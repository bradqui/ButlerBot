"""
Starglance cog for Red-DiscordBot: ButlerBot as the product expert for Starglance, an open-source Star Citizen
companion app (https://www.starglance.app, source at github.com/bradqui/starglance).

Support (2026-12-04). In servers that switch it on (`[p]starglance ai on`), the AI chat gets three lookups, so
`[p]ai`, `[p]butler` and @mentions there answer Starglance questions:
- starglance_docs: the docs site's pages, the README, the changelog and the hub API reference, by page or keyword.
  A map of the pages goes into the AI's system prompt (`guide_prompt_lines`), so it can pick pages by name.
- starglance_code: the source code at the latest releases and main (search, read numbered lines, list a folder), so
  it can answer what the docs don't and tell a bug from expected behaviour.
- starglance_issues: GitHub issues and pull requests (search, or one by number with its comments).

The docs and code come from GitHub's source downloads (`refresh`, hourly): the newest KEEP_RELEASES releases and main,
unpacked under this cog's data folder. Docs are read from main, since the site is built from it.

Help channels (`[p]starglance support add`): in a forum each post is answered; in a text channel each new message gets
its own thread. The asker's follow-ups are answered without an @mention (the Claude cog's `guide_claims_message` hook).
The first answer carries Solved and Ask a human buttons; after Ask a human the bot only answers @mentions there.

Hub link (2026-12-04). A server can connect its org's Starglance hub (`[p]starglance hub connect`: the address and an
API key with the read scope, plus invites for `[p]fleet invite`). ButlerBot follows the hub's event stream and:
- posts one card per op in the ops channel, updated as it changes (signups, open places, live, ended with the
  after-action totals); a ping line for the ops role 30 minutes before, and one for the players when it starts;
- posts short alerts (downed, ship lost) in an alerts channel, if one is set;
- lets admins choose what it announces and when (`[p]starglance hub notices`: a switch per notice, how early op
  cards appear, alerts only during ops, quiet hours);
- answers `[p]fleet` / `/fleet` (who's on) and `[p]ops`, and gives the AI chat starglance_fleet and starglance_ops.
The hub client and the card helpers are in hub.py.

Hosting requests (2026-12-04). A front-desk card (`[p]starglance hosting setup #desk #staff`) has Request a hub and
Read the terms. The request form (org name, address, size, RSI page, and agreeing to the terms) is checked against
Spaceport's rules and what's taken, then lands in the staff channel as a card with Approve, Ask a question and
Deny. Approve has Spaceport create the hub at once (its provisioning API, on its Docker network; hosting.py) and
DMs the requester the single-use setup link (a private thread if their DMs are closed), with a Get a new link
button for when the hub restarted before they used it.
The terms are a list staff edit in a menu (TermsView) or one at a time by command. From then on the bot keeps who's
responsible for each hub (`hosted`): staff can message them (Reply comes back to the staff channel), change them, and
turn the hub off and on (Spaceport pauses it, its data stays). If that person leaves the server, staff are told and the
hub is turned off a day later (`hosting leaving`), and turned on again if they come back or someone takes it over.

Issue reports (2026-12-04; feature requests 2026-12-09). With a review channel set (`[p]starglance issues
#channel`), the AI chat gets starglance_report_issue. When someone asks it to open an issue (a bug or a feature
request), in any channel, it writes one up and sends it; for a likely bug it found itself, it offers first. Bugs take
the shape of Starglance's bug form; reports.py cleans out keys, invite links, hub addresses and the like. Staff see
each as a card with File it, Edit and Reject; File it opens the GitHub issue (label bug or enhancement; Red's shared
token `github`, which needs Issues: write) and the reporter hears back in their conversation.
"""

import asyncio
import hashlib
import importlib.util
import json
import logging
import math
import os
import re
import shutil
import sys
import tarfile
import time
import unicodedata
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone, tzinfo
from io import BytesIO
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

import aiohttp
import discord
from discord.ext import tasks
from redbot.core import Config, app_commands, checks, commands
from redbot.core.bot import Red
from redbot.core.data_manager import cog_data_path


def _load_butlerui():
    """The shared style module (../_shared/butlerui.py), re-read when the file changes."""
    path = Path(__file__).resolve().parent.parent / "_shared" / "butlerui.py"
    module, mtime = sys.modules.get("butlerui"), path.stat().st_mtime
    if module is None or getattr(module, "_mtime", None) != mtime:
        spec = importlib.util.spec_from_file_location("butlerui", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module._mtime = mtime
        sys.modules["butlerui"] = module
    return module


def _load_sibling(name: str):
    """A module next to this file (loaded by path, like butlerui, so the tests can load it the same way)."""
    path = Path(__file__).resolve().parent / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"starglance_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ui = _load_butlerui()
hublib = _load_sibling("hub")
hostlib = _load_sibling("hosting")
bugslib = _load_sibling("reports")
log = logging.getLogger("red.starglance")


# ==========================================
#                 CONSTANTS
# ==========================================

TOPIC = "🛰️"
REPO = "bradqui/starglance"
SITE = "https://www.starglance.app"
GITHUB = f"https://github.com/{REPO}"
API = "https://api.github.com"
TARBALL_URL = "https://codeload.github.com/" + REPO + "/tar.gz/{ref}"
ISSUE_FORM = f"{GITHUB}/issues/new?template=bug_report.yml"

KEEP_RELEASES = 3                 # the newest releases kept for reading code, plus main
REFRESH_SECONDS = 3600
MAX_TARBALL = 60 * 1024 * 1024
MAX_SOURCE_FILE = 400 * 1024      # bigger files (generated data) aren't kept
SOURCE_EXTENSIONS = {
    ".py", ".pyi", ".ts", ".js", ".mjs", ".mts", ".svelte", ".vue", ".css", ".html", ".md", ".toml", ".json",
    ".yml", ".yaml", ".ini", ".cfg", ".txt", ".ps1", ".bat", ".cmd", ".sh", ".iss", ".spec", ".sql", ".env",
    ".example", ".conf",
}
SKIP_DIRS = {".git", "node_modules", "dist", "__pycache__", ".venv", "fixtures", "captures", "brand", "public",
             ".pytest_cache"}
SKIP_FILES = {"uv.lock", "package-lock.json", "pnpm-lock.yaml", "yarn.lock"}

# Docs read from main: (repo path, page id, link). Site pages are added from site/**.md.
REPO_DOCS = [
    ("README.md", "readme", GITHUB),   # GitHub shows it on the repo page, with its anchors
    ("CHANGELOG.md", "changelog", f"{GITHUB}/blob/main/CHANGELOG.md"),
    ("CONTRIBUTING.md", "contributing", f"{GITHUB}/blob/main/CONTRIBUTING.md"),
    ("docs/HUB_API.md", "hub-api", f"{GITHUB}/blob/main/docs/HUB_API.md"),
    ("docs/FIELDS.md", "fields", f"{GITHUB}/blob/main/docs/FIELDS.md"),
    ("docs/REPORTS.md", "reports", f"{GITHUB}/blob/main/docs/REPORTS.md"),
    ("docs/THEMES.md", "themes", f"{GITHUB}/blob/main/docs/THEMES.md"),
    ("deploy/README.md", "deploy", f"{GITHUB}/blob/main/deploy/README.md"),
]
PAGE_CHARS = 14000                # one page in a docs lookup (the changelog: its newest part)
SECTION_CHARS = 1800              # one search hit
SEARCH_HITS = 6
CODE_HITS = 40
READ_LINES = 250
LIST_ENTRIES = 150
ISSUE_CACHE_SECONDS = 600
STOPWORDS = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "it", "is", "my", "i", "how", "do", "does", "what",
             "why", "when", "can", "for", "with", "not", "be", "this", "that", "me", "you", "are", "at", "from"}

HUMAN_NOTE = "Staff will take a look."

# Hub link
FRESH_MS = 10 * 60 * 1000         # older events (caught up after a restart) update cards but never ping
FLEET_CACHE_SECONDS = 60
OPS_POLL_MINUTES = 5              # signups have no events: cards of open ops are redrawn this often
OP_KEEP_DAYS = 14                 # finished ops' card records are forgotten after this
ALERT_GAP_SECONDS = 120           # the same alert about the same person, at most this often
HUB_RETRY_SECONDS = 1800          # after the hub refuses the key

# Hosting requests
PROVISION_WAIT_SECONDS = 300      # how long a new hub may take to come up
PROVISION_POLL_SECONDS = 5
PROVISION_BUSY_TRIES = 30         # Spaceport runs one action at a time: wait for it this many times (10 s apart)
SWITCH_BUSY_TRIES = 6             # turning a hub off or on: the same wait, shorter (someone is waiting for it)
SWITCH_WAIT_SECONDS = 240
OWNER_GAPS = {"restart": 300, "update": 60, "channel": 60}   # seconds before an owner can do the same to a hub again
MY_HUBS_MAX = 10                  # hubs on one person's list
SWITCH_RETRY_HOURS = 1            # when a hub couldn't be turned off after its owner left
TERMS_FILE_MAX = 20000            # characters in an imported terms file
LEFT_REASON = "Its owner left the server"

# Issue reports (bugs and feature requests)
DRAFTS_PER_DAY = 3                # per person, unless the server sets its own (`issues limit`); staff aren't limited
DRAFTS_WAITING_MAX = 25           # per server, waiting for staff
REPORT_TOOL = {
    "name": "starglance_report_issue",
    "description": (
        "Send a bug report or a feature request about Starglance to the team. Staff review every one and decide "
        "whether to file it as a public GitHub issue, so send it whenever someone asks you to open, file, capture "
        "or pass on an issue. Write it as the person would: plain facts, no names, keys, invite links or hub "
        "addresses."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": ["bug", "feature"],
                     "description": "bug: something doesn't work. feature: something new or different they want."},
            "title": {"type": "string", "description": "Short and specific, like 'Cockpit stays on Waiting for Star "
                                                         "Citizen after the 4.2 patch' or 'Setting for what closing "
                                                         "the window does'."},
            "what": {"type": "string", "description": "Bug: what happened, and what they expected instead. Feature: "
                                                      "what they want, keeping their own wording and options."},
            "steps": {"type": "string", "description": "Bug: what they were doing when it happened. Feature: why it "
                                                       "would help, or how they'd use it."},
            "version": {"type": "string", "description": "Their Starglance version, like 1.4.0 (bugs: needed)."},
            "part": {"type": "string", "enum": bugslib.PARTS},
            "game": {"type": "string", "description": "Star Citizen channel and patch, like LIVE 4.2."},
            "logs": {"type": "string", "description": "Bugs: the log lines around the problem, if they shared any (at "
                                                      "most 40 lines)."},
            "evidence": {"type": "string", "description": "For the team: what the docs say and what the code does, "
                                                          "with file and line (how it works today, for a feature)."},
        },
        "required": ["kind", "title", "what"],
        "additionalProperties": False,
    },
}
FLEET_TOOL = {
    "name": "starglance_fleet",
    "description": (
        "This server's Starglance fleet right now: who's on, in which ship and seat, where, on which mission and in "
        "which wing. With `member`, that member even if they're offline (with when they were last seen)."
    ),
    "input_schema": {
        "type": "object",
        "properties": {"member": {"type": "string", "description": "A member's name or in-game handle."}},
        "additionalProperties": False,
    },
}
OPS_TOOL = {
    "name": "starglance_ops",
    "description": (
        "This server's Starglance ops (planned group play on the fleet page): posted and live ones with their time, "
        "commander, who's going and open places; with include_ended, recent ended and cancelled ones and how "
        "they went. Each has a link to sign up on the fleet page."
    ),
    "input_schema": {
        "type": "object",
        "properties": {"include_ended": {"type": "boolean"}},
        "additionalProperties": False,
    },
}
THREAD_KEEP_DAYS = 60             # help threads' state (owner, solved, handed to a person) is forgotten after this

DOCS_TOOL = {
    "name": "starglance_docs",
    "description": (
        "Starglance's documentation: the docs site's guide pages, FAQ and troubleshooting, the README, the "
        "changelog (newest first), the hub API reference and self-hosting notes. Ask for pages by id from the "
        "docs map in your instructions, and/or search for words (an error message, a setting, a symptom). "
        "Returns the text with a link to each page or section."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "pages": {"type": "array", "items": {"type": "string"}, "description": "Up to 3 page ids from the docs map."},
            "search": {"type": "string", "description": "Words to search for across every page."},
        },
        "additionalProperties": False,
    },
}
CODE_TOOL = {
    "name": "starglance_code",
    "description": (
        "Starglance's source code (the Windows agent and the hub in Python, the web page in Svelte, the shared "
        "schema, the docs) at a release or main. action \"search\": lines containing the query (case-insensitive "
        "words or phrase; or a regular expression with regex true), optionally only under `path`. \"read\": "
        "numbered lines of one file (a unique end of its path is enough), up to 250 at a time. \"list\": the files "
        "and folders in a folder (\"\" for the top). Use it when the docs don't settle a question, or to check "
        "whether something is a bug."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["search", "read", "list"]},
            "query": {"type": "string", "description": "search: what to look for."},
            "regex": {"type": "boolean", "description": "search: treat the query as a regular expression."},
            "path": {"type": "string", "description": "search: a folder to look in; read: the file; list: the folder."},
            "start_line": {"type": "integer"},
            "end_line": {"type": "integer"},
            "version": {"type": "string", "description": "A release such as 1.3.0, or main. Default: the latest release."},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
}
ISSUES_TOOL = {
    "name": "starglance_issues",
    "description": (
        "Starglance's GitHub issues and pull requests: search them for a known bug or a feature request, or read "
        "one by number with its comments."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "search": {"type": "string", "description": "Words to search issue titles and text for."},
            "number": {"type": "integer", "description": "Read this issue or pull request in full."},
            "state": {"type": "string", "enum": ["open", "closed", "all"], "description": "Default: all."},
        },
        "additionalProperties": False,
    },
}


# ==========================================
#              DOCS: PARSING
# ==========================================

def vitepress_slug(text: str) -> str:
    """A heading's anchor on the VitePress site (the same rules as its default slugify)."""
    text = unicodedata.normalize("NFKD", text)
    text = re.sub(r"[̀-ͯ]", "", text)
    text = re.sub(r"[\u0000-\u001f]", "", text)
    text = re.sub(r"[\s~`!@#$%^&*()\-_+=\[\]{}|\\;:\"'“”‘’<>,.?/]+", "-", text)
    text = re.sub(r"-{2,}", "-", text).strip("-")
    text = re.sub(r"^(\d)", r"_\1", text)
    return text.lower()


def github_slug(text: str) -> str:
    """A heading's anchor on GitHub."""
    text = re.sub(r"[^\w\- ]", "", text.strip().lower())
    return text.replace(" ", "-")


def plain_heading(text: str) -> str:
    """Heading text without markdown links, code ticks or emphasis."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return re.sub(r"[`*_]", "", text).strip()


@dataclass
class Section:
    page: str
    heading: str
    url: str
    text: str


@dataclass
class Page:
    id: str
    title: str
    url: str
    text: str
    sections: List[Section] = field(default_factory=list)


HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*(?:\{#([\w-]+)\})?\s*$")


def parse_page(page_id: str, text: str, url: str, site: bool) -> Page:
    """A markdown page split into sections at its #, ## and ### headings, each with its link."""
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            front = text[3:end]
            text = text[end + 4:].lstrip("\n")
            title = re.search(r"^title:\s*(.+)$", front, re.M)
        else:
            title = None
    else:
        title = None
    sections, heading, anchor, buf = [], None, "", []
    fence = False
    page_title = title.group(1).strip().strip("\"'") if title else ""

    def flush():
        body = "\n".join(buf).strip()
        if body or heading:
            link = f"{url}#{anchor}" if anchor else url
            sections.append(Section(page_id, heading or page_title or page_id, link, body))

    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
        match = None if fence else HEADING_RE.match(line)
        if match:
            level, raw, custom = len(match.group(1)), match.group(2), match.group(3)
            if level == 1 and not page_title:
                page_title = plain_heading(raw)
            flush()
            buf = []
            heading = plain_heading(raw)
            anchor = "" if level == 1 else (custom or (vitepress_slug(heading) if site else github_slug(heading)))
            continue
        buf.append(line)
    flush()
    return Page(page_id, page_title or page_id, url, text.strip(), sections)


def site_page(path: str) -> Tuple[str, str]:
    """(page id, URL) for a file under site/: site/guide/cockpit.md -> guide/cockpit, /guide/cockpit."""
    rel = path[len("site/"):-len(".md")]
    if rel == "index":
        return "home", SITE + "/"
    if rel.endswith("/index"):
        rel = rel[:-len("/index")]
    return rel, f"{SITE}/{rel}"


def build_docs(files: Dict[str, str]) -> Dict[str, Page]:
    """Every doc page in a source tree, by page id: the site's pages first (in path order), then REPO_DOCS."""
    pages = {}
    for path in sorted(p for p in files if p.startswith("site/") and p.endswith(".md") and "/." not in p):
        page_id, url = site_page(path)
        pages[page_id] = parse_page(page_id, files[path], url, site=True)
    for path, page_id, url in REPO_DOCS:
        if path in files:
            pages[page_id] = parse_page(page_id, files[path], url, site=False)
    return pages


def person_name(user) -> str:
    """"Alex (@alex99)", ready for card text: staff cards name people this way, beside the mention."""
    esc = discord.utils.escape_markdown
    return f"{esc(user.display_name)} (@{esc(user.name)})"


def words(text: str) -> List[str]:
    return [w for w in re.findall(r"[a-z0-9][a-z0-9_.\-]*[a-z0-9]|[a-z0-9]", text.lower()) if w not in STOPWORDS]


def search_docs(pages: Dict[str, Page], query: str, limit: int = SEARCH_HITS) -> List[Tuple[float, Section]]:
    """
    Sections ranked for a query: each word's matches (in the heading count triple) weighted by how rare the word is
    across sections, plus a bonus when the whole query appears as written.
    """
    terms = list(dict.fromkeys(words(query)))
    sections = [s for p in pages.values() for s in p.sections]
    if not terms or not sections:
        return []
    lowered = [(s, s.heading.lower(), s.text.lower()) for s in sections]
    weight = {}
    for t in terms:
        df = sum(1 for _, h, b in lowered if t in h or t in b)
        weight[t] = math.log(1 + len(sections) / (1 + df)) if df else 0.0
    phrase = query.strip().lower()
    scored = []
    for s, h, b in lowered:
        score = sum(weight[t] * (3 * h.count(t) + min(b.count(t), 10)) for t in terms)
        if score <= 0:
            continue
        if len(phrase) > 3 and phrase in b:
            score += 5
        matched = sum(1 for t in terms if t in h or t in b)
        score *= matched / len(terms)
        scored.append((score, s))
    scored.sort(key=lambda x: -x[0])
    return scored[:limit]


# ==========================================
#              SOURCE: UNPACKING
# ==========================================

def keep_source(path: str, size: int) -> bool:
    parts = path.split("/")
    if any(p in SKIP_DIRS or p.startswith(".") and p not in (".github",) for p in parts[:-1]):
        return False
    name = parts[-1]
    if name in SKIP_FILES or size > MAX_SOURCE_FILE:
        return False
    ext = os.path.splitext(name)[1].lower()
    return ext in SOURCE_EXTENSIONS or name in ("Dockerfile", "LICENSE", "Makefile")


def unpack_tarball(raw: bytes, dest: Path) -> int:
    """
    Unpack GitHub's source download into `dest` (replacing it): text files only, the top folder stripped, nothing
    outside `dest`, no links. Returns how many files were kept.
    """
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    kept = 0
    with tarfile.open(fileobj=BytesIO(raw), mode="r:gz") as tar:
        for member in tar:
            if not member.isfile():
                continue
            parts = member.name.replace("\\", "/").split("/")[1:]   # drop "starglance-<sha>/"
            if not parts or any(p in ("", "..") for p in parts) or member.name.startswith("/"):
                continue
            rel = "/".join(parts)
            if not keep_source(rel, member.size):
                continue
            handle = tar.extractfile(member)
            if handle is None:
                continue
            target = tmp.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(handle.read())
            kept += 1
    shutil.rmtree(dest, ignore_errors=True)
    tmp.rename(dest)
    return kept


async def read_all(content, limit: int) -> bytes:
    """
    A whole response body, up to `limit` bytes. (aiohttp's content.read(n) returns as soon as some data arrives, so
    it gave back a cut-off download; read every chunk to the end instead.)
    """
    data = bytearray()
    async for chunk in content.iter_chunked(1 << 16):
        data += chunk
        if len(data) > limit:
            raise RuntimeError("The source download is too large.")
    return bytes(data)


def read_tree(root: Path) -> Dict[str, str]:
    """Every kept file under `root` as text, by its path with forward slashes."""
    files = {}
    for path in root.rglob("*"):
        if path.is_file():
            files[path.relative_to(root).as_posix()] = path.read_bytes().decode("utf-8", errors="replace")
    return files


def label_dir(label: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", label)


def norm_version(text: str) -> str:
    return (text or "").strip().lower().lstrip("v")


# ==========================================
#              SOURCE: LOOKUPS
# ==========================================

def code_search(files: Dict[str, str], query: str, *, regex: bool = False, under: str = "") -> str:
    """Lines matching a query, as `path:line: text`, grouped in path order, at most CODE_HITS."""
    under = under.strip().strip("/")
    paths = sorted(p for p in files if not under or p == under or p.startswith(under + "/"))
    if regex:
        try:
            pattern = re.compile(query, re.I)
        except re.error as e:
            return f"That regular expression doesn't work: {e}."
        test = pattern.search
    else:
        phrase = query.strip().lower()
        terms = [w for w in phrase.split() if w]
        if not terms:
            return "Give something to search for."

        def test(line, phrase=phrase, terms=terms):
            low = line.lower()
            return phrase in low or (len(terms) > 1 and all(t in low for t in terms))
    hits, files_hit, total = [], set(), 0
    for path in paths:
        for n, line in enumerate(files[path].splitlines(), 1):
            if len(line) > 400:
                line = line[:400]
            if test(line):
                total += 1
                files_hit.add(path)
                if len(hits) < CODE_HITS:
                    hits.append(f"{path}:{n}: {line.strip()[:200]}")
    if not hits:
        return f"No lines match {query!r}" + (f" under {under}/" if under else "") + "."
    head = f"{total} matching lines in {len(files_hit)} files" + (f" (first {CODE_HITS})" if total > CODE_HITS else "")
    return head + ":\n" + "\n".join(hits)


def find_file(files: Dict[str, str], path: str) -> Tuple[Optional[str], List[str]]:
    """(the file `path` means, other candidates): an exact path, else a unique file whose path ends with it."""
    path = path.strip().lstrip("./").strip("/")
    if path in files:
        return path, []
    found = [p for p in files if p.endswith("/" + path) or p == path]
    if len(found) == 1:
        return found[0], []
    if not found:
        name = path.rsplit("/", 1)[-1].lower()
        found = [p for p in files if p.rsplit("/", 1)[-1].lower() == name]
        if len(found) == 1:
            return found[0], []
    return None, sorted(found)[:15]


def code_read(files: Dict[str, str], path: str, start: Optional[int], end: Optional[int]) -> str:
    found, others = find_file(files, path or "")
    if found is None:
        if others:
            return f"Several files match {path!r}:\n" + "\n".join(others)
        return f"There's no file {path!r}. Use action list or search to find it."
    lines = files[found].splitlines()
    total = len(lines)
    start = max(1, int(start or 1))
    end = int(end or start + 199)
    end = min(total, max(start, end), start + READ_LINES - 1)
    if start > total:
        return f"{found} has only {total} lines."
    width = len(str(end))
    body = "\n".join(f"{n:>{width}}  {lines[n - 1]}" for n in range(start, end + 1))
    return f"{found} (lines {start}-{end} of {total}):\n{body}"


def code_list(files: Dict[str, str], path: str) -> str:
    folder = (path or "").strip().strip("/")
    prefix = folder + "/" if folder else ""
    dirs: Dict[str, int] = {}
    entries = []
    for p in sorted(files):
        if not p.startswith(prefix):
            continue
        rest = p[len(prefix):]
        if "/" in rest:
            top = rest.split("/", 1)[0]
            dirs[top] = dirs.get(top, 0) + 1
        else:
            entries.append(f"{rest} ({max(1, len(files[p]) // 1024)} KB)")
    if not dirs and not entries:
        return f"There's no folder {folder!r}."
    out = [f"{d}/ ({n} files)" for d, n in sorted(dirs.items())] + entries
    more = len(out) - LIST_ENTRIES
    return (f"{folder or 'The top'}/:\n" if folder else "The top folder:\n") + "\n".join(out[:LIST_ENTRIES]) + \
        (f"\n…and {more} more" if more > 0 else "")


# ==========================================
#                 HELP BUTTONS
# ==========================================

class HelpButton(discord.ui.DynamicItem[discord.ui.Button],
                 template=r"sg:help:(?P<action>solved|human):(?P<tid>[0-9]+)"):
    """Solved and Ask a human, on the first answer in a help thread. Work after restarts."""
    LOOKS = {"solved": ("Solved", "✅"), "human": ("Ask a human", "🙋")}

    def __init__(self, action: str, tid: int):
        label, emoji = self.LOOKS[action]
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=discord.ButtonStyle.secondary,
                                           custom_id=f"sg:help:{action}:{tid}"))
        self.action, self.tid = action, int(tid)

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["action"], int(match["tid"]))

    async def callback(self, interaction: discord.Interaction):
        cog = interaction.client.get_cog("Starglance")
        if cog is not None and interaction.guild is not None:
            await cog.on_help_button(interaction, self.action, self.tid)


class HostButton(discord.ui.DynamicItem[discord.ui.Button],
                 template=r"sg:host:(?P<action>[a-z]+):(?P<gid>[0-9]+)(?::(?P<rid>[0-9a-f]{8}))?"):
    """Hosting buttons: the front desk's, the staff card's and the requester's (in DMs: so the guild is in the ID)."""
    LOOKS = {"request": ("Request a hub", discord.ButtonStyle.primary), "terms": ("Read the terms", None),
             "approve": ("Approve", discord.ButtonStyle.primary), "ask": ("Ask a question", None),
             "deny": ("Deny", None), "retry": ("Try again", discord.ButtonStyle.primary),
             "showlink": ("Show setup link", None), "reply": ("Reply", discord.ButtonStyle.primary),
             "link": ("Get a new link", None), "mine": ("My hub", None)}

    def __init__(self, action: str, gid: int, rid: Optional[str] = None):
        label, style = self.LOOKS.get(action, (action, None))
        custom = f"sg:host:{action}:{gid}" + (f":{rid}" if rid else "")
        super().__init__(discord.ui.Button(label=label, style=style or discord.ButtonStyle.secondary,
                                           custom_id=custom))
        self.action, self.gid, self.rid = action, int(gid), rid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["action"], int(match["gid"]), match["rid"])

    async def callback(self, interaction: discord.Interaction):
        cog = interaction.client.get_cog("Starglance")
        if cog is not None:
            await cog.on_host_button(interaction, self.action, self.gid, self.rid)


class HubButton(discord.ui.DynamicItem[discord.ui.Button],
                template=r"sg:hub:(?P<action>[a-z]+):(?P<gid>[0-9]+):(?P<slug>[a-z0-9-]{1,32})"):
    """
    A hosted hub's buttons: staff's on its card, and its owner's on theirs (often in DMs: so the guild is in the ID).
    The actions on the owner's card start with "my", so a press says which of the two cards it's on.
    """
    LOOKS = {"message": ("Message owner", None), "owner": ("Change owner", None), "own": ("Set owner", None),
             "restart": ("Restart", None), "update": ("Update", None), "channel": ("Release channel", None),
             "dorestart": ("Restart it", discord.ButtonStyle.primary),
             "doupdate": ("Update it", discord.ButtonStyle.primary),
             "dobeta": ("Switch to Beta", discord.ButtonStyle.primary),
             "dostable": ("Switch to Stable", discord.ButtonStyle.primary), "back": ("Back", None),
             "open": ("Manage", None), "list": ("All my hubs", None), "ask": ("Ask the staff", None), "off": ("Turn off", None),
             "offnow": ("Turn off now", None), "keep": ("Keep it on", None),
             "on": ("Turn on", discord.ButtonStyle.primary),
             "forget": ("Remove from list", discord.ButtonStyle.primary), "reply": ("Reply", discord.ButtonStyle.primary)}

    def __init__(self, action: str, gid: int, slug: str):
        label, style = self.LOOKS.get(action[2:] if action.startswith("my") else action, (action, None))
        super().__init__(discord.ui.Button(label=label, style=style or discord.ButtonStyle.secondary,
                                           custom_id=f"sg:hub:{action}:{gid}:{slug}"))
        self.action, self.gid, self.slug = action, int(gid), slug

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["action"], int(match["gid"]), match["slug"])

    async def callback(self, interaction: discord.Interaction):
        cog = interaction.client.get_cog("Starglance")
        if cog is not None:
            await cog.on_hub_button(interaction, self.action, self.gid, self.slug)


class PrivateCard:
    """A private card a button was pressed on. Discord only lets it be edited through the interaction."""

    def __init__(self, interaction: discord.Interaction):
        self.interaction, self.id = interaction, interaction.message.id

    async def edit(self, **kwargs):
        await self.interaction.followup.edit_message(self.id, **kwargs)


def pressed_card(interaction: discord.Interaction):
    """The card a button was pressed on, as something with .id and .edit()."""
    message = interaction.message
    return PrivateCard(interaction) if message is not None and message.flags.ephemeral else message


class BugButton(discord.ui.DynamicItem[discord.ui.Button],
                template=r"sg:bug:(?P<action>file|edit|reject):(?P<gid>[0-9]+):(?P<did>[0-9a-f]{8})"):
    """File it, Edit and Reject on an issue report's staff card."""
    LOOKS = {"file": ("File it", discord.ButtonStyle.primary), "edit": ("Edit", discord.ButtonStyle.secondary),
             "reject": ("Reject", discord.ButtonStyle.secondary)}

    def __init__(self, action: str, gid: int, did: str):
        label, style = self.LOOKS[action]
        super().__init__(discord.ui.Button(label=label, style=style, custom_id=f"sg:bug:{action}:{gid}:{did}"))
        self.action, self.gid, self.did = action, int(gid), did

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["action"], int(match["gid"]), match["did"])

    async def callback(self, interaction: discord.Interaction):
        cog = interaction.client.get_cog("Starglance")
        if cog is not None and interaction.guild is not None:
            await cog.on_bug_button(interaction, self.action, self.did)


def help_view(tid: int, *, human: bool = True) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(HelpButton("solved", tid))
    if human:
        view.add_item(HelpButton("human", tid))
    return view


def thread_name(message: discord.Message) -> str:
    """A help thread's name: the question's first line, or who asked."""
    text = re.sub(r"<[@#][!&]?\d+>", "", message.content or "").strip()
    first = text.splitlines()[0].strip() if text else ""
    return ui.truncate(first, 90) if len(first) >= 3 else f"Question from {message.author.display_name}"[:90]


# ==========================================
#                   THE COG
# ==========================================

@dataclass
class Snapshot:
    label: str          # "1.3.0" or "main"
    files: Dict[str, str]


class Starglance(commands.Cog):
    """Starglance help: the AI knows Starglance's docs and code, and help channels get answers."""

    GUIDE_ROUNDS = 8          # reading code takes a few lookups
    GUIDE_RESULT_CHARS = 20000
    GUIDE_COUNTS = True       # product questions count toward the daily AI limit

    def __init__(self, bot: Red):
        self.bot = bot
        self.config = Config.get_conf(self, identifier=6203948175, force_registration=True)
        self.config.register_guild(ai=False, support_channels=[], human_role=None, threads={},
                                   hub={}, hub_error=None, hub_last_t=0, hub_links={}, hub_ops={},
                                   ops_channel=None, ops_role=None, alerts_channel=None, notices={},
                                   hosting={}, host_requests={}, hosted={}, issues_channel=None, issue_drafts={},
                                   issues_limit=DRAFTS_PER_DAY)
        self.root = cog_data_path(self) / "source"
        self.index: dict = {}                   # what's on disk: {"releases": [...], "main": {...}, "checked": iso}
        self.docs: Dict[str, Page] = {}
        self._trees: Dict[str, Snapshot] = {}
        self._on: Set[int] = set()       # servers that switched Starglance knowledge on (it's off by default)
        self._support: Dict[int, Set[int]] = {}
        self._refresh_lock = asyncio.Lock()
        self._issue_cache: Dict[str, Tuple[float, str]] = {}
        self.refresh_error: Optional[str] = None
        self.token_problem: Optional[str] = None
        # hub link
        self._hubs: Dict[int, "hublib.HubClient"] = {}
        self._followers: Dict[int, asyncio.Task] = {}
        self._hub_seen: Dict[int, deque] = {}
        self._fleet_cache: Dict[int, Tuple[float, dict]] = {}
        self._op_locks: Dict[Tuple[int, int], asyncio.Lock] = {}
        self._alerted: Dict[Tuple[int, str, str], float] = {}
        self._live_ops: Dict[int, Tuple[float, List[dict]]] = {}   # guild: (when read, its running ops)
        # hosting
        self._drafts: Dict[Tuple[int, int], dict] = {}       # (guild, user): what they typed, if it was refused
        self._provisioning: Dict[Tuple[int, str], asyncio.Task] = {}
        self._live: Dict[str, dict] = {}                     # address: what Spaceport last said about that hub
        self._upkeep_at: Dict[Tuple[int, str, str], float] = {}   # (guild, address, action): when its owner last did it
        self._hub_busy: Dict[Tuple[int, str], str] = {}      # (guild, address): what's being done to a hosted hub
        self._issue_channels: Dict[int, int] = {}            # guild: where issue reports go for review

    async def cog_load(self):
        self.bot.add_dynamic_items(HelpButton, HostButton, HubButton, BugButton)
        for gid, data in (await self.config.all_guilds()).items():
            if data.get("ai"):
                self._on.add(gid)
            if data.get("support_channels"):
                self._support[gid] = set(data["support_channels"])
            if data.get("issues_channel"):
                self._issue_channels[gid] = data["issues_channel"]
            hub = data.get("hub") or {}
            if hub.get("url") and hub.get("key"):
                self._start_hub(gid, hub["url"], hub["key"])
            for rid, req in (data.get("host_requests") or {}).items():
                if req.get("state") == "creating":   # a restart while Spaceport was making it: pick it up again
                    self._start_provision(gid, rid)
        await asyncio.to_thread(self._load_local)
        self.refresh_loop.start()
        self.ops_loop.start()
        self.hosting_loop.start()

    async def cog_unload(self):
        self.refresh_loop.cancel()
        self.ops_loop.cancel()
        self.hosting_loop.cancel()
        self.bot.remove_dynamic_items(HelpButton, HostButton, HubButton, BugButton)
        for task in self._provisioning.values():
            task.cancel()
        for gid in list(self._hubs):
            await self._stop_hub(gid)

    # ---------- what's on disk ----------

    def _load_local(self):
        """Read the index and main's docs from disk, so answers work at once after a restart."""
        try:
            self.index = json.loads((self.root / "index.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.index = {}
            return
        main = self.root / "main"
        if main.is_dir():
            self.docs = build_docs(read_tree(main))

    def releases(self) -> List[dict]:
        return list(self.index.get("releases") or [])

    def versions(self) -> List[str]:
        return [r["version"] for r in self.releases()] + (["main"] if self.index.get("main") else [])

    def snapshot(self, version: Optional[str]) -> Tuple[Optional[Snapshot], str]:
        """The source tree a version means (default: the latest release), or (None, why not)."""
        available = self.versions()
        if not available:
            return None, "Starglance's source hasn't been downloaded yet. Try again in a few minutes."
        wanted = norm_version(version or "")
        if wanted in ("", "latest", "release"):
            label = available[0]
        elif wanted in ("main", "master", "dev", "unreleased"):
            label = "main" if "main" in available else available[0]
        elif wanted in available:
            label = wanted
        else:
            return None, (f"I only have {', '.join(available)}. Version {wanted} isn't one of them, so use the "
                          "nearest, and say the code may differ.")
        if label not in self._trees:
            folder = self.root / label_dir(label)
            if not folder.is_dir():
                return None, f"The source for {label} isn't on disk yet."
            self._trees[label] = Snapshot(label, read_tree(folder))
            while len(self._trees) > KEEP_RELEASES + 1:
                self._trees.pop(next(iter(self._trees)))
        return self._trees[label], ""

    # ---------- downloading ----------

    async def _github_headers(self) -> dict:
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "ButlerBot-Starglance"}
        try:
            token = (await self.bot.get_shared_api_tokens("github")).get("token")
        except Exception:
            token = None
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    async def _http_json(self, url: str, params: Optional[dict] = None):
        """
        A GitHub API read. The token (when set) is only for higher rate limits here: if GitHub refuses it for a read
        (a typo, an expired token, or an endpoint that doesn't take fine-grained tokens: 401, 403 or 422), it's tried again
        without it, so docs, code and issue lookups keep working. Filing still needs a working token.
        """
        headers = await self._github_headers()
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
            async with session.get(url, params=params, headers=headers) as resp:
                # 422: the search API's answer when a fine-grained token "can't see" what the query names
                if resp.status in (401, 403, 422) and "Authorization" in headers:
                    self.token_problem = f"GitHub refused the token for reading ({resp.status})"
                    log.warning("GitHub refused the token for %s (%s); trying without it", url, resp.status)
                else:
                    if resp.status >= 400:
                        raise RuntimeError(f"GitHub answered {resp.status} for {url}")
                    return await resp.json(content_type=None)
            headers.pop("Authorization", None)
            async with session.get(url, params=params, headers=headers) as resp:
                if resp.status >= 400:
                    raise RuntimeError(f"GitHub answered {resp.status} for {url}")
                return await resp.json(content_type=None)

    async def token_status(self) -> str:
        """Whether GitHub takes the token (a read of the repo), for the settings card."""
        try:
            token = (await self.bot.get_shared_api_tokens("github")).get("token")
        except Exception:
            token = None
        if not token:
            return "Not set (only filing issues needs one)"
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
                async with session.get(f"{API}/repos/{REPO}", headers=await self._github_headers()) as resp:
                    if resp.status == 200:
                        return "Works"
                    return f"⚠️ GitHub refused it ({resp.status}): check it, or make a new one"
        except (aiohttp.ClientError, TimeoutError):
            return "Couldn't reach GitHub to check it"

    async def _http_bytes(self, url: str) -> bytes:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as session:
            async with session.get(url, headers={"User-Agent": "ButlerBot-Starglance"}) as resp:
                if resp.status >= 400:
                    raise RuntimeError(f"GitHub answered {resp.status} for {url}")
                return await read_all(resp.content, MAX_TARBALL)

    async def refresh(self, force: bool = False) -> str:
        """
        Bring the source on disk up to date: the newest KEEP_RELEASES releases and main. Downloads only what's new.
        Returns a line saying what happened.
        """
        async with self._refresh_lock:
            try:
                raw_releases = await self._http_json(f"{API}/repos/{REPO}/releases", {"per_page": 15})
                main = await self._http_json(f"{API}/repos/{REPO}/commits/main")
            except Exception as e:
                self.refresh_error = "couldn't reach GitHub"
                log.warning("Starglance refresh failed: %s", e)
                return "❌ Couldn't reach GitHub to check for new versions."
            releases = []
            for r in raw_releases or []:
                if r.get("draft") or not r.get("tag_name"):
                    continue
                releases.append({"tag": r["tag_name"], "version": norm_version(r["tag_name"]),
                                 "published": r.get("published_at") or "", "prerelease": bool(r.get("prerelease")),
                                 "url": r.get("html_url") or f"{GITHUB}/releases"})
            releases = releases[:KEEP_RELEASES]
            sha = (main or {}).get("sha") or ""
            old = {r["version"]: r for r in self.releases()}
            fetched = []
            try:
                for r in releases:
                    if force or r["version"] not in old or not (self.root / label_dir(r["version"])).is_dir():
                        await self._download(f"refs/tags/{r['tag']}", r["version"])
                        fetched.append(r["version"])
                if sha and (force or sha != (self.index.get("main") or {}).get("sha")
                            or not (self.root / "main").is_dir()):
                    await self._download(sha, "main")
                    fetched.append("main")
            except Exception as e:
                self.refresh_error = "a download failed"
                log.warning("Starglance download failed: %s", e)
                return "❌ A download from GitHub failed. The versions already here still work."
            keep = {label_dir(r["version"]) for r in releases} | {"main"}
            if self.root.is_dir():
                for folder in self.root.iterdir():
                    if folder.is_dir() and folder.name not in keep:
                        shutil.rmtree(folder, ignore_errors=True)
            self.index = {"releases": releases, "main": {"sha": sha} if sha else self.index.get("main"),
                          "checked": datetime.now(timezone.utc).isoformat()}
            self.root.mkdir(parents=True, exist_ok=True)
            (self.root / "index.json").write_text(json.dumps(self.index, indent=1), encoding="utf-8")
            for label in fetched:
                self._trees.pop(label, None)
            if "main" in fetched or not self.docs:
                main_dir = self.root / "main"
                if main_dir.is_dir():
                    self.docs = build_docs(await asyncio.to_thread(read_tree, main_dir))
            self.refresh_error = None
        if fetched:
            return ui.line(ui.DONE, f"Downloaded {ui.plural(len(fetched), 'version')}: {', '.join(fetched)}.")
        return ui.line(ui.DONE, "Already up to date.")

    async def _download(self, ref: str, label: str):
        raw = await self._http_bytes(TARBALL_URL.format(ref=ref))
        kept = await asyncio.to_thread(unpack_tarball, raw, self.root / label_dir(label))
        log.info("Starglance %s: kept %d files", label, kept)

    @tasks.loop(seconds=REFRESH_SECONDS)
    async def refresh_loop(self):
        await self.refresh()
        await self._forget_old_threads()

    @refresh_loop.before_loop
    async def _before_refresh(self):
        await self.bot.wait_until_red_ready()

    # ==========================================
    #          LOOKUPS FOR THE AI CHAT
    # ==========================================

    def ai_on(self, guild: Optional[discord.Guild]) -> bool:
        """Whether the AI chat knows Starglance here (each server switches it on: `[p]starglance ai on`)."""
        return guild is not None and guild.id in self._on

    def guide_tools(self, guild: Optional[discord.Guild] = None) -> List[dict]:
        if guild is None:
            return []
        tools = [DOCS_TOOL, CODE_TOOL, ISSUES_TOOL] if self.ai_on(guild) else []
        if tools and guild.id in self._issue_channels:
            tools.append(REPORT_TOOL)
        if guild.id in self._hubs:
            tools += [FLEET_TOOL, OPS_TOOL]
        return tools

    async def guide_prompt_lines(self, guild: discord.Guild) -> List[str]:
        """What Starglance is, how to look things up, and a map of the docs (stable between refreshes, for the cache)."""
        hub_lines = []
        if guild.id in self._hubs:
            org = (await self.config.guild(guild).hub()).get("org") or "this server's org"
            hub_lines = [
                f"- This server is connected to {org}'s Starglance hub (its fleet page). For who's flying now, use "
                "starglance_fleet; for planned or recent ops, starglance_ops. Answer only from what they return "
                "this turn, give times as the Discord timestamps they include, and link an op's fleet-page address "
                "when people want to sign up (signing up happens there).",
                "- Never share invite links; staff hand those out.",
            ]
        if (await self.config.guild(guild).hosting()).get("desk"):
            hub_lines += [
                "- This server also takes hosting requests (orgs asking for a hosted hub). The hosting terms, the "
                "front desk, who's pinged and the waiting requests are your own settings here, not Starglance's docs "
                "or code: for those, look up your `starglance hosting` commands with bot_commands, and don't send "
                "one as a Starglance issue unless they ask for an issue. The terms are a numbered list: staff can open the editor, or you can add, edit or "
                "remove one term for them. Your `starglance hosting` commands also cover who's responsible for each "
                "hosted hub, and what happens when that person leaves this server. Someone with a hub hosted here can "
                "restart it, update it and pick its release channel with `starglance myhub`.",
            ]
        if not self.ai_on(guild):
            return ["", "Starglance:", *hub_lines] if hub_lines else []
        releases = self.releases()
        if releases:
            latest = releases[0]
            when = latest["published"][:10]
            versions = f"{latest['version']} (the latest, released {when})" + "".join(
                f", {r['version']}" for r in releases[1:]) + " and main (changes not released yet)"
        else:
            versions = "none downloaded yet (the lookups will say so)"
        lines = [
            "",
            "Starglance:",
            "You're also the expert on Starglance (https://www.starglance.app), an open-source Star Citizen "
            "companion app: a Windows app reads the game's telemetry and shows a cockpit dashboard, and an org's "
            "hub shows its fleet, ops and wings. People here ask how to use it and for help when it misbehaves.",
            f"- Source versions you can read: {versions}.",
            "- Questions about your own commands and settings, `starglance` ones included, are about you, not the "
            "app: answer those from bot_commands.",
            "- For anything about the Starglance app or hub, look it up in the same turn and answer only from what the lookups "
            "return, never from memory. Start with starglance_docs: pick pages from the map below, and search for "
            "any error message, setting or symptom they mention.",
            "- When the docs don't settle it, or it might be a bug, read the code with starglance_code: search for "
            "the message or setting, then read around it. Use the version they run if it matters (ask if you need "
            "it: it's at the bottom of Settings → Agent, as \"Agent 1.3.0\", and in a problem report's report.json).",
            "- Before calling something a new bug, search starglance_issues; if an issue matches, link it.",
            "- Say what the docs say, what the code does (name the file and line), and how sure you are. If it "
            "looks like a bug, say so plainly, then suggest a problem report (the problem-reports page) and a "
            f"GitHub issue with the bug form: {ISSUE_FORM}",
            "- People can attach starglance.log (in %LOCALAPPDATA%\\Starglance\\logs) or a problem-report zip, "
            "and you can read both.",
            "- Link the page or section you used (its full URL), one or two links at most.",
            "- Never ask anyone to post an invite link, API key, token or their hub's address. If they post one, "
            "tell them to delete it.",
            "- Settings, menu names, commands and file paths must match the docs or code exactly.",
            *([
                "- Issues: when anyone asks you to open, file, capture, log or pass on an issue (a bug report or a "
                "feature request, theirs or one someone else wrote above), send it with starglance_report_issue in "
                "the same turn, in whatever channel you're in. Staff review every report before anything goes on "
                "GitHub, so never refuse because of its kind or your own view of it, and don't send them to GitHub "
                "themselves instead. Write it up from the conversation, keeping a feature request's own wording and "
                "options. Search starglance_issues first and mention a matching issue, but send it anyway if they "
                "asked.",
                "- When the docs and code show something is very likely a bug nobody has reported, offer to send "
                "it, and send it only if they say yes. For a bug include their version, what happened, how to see "
                "it, any log lines they shared, and what you found (file and line).",
                "- After sending, tell them staff will review it and they'll hear back in this conversation. Never "
                "claim it was filed: staff decide.",
            ] if guild.id in self._issue_channels else []),
            *hub_lines,
        ]
        if self.docs:
            lines.append("Docs map (page id: title; its sections):")
            for page in self.docs.values():
                heads = [s.heading for s in page.sections[1:] if s.heading != page.title]
                if page.id == "changelog":   # just the newest versions, so the map stays the same between releases
                    heads = [h for h in heads if re.match(r"v?\d", h)][:4]
                heads = heads[:12]
                lines.append(f"- {page.id}: {page.title}" + (f"; {' · '.join(heads)}" if heads else ""))
        return lines

    async def guide_call_tool(self, name: str, args: dict, asker: discord.Member, channel=None) -> str:
        if asker.guild is None:
            return "Starglance lookups aren't on in this server."
        if name in ("starglance_fleet", "starglance_ops"):
            return await self.hub_lookup(asker.guild, name, args)
        if not self.ai_on(asker.guild):
            return "Starglance lookups aren't on in this server."
        if name == "starglance_docs":
            return self.docs_lookup(args.get("pages") or [], str(args.get("search") or ""))
        if name == "starglance_code":
            return await self.code_lookup(args)
        if name == "starglance_issues":
            return await self.issues_lookup(args)
        if name == "starglance_report_issue":
            return await self.draft_report(asker, channel, args)
        return f"Unknown lookup: {name}"

    def docs_lookup(self, page_ids, search: str) -> str:
        if not self.docs:
            return "Starglance's docs haven't been downloaded yet. Try again in a few minutes."
        out = []
        if isinstance(page_ids, str):
            page_ids = [page_ids]
        for raw in list(page_ids)[:3]:
            key = str(raw).strip().strip("/").lower()
            page = self.docs.get(key) or next((p for p in self.docs.values() if p.id.endswith(key)), None)
            if page is None:
                out.append(f"There's no page {raw!r}. Page ids are in the docs map.")
                continue
            text = page.text if len(page.text) <= PAGE_CHARS else page.text[:PAGE_CHARS] + "\n…(the rest is cut)"
            out.append(f"# {page.title}\n{page.url}\n\n{text}")
        if search.strip():
            hits = search_docs(self.docs, search)
            if not hits:
                out.append(f"No sections match {search!r}.")
            for _, s in hits:
                title = self.docs[s.page].title
                head = title if s.heading == title else f"{title} › {s.heading}"
                body = s.text if len(s.text) <= SECTION_CHARS else s.text[:SECTION_CHARS] + "…"
                out.append(f"## {head}\n{s.url}\n{body}")
        return "\n\n".join(out) or "Ask for pages by id, or give words to search for."

    async def code_lookup(self, args: dict) -> str:
        tree, problem = self.snapshot(args.get("version"))
        if tree is None:
            return problem
        action = str(args.get("action") or "search")
        head = f"[Starglance {tree.label}]\n"
        if action == "read":
            return head + code_read(tree.files, str(args.get("path") or ""), args.get("start_line"), args.get("end_line"))
        if action == "list":
            return head + code_list(tree.files, str(args.get("path") or ""))
        query = str(args.get("query") or "").strip()
        if not query:
            return "Give a query to search for."
        result = await asyncio.to_thread(code_search, tree.files, query, regex=bool(args.get("regex")),
                                         under=str(args.get("path") or ""))
        return head + result

    async def issues_lookup(self, args: dict) -> str:
        number, search = args.get("number"), str(args.get("search") or "").strip()
        state = args.get("state") if args.get("state") in ("open", "closed") else None
        key = json.dumps([number, search, state])
        cached = self._issue_cache.get(key)
        if cached and time.monotonic() - cached[0] < ISSUE_CACHE_SECONDS:
            return cached[1]
        try:
            if number:
                result = await self._read_issue(int(number))
            elif search:
                result = await self._search_issues(search, state)
            else:
                return "Give words to search for, or an issue number."
        except Exception as e:
            log.warning("Starglance issue lookup failed: %s", e)
            return ("GitHub didn't answer, so existing issues couldn't be checked just now. Say so. If they want "
                    "an issue sent, you can still send it: staff check for duplicates.")
        self._issue_cache[key] = (time.monotonic(), result)
        return result

    async def _search_issues(self, search: str, state: Optional[str]) -> str:
        q = f"{search} repo:{REPO}" + (f" state:{state}" if state else "")
        data = await self._http_json(f"{API}/search/issues", {"q": q, "per_page": 8, "sort": "updated"})
        items = (data or {}).get("items") or []
        if not items:
            return f"No issues or pull requests match {search!r}."
        out = [f"{data.get('total_count', len(items))} found; the most recently updated:"]
        for it in items:
            kind = "pull request" if it.get("pull_request") else "issue"
            labels = ", ".join(lb.get("name", "") for lb in it.get("labels") or [])
            body = re.sub(r"\s+", " ", it.get("body") or "").strip()
            out.append(f"#{it.get('number')} [{it.get('state')} {kind}] {it.get('title')}"
                       + (f" (labels: {labels})" if labels else "")
                       + f", updated {str(it.get('updated_at', ''))[:10]}: {it.get('html_url')}\n  "
                       + (body[:300] + ("…" if len(body) > 300 else "") if body else "(no description)"))
        return "\n".join(out)

    async def _read_issue(self, number: int) -> str:
        it = await self._http_json(f"{API}/repos/{REPO}/issues/{number}")
        comments = await self._http_json(f"{API}/repos/{REPO}/issues/{number}/comments", {"per_page": 20}) \
            if it.get("comments") else []
        kind = "Pull request" if it.get("pull_request") else "Issue"
        labels = ", ".join(lb.get("name", "") for lb in it.get("labels") or [])
        body = (it.get("body") or "(no description)").strip()
        out = [f"{kind} #{number}: {it.get('title')} [{it.get('state')}]" + (f" (labels: {labels})" if labels else ""),
               f"{it.get('html_url')}, opened {str(it.get('created_at', ''))[:10]}"
               + (f", closed {str(it.get('closed_at'))[:10]}" if it.get("closed_at") else ""),
               "", body[:3000] + ("…" if len(body) > 3000 else "")]
        for c in comments or []:
            text = (c.get("body") or "").strip()
            out += ["", f"Comment, {str(c.get('created_at', ''))[:10]}:", text[:800] + ("…" if len(text) > 800 else "")]
        return "\n".join(out)

    # ==========================================
    #               HELP CHANNELS
    # ==========================================

    def _help_parent(self, channel) -> Optional[int]:
        """The help channel a thread is in, or None."""
        if not isinstance(channel, discord.Thread) or channel.guild is None:
            return None
        parent = channel.parent_id
        return parent if parent in self._support.get(channel.guild.id, set()) else None

    def _addressed(self, message: discord.Message) -> bool:
        me = message.guild.me
        role = getattr(message.guild, "self_role", None)   # the bot's own role: Discord offers it under its name
        if me in message.mentions or (role is not None and role in message.role_mentions):
            return True
        ref = message.reference
        return ref is not None and isinstance(ref.resolved, discord.Message) and ref.resolved.author.id == me.id

    async def _thread_state(self, thread: discord.Thread, starter: Optional[discord.Message] = None) -> dict:
        """A help thread's state, made the first time it's seen (its owner is whoever started it)."""
        tid = str(thread.id)
        async with self.config.guild(thread.guild).threads() as threads:
            state = threads.get(tid)
            if state is None:
                owner = getattr(thread, "owner_id", None) or (starter.author.id if starter is not None else None)
                state = threads[tid] = {"owner": owner, "human": False, "solved": False, "buttons": False,
                                        "at": datetime.now(timezone.utc).isoformat()}
            return dict(state)

    async def _update_thread(self, guild: discord.Guild, tid: int, **changes) -> Optional[dict]:
        async with self.config.guild(guild).threads() as threads:
            state = threads.get(str(tid))
            if state is None:
                return None
            state.update(changes)
            return dict(state)

    async def guide_claims_message(self, message: discord.Message) -> Optional[str]:
        """
        For the Claude cog: "answer" for messages the AI should answer in a help thread (the asker's, or anyone's
        that @mentions or replies to the bot), "skip" for new questions in a text help channel (handled here).
        """
        if message.guild is None or message.author.bot or not self.ai_on(message.guild):
            return None
        channel = message.channel
        if isinstance(channel, discord.TextChannel) and channel.id in self._support.get(message.guild.id, set()):
            return "skip"
        if self._help_parent(channel) is None:
            return None
        state = await self._thread_state(channel, message)
        if self._addressed(message):
            return "answer"
        if state.get("human"):
            return None
        return "answer" if message.author.id == state.get("owner") else None

    @commands.Cog.listener()
    async def on_message_without_command(self, message: discord.Message):
        """A new question in a text help channel: give it a thread and answer it there."""
        guild = message.guild
        if guild is None or message.author.bot or not self.ai_on(guild):
            return
        channel = message.channel
        if not isinstance(channel, discord.TextChannel) or channel.id not in self._support.get(guild.id, set()):
            return
        if not (message.content or message.attachments):
            return
        claude = self.bot.get_cog("ClaudeChat")
        if claude is None or not hasattr(claude, "answer"):
            return
        try:
            thread = await message.create_thread(name=thread_name(message), auto_archive_duration=1440)
        except discord.HTTPException as e:
            log.warning("Couldn't start a help thread in %s: %s", channel.id, e)
            return
        await self._thread_state(thread, message)
        await claude.answer(message, thread)

    async def guide_answered(self, message: discord.Message, channel, sent: List[discord.Message]):
        """After the first answer in a help thread: Solved and Ask a human buttons on it."""
        if self._help_parent(channel) is None:
            return
        state = await self._thread_state(channel, message)
        if state.get("buttons") or state.get("human"):
            return
        target = next((m for m in reversed(sent) if m.content), None)
        if target is None:
            return
        try:
            await target.edit(view=help_view(channel.id))
        except discord.HTTPException as e:
            log.debug("Couldn't add help buttons: %s", e)
            return
        await self._update_thread(channel.guild, channel.id, buttons=True)

    async def on_help_button(self, interaction: discord.Interaction, action: str, tid: int):
        guild, member = interaction.guild, interaction.user
        threads = await self.config.guild(guild).threads()
        state = threads.get(str(tid))
        thread = guild.get_channel_or_thread(tid)
        if state is None or thread is None:
            return await ui.respond(interaction, ui.line(ui.ASK, "I can't find this help thread any more."))
        staff = isinstance(member, discord.Member) and (member.guild_permissions.manage_threads
                                                        or await self.bot.is_mod(member))
        if member.id != state.get("owner") and not staff:
            return await ui.respond(interaction, "🔒 Only the person who asked, or staff, can do that.")
        name = discord.utils.escape_markdown(member.display_name)
        if action == "solved":
            await self._update_thread(guild, tid, solved=True)
            await interaction.response.edit_message(view=None)
            await thread.send(ui.line(ui.DONE, f"**{name}** marked this solved."), allowed_mentions=ui.NO_PINGS)
            await self._mark_solved(thread)
            return
        if state.get("human"):
            return await ui.respond(interaction, "⚠️ Staff have already been asked.")
        await self._update_thread(guild, tid, human=True)
        await interaction.response.edit_message(view=help_view(tid, human=False))
        role = guild.get_role(await self.config.guild(guild).human_role() or 0)
        if role is not None:
            text = f"🙋 {role.mention} **{name}** would like a person to help with this."
            pings = discord.AllowedMentions(everyone=False, users=False, roles=[role])
        else:
            text = f"🙋 **{name}** would like a person to help with this. {HUMAN_NOTE}"
            pings = ui.NO_PINGS
        await thread.send(text + "\n" + ui.hint("I'll only answer here when someone @mentions me."),
                          allowed_mentions=pings)

    async def _mark_solved(self, thread: discord.Thread):
        """Tag a forum post Solved (if the forum has a tag like that) and archive the thread. Best effort."""
        changes = {"archived": True}
        parent = thread.parent
        tags = getattr(parent, "available_tags", None) or []
        tag = next((t for t in tags if t.name.strip().lower() in ("solved", "resolved", "answered", "fixed")), None)
        if tag is not None and tag not in thread.applied_tags:
            changes["applied_tags"] = (list(thread.applied_tags) + [tag])[-5:]
        try:
            await thread.edit(**changes)
        except discord.HTTPException as e:
            log.debug("Couldn't close help thread %s: %s", thread.id, e)

    async def _forget_old_threads(self):
        cutoff = datetime.now(timezone.utc) - timedelta(days=THREAD_KEEP_DAYS)
        for gid in list(self._support):
            async with self.config.guild_from_id(gid).threads() as threads:
                for tid in [t for t, s in threads.items() if (s.get("at") or "") < cutoff.isoformat()]:
                    threads.pop(tid, None)

    # ==========================================
    #                 HUB LINK
    # ==========================================

    def _start_hub(self, gid: int, url: str, key: str):
        self._hubs[gid] = hublib.HubClient(url, key)
        self._followers[gid] = asyncio.create_task(self._follow(gid))

    async def _stop_hub(self, gid: int):
        task = self._followers.pop(gid, None)
        if task is not None:
            task.cancel()
        client = self._hubs.pop(gid, None)
        if client is not None:
            await client.close()
        self._fleet_cache.pop(gid, None)
        self._live_ops.pop(gid, None)

    async def _set_hub_error(self, guild: discord.Guild, text: Optional[str]):
        if await self.config.guild(guild).hub_error() != text:
            await self.config.guild(guild).hub_error.set(text)

    async def _follow(self, gid: int):
        """Follow a hub's event stream for good: catch up after each (re)connect, back off while it's down."""
        delay = 5
        while gid in self._hubs:
            client, guild = self._hubs[gid], self.bot.get_guild(gid)
            if guild is None:
                await asyncio.sleep(60)
                continue
            try:
                async with client.connect_stream() as ws:
                    delay = 5
                    await self._set_hub_error(guild, None)
                    await self._catch_up(guild)
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            try:
                                data = msg.json()
                            except ValueError:
                                continue
                            if isinstance(data, dict) and data.get("type") == "event":
                                await self._hub_event(guild, data)
                        elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            break
                    if ws.close_code == 4001:
                        raise hublib.HubError(401, "The hub's API key was deleted.")
            except asyncio.CancelledError:
                raise
            except aiohttp.WSServerHandshakeError as e:
                refused = e.status in (401, 403)
                await self._set_hub_error(guild, "The hub refused the API key." if refused
                                          else f"The hub's event stream answered {e.status}.")
                delay = HUB_RETRY_SECONDS if refused else delay
            except hublib.HubError as e:
                await self._set_hub_error(guild, e.text)
                delay = HUB_RETRY_SECONDS if e.status in (401, 403) else delay
            except Exception as e:
                log.warning("Starglance hub stream for guild %s: %r", gid, e)
                await self._set_hub_error(guild, "I couldn't reach the hub.")
            await asyncio.sleep(delay)
            delay = delay if delay >= HUB_RETRY_SECONDS else min(delay * 2, 600)

    async def _catch_up(self, guild: discord.Guild):
        """Events since the last one acted on (the stream only sends new ones)."""
        client = self._hubs.get(guild.id)
        since = await self.config.guild(guild).hub_last_t()
        if client is None or not since:
            return
        for event in await client.events(since):
            await self._hub_event(guild, event)

    async def _hub_event(self, guild: discord.Guild, event: dict):
        """One event from the stream or the catch-up: op events update op cards; alerts go to the alerts channel."""
        kind, t = event.get("kind"), int(event.get("t") or 0)
        acts = (event.get("member") is None and kind in hublib.OP_KINDS) or kind in hublib.ALERT_KINDS
        if not acts:
            return
        seen = self._hub_seen.setdefault(guild.id, deque(maxlen=500))
        key = (t, kind, event.get("member"), json.dumps(event.get("data"), sort_keys=True, default=str)[:300])
        if key in seen:
            return
        seen.append(key)
        fresh = hublib.now_ms() - t < FRESH_MS
        try:
            if kind in hublib.ALERT_KINDS:
                if fresh:
                    await self._alert(guild, event)
            else:
                await self._op_event(guild, event, fresh)
        except Exception:
            log.exception("Starglance hub event %s failed", kind)
        if t > await self.config.guild(guild).hub_last_t():
            await self.config.guild(guild).hub_last_t.set(t)

    # ---------- the fleet and names ----------

    async def fleet(self, guild: discord.Guild, fresh: bool = False) -> dict:
        client = self._hubs.get(guild.id)
        if client is None:
            raise hublib.HubError(0, "This server isn't connected to a Starglance hub.")
        cached = self._fleet_cache.get(guild.id)
        if cached and not fresh and time.monotonic() - cached[0] < FLEET_CACHE_SECONDS:
            return cached[1]
        data = await client.fleet()
        self._fleet_cache[guild.id] = (time.monotonic(), data)
        return data

    async def who_is_who(self, guild: discord.Guild, extra: Optional[List[dict]] = None
                         ) -> Tuple[Dict[str, str], Dict[str, int]]:
        """
        ({hub member id: name}, {hub member id: Discord user id}) for the roster, every wing's members and `extra`
        ({id, name}: an op's people, who may have no PC and so aren't on the roster). Empty if the fleet can't be read.
        """
        try:
            fleet = await self.fleet(guild)
        except hublib.HubError:
            fleet = {}
        members = list(fleet.get("members") or [])
        known = {m.get("id") for m in members}
        for m in [m for wing in fleet.get("wings") or [] for m in wing.get("members") or []] + list(extra or []):
            if m.get("id") and m["id"] not in known:
                known.add(m["id"])
                members.append(m)
        names = {m["id"]: m.get("name") for m in members if m.get("id")}
        manual = await self.config.guild(guild).hub_links()
        return names, hublib.discord_links(members, manual, getattr(guild, "members", []))

    # ---------- ops ----------

    def op_view(self, op: dict, names: Dict[str, str], links: Dict[str, int]) -> ui.CardView:
        state = op.get("state") or "posted"
        url = hublib.op_url(op)
        buttons = [discord.ui.Button(style=discord.ButtonStyle.link, label="Open on the fleet page", url=url)] \
            if url.startswith("http") else []
        footer = {"posted": "Sign up on the fleet page", "live": "Join in on the fleet page",
                  "ended": "The after-action report is on the fleet page"}.get(state)
        color = ui.MUTED if state in ("ended", "cancelled") else ui.SUCCESS
        return ui.CardView(ui.card(*hublib.op_blocks(op, links, names), ui.SEPARATOR if buttons else None,
                                   buttons or None, title=f"{TOPIC} {ui.truncate(op.get('title') or 'An op', 90)}",
                                   color=color, footer=footer))

    async def _ops(self, guild: discord.Guild) -> List[dict]:
        client = self._hubs.get(guild.id)
        if client is None:
            raise hublib.HubError(0, "This server isn't connected to a Starglance hub.")
        return await client.ops()

    async def _op_event(self, guild: discord.Guild, event: dict, fresh: bool):
        data = event.get("data") or {}
        summary = data.get("op") or {}
        if summary.get("id") is None:
            return
        try:
            op = next((o for o in await self._ops(guild) if o.get("id") == summary["id"]), None)
        except hublib.HubError:
            op = None
        if op is None:   # gone from the hub's list: build what the event says
            kind = event.get("kind")
            state = {"event_cancelled": "cancelled", "event_ended": "ended", "event_started": "live"}.get(
                kind, summary.get("state") or "posted")
            op = {**summary, "summary": summary, "state": state, "commander": None}
            if kind == "event_ended" and data.get("report"):
                op["report"] = {"minutes": data.get("minutes"), "totals": data.get("report")}
        self._live_ops.pop(guild.id, None)
        await self.show_op(guild, op, kind=event.get("kind"), fresh=fresh)

    # ---------- notices: what's announced, and when ----------

    async def notices(self, guild: discord.Guild) -> dict:
        return {**hublib.NOTICES, **(await self.config.guild(guild).notices() or {})}

    async def set_notices(self, guild: discord.Guild, **changes):
        async with self.config.guild(guild).notices() as saved:
            saved.update(changes)

    async def server_zone(self, guild: discord.Guild) -> Tuple[tzinfo, str]:
        """The server's timezone, as set for game nights; UTC without one."""
        gm = self.bot.get_cog("GameManager")
        try:
            name = await gm.config.guild(guild).timezone() if gm is not None else None
            return (ZoneInfo(name), name) if name else (timezone.utc, "UTC")
        except Exception:
            return timezone.utc, "UTC"

    async def quiet_now(self, guild: discord.Guild, notices: dict) -> bool:
        if not notices["quiet"]:
            return False
        zone, _ = await self.server_zone(guild)
        now = datetime.fromtimestamp(hublib.now_ms() / 1000, zone)
        return hublib.in_quiet(notices["quiet"], now.hour * 60 + now.minute)

    async def live_ops(self, guild: discord.Guild) -> List[dict]:
        """The ops running now (read at most once a minute). Raises HubError."""
        cached = self._live_ops.get(guild.id)
        if cached and time.monotonic() - cached[0] < FLEET_CACHE_SECONDS:
            return cached[1]
        ops = [o for o in await self._ops(guild) if o.get("state") == "live"]
        self._live_ops[guild.id] = (time.monotonic(), ops)
        return ops

    async def alert_allowed(self, guild: discord.Guild, kind: str, mid: str) -> bool:
        """Whether this alert is switched on, outside quiet hours, and at a time alerts are wanted."""
        notices = await self.notices(guild)
        if not notices[hublib.ALERT_SWITCH[kind]] or await self.quiet_now(guild, notices):
            return False
        if notices["alert_when"] == "any":
            return True
        try:
            ops = await self.live_ops(guild)
        except hublib.HubError:
            return False   # can't tell whether an op is running: stay quiet
        return any(notices["alert_when"] == "ops" or hublib.in_op(op, mid) for op in ops)

    async def show_op(self, guild: discord.Guild, op: dict, *, kind: Optional[str] = None, fresh: bool = False):
        """
        Post or redraw an op's card in the ops channel, and send its pings: the ops role 30 minutes before, the
        players (or the role) when it starts. Finished ops are never posted, and their ping lines are deleted.
        The server's notices decide which of these happen: a card that isn't due yet, or falls in quiet hours, is
        posted by ops_loop later; with cards off, pings link to the fleet page instead.
        """
        conf = self.config.guild(guild)
        channel_id = await conf.ops_channel()
        if not channel_id or op.get("id") is None:
            return
        lock = self._op_locks.setdefault((guild.id, op["id"]), asyncio.Lock())
        async with lock:
            notices = await self.notices(guild)
            rec = (await conf.hub_ops()).get(str(op["id"]))
            names, links = await self.who_is_who(guild, hublib.op_people(op))
            view = self.op_view(op, names, links)
            sig = hashlib.sha1(card_signature(view).encode()).hexdigest()
            state = op.get("state") or "posted"
            finished = state in ("ended", "cancelled")
            if rec is None:
                if finished:
                    return
                rec = {"message_id": None, "channel_id": channel_id, "pings": [], "pinged": [], "sig": ""}
            if not rec.get("message_id"):   # no card yet
                if not finished and notices["cards"] and hublib.card_due(op, notices["card_when"], hublib.now_ms()) \
                        and not await self.quiet_now(guild, notices):
                    channel = guild.get_channel_or_thread(channel_id)
                    if channel is None:
                        return
                    try:
                        message = await ui.send_card(channel, view)
                    except discord.HTTPException as e:
                        log.warning("Couldn't post an op card in %s: %s", channel_id, e)
                        return
                    rec.update(message_id=message.id, channel_id=channel.id, sig=sig)
            elif rec.get("sig") != sig and not rec.get("gone"):
                channel = guild.get_channel_or_thread(rec["channel_id"])
                try:
                    if channel is not None:
                        await channel.get_partial_message(rec["message_id"]).edit(view=view,
                                                                                  allowed_mentions=ui.NO_PINGS)
                    rec["sig"] = sig
                except discord.NotFound:
                    rec["gone"] = True   # someone deleted the card: leave the op alone
                except discord.HTTPException as e:
                    log.debug("Couldn't redraw op card %s: %s", rec["message_id"], e)
            rec["state"], rec["at"] = state, hublib.now_ms()
            if fresh and not rec.get("gone"):
                if kind == "event_starting" and notices["reminder"] and "starting" not in rec["pinged"]:
                    await self._op_ping(guild, rec, op, "starting", links, role=True)
                elif kind == "event_started" and notices["start"] and "started" not in rec["pinged"]:
                    await self._op_ping(guild, rec, op, "started", links, role=False)
            if state in ("ended", "cancelled") and rec.get("pings"):
                channel = guild.get_channel_or_thread(rec["channel_id"])
                for mid in rec["pings"]:
                    try:
                        if channel is not None:
                            await channel.get_partial_message(mid).delete()
                    except discord.HTTPException:
                        pass
                rec["pings"] = []
            if not (rec.get("message_id") or rec["pinged"]):
                return   # nothing announced yet
            async with conf.hub_ops() as saved:
                saved[str(op["id"])] = rec

    async def _op_ping(self, guild: discord.Guild, rec: dict, op: dict, which: str, links: Dict[str, int], *,
                       role: bool):
        """A short line that pings, linking to the op's card."""
        rec["pinged"].append(which)
        users = [links[s["member"]] for s in hublib.signed_up(op, "going") if s.get("member") in links]
        role_obj = guild.get_role(await self.config.guild(guild).ops_role() or 0)
        if not role and not users:
            role = True   # nobody linked: the role hears it instead
        mentions = ([role_obj.mention] if role and role_obj else []) + [f"<@{u}>" for u in dict.fromkeys(users)]
        if not mentions:
            return
        title = discord.utils.escape_markdown(op.get("title") or "The op")
        text = (f"⏰ {' '.join(mentions)} **{title}** starts {hublib.stamp(op.get('starts_at'), 'R')}"
                if which == "starting" else f"🚀 {' '.join(mentions)} **{title}** is forming up")
        link = f"https://discord.com/channels/{guild.id}/{rec['channel_id']}/{rec['message_id']}" \
            if rec.get("message_id") else hublib.op_url(op)   # no card: the op on the fleet page
        channel = guild.get_channel_or_thread(rec["channel_id"])
        if channel is None:
            return
        pings = discord.AllowedMentions(everyone=False, users=[discord.Object(u) for u in users][:100],
                                        roles=[role_obj] if role and role_obj else False)
        try:
            message = await channel.send(f"{text}: {link}" if link else f"{text}.", allowed_mentions=pings,
                                         suppress_embeds=True)
            rec["pings"].append(message.id)
        except discord.HTTPException as e:
            log.debug("Couldn't send an op ping: %s", e)

    async def _alert(self, guild: discord.Guild, event: dict):
        channel = guild.get_channel_or_thread(await self.config.guild(guild).alerts_channel() or 0)
        mid, kind = event.get("member") or "", event.get("kind")
        if channel is None or not mid:
            return
        last = self._alerted.get((guild.id, mid, kind))
        if last and time.monotonic() - last < ALERT_GAP_SECONDS:
            return
        if not await self.alert_allowed(guild, kind, mid):
            return
        self._alerted[(guild.id, mid, kind)] = time.monotonic()
        names, links = await self.who_is_who(guild)
        name = hublib.who(mid, names.get(mid), links)
        data = event.get("data") or {}
        if kind == "incapacitated":
            text = f"🚑 {name} is down."
        else:
            ship = data.get("ship") or "their ship"
            by = data.get("by")
            text = f"💥 {name} lost {ship if data.get('ship') else 'their ship'}" + (f" to {by}" if by else "") + "."
        try:
            await channel.send(text, allowed_mentions=ui.NO_PINGS)
        except discord.HTTPException as e:
            log.debug("Couldn't post a fleet alert: %s", e)

    @tasks.loop(minutes=OPS_POLL_MINUTES)
    async def ops_loop(self):
        """Signups have no events: redraw open ops' cards, post ones missed, and forget old finished ones."""
        cutoff = hublib.now_ms() - OP_KEEP_DAYS * 86_400_000
        for gid in list(self._hubs):
            guild = self.bot.get_guild(gid)
            if guild is None or not await self.config.guild(guild).ops_channel():
                continue
            try:
                ops = await self._ops(guild)
            except hublib.HubError:
                continue
            records = await self.config.guild(guild).hub_ops()
            for op in ops:
                rec = records.get(str(op.get("id")))
                if rec is None and op.get("state") not in ("posted", "live"):
                    continue
                if rec is not None and rec.get("state") in ("ended", "cancelled") and \
                        op.get("state") == rec.get("state"):
                    continue
                try:
                    await self.show_op(guild, op)
                except Exception:
                    log.exception("Couldn't refresh op %s", op.get("id"))
            async with self.config.guild(guild).hub_ops() as saved:
                for key in [k for k, r in saved.items()
                            if r.get("state") in ("ended", "cancelled") and (r.get("at") or 0) < cutoff]:
                    saved.pop(key, None)

    @ops_loop.before_loop
    async def _before_ops(self):
        await self.bot.wait_until_red_ready()

    # ---------- for the AI chat ----------

    async def hub_lookup(self, guild: discord.Guild, name: str, args: dict) -> str:
        if guild.id not in self._hubs:
            return "This server isn't connected to a Starglance hub."
        try:
            if name == "starglance_fleet":
                return hublib.fleet_text(await self.fleet(guild), str(args.get("member") or ""))
            ops = await self._ops(guild)
        except hublib.HubError as e:
            return f"{e.text} Say you couldn't check just now."
        names, _ = await self.who_is_who(guild)
        wanted = ("posted", "live", "ended", "cancelled") if args.get("include_ended") else ("posted", "live")
        ops = [o for o in ops if o.get("state") in wanted]
        if not ops:
            return "No ops are posted or running." if not args.get("include_ended") else "No recent ops."
        return "\n".join(hublib.op_text(o, names) for o in ops)

    # ---------- connecting ----------

    async def connect_hub(self, guild: discord.Guild, url: str, key: str) -> str:
        """Check a hub address and key, save them, and start following its events. Returns a line for the admin."""
        base = hublib.normalize_url(url)
        key = (key or "").strip()
        if base is None:
            return ui.line(ui.FAIL, "That isn't a hub address.", hint="Use its web address, like https://yourorg.starglance.app")
        if len(key) < 10:
            return ui.line(ui.FAIL, "That isn't an API key.",
                           hint="Make one on the fleet page: your name → Admin → Integrations.")
        client = hublib.HubClient(base, key)
        try:
            await client.health()
            fleet = await client.fleet()
        except hublib.HubError as e:
            return ui.line(ui.FAIL, e.text, hint="Check the address, and that the key has the read scope.")
        finally:
            await client.close()
        await self._stop_hub(guild.id)
        conf = self.config.guild(guild)
        org = fleet.get("org") or "the org"
        await conf.hub.set({"url": base, "key": key, "org": org, "at": hublib.now_ms()})
        await conf.hub_last_t.set(int(fleet.get("t") or hublib.now_ms()))
        await conf.hub_error.set(None)
        await conf.hub_ops.set({})
        self._start_hub(guild.id, base, key)
        count = len(fleet.get("members") or [])
        channel = guild.get_channel_or_thread(await conf.ops_channel() or 0)
        prefix = (await self.bot.get_valid_prefixes(guild))[0]
        hint = f"Op cards go to {channel.mention}." if channel else \
            f"Pick where op cards go: `{prefix}starglance hub ops #channel`."
        return ui.line(ui.DONE, f"Connected to **{discord.utils.escape_markdown(org)}**: "
                       f"{ui.plural(count, 'member')} with a linked PC.", hint=hint)

    async def disconnect_hub(self, guild: discord.Guild) -> str:
        if guild.id not in self._hubs and not (await self.config.guild(guild).hub()).get("url"):
            return "⚠️ This server isn't connected to a hub."
        await self._stop_hub(guild.id)
        conf = self.config.guild(guild)
        await conf.hub.set({})
        await conf.hub_error.set(None)
        return ui.line(ui.DONE, "Disconnected from the hub. Its API key is deleted here.",
                       hint="Delete the key on the fleet page too: your name → Admin → Integrations.")

    # ==========================================
    #               BUG REPORTS
    # ==========================================

    async def _github_post(self, url: str, payload: dict) -> dict:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
            async with session.post(url, json=payload, headers=await self._github_headers()) as resp:
                try:
                    data = await resp.json(content_type=None)
                except ValueError:
                    data = None
                if resp.status in (401, 403, 404):
                    raise RuntimeError("GitHub refused: the token needs Issues: write on the Starglance repo.")
                if resp.status >= 400:
                    raise RuntimeError(f"GitHub answered {resp.status}.")
                return data if isinstance(data, dict) else {}

    async def _similar_issues(self, title: str) -> List[dict]:
        """Up to three issues whose words match the title (for staff to spot duplicates)."""
        words_ = " ".join(list(dict.fromkeys(words(title)))[:6])
        if not words_:
            return []
        try:
            data = await self._http_json(f"{API}/search/issues", {"q": f"{words_} repo:{REPO} is:issue",
                                                                  "per_page": 3})
        except Exception:
            return []
        return [{"number": i.get("number"), "title": i.get("title") or "", "state": i.get("state") or "",
                 "url": i.get("html_url") or ""} for i in (data or {}).get("items") or []][:3]

    async def draft_report(self, asker: discord.Member, channel, args: dict) -> str:
        """The AI's report (a bug or a feature request): cleaned, checked against limits, and posted for staff.
        Returns what to tell it."""
        guild = asker.guild
        review = guild.get_channel_or_thread(self._issue_channels.get(guild.id) or 0)
        if review is None:
            return "Issue reports aren't set up in this server. Point them to " + f"{GITHUB}/issues/new"
        report = bugslib.clean_report(args)
        if not report["title"] or not report["what"]:
            return "Not sent: a report needs a title and what it's about."
        drafts = await self.config.guild(guild).issue_drafts()
        day_ago = hublib.now_ms() - 86_400_000
        limit = await self.config.guild(guild).issues_limit()   # 0: no limit; support staff are never limited
        if limit and not await self.is_support_staff(asker) and                 sum(1 for d in drafts.values() if d["user"] == asker.id and d["at"] > day_ago) >= limit:
            return "Not sent: they've sent the most reports allowed in a day. Point them to the bug form: " + ISSUE_FORM
        if sum(1 for d in drafts.values() if d.get("state") == "pending") >= DRAFTS_WAITING_MAX:
            return "Not sent: staff have too many reports waiting. Point them to the bug form: " + ISSUE_FORM
        did = os.urandom(4).hex()
        source = None
        if channel is not None and getattr(channel, "guild", None) is not None:
            source = {"channel": channel.id}
        draft = {"id": did, "user": asker.id, "who": person_name(asker), "at": hublib.now_ms(),
                 "state": "pending", "report": report,
                 "source": source, "similar": await self._similar_issues(report["title"]), "by": None}
        try:
            card = await ui.send_card(review, await self.issue_view(guild, draft))
        except discord.HTTPException as e:
            log.warning("Couldn't post an issue report in %s: %s", review.id, e)
            return "Not sent: I couldn't reach the review channel. Point them to the bug form: " + ISSUE_FORM
        draft["card"] = {"channel": review.id, "message": card.id}
        role = guild.get_role(await self.config.guild(guild).human_role() or 0)
        if role is not None:
            try:
                ping = await review.send(f"🛰️ {role.mention} A {bugslib.kind_name(report).lower()} to review: "
                                         f"**{discord.utils.escape_markdown(report['title'])}**: "
                                         f"https://discord.com/channels/{guild.id}/{review.id}/{card.id}",
                                         allowed_mentions=discord.AllowedMentions(everyone=False, users=False,
                                                                                  roles=[role]))
                draft["ping"] = ping.id
            except discord.HTTPException:
                pass
        async with self.config.guild(guild).issue_drafts() as saved:
            saved[did] = draft
        return (f"Sent to staff for review as a {bugslib.kind_name(report).lower()}, \"{report['title']}\". Tell "
                "them the team will look at it, and they'll hear back here if it's filed.")

    def _source_link(self, guild: discord.Guild, draft: dict) -> Optional[str]:
        source = draft.get("source") or {}
        return f"https://discord.com/channels/{guild.id}/{source['channel']}" if source.get("channel") else None

    async def issue_view(self, guild: discord.Guild, draft: dict) -> ui.CardView:
        state, gid, did = draft.get("state"), guild.id, draft["id"]
        buttons = [BugButton("file", gid, did), BugButton("edit", gid, did), BugButton("reject", gid, did)] \
            if state == "pending" else []
        color = {"pending": ui.ATTENTION, "filed": ui.SUCCESS}.get(state, ui.MUTED)
        footer = "Staff only · File it makes a public GitHub issue" if state == "pending" else "Staff only"
        return ui.CardView(ui.card(*bugslib.draft_blocks(draft, self._source_link(guild, draft)),
                                   ui.SEPARATOR if buttons else None, buttons or None,
                                   title=f"{TOPIC} {bugslib.kind_name(draft['report'])}: "
                                         f"{ui.truncate(draft['report']['title'], 80)}",
                                   color=color, footer=footer))

    async def _save_draft(self, guild: discord.Guild, draft: dict):
        async with self.config.guild(guild).issue_drafts() as saved:
            saved[draft["id"]] = draft

    async def is_support_staff(self, member) -> bool:
        perms = getattr(member, "guild_permissions", None)
        if perms is None or getattr(member, "guild", None) is None:
            return False
        if any(getattr(perms, p, False) for p in ("manage_threads", "manage_guild", "administrator")):
            return True
        if await self.bot.is_mod(member):
            return True
        role_id = await self.config.guild(member.guild).human_role()
        return bool(role_id) and any(r.id == role_id for r in member.roles)

    async def on_bug_button(self, interaction: discord.Interaction, action: str, did: str):
        guild = interaction.guild
        draft = (await self.config.guild(guild).issue_drafts()).get(did)
        if draft is None:
            return await ui.respond(interaction, ui.line(ui.ASK, "I can't find that report any more."))
        if not await self.is_support_staff(interaction.user):
            return await ui.respond(interaction, "🔒 Only support staff can do that.")
        if draft.get("state") != "pending":
            return await ui.respond(interaction, f"⚠️ It's {draft.get('state')} already.")
        if action == "edit":
            return await interaction.response.send_modal(ReportEditModal(self, guild, draft))
        if action == "reject":
            return await interaction.response.send_modal(TextFormModal(
                "Don't file it", "Why (the reporter is told)", "Optional: already known, not a bug…", 300,
                lambda i, text: self.reject_report(i, guild, did, text), required=False))
        await self.file_report(interaction, guild, draft)

    async def file_report(self, interaction: discord.Interaction, guild: discord.Guild, draft: dict):
        try:
            token = (await self.bot.get_shared_api_tokens("github")).get("token")
        except Exception:
            token = None
        if not token:
            prefix = (await self.bot.get_valid_prefixes(guild))[0]
            return await ui.respond(interaction, ui.line(
                ui.WARN, "There's no GitHub token to file with.",
                hint=f"The bot owner sets one with Issues: write on {REPO}: `{prefix}set api github token,<token>`"))
        await interaction.response.defer()
        report = draft["report"]
        try:
            issue = await self._github_post(f"{API}/repos/{REPO}/issues", {
                "title": report["title"], "body": bugslib.issue_body(report),
                "labels": [bugslib.kind_label(report)]})
        except Exception as e:
            log.warning("Filing a Starglance issue failed: %s", e)
            text = str(e) if str(e).startswith("GitHub") else "I couldn't reach GitHub."
            return await interaction.followup.send(ui.line(ui.FAIL, text, hint="Nothing was filed. Try again."),
                                                   ephemeral=True)
        draft.update(state="filed", by=interaction.user.id, number=issue.get("number"),
                     issue_url=issue.get("html_url") or f"{GITHUB}/issues")
        await self._finish_draft(guild, draft)
        await self._tell_reporter(guild, draft, f"The team filed your {bugslib.kind_name(report).lower()}: "
                                                f"{draft['issue_url']}")

    async def reject_report(self, interaction: discord.Interaction, guild: discord.Guild, did: str, reason: str):
        draft = (await self.config.guild(guild).issue_drafts()).get(did)
        if draft is None or draft.get("state") != "pending":
            return await ui.respond(interaction, "⚠️ It's been decided already.")
        await interaction.response.defer(ephemeral=True)
        draft.update(state="rejected", by=interaction.user.id, reason=hostlib.clean_line(reason, 300) or None)
        await self._finish_draft(guild, draft)
        await self._tell_reporter(guild, draft, f"The team decided not to file your "
                                  f"{bugslib.kind_name(draft['report']).lower()} as an issue."
                                  + (f"\n> {draft['reason']}" if draft.get("reason") else ""))
        await interaction.followup.send(ui.line(ui.DONE, "Not filed. They've been told."), ephemeral=True)

    async def edit_report(self, interaction: discord.Interaction, guild: discord.Guild, did: str, fields: dict):
        draft = (await self.config.guild(guild).issue_drafts()).get(did)
        if draft is None or draft.get("state") != "pending":
            return await ui.respond(interaction, "⚠️ It's been decided already.")
        draft["report"] = bugslib.clean_report({**draft["report"], **fields})
        await self._save_draft(guild, draft)
        await interaction.response.edit_message(view=await self.issue_view(guild, draft), allowed_mentions=ui.NO_PINGS)

    async def _finish_draft(self, guild: discord.Guild, draft: dict):
        """Save a decided report, redraw its card and take back its ping line."""
        card = draft.get("card") or {}
        channel = guild.get_channel_or_thread(card.get("channel") or 0)
        if channel is not None:
            try:
                await channel.get_partial_message(card["message"]).edit(view=await self.issue_view(guild, draft),
                                                                       allowed_mentions=ui.NO_PINGS)
            except discord.HTTPException as e:
                log.debug("Couldn't redraw issue report %s: %s", draft["id"], e)
            if draft.get("ping"):
                try:
                    await channel.get_partial_message(draft["ping"]).delete()
                except discord.HTTPException:
                    pass
                draft["ping"] = None
        await self._save_draft(guild, draft)

    async def _tell_reporter(self, guild: discord.Guild, draft: dict, text: str):
        """A line for the reporter where they asked (a ping: it's their report), else a DM."""
        member = guild.get_member(draft["user"])
        channel = guild.get_channel_or_thread((draft.get("source") or {}).get("channel") or 0)
        if channel is not None:
            try:
                await channel.send(f"🛰️ <@{draft['user']}> {text}", allowed_mentions=discord.AllowedMentions(
                    everyone=False, roles=False, users=[discord.Object(draft["user"])]), suppress_embeds=True)
                return
            except discord.HTTPException:
                pass
        try:
            if member is not None:
                await member.send(f"🛰️ {text}")
        except (discord.HTTPException, AttributeError):
            pass

    # ==========================================
    #              HOSTING REQUESTS
    # ==========================================

    async def spaceport(self) -> Optional["hostlib.SpaceportClient"]:
        """Spaceport's provisioning API, from Red's shared token `spaceport` (key, and url if not the default)."""
        try:
            tokens = await self.bot.get_shared_api_tokens("spaceport")
        except Exception:
            tokens = {}
        key = (tokens or {}).get("key")
        return hostlib.SpaceportClient(tokens.get("url") or hostlib.DEFAULT_SPACEPORT_URL, key) if key else None

    async def _domain(self, guild: discord.Guild) -> str:
        return (await self.config.guild(guild).hosting()).get("domain") or "starglance.app"

    async def is_hosting_staff(self, member) -> bool:
        perms = getattr(member, "guild_permissions", None)   # a server member (not a DM's user)
        if perms is None or getattr(member, "guild", None) is None:
            return False
        if getattr(perms, "manage_guild", False) or getattr(perms, "administrator", False):
            return True
        if await self.bot.is_admin(member):
            return True
        role_id = (await self.config.guild(member.guild).hosting()).get("role")
        return bool(role_id) and any(r.id == role_id for r in member.roles)

    async def terms(self, guild: discord.Guild) -> dict:
        return hostlib.load_terms((await self.config.guild(guild).hosting()).get("terms"))

    async def save_terms(self, guild: discord.Guild, terms: Optional[dict]):
        """Save the terms as a list (None: the starter draft again)."""
        async with self.config.guild(guild).hosting() as conf:
            conf["terms"] = {"intro": terms.get("intro") or "", "items": terms["items"]} if terms else None

    async def terms_text(self, guild: discord.Guild) -> str:
        return hostlib.terms_markdown(await self.terms(guild))

    async def leave_hours(self, guild: discord.Guild) -> Optional[int]:
        """Hours from a hub's owner leaving to the hub being turned off (0: at once; None: it stays on)."""
        return (await self.config.guild(guild).hosting()).get("leave_hours", hostlib.LEAVE_HOURS)

    async def desk_view(self, guild: discord.Guild) -> ui.CardView:
        domain = await self._domain(guild)
        stay = await self.leave_hours(guild) is not None
        return ui.CardView(ui.card(
            f"Get your org its own Starglance hub at **yourorg.{domain}**, hosted here for free.",
            ui.two_line("**How it works**", "Ask with the button below. Staff look at each request; once it's "
                        "approved the hub is made right away, and you get the link to set it up by DM."),
            ui.two_line("**What you need**", "A Star Citizen org (its RSI page helps), and to agree to the "
                        "hosting terms. Whoever asks becomes the hub's first admin"
                        + (", and needs to stay in this server for as long as the hub is hosted." if stay else ".")),
            [HostButton("request", guild.id), HostButton("terms", guild.id), HostButton("mine", guild.id)],
            title=f"{TOPIC} Host your org's Starglance hub", color=ui.BRAND,
            footer="Questions about hosting? Ask in the help channel."))

    async def request_view(self, guild: discord.Guild, req: dict) -> ui.CardView:
        member = guild.get_member(req["user"])
        joined = getattr(member, "joined_at", None)
        if not req.get("who") and member is not None:   # asked before names were kept
            req = {**req, "who": person_name(member)}
        blocks = hostlib.request_blocks(req, await self._domain(guild), member, joined)
        state, rid, gid = req.get("state"), req["id"], guild.id
        buttons = {"pending": [HostButton("approve", gid, rid), HostButton("ask", gid, rid),
                               HostButton("deny", gid, rid)],
                   "failed": [HostButton("retry", gid, rid), HostButton("deny", gid, rid)]}.get(state, [])
        if state == "approved" and not req.get("delivered"):
            buttons = [HostButton("showlink", gid, rid)]
        color = {"pending": ui.ATTENTION, "failed": ui.ATTENTION, "creating": ui.BRAND, "approved": ui.SUCCESS}.get(
            state, ui.MUTED)
        footer = "Staff only · Approve creates the hub at once" if state == "pending" else "Staff only"
        return ui.CardView(ui.card(*blocks, ui.SEPARATOR if buttons else None, buttons or None,
                                   title=f"{TOPIC} Hosting request: {ui.truncate(req['name'], 80)}",
                                   color=color, footer=footer))

    async def _save_request(self, guild: discord.Guild, req: dict):
        async with self.config.guild(guild).host_requests() as reqs:
            reqs[req["id"]] = req

    async def _request(self, guild: discord.Guild, rid: Optional[str]) -> Optional[dict]:
        return (await self.config.guild(guild).host_requests()).get(rid or "")

    async def _redraw_request(self, guild: discord.Guild, req: dict):
        card = req.get("card") or {}
        channel = guild.get_channel_or_thread(card.get("channel") or 0)
        if channel is None:
            return
        try:
            await channel.get_partial_message(card["message"]).edit(view=await self.request_view(guild, req),
                                                                   allowed_mentions=ui.NO_PINGS)
        except discord.HTTPException as e:
            log.debug("Couldn't redraw hosting request %s: %s", req["id"], e)

    async def _drop_ping(self, guild: discord.Guild, req: dict):
        if not req.get("ping"):
            return
        channel = guild.get_channel_or_thread((req.get("card") or {}).get("channel") or 0)
        try:
            if channel is not None:
                await channel.get_partial_message(req["ping"]).delete()
        except discord.HTTPException:
            pass
        req["ping"] = None

    def _card_link(self, guild: discord.Guild, req: dict) -> str:
        card = req.get("card") or {}
        return f"https://discord.com/channels/{guild.id}/{card.get('channel')}/{card.get('message')}"

    async def on_host_button(self, interaction: discord.Interaction, action: str, gid: int, rid: Optional[str]):
        guild = interaction.guild or self.bot.get_guild(gid)
        if guild is None:
            return await ui.respond(interaction, ui.line(ui.ASK, "I can't find that server any more."))
        if action == "request":
            return await self.open_request(interaction, guild)
        if action == "mine":
            await interaction.response.defer(ephemeral=True, thinking=True)
            view = await self.my_hubs(guild, interaction.user)
            if view is None:
                return await interaction.followup.send(self.NO_HUB, ephemeral=True)
            return await interaction.followup.send(view=view, ephemeral=True, allowed_mentions=ui.NO_PINGS)
        if action == "terms":
            pages = ui.split_text(await self.terms_text(guild), 1900)
            await interaction.response.send_message(pages[0], ephemeral=True, allowed_mentions=ui.NO_PINGS)
            for page in pages[1:]:
                await interaction.followup.send(page, ephemeral=True, allowed_mentions=ui.NO_PINGS)
            return
        req = await self._request(guild, rid)
        if req is None:
            return await ui.respond(interaction, ui.line(ui.ASK, "I can't find that request any more."))
        if action in ("reply", "link"):
            if interaction.user.id != req["user"]:
                return await ui.respond(interaction, "🔒 That's for the person who asked.")
            if action == "reply":
                return await interaction.response.send_modal(TextFormModal(
                    "Answer the question", "Your answer", (req.get("qa") or [{}])[-1].get("q", "")[:100],
                    1000, lambda i, text: self.answer_question(i, guild, rid, text)))
            return await self.send_fresh_link(interaction, guild, req)
        if not await self.is_hosting_staff(interaction.user):
            return await ui.respond(interaction, "🔒 Only hosting staff can do that.")
        if action in ("approve", "retry"):
            if req.get("state") not in ("pending", "failed"):
                return await ui.respond(interaction, f"⚠️ It's {req.get('state')} already.")
            req.update(state="creating", by=interaction.user.id, error=None)
            await self._save_request(guild, req)
            await interaction.response.edit_message(view=await self.request_view(guild, req),
                                                    allowed_mentions=ui.NO_PINGS)
            self._start_provision(guild.id, rid)
            return
        if action == "deny":
            if req.get("state") not in ("pending", "failed"):
                return await ui.respond(interaction, f"⚠️ It's {req.get('state')} already.")
            return await interaction.response.send_modal(TextFormModal(
                f"Deny {ui.truncate(req['name'], 30)}", "Why (they're told this)", "Optional", 300,
                lambda i, text: self.deny_request(i, guild, rid, text), required=False))
        if action == "ask":
            return await interaction.response.send_modal(TextFormModal(
                "Ask the requester", "Your question (sent to them by DM)", "What's your org about?", 500,
                lambda i, text: self.ask_question(i, guild, rid, text)))
        if action == "showlink":
            return await self.send_fresh_link(interaction, guild, req, staff=True)

    # ---------- asking ----------

    async def open_request(self, interaction: discord.Interaction, guild: discord.Guild):
        conf = await self.config.guild(guild).hosting()
        if not conf.get("staff"):
            return await ui.respond(interaction, ui.line(ui.WARN, "Hosting requests aren't set up yet."))
        mine = [r for r in (await self.config.guild(guild).host_requests()).values()
                if r["user"] == interaction.user.id and r.get("state") in hostlib.OPEN_STATES]
        if mine:
            return await ui.respond(interaction, ui.line(
                "⏳", f"Your request for **{discord.utils.escape_markdown(mine[0]['name'])}** is still waiting.",
                hint="Staff will reply by DM."))
        client = await self.spaceport()
        if client is not None:
            try:
                check = await client.check("x")
                if check.get("full"):
                    return await ui.respond(interaction, ui.line(
                        "⏳", "Hosting is full right now.", hint="Ask again later, or in the help channel."))
            except hostlib.SpaceportError:
                pass   # staff will see it when they approve
        draft = self._drafts.get((guild.id, interaction.user.id), {})
        stay = await self.leave_hours(guild) is not None
        await interaction.response.send_modal(HostingModal(self, guild, draft, stay=stay))

    async def submit_request(self, interaction: discord.Interaction, guild: discord.Guild, form: dict):
        """The request form, checked: then saved and posted for staff. Refused forms keep what was typed."""
        await interaction.response.defer(ephemeral=True, thinking=True)
        key = (guild.id, interaction.user.id)
        self._drafts[key] = dict(form)
        name = hostlib.clean_line(form.get("name"), 80)
        slug = hostlib.normalize_slug(form.get("slug"))
        size = hostlib.clean_line(form.get("size"), 40)
        rsi, rsi_problem = hostlib.normalize_rsi(form.get("rsi"))
        problem = None
        if not name:
            problem = "Give your org's name."
        elif not form.get("agreed"):
            problem = "You need to agree to the hosting terms."
        else:
            problem = hostlib.slug_problem(slug) or rsi_problem
        domain = await self._domain(guild)
        client = await self.spaceport()
        if problem is None and client is not None:
            try:
                check = await client.check(slug)
                if check.get("domain") and check["domain"] != domain:
                    domain = check["domain"]
                    async with self.config.guild(guild).hosting() as conf:
                        conf["domain"] = domain
                if check.get("full"):
                    problem = "Hosting is full right now. Ask again later."
                elif check.get("reason"):
                    problem = f"{check['reason']} Pick another address." if "taken" in check["reason"] \
                        else check["reason"]
            except hostlib.SpaceportError as e:
                log.warning("Spaceport check failed: %s", e.text)   # staff see it when they approve
        if problem is None:
            taken = [r for r in (await self.config.guild(guild).host_requests()).values()
                     if r["slug"] == slug and r.get("state") in hostlib.OPEN_STATES]
            if taken:
                problem = f"Someone has already asked for {slug}.{domain}. Pick another address."
        if problem:
            view = ui.ExpiringCard(interaction.user.id, ui.card(
                ui.line(ui.FAIL, problem), [HostButton("request", guild.id)],
                title=f"{TOPIC} Hosting request", color=ui.DANGER, footer="What you typed is kept"), timeout=840)
            return await interaction.followup.send(view=view, ephemeral=True)
        self._drafts.pop(key, None)
        conf = await self.config.guild(guild).hosting()
        staff = guild.get_channel_or_thread(conf.get("staff") or 0)
        if staff is None:
            return await interaction.followup.send(ui.line(ui.WARN, "Hosting requests aren't set up yet."),
                                                   ephemeral=True)
        earlier = sum(1 for r in (await self.config.guild(guild).host_requests()).values()
                      if r["user"] == interaction.user.id)
        rid = os.urandom(4).hex()
        req = {"id": rid, "user": interaction.user.id, "who": person_name(interaction.user), "name": name,
               "slug": slug, "size": size, "rsi": rsi,
               "at": hublib.now_ms(), "state": "pending", "earlier": earlier, "qa": [], "by": None}
        try:
            card = await ui.send_card(staff, await self.request_view(guild, req))
        except discord.HTTPException as e:
            log.warning("Couldn't post a hosting request in %s: %s", staff.id, e)
            return await interaction.followup.send(ui.line(ui.FAIL, "I couldn't pass your request to staff.",
                                                           hint="Ask in the help channel."), ephemeral=True)
        req["card"] = {"channel": staff.id, "message": card.id}
        role = guild.get_role(conf.get("role") or 0)
        if role is not None:
            try:
                ping = await staff.send(f"🛰️ {role.mention} New hosting request: **{discord.utils.escape_markdown(name)}**"
                                        f": {self._card_link(guild, req)}",
                                        allowed_mentions=discord.AllowedMentions(everyone=False, users=False,
                                                                                 roles=[role]))
                req["ping"] = ping.id
            except discord.HTTPException:
                pass
        await self._save_request(guild, req)
        await interaction.followup.send(ui.line(ui.DONE, f"Request sent for **{discord.utils.escape_markdown(name)}** "
                                                f"at **{slug}.{domain}**.",
                                                hint="Staff will look at it. You'll hear back by DM, so keep DMs "
                                                "from this server open."), ephemeral=True)

    # ---------- staff ----------

    def _start_provision(self, gid: int, rid: str):
        task = self._provisioning.get((gid, rid))
        if task is None or task.done():
            self._provisioning[(gid, rid)] = asyncio.create_task(self._provision(gid, rid))

    async def _provision(self, gid: int, rid: str):
        """Have Spaceport create the hub (if it hasn't yet), wait for it, and send the requester the setup link."""
        guild = self.bot.get_guild(gid)
        req = await self._request(guild, rid) if guild else None
        if req is None:
            return
        client = await self.spaceport()
        try:
            if client is None:
                raise hostlib.SpaceportError(0, "Spaceport isn't connected: the bot owner sets the key with "
                                                "`set api spaceport key,<key>`.")
            try:
                status = await client.status(req["slug"])
            except hostlib.SpaceportError as e:
                if e.status != 404:
                    raise
                status = None
                if hostlib.org_gone(e):   # an earlier hub here was removed: its owner has nothing to do with this one
                    await self._forget_hub(guild, req["slug"])
            if status is None:
                user = guild.get_member(req["user"])
                note = f"Discord: {user.display_name if user else req['user']}"
                for _ in range(PROVISION_BUSY_TRIES):
                    try:
                        await client.create(req["slug"], req["name"], note)
                        break
                    except hostlib.SpaceportError as e:
                        if e.status != 409:
                            raise
                        await asyncio.sleep(10)   # another action is running on Spaceport
                else:
                    raise hostlib.SpaceportError(409, "Spaceport stayed busy with something else. Try again.")
            deadline = time.monotonic() + PROVISION_WAIT_SECONDS
            while True:
                status = await client.status(req["slug"])
                if status.get("state") == "failed":
                    raise hostlib.SpaceportError(500, status.get("error") or "The hub didn't start.")
                if status.get("state") == "ready" and (status.get("link") or status.get("claimed")):
                    break
                if time.monotonic() > deadline:
                    raise hostlib.SpaceportError(504, "The hub didn't come up within 5 minutes. Check it on the "
                                                      "Spaceport page.")
                await asyncio.sleep(PROVISION_POLL_SECONDS)
            delivered = await self._deliver(guild, req, status)
            req = await self._request(guild, rid) or req
            req.update(state="approved", url=status.get("url"), delivered=delivered, error=None)
            await self._drop_ping(guild, req)
        except asyncio.CancelledError:
            raise
        except hostlib.SpaceportError as e:
            req = await self._request(guild, rid) or req
            req.update(state="failed", error=e.text)
        except Exception:
            log.exception("Provisioning %s failed", rid)
            req = await self._request(guild, rid) or req
            req.update(state="failed", error="Something went wrong on my side (it's in the bot's log).")
        await self._save_request(guild, req)
        if req["state"] == "approved":
            await self._add_hub(guild, req)
        await self._redraw_request(guild, req)

    def _link_text(self, req: dict, status: dict) -> str:
        name = discord.utils.escape_markdown(req["name"])
        url = status.get("url") or ""
        if status.get("claimed") or not status.get("link"):
            return f"🛰️ Your Starglance hub **{name}** is ready: {url}\n" + ui.hint(
                "Sign in there. Later, My hub at the front desk restarts or updates it.")
        return (f"🛰️ Your Starglance hub **{name}** is ready: {url}\n"
                f"Open this link to make yourself its admin: {status['link']}\n"
                + ui.hint("It works once, and only until the hub restarts. Don't share it. If it stops working, "
                          "press Get a new link. Later, My hub at the front desk restarts or updates the hub."))

    async def _deliver(self, guild: discord.Guild, req: dict, status: dict) -> Optional[str]:
        """The setup link to the requester: by DM, else a private thread off the front desk. Returns how, or None."""
        view = discord.ui.View(timeout=None)
        view.add_item(HostButton("link", guild.id, req["id"]))
        return await self._reach(guild, req["user"], self._link_text(req, status), view, req["name"])

    async def _reach(self, guild: discord.Guild, uid: int, text: str, view: Optional[discord.ui.View],
                     name: str) -> Optional[str]:
        """Say something to one member: by DM, else a private thread off the front desk. Returns how, or None."""
        member = guild.get_member(uid)
        if member is None:
            return None
        extra = {"view": view} if view is not None else {}
        try:
            await member.send(text, **extra)
            return "dm"
        except (discord.HTTPException, AttributeError):
            pass
        desk = guild.get_channel_or_thread((await self.config.guild(guild).hosting()).get("desk") or 0)
        try:
            thread = await desk.create_thread(name=f"Hosting: {ui.truncate(name, 80)}",
                                              type=discord.ChannelType.private_thread, invitable=False)
            await thread.add_user(member)
            await thread.send(f"{member.mention} {text}", **extra,
                              allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=[member]))
            return "thread"
        except (discord.HTTPException, AttributeError) as e:
            log.warning("Couldn't reach someone about hosting: %s", e)
            return None

    async def send_fresh_link(self, interaction: discord.Interaction, guild: discord.Guild, req: dict, *,
                              staff: bool = False):
        await interaction.response.defer(ephemeral=True, thinking=True)
        client = await self.spaceport()
        try:
            if client is None:
                raise hostlib.SpaceportError(0, "Spaceport isn't connected right now.")
            status = await client.status(req["slug"])
        except hostlib.SpaceportError as e:
            return await interaction.followup.send(ui.line(ui.FAIL, e.text, hint="Try again in a few minutes."),
                                                   ephemeral=True)
        if status.get("claimed"):
            text = ui.line(ui.DONE, f"It's set up already: sign in at {status.get('url')}")
        elif status.get("link"):
            text = (f"Setup link for **{discord.utils.escape_markdown(req['name'])}**: {status['link']}\n"
                    + ui.hint("It works once. Send it to them privately." if staff else
                              "It works once, and only until the hub restarts. Don't share it."))
        else:
            text = ui.line("⏳", "The hub is starting up.", hint="Try again in a minute.")
        await interaction.followup.send(text, ephemeral=True)

    async def deny_request(self, interaction: discord.Interaction, guild: discord.Guild, rid: str, reason: str):
        req = await self._request(guild, rid)
        if req is None or req.get("state") not in ("pending", "failed"):
            return await ui.respond(interaction, "⚠️ It's been decided already.")
        await interaction.response.defer(ephemeral=True)
        req.update(state="denied", by=interaction.user.id, reason=hostlib.clean_line(reason, 300) or None)
        await self._drop_ping(guild, req)
        await self._save_request(guild, req)
        await self._redraw_request(guild, req)
        member = guild.get_member(req["user"])
        text = (f"🛰️ Your hosting request for **{discord.utils.escape_markdown(req['name'])}** wasn't approved."
                + (f"\n> {req['reason']}" if req.get("reason") else "")
                + "\n" + ui.hint("Questions? Ask in the server's help channel."))
        told = False
        try:
            if member is not None:
                await member.send(text)
                told = True
        except (discord.HTTPException, AttributeError):
            pass
        await interaction.followup.send(ui.line(ui.DONE, "Denied." + ("" if told else " I couldn't DM them.")),
                                        ephemeral=True)

    async def ask_question(self, interaction: discord.Interaction, guild: discord.Guild, rid: str, question: str):
        req = await self._request(guild, rid)
        question = (question or "").strip()[:500]
        if req is None or req.get("state") != "pending" or not question:
            return await ui.respond(interaction, "⚠️ That request isn't waiting any more.")
        member = guild.get_member(req["user"])
        view = discord.ui.View(timeout=None)
        view.add_item(HostButton("reply", guild.id, rid))
        try:
            await member.send(f"🛰️ Staff have a question about your hosting request for "
                              f"**{discord.utils.escape_markdown(req['name'])}**:\n> {question}\n"
                              + ui.hint("Press Reply to answer."), view=view)
        except (discord.HTTPException, AttributeError):
            return await ui.respond(interaction, ui.line(ui.FAIL, "I couldn't DM them.",
                                                         hint="Their DMs are closed: reach them another way."))
        req.setdefault("qa", []).append({"q": question, "by": interaction.user.id, "at": hublib.now_ms(), "a": None})
        await self._save_request(guild, req)
        await self._redraw_request(guild, req)
        await ui.respond(interaction, ui.line(ui.DONE, "Asked. Their answer shows on the card."))

    async def answer_question(self, interaction: discord.Interaction, guild: discord.Guild, rid: str, answer: str):
        req = await self._request(guild, rid)
        open_qa = [qa for qa in (req or {}).get("qa", []) if not qa.get("a")]
        answer = (answer or "").strip()[:1000]
        if req is None or not open_qa or not answer:
            return await ui.respond(interaction, "⚠️ There's no question waiting for an answer.")
        open_qa[-1]["a"] = answer
        await self._save_request(guild, req)
        await self._redraw_request(guild, req)
        staff = guild.get_channel_or_thread((req.get("card") or {}).get("channel") or 0)
        asker = guild.get_member(open_qa[-1]["by"])
        if staff is not None:
            who = discord.utils.escape_markdown(getattr(interaction.user, "display_name", "They"))
            try:
                await staff.send(f"💬 {asker.mention + ' ' if asker else ''}**{who}** answered about "
                                 f"**{discord.utils.escape_markdown(req['name'])}**: {self._card_link(guild, req)}",
                                 allowed_mentions=discord.AllowedMentions(everyone=False, roles=False,
                                                                          users=[asker] if asker else False))
            except discord.HTTPException:
                pass
        await ui.respond(interaction, ui.line(ui.DONE, "Sent to staff."))

    # ---------- hosted hubs: who's responsible, and what happens if they leave ----------

    @staticmethod
    def _leave_text(hours: Optional[int]) -> str:
        if hours is None:
            return "The hub stays on; staff are told"
        return "The hub is turned off at once" if hours == 0 else f"The hub is turned off after {hostlib.hours_text(hours)}"

    async def _hub(self, guild: discord.Guild, slug: str) -> Optional[dict]:
        return (await self.config.guild(guild).hosted()).get(slug)

    async def _update_hub(self, guild: discord.Guild, slug: str, **changes) -> Optional[dict]:
        async with self.config.guild(guild).hosted() as hubs:
            if slug not in hubs:
                return None
            hubs[slug].update(changes)
            return dict(hubs[slug])

    async def _add_hub(self, guild: discord.Guild, req: dict):
        """Remember who's responsible for a hub, once a request for it went through."""
        async with self.config.guild(guild).hosted() as hubs:
            if req["slug"] in hubs:
                return
            member = guild.get_member(req["user"])
            hubs[req["slug"]] = {"user": req["user"], "name": req["name"], "at": hublib.now_ms(), "state": "on",
                                 "who": req.get("who") or (person_name(member) if member else None)}

    async def _find_hub(self, guild: discord.Guild, text: str) -> Tuple[Optional[str], Optional[str]]:
        """(address, None) for an address, a hub's name, or its owner (a mention, ID or name); or (None, why not)."""
        hubs = await self.config.guild(guild).hosted()
        text = (text or "").strip()
        slug = hostlib.normalize_slug(text)
        if slug in hubs:
            return slug, None
        m = re.fullmatch(r"<@!?(\d+)>|(\d{15,21})", text)
        uid, low = int(m.group(1) or m.group(2)) if m else None, text.lower().lstrip("@")

        def names(hub):
            member = guild.get_member(hub["user"])
            return {n.lower() for n in (hub.get("name"), getattr(member, "display_name", None),
                                        getattr(member, "name", None)) if n}
        hits = [k for k, h in hubs.items() if (h["user"] == uid if uid else low in names(h))]
        if len(hits) == 1:
            return hits[0], None
        if hits:
            return None, ui.line(ui.ASK, "That fits more than one hub: " + ", ".join(f"`{h}`" for h in hits[:10]) + ".")
        prefix = (await self.bot.get_valid_prefixes(guild))[0]
        for org in (await self._all_orgs())[0] or []:
            if org["slug"] == slug or org["name"].lower() == low:
                return None, ui.line(ui.ASK, f"**{discord.utils.escape_markdown(org['name'])}** has no owner yet.",
                                     hint=f"Set one first: `{prefix}starglance hosting link {org['slug']} @member`")
        return None, ui.line(ui.ASK, "I don't know a hosted hub like that.",
                             hint=f"`{prefix}starglance hosting hubs` lists them.")

    def _upkeep_actions(self, slug: str) -> List[str]:
        """What can be done to keep a hub in shape: nothing while it's off, or with a Spaceport before 0.11.0."""
        live = self._live.get(slug) or {}
        if not live.get("tag") or live.get("state") == "paused":
            return []
        return ["restart"] + (["update"] if live.get("update") else []) + ["channel"]

    async def hub_view(self, guild: discord.Guild, slug: str, hub: Optional[dict],
                       note: Optional[str] = None) -> ui.CardView:
        """A hub's card for staff. `hub` is None when nobody is responsible for it; `note` says how something went."""
        busy, live = self._hub_busy.get((guild.id, slug)), self._live.get(slug)
        present = hub is not None and guild.get_member(hub["user"]) is not None
        blocks = hostlib.hub_blocks(hub, slug, await self._domain(guild), present, busy, live)
        if note:
            blocks.append(note)
        if hub is None:
            buttons = [] if busy else [HubButton(a, guild.id, slug) for a in [*self._upkeep_actions(slug), "own"]]
            return ui.CardView(ui.card(*blocks, ui.SEPARATOR if buttons else None, buttons or None,
                                       title=f"{TOPIC} Hosted hub: {ui.truncate((live or {}).get('name') or slug, 80)}",
                                       color=ui.BRAND, footer="Staff only"))
        on = hub.get("state") != "off"
        actions = ["message"] if present else []
        if on and not hub.get("missing") and not hub.get("hand"):
            actions += self._upkeep_actions(slug)
        if hub.get("missing"):
            actions.insert(0, "forget")
        elif not hub.get("hand"):
            if not on:
                actions.append("on")
            elif hub.get("left") and hub.get("off_at"):
                actions += ["keep", "offnow"]
            else:
                actions.append("off")
        if not hub.get("missing"):
            actions.append("owner")
        buttons = [] if busy else [HubButton(a, guild.id, slug) for a in actions]
        color = ui.MUTED if not on or hub.get("missing") else ui.ATTENTION if hub.get("left") or hub.get("error") else ui.BRAND
        return ui.CardView(ui.card(*blocks, ui.SEPARATOR if buttons else None, buttons or None,
                                   title=f"{TOPIC} Hosted hub: {ui.truncate(hub.get('name') or slug, 80)}",
                                   color=color, footer="Staff only"))

    # ---------- restart, update and release channel: on staff's card and on the owner's ----------

    def upkeep_view(self, gid: int, slug: str, what: str, name: str, mine: bool) -> ui.CardView:
        """Asks before a restart, an update or another channel, saying what it does. It takes the card's place."""
        live, my = self._live.get(slug) or {}, "my" if mine else ""
        if what == "restart":
            title, go = "Restart", "dorestart"
            text = ui.two_line("**Restart it now?**", "The fleet page and everyone's connection drop for a few seconds. "
                                                      "Nothing is lost.")
        elif what == "update":
            title, go = "Update", "doupdate"
            text = ui.two_line(f"**From {hostlib.version_name(live.get('tag'))} to "
                               f"{hostlib.version_name(live.get('update'))}?**",
                               "The hub is backed up first, then it's offline for up to a minute. Everyone reconnects "
                               "by themselves.")
        elif live.get("channel") == "beta":
            title, go = "Release channel", "dostable"
            stays = (f"It stays on {hostlib.version_name(live['tag'])} until a Stable release is newer. "
                     if hostlib.is_beta(live.get("tag")) else "")
            text = ui.two_line("**On Beta. Switch to Stable?**", stays + "Nothing is lost.")
        else:
            title, go = "Release channel", "dobeta"
            text = ui.two_line("**On Stable. Switch to Beta?**",
                               "Beta gets new versions early, so some things may not work yet. The hub is backed up before "
                               "its first beta. To come back you wait for the next Stable release, or staff restore that "
                               "backup and you lose what changed since. Members choose their own app's channel.")
        return ui.CardView(ui.card(text, [HubButton(my + go, gid, slug), HubButton(my + "back", gid, slug)],
                                   title=f"{TOPIC} {title}: {ui.truncate(name, 80)}", color=ui.ATTENTION))

    async def _hub_card(self, guild: discord.Guild, slug: str, mine: bool, note: Optional[str] = None) -> ui.CardView:
        hub = await self._hub(guild, slug)
        if mine and hub is not None:
            return await self.my_hub_view(guild, slug, hub, note)
        return await self.hub_view(guild, slug, hub, note)

    async def on_upkeep(self, interaction: discord.Interaction, guild: discord.Guild, slug: str, action: str, mine: bool):
        """Restart, Update, Release channel and Back, and the buttons that go ahead. The caller checked who it is."""
        if action in ("restart", "update", "channel", "back"):
            await interaction.response.defer()
            await self._sync_hub(guild, slug)
            hub = await self._hub(guild, slug)
            if action == "back" or action not in self._upkeep_actions(slug) or (hub or {}).get("state") == "off":
                view = await self._hub_card(guild, slug, mine)
            else:
                name = (hub or self._live.get(slug) or {}).get("name") or slug
                view = self.upkeep_view(guild.id, slug, action, name, mine)
            return await pressed_card(interaction).edit(view=view, allowed_mentions=ui.NO_PINGS)
        what = {"dorestart": "restart", "doupdate": "update"}.get(action, "channel")
        key, at = (guild.id, slug), self._upkeep_at.get((guild.id, slug, what))
        wait = OWNER_GAPS[what] - (time.monotonic() - at) if mine and at is not None else 0
        if wait > 0:
            return await ui.respond(interaction, ui.line(
                ui.WAIT, f"That was done just now. You can again in {ui.plural(max(1, round(wait / 60)), 'minute')}."))
        self._hub_busy[key] = {"restart": "Restarting…", "update": "Updating…", "channel": "Switching the channel…"}[what]
        if mine:
            self._upkeep_at[(guild.id, slug, what)] = time.monotonic()
        card, note = pressed_card(interaction), None
        try:
            await interaction.response.defer()
            await card.edit(view=await self._hub_card(guild, slug, mine), allowed_mentions=ui.NO_PINGS)
            more = {"channel": action[2:], "by": f"{interaction.user.display_name} (Discord)"} if what == "channel" else {}
            before = (self._live.get(slug) or {}).get("tag")
            live = self._live[slug] = await self._spaceport_do(slug, what, person_name(interaction.user), **more)
            note = ui.line(ui.DONE, self._upkeep_done(what, before, live))
        except hostlib.SpaceportError as e:
            note = await self._upkeep_failed(guild, slug, what, e, interaction.user, mine)
        except Exception:
            log.exception("%s of hub %s failed", what, slug)
            note = ui.line(ui.FAIL, "Something went wrong on my side (it's in the bot's log).")
        finally:
            self._hub_busy.pop(key, None)
        try:
            await card.edit(view=await self._hub_card(guild, slug, mine, note), allowed_mentions=ui.NO_PINGS)
        except discord.HTTPException as e:
            log.debug("Couldn't say how the %s of hub %s went: %s", what, slug, e)
        if ((await self._hub(guild, slug) or {}).get("card") or {}).get("message") != card.id:
            await self._redraw_hub(guild, slug)   # the card staff have, if there's one

    @staticmethod
    def _upkeep_done(what: str, before: Optional[str], live: dict) -> str:
        if what == "restart":
            return "Restarted. Everyone reconnects by themselves."
        tag = hostlib.version_name(live.get("tag") or "the newest version")
        if what == "update":
            return f"Updated to {tag}." if live.get("tag") != before else f"It's on the newest version already ({tag})."
        if live.get("channel") == "beta":
            return (f"On Beta now. Press Update to move to {hostlib.version_name(live['update'])}." if live.get("update")
                    else "On Beta now. There's no newer beta yet.")
        return (f"Going back to Stable. It stays on {tag} until a Stable release is newer."
                if hostlib.is_beta(live.get("tag")) else "On Stable now.")

    async def _upkeep_failed(self, guild: discord.Guild, slug: str, what: str, error: "hostlib.SpaceportError", user,
                             mine: bool) -> str:
        """The line to show when it didn't work. Staff hear of an owner's, unless waiting a bit fixes it."""
        if hostlib.org_gone(error):
            await self._update_hub(guild, slug, missing=True, error=None, off_at=None)
            return ui.line(ui.FAIL, "It isn't on Spaceport any more.")
        if mine:
            self._upkeep_at.pop((guild.id, slug, what), None)
        if error.status in (0, 409):   # what's running may be about someone else's hub: not for an owner to read
            return ui.line(ui.WAIT, "The hosting server is busy or can't be reached. Try again in a minute."
                           if mine else error.text)
        if not mine:
            return ui.line(ui.FAIL, f"That didn't work: {hostlib.clean_line(error.text, 300)}")
        hub = await self._hub(guild, slug) or {}
        doing = {"restart": "restart", "update": "update", "channel": "change the channel of"}[what]
        await self._post_hub(guild, slug, f"{person_name(user)} tried to {doing} the hub "
                             f"**{discord.utils.escape_markdown(hub.get('name') or slug)}**, and it didn't work: "
                             f"{hostlib.clean_line(error.text, 300)}")
        return ui.line(ui.FAIL, "That didn't work. I told the hosting staff.")

    # ---------- the owner's own card: `starglance myhub`, and My hub at the front desk ----------

    NO_HUB = ui.line(ui.ASK, "You don't have a hub hosted here.",
                     hint="Ask for one at the hosting front desk. If you should have one, ask staff to link it to you.")

    async def my_hub_view(self, guild: discord.Guild, slug: str, hub: dict, note: Optional[str] = None) -> ui.CardView:
        busy, live = self._hub_busy.get((guild.id, slug)), self._live.get(slug)
        there = hub.get("state") != "off" and not hub.get("missing")
        if hub.get("missing"):
            detail = "Not hosted any more"
        elif not there:
            detail = "Off" + (f" · {hostlib.clean_line(hub['reason'], 300)}" if hub.get("reason") else "")
        else:
            detail = " · ".join(p for p in ("On", hostlib.version_text(live)) if p)
        actions = self._upkeep_actions(slug) if there and not hub.get("hand") else []
        blocks = [ui.two_line(f"**{slug}.{await self._domain(guild)}**", detail)]
        if busy:
            blocks.append(f"⏳ **{busy}**")
        elif note:
            blocks.append(note)
        elif not actions:
            if there and hub.get("hand"):
                why = (f"{hostlib.BY_HAND} Then open this again to restart or update it."
                       if await self.is_hosting_staff(guild.get_member(hub["user"])) else
                       "The hosting staff haven't let me manage this one yet, so I can't restart or update it. Ask them to.")
            elif there and live is None:
                why = "I can't reach the hosting server right now. Try again in a few minutes."
            else:
                why = "The hosting staff look after this one: ask them for anything it needs."
            blocks.append(ui.hint(why))
        many = sum(h["user"] == hub["user"] for h in (await self.config.guild(guild).hosted()).values()) > 1
        buttons = [] if busy else [HubButton("my" + a, guild.id, slug)
                                   for a in [*actions, "ask"] + (["list"] if many else [])]
        return ui.CardView(ui.card(*blocks, ui.SEPARATOR if buttons else None, buttons or None,
                                   title=f"{TOPIC} Your hub: {ui.truncate(hub.get('name') or slug, 80)}",
                                   color=ui.BRAND if there else ui.MUTED,
                                   footer="Members, roles and Discord sign-in are set on the hub's own page"))

    async def my_hubs(self, guild: discord.Guild, user) -> Optional[ui.CardView]:
        """Someone's hub, or the list of theirs when they have several. None when they have none."""
        mine = {k: h for k, h in (await self.config.guild(guild).hosted()).items() if h["user"] == user.id}
        slugs = sorted(mine, key=lambda k: (mine[k].get("name") or k).lower())
        await asyncio.gather(*(self._sync_hub(guild, slug) for slug in slugs[:MY_HUBS_MAX]))
        if len(slugs) <= 1:
            hub = await self._hub(guild, slugs[0]) if slugs else None
            return await self.my_hub_view(guild, slugs[0], hub) if hub else None
        domain, rows = await self._domain(guild), []
        for slug in slugs[:MY_HUBS_MAX]:
            hub = await self._hub(guild, slug) or mine[slug]
            state = ("Not hosted any more" if hub.get("missing") else "Off" if hub.get("state") == "off"
                     else hostlib.version_text(self._live.get(slug)) or "On")
            rows.append(discord.ui.Section(discord.ui.TextDisplay(ui.two_line(
                f"**{discord.utils.escape_markdown(hub.get('name') or slug)}**", f"{slug}.{domain} · {state}")),
                accessory=HubButton("myopen", guild.id, slug)))
        more = len(slugs) - MY_HUBS_MAX
        return ui.CardView(ui.card(*rows, title=f"{TOPIC} Your hubs", color=ui.BRAND,
                                   footer=f"And {more} more: ask the staff about those" if more > 0 else None))

    async def on_my_hub(self, interaction: discord.Interaction, guild: discord.Guild, slug: str, hub: dict, action: str):
        """The buttons on an owner's card. Theirs alone, and only while they're in the server."""
        if interaction.user.id != hub["user"] or guild.get_member(hub["user"]) is None:
            return await ui.respond(interaction, "🔒 That's for the person responsible for the hub.")
        if action == "ask":
            return await interaction.response.send_modal(TextFormModal(
                f"About {ui.truncate(hub.get('name') or slug, 28)}", "Your message (hosting staff see it)", "", 1000,
                lambda i, text: self.owner_replied(i, guild, slug, text)))
        if action == "list":
            await interaction.response.defer()
            view = await self.my_hubs(guild, interaction.user)
            return await pressed_card(interaction).edit(view=view, allowed_mentions=ui.NO_PINGS)
        if (guild.id, slug) in self._hub_busy:
            return await ui.respond(interaction, "⏳ Something's being done to it already.")
        await self.on_upkeep(interaction, guild, slug, "back" if action == "open" else action, True)

    async def _redraw_hub(self, guild: discord.Guild, slug: str, message=None):
        """Redraw the card someone used, and the one posted when the owner left."""
        hub = await self._hub(guild, slug)
        if hub is not None:
            await self._edit_hub_cards(guild, slug, hub, await self.hub_view(guild, slug, hub), message)

    async def _forget_hub(self, guild: discord.Guild, slug: str, message=None) -> Optional[dict]:
        """Take a hub off the list. Returns what was known about it, or None if it wasn't on it."""
        async with self.config.guild(guild).hosted() as hubs:
            hub = hubs.pop(slug, None)
        if hub is not None:
            view = ui.CardView(ui.card(f"**{slug}.{await self._domain(guild)}**\n-# Removed from the list of hosted hubs",
                                       title=f"{TOPIC} Hosted hub: {ui.truncate(hub.get('name') or slug, 80)}",
                                       color=ui.MUTED, footer="Staff only"))
            await self._edit_hub_cards(guild, slug, hub, view, message)
        return hub

    async def _edit_hub_cards(self, guild: discord.Guild, slug: str, hub: dict, view: ui.CardView, message=None):
        card = hub.get("card") or {}
        channel = guild.get_channel_or_thread(card.get("channel") or 0)
        targets = [message] if message is not None else []
        if channel is not None and card.get("message") != getattr(message, "id", None):
            targets.append(channel.get_partial_message(card["message"]))
        for target in targets:
            try:
                await target.edit(view=view, allowed_mentions=ui.NO_PINGS)
            except discord.HTTPException as e:
                log.debug("Couldn't redraw the card of hub %s: %s", slug, e)

    async def _post_hub(self, guild: discord.Guild, slug: str, line: str):
        """Tell hosting staff something about a hub: its card (replacing the last one), and a line that pings them."""
        conf = await self.config.guild(guild).hosting()
        staff = guild.get_channel_or_thread(conf.get("staff") or 0)
        hub = await self._hub(guild, slug)
        if staff is None or hub is None:
            return
        old = hub.get("card") or {}
        try:
            card = await ui.send_card(staff, await self.hub_view(guild, slug, hub))
            await self._update_hub(guild, slug, card={"channel": staff.id, "message": card.id})
            role = guild.get_role(conf.get("role") or 0)
            await staff.send(f"{TOPIC} {role.mention + ' ' if role else ''}{line}",
                             allowed_mentions=discord.AllowedMentions(everyone=False, users=False,
                                                                      roles=[role] if role else False))
        except discord.HTTPException as e:
            return log.warning("Couldn't tell hosting staff about hub %s: %s", slug, e)
        channel = guild.get_channel_or_thread(old.get("channel") or 0)
        try:
            if channel is not None:
                await channel.get_partial_message(old["message"]).delete()
        except discord.HTTPException:
            pass

    async def _tell_owner(self, guild: discord.Guild, slug: str, text: str, *, reply: bool = True) -> Optional[str]:
        """Say something to the person responsible for a hub. Returns how ("dm", "thread"), or None."""
        hub = await self._hub(guild, slug)
        if hub is None:
            return None
        view = None
        if reply:
            view = discord.ui.View(timeout=None)
            view.add_item(HubButton("reply", guild.id, slug))
        return await self._reach(guild, hub["user"], text, view, hub.get("name") or slug)

    async def _spaceport_do(self, slug: str, what: str, note: str, **more) -> dict:
        """Have Spaceport do something to a hub and wait until it's done. Returns the hub's status then. Raises
        SpaceportError with a sentence."""
        client = await self.spaceport()
        if client is None:
            raise hostlib.SpaceportError(0, "Spaceport isn't connected right now.")
        status: dict = {}
        for attempt in range(SWITCH_BUSY_TRIES):
            try:
                status = await client.switch(slug, what, note, **more)
                break
            except hostlib.SpaceportError as e:
                if e.status != 409 or attempt == SWITCH_BUSY_TRIES - 1:
                    raise
                await asyncio.sleep(10)   # another action is running on Spaceport
        deadline = time.monotonic() + SWITCH_WAIT_SECONDS
        started = status.get("state") == "switching"   # not when there was nothing to do: `last` is an older one then
        while status.get("state") in ("switching", "starting"):
            if time.monotonic() > deadline:
                raise hostlib.SpaceportError(504, "Spaceport didn't finish in time. Look at the hub on its page.")
            await asyncio.sleep(PROVISION_POLL_SECONDS)
            status = await client.status(slug)
            last = status.get("last") or {}
            if started and status.get("state") != "switching" and last.get("ok") is False:
                raise hostlib.SpaceportError(500, f"{last.get('error') or 'It failed.'} Spaceport's page has the log.")
        return status

    async def _spaceport_switch(self, slug: str, what: str, note: str):
        """Pause or resume a hub on Spaceport and wait until it's done. Raises SpaceportError with a sentence."""
        status = await self._spaceport_do(slug, what, note)
        if (status.get("state") == "paused") != (what == "pause"):
            raise hostlib.SpaceportError(500, "Spaceport couldn't do it. Its page has the log.")
        self._live[slug] = status

    async def switch_hub(self, guild: discord.Guild, slug: str, on: bool, *, reason: Optional[str] = None,
                         by_leaving: bool = False, message=None) -> Optional[str]:
        """Turn a hosted hub on or off, keeping its data. Returns why it didn't work, or None."""
        key = (guild.id, slug)
        if key in self._hub_busy:
            return "Something's being done to it already."
        self._hub_busy[key] = "Turning it on…" if on else "Turning it off…"
        error, gone = None, False
        try:
            await self._redraw_hub(guild, slug, message)
            await self._spaceport_switch(slug, "resume" if on else "pause", reason or "")
        except hostlib.SpaceportError as e:
            gone = hostlib.org_gone(e)
            error = "It isn't on Spaceport any more." if gone else e.text
        except Exception:
            log.exception("Turning hub %s %s failed", slug, "on" if on else "off")
            error = "Something went wrong on my side (it's in the bot's log)."
        finally:
            del self._hub_busy[key]
        if gone:
            await self._update_hub(guild, slug, missing=True, error=None, off_at=None)
        elif error:
            await self._update_hub(guild, slug, error=error)
        elif on:
            await self._update_hub(guild, slug, state="on", error=None, reason=None, off_since=None, by_leaving=False)
        else:
            await self._update_hub(guild, slug, state="off", error=None, reason=reason, off_at=None,
                                   off_since=hublib.now_ms(), by_leaving=by_leaving)
        await self._redraw_hub(guild, slug, message)
        return error

    async def _in_server(self, guild: discord.Guild, uid: int) -> Optional[bool]:
        """Is someone in the server? None when Discord doesn't say, so nothing is done about it."""
        if guild.get_member(uid) is not None:
            return True
        try:
            await guild.fetch_member(uid)
            return True
        except discord.NotFound:
            return False
        except discord.HTTPException:
            return None

    async def _owner_left(self, guild: discord.Guild, slug: str):
        hub = await self._hub(guild, slug)
        if hub is None or hub.get("left"):
            return
        hours, now = await self.leave_hours(guild), hublib.now_ms()
        due = hours is not None and hub.get("state") != "off" and not hub.get("hand") and not hub.get("missing")
        hub = await self._update_hub(guild, slug, left=now, off_at=now + hours * 3_600_000 if due else None)
        who = hub.get("who") or f"<@{hub['user']}>"
        name = discord.utils.escape_markdown(hub.get("name") or slug)
        if hub.get("missing"):
            what = "It isn't on Spaceport any more."
        elif hub.get("state") == "off":
            what = "It's off already."
        elif not due:
            what = "It stays on."
        else:
            what = "I'm turning it off now." if hours == 0 else f"It's turned off <t:{hub['off_at'] // 1000}:R>."
        await self._post_hub(guild, slug, f"{who} left the server, and is responsible for the hub **{name}**. {what}")
        if due and hours == 0:
            await self._turn_off_left(guild, slug)

    async def _turn_off_left(self, guild: discord.Guild, slug: str):
        """The time is up: turn the hub off, unless its owner is back (or Discord can't say)."""
        hub = await self._hub(guild, slug)
        if hub is None or (guild.id, slug) in self._hub_busy:
            return
        present = await self._in_server(guild, hub["user"])
        if present is None:
            return
        if present:
            return await self._owner_back(guild, slug)
        failed_before = hub.get("error")
        error = await self.switch_hub(guild, slug, False, reason=LEFT_REASON, by_leaving=True)
        name = discord.utils.escape_markdown(hub.get("name") or slug)
        hub = await self._hub(guild, slug)
        if hub is None:
            return
        if not hub.get("left"):   # they came back, or someone took it over, while it was being turned off
            await self._owner_settled(guild, slug)
            return
        if error is None:
            return await self._post_hub(guild, slug, f"The hub **{name}** is off now: its owner left the server. "
                                                     "Its data is kept.")
        if hub.get("missing"):   # nothing to turn off, so no trying again
            return await self._post_hub(guild, slug, f"The hub **{name}** isn't on Spaceport any more, so there's "
                                                     "nothing to turn off.")
        await self._update_hub(guild, slug, off_at=hublib.now_ms() + SWITCH_RETRY_HOURS * 3_600_000)
        if error != failed_before:
            await self._post_hub(guild, slug, f"I couldn't turn off the hub **{name}**: {error}")
        else:
            await self._redraw_hub(guild, slug)

    async def _owner_settled(self, guild: discord.Guild, slug: str, *, message=None) -> Optional[str]:
        """Its owner came back, or someone else took it over: nothing's due any more, and a hub that was turned off
        because its owner left is turned on again. Returns why that didn't work, or None."""
        hub = await self._update_hub(guild, slug, left=None, off_at=None, error=None)
        if hub is None:
            return None
        if hub.get("state") == "off" and hub.get("by_leaving") and not hub.get("missing"):
            return await self.switch_hub(guild, slug, True, message=message)
        await self._redraw_hub(guild, slug, message)
        return None

    async def _owner_back(self, guild: discord.Guild, slug: str):
        hub = await self._hub(guild, slug)
        if hub is None or not hub.get("left"):
            return
        was_off = hub.get("state") == "off" and hub.get("by_leaving") and not hub.get("missing")
        error = await self._owner_settled(guild, slug)
        name = discord.utils.escape_markdown(hub.get("name") or slug)
        who = hub.get("who") or f"<@{hub['user']}>"
        if error:
            return await self._post_hub(guild, slug, f"{who} is back, but I couldn't turn the hub **{name}** on again: "
                                                     f"{error}")
        await self._post_hub(guild, slug, f"{who} is back in the server. Their hub **{name}** "
                                          + ("is on again." if was_off else "isn't on Spaceport any more."
                                             if hub.get("missing") else "stays as it was."))
        if was_off:
            await self._tell_owner(guild, slug, f"{TOPIC} Welcome back. Your Starglance hub **{name}** is on again: "
                                                f"https://{slug}.{await self._domain(guild)}", reply=False)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        guild = member.guild
        for slug, hub in (await self.config.guild(guild).hosted()).items():
            if hub["user"] == member.id:
                await self._owner_left(guild, slug)
        for req in (await self.config.guild(guild).host_requests()).values():
            if req["user"] == member.id and req.get("state") == "pending":
                req.update(state="cancelled", reason="They left the server")
                await self._drop_ping(guild, req)
                await self._save_request(guild, req)
                await self._redraw_request(guild, req)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        for slug, hub in (await self.config.guild(member.guild).hosted()).items():
            if hub["user"] == member.id:
                await self._owner_back(member.guild, slug)

    @tasks.loop(minutes=5)
    async def hosting_loop(self):
        """Turn off hubs whose owner left long enough ago, and catch leaving and coming back while the bot was away."""
        for gid, data in (await self.config.all_guilds()).items():
            guild = self.bot.get_guild(gid)
            if guild is None or getattr(guild, "unavailable", False):
                continue
            for slug in list(data.get("hosted") or {}):
                try:
                    await self._check_hub(guild, slug)
                except Exception:
                    log.exception("Checking the hosted hub %s failed", slug)

    async def _check_hub(self, guild: discord.Guild, slug: str):
        hub = await self._hub(guild, slug)
        if hub is None:
            return
        if hub.get("left"):
            if guild.get_member(hub["user"]) is not None:
                await self._owner_back(guild, slug)
            elif hub.get("off_at") and hub["off_at"] <= hublib.now_ms() and hub.get("state") != "off":
                await self._turn_off_left(guild, slug)
        elif await self._in_server(guild, hub["user"]) is False:
            await self._owner_left(guild, slug)

    @hosting_loop.before_loop
    async def _before_hosting(self):
        await self.bot.wait_until_red_ready()
        for gid, data in (await self.config.all_guilds()).items():
            guild = self.bot.get_guild(gid)
            if guild is not None and (data.get("hosting") or {}).get("desk"):
                await self._adopt_requests(guild)
                await self._refresh_desk(guild)

    async def _adopt_requests(self, guild: discord.Guild):
        """Once: hubs approved before the bot kept track of who's responsible for them."""
        if (await self.config.guild(guild).hosting()).get("adopted"):
            return
        for req in (await self.config.guild(guild).host_requests()).values():
            if req.get("state") == "approved":
                await self._add_hub(guild, req)
        async with self.config.guild(guild).hosting() as conf:
            conf["adopted"] = True

    async def _refresh_desk(self, guild: discord.Guild):
        """Redraw the front-desk card if what it says changed (a new version, or the rule about leaving)."""
        conf = await self.config.guild(guild).hosting()
        channel = guild.get_channel_or_thread(conf.get("desk") or 0)
        view = await self.desk_view(guild)
        sig = hashlib.sha1(card_signature(view).encode()).hexdigest()
        if channel is None or not conf.get("desk_message") or conf.get("desk_sig") == sig:
            return
        try:
            await channel.get_partial_message(conf["desk_message"]).edit(view=view, allowed_mentions=ui.NO_PINGS)
        except discord.HTTPException as e:
            return log.debug("Couldn't redraw the hosting front desk: %s", e)
        async with self.config.guild(guild).hosting() as conf:
            conf["desk_sig"] = sig

    async def on_hub_button(self, interaction: discord.Interaction, action: str, gid: int, slug: str):
        guild = interaction.guild or self.bot.get_guild(gid)
        hub = await self._hub(guild, slug) if guild is not None else None
        upkeep = ("restart", "update", "channel", "back", "dorestart", "doupdate", "dobeta", "dostable")
        if hub is None and (guild is None or action not in (*upkeep, "own")):   # those work without an owner
            return await ui.respond(interaction, ui.line(ui.ASK, "I don't keep track of that hub any more."))
        if action.startswith("my"):
            return await self.on_my_hub(interaction, guild, slug, hub, action[2:])
        name = ui.truncate((hub or self._live.get(slug) or {}).get("name") or slug, 28)
        if action == "reply":
            if interaction.user.id != hub["user"]:
                return await ui.respond(interaction, "🔒 That's for the person responsible for the hub.")
            return await interaction.response.send_modal(TextFormModal(
                f"About {name}", "Your reply (hosting staff see it)", "", 1000,
                lambda i, text: self.owner_replied(i, guild, slug, text)))
        if not await self.is_hosting_staff(interaction.user):
            return await ui.respond(interaction, "🔒 Only hosting staff can do that.")
        if (guild.id, slug) in self._hub_busy:
            return await ui.respond(interaction, "⏳ Something's being done to it already.")
        if action == "message":
            return await interaction.response.send_modal(TextFormModal(
                f"Message the owner of {name}", "Your message (sent by DM)", "What they should know about their hub",
                1500, lambda i, text: self.message_owner(i, guild, slug, text)))
        if action in upkeep:
            return await self.on_upkeep(interaction, guild, slug, action, False)
        if action in ("owner", "own"):
            return await interaction.response.send_message(view=OwnerView(self, guild, slug, hub, interaction),
                                                           ephemeral=True, allowed_mentions=ui.NO_PINGS)
        if action in ("off", "offnow"):
            left = action == "offnow"   # then coming back turns it on again, as if the time had run out
            return await interaction.response.send_modal(TextFormModal(
                f"Turn off {name}", "Why" if left else "Why (the owner is told this)",
                "Optional. Its data is kept, and you can turn it on again", 300,
                lambda i, text: self.staff_switch(i, guild, slug, False, text or (LEFT_REASON if left else ""), left),
                required=False))
        if action == "on":
            return await self.staff_switch(interaction, guild, slug, True)
        if action == "forget":
            return await self.forget_gone_hub(interaction, guild, slug)
        if action == "keep":
            await interaction.response.defer()
            await self._update_hub(guild, slug, off_at=None, error=None)
            await self._redraw_hub(guild, slug, pressed_card(interaction))

    async def forget_gone_hub(self, interaction: discord.Interaction, guild: discord.Guild, slug: str):
        """Remove from list: only for a hub that's really gone, so one that's running never loses its owner this way."""
        await interaction.response.defer(ephemeral=True)
        gone, error = await self._gone(slug)
        if gone is None:
            return await interaction.followup.send(ui.line(ui.FAIL, f"I couldn't check it's gone: {error}",
                                                           hint="Nothing was removed."), ephemeral=True)
        if not gone:
            await self._update_hub(guild, slug, missing=False)
            await self._redraw_hub(guild, slug, pressed_card(interaction))
            return await interaction.followup.send(ui.line(ui.WARN, "It's on Spaceport again, so it stays on the list."),
                                                   ephemeral=True)
        hub = await self._forget_hub(guild, slug, pressed_card(interaction))
        name = discord.utils.escape_markdown((hub or {}).get("name") or slug)
        await interaction.followup.send(ui.line(ui.DONE, f"Removed **{name}** from the list."), ephemeral=True)

    async def _gone(self, slug: str) -> Tuple[Optional[bool], Optional[str]]:
        """(is this hub gone from Spaceport, None), or (None, why that can't be told)."""
        client = await self.spaceport()
        if client is None:
            return None, "Spaceport isn't connected."
        try:
            await client.status(slug)
        except hostlib.SpaceportError as e:
            if hostlib.org_gone(e):
                return True, None
            if e.status != 403:   # 403: it's there, added by hand
                return None, e.text
        return False, None

    async def staff_switch(self, interaction: discord.Interaction, guild: discord.Guild, slug: str, on: bool,
                           reason: str = "", by_leaving: bool = False):
        await interaction.response.defer(ephemeral=True)
        reason = hostlib.clean_line(reason, 300) or None
        error = await self.switch_hub(guild, slug, on, reason=reason, by_leaving=by_leaving,
                                      message=pressed_card(interaction))
        hub = await self._hub(guild, slug)
        if error or hub is None:
            return await interaction.followup.send(ui.line(ui.FAIL, error or "That hub isn't tracked any more."),
                                                   ephemeral=True)
        name = discord.utils.escape_markdown(hub.get("name") or slug)
        if on:
            text = f"{TOPIC} Your Starglance hub **{name}** is on again: https://{slug}.{await self._domain(guild)}"
        else:
            text = (f"{TOPIC} Your Starglance hub **{name}** has been turned off by the hosting staff."
                    + (f"\n> {reason}" if reason else "") + "\n" + ui.hint("Its data is kept. Press Reply to answer."))
        told = await self._tell_owner(guild, slug, text, reply=not on)
        await interaction.followup.send(ui.line(ui.DONE, f"It's {'on' if on else 'off'} now. " + (
            "I told its owner." if told else "I couldn't reach its owner.")), ephemeral=True)

    async def message_owner(self, interaction: discord.Interaction, guild: discord.Guild, slug: str, text: str):
        await interaction.response.defer(ephemeral=True)
        hub = await self._hub(guild, slug)
        text = (text or "").strip()[:1500]
        if hub is None or not text:
            return await interaction.followup.send(ui.line(ui.ASK, "There's nothing to send."), ephemeral=True)
        name = discord.utils.escape_markdown(hub.get("name") or slug)
        quoted = "\n".join(f"> {line}" for line in text.splitlines())
        how = await self._tell_owner(guild, slug, f"{TOPIC} A message from the hosting staff about your hub "
                                                  f"**{name}**:\n{quoted}\n" + ui.hint("Press Reply to answer."))
        if how is None:
            return await interaction.followup.send(ui.line(
                ui.FAIL, "I couldn't reach them.", hint="Their DMs are closed, or they left the server."), ephemeral=True)
        await self._update_hub(guild, slug, asked_by=interaction.user.id)
        await interaction.followup.send(ui.line(
            ui.DONE, "Sent by DM." if how == "dm" else "Their DMs are closed, so I sent it in a private thread.",
            hint="Their reply comes to the staff channel."), ephemeral=True)

    async def owner_replied(self, interaction: discord.Interaction, guild: discord.Guild, slug: str, text: str):
        hub = await self._hub(guild, slug)
        staff = guild.get_channel_or_thread((await self.config.guild(guild).hosting()).get("staff") or 0)
        text = (text or "").strip()[:1000]
        failed = ui.line(ui.FAIL, "I couldn't pass that on.", hint="Ask in the server's help channel.")
        if hub is None or staff is None or not text:
            return await ui.respond(interaction, failed)
        asker = guild.get_member(hub.get("asked_by") or 0)
        quoted = "\n".join(f"> {line}" for line in text.splitlines())
        try:
            await staff.send(f"💬 {asker.mention + ' ' if asker else ''}**{person_name(interaction.user)}** "
                             f"{'answered' if hub.get('asked_by') else 'wrote'} about "
                             f"the hub **{discord.utils.escape_markdown(hub.get('name') or slug)}** (`{slug}`):\n{quoted}",
                             suppress_embeds=True, allowed_mentions=discord.AllowedMentions(
                                 everyone=False, roles=False, users=[asker] if asker else False))
        except discord.HTTPException:
            return await ui.respond(interaction, failed)
        await ui.respond(interaction, ui.line(ui.DONE, "Sent to staff."))

    async def set_owner(self, guild: discord.Guild, slug: str, member, *, message=None) -> str:
        """Make a member responsible for a hub. Returns the line to show."""
        if getattr(member, "bot", False):
            return ui.line(ui.FAIL, "A bot can't be responsible for a hub.")
        if guild.get_member(member.id) is None:
            return ui.line(ui.FAIL, "They need to be in this server.")
        hub = await self._update_hub(guild, slug, user=member.id, who=person_name(member), asked_by=None)
        if hub is None:
            return ui.line(ui.ASK, "I don't keep track of that hub any more.")
        error = await self._owner_settled(guild, slug, message=message)
        name = discord.utils.escape_markdown(hub.get("name") or slug)
        stay = await self.leave_hours(guild) is not None and not hub.get("hand")
        prefix = (await self.bot.get_valid_prefixes(guild))[0]
        manage = "" if hub.get("hand") else f"Restart or update it with `{prefix}starglance myhub`. "
        told = await self._tell_owner(
            guild, slug, f"{TOPIC} You're now the person we contact about the Starglance hub **{name}**: "
            f"https://{slug}.{await self._domain(guild)}\n" + ui.hint(
                ("Please stay in the server: if you leave, the hub is turned off. " if stay else "")
                + manage + "If this is a mistake, press Reply."))
        if error:
            return ui.line(ui.FAIL, f"{member.mention} is responsible for **{name}** now, but I couldn't turn it on "
                                    f"again: {error}")
        return ui.line(ui.DONE, f"{member.mention} is responsible for **{name}** now."
                       + ("" if told else " I couldn't DM them."),
                       hint="That's who I contact. Who can manage the hub itself is set on the hub.")

    async def _sync_hub(self, guild: discord.Guild, slug: str):
        """Someone may have paused, resumed or removed it on the Spaceport page: say what's true."""
        client = await self.spaceport()
        if client is None or (guild.id, slug) in self._hub_busy:
            return
        try:
            status = await client.status(slug)
        except hostlib.SpaceportError as e:
            if hostlib.org_gone(e):
                self._live.pop(slug, None)
                await self._update_hub(guild, slug, missing=True, error=None, off_at=None)
            elif e.status == 403:
                self._live.pop(slug, None)
                await self._update_hub(guild, slug, missing=False, hand=True)
            return
        self._live[slug], state = status, status.get("state")
        hub = await self._update_hub(guild, slug, missing=False, hand=False)   # (it may have been let in since)
        if hub is not None and hub.get("name") in (None, slug) and status.get("name"):   # linked while it was by hand
            hub = await self._update_hub(guild, slug, name=status["name"])
        paused = state == "paused"
        if hub is not None and state in ("paused", "ready", "starting") and paused != (hub.get("state") == "off"):
            await self._update_hub(guild, slug, state="off" if paused else "on", error=None, by_leaving=False,
                                   reason="Paused on the Spaceport page" if paused else None,
                                   off_since=hublib.now_ms() if paused else None)

    async def hosting_view(self, guild: discord.Guild) -> ui.CardView:
        conf = await self.config.guild(guild).hosting()
        mention = lambda cid: getattr(guild.get_channel_or_thread(cid or 0), "mention", None)  # noqa: E731
        role = guild.get_role(conf.get("role") or 0)
        prefix = (await self.bot.get_valid_prefixes(guild))[0]
        client = await self.spaceport()
        if client is None:
            spaceport = f"Not connected (bot owner: `{prefix}set api spaceport key,<key>`)"
        else:
            try:
                check = await client.check("x")
                spaceport = f"Connected · {check.get('orgs', '?')} " + (
                    f"of {check['max']} orgs" if check.get("max") else "orgs") + (" · full" if check.get("full") else "")
            except hostlib.SpaceportError as e:
                spaceport = f"⚠️ {e.text}"
        waiting = sum(1 for r in (await self.config.guild(guild).host_requests()).values()
                      if r.get("state") in hostlib.OPEN_STATES)
        rows = [("Front desk", mention(conf.get("desk")) or "Not set"),
                ("Staff channel", mention(conf.get("staff")) or "Not set"),
                ("Staff role", role.mention if role else "Admins and Manage Server only"),
                ("Terms", ui.plural(len((await self.terms(guild))["items"]), "term")
                 + ("" if conf.get("terms") else " (the starter draft)")),
                ("When a hub's owner leaves", self._leave_text(await self.leave_hours(guild))),
                ("Hosted hubs", str(len(await self.config.guild(guild).hosted()))),
                ("Spaceport", spaceport), ("Waiting", str(waiting))]
        return ui.CardView(ui.card(ui.settings_text(rows), ui.SEPARATOR, title=f"{TOPIC} Hosting settings",
                                   color=ui.BRAND,
                                   footer=f"`{prefix}help starglance hosting` shows how to change these · Staff only"))

    # ==========================================
    #                  COMMANDS
    # ==========================================

    async def settings_view(self, guild: discord.Guild) -> ui.CardView:
        conf = await self.config.guild(guild).all()
        channels = [guild.get_channel_or_thread(c) for c in conf["support_channels"]]
        role = guild.get_role(conf["human_role"] or 0)
        versions = self.versions()
        if versions:
            checked = self.index.get("checked")
            source = ", ".join(versions)
            if checked:
                source += f" · checked <t:{int(datetime.fromisoformat(checked).timestamp())}:R>"
        else:
            source = "Not downloaded yet"
        if self.refresh_error:
            source += f" (last check: {self.refresh_error})"
        rows = [
            ("AI knows Starglance", conf["ai"]),
            ("Help channels", ", ".join(c.mention for c in channels if c is not None) or "None"),
            ("Ask a human pings", role.mention if role else "Nobody (staff just see the message)"),
            ("Docs and code", source),
            ("Issue reports go to", getattr(guild.get_channel_or_thread(conf["issues_channel"] or 0), "mention", None)
             or "Off"),
            ("Issue reports per person", f"{conf['issues_limit']} a day (staff: no limit)" if conf["issues_limit"]
             else "No limit"),
            ("GitHub token", await self.token_status()),
        ]
        hub = conf["hub"] or {}
        mention = lambda cid: getattr(guild.get_channel_or_thread(cid or 0), "mention", None)  # noqa: E731
        ops_role = guild.get_role(conf["ops_role"] or 0)
        hub_rows = [
            ("Hub", f"{hub.get('org')} · {hub.get('url')} · key {hublib.mask_key(hub.get('key', ''))}"
             if hub.get("url") else "Not connected"),
            ("Op cards", mention(conf["ops_channel"]) or "Off"),
            ("Op reminders ping", ops_role.mention if ops_role else "Nobody (players still hear the start)"),
            ("Fleet alerts", mention(conf["alerts_channel"]) or "Off"),
            ("Notices", await self.notices_summary(guild)),
        ]
        prefix = (await self.bot.get_valid_prefixes(guild))[0]
        problem = ui.line(ui.WARN, f"The hub: {conf['hub_error']}") if hub.get("url") and conf["hub_error"] else None
        return ui.CardView(ui.card(ui.settings_text(rows), "**Hub link**", ui.settings_text(hub_rows), problem,
                                   ui.SEPARATOR,
                                   title=f"{TOPIC} Starglance settings", color=ui.BRAND,
                                   footer=f"`{prefix}help starglance` shows how to change these · Staff only"))

    @commands.group(name="starglance", aliases=["sg"], invoke_without_command=True)
    async def starglance(self, ctx: commands.Context):   # (no checks: Red applies a group's to its subcommands too)
        """Starglance: your own hosted hub (`[p]starglance myhub`), and for admins everything about Starglance here."""
        if ctx.guild is None:   # in DMs: just their own hubs
            return await self.send_my_hubs(ctx)
        perms = ctx.author.guild_permissions
        if (perms.manage_guild or perms.administrator or await self.bot.is_admin(ctx.author)
                or await self.bot.is_owner(ctx.author)):
            return await ui.send_card(ctx, await self.settings_view(ctx.guild))
        await self.send_my_hubs(ctx)

    @starglance.command(name="myhub", aliases=["myhubs"])
    async def starglance_myhub(self, ctx: commands.Context):
        """Your own hub hosted here, by DM: restart it, update it, or pick its release channel (Stable or Beta)."""
        await self.send_my_hubs(ctx)

    async def send_my_hubs(self, ctx: commands.Context):
        if ctx.guild is None:   # asked by DM: the hubs they have in any server, while they're in it
            guilds = [self.bot.get_guild(gid) for gid, data in (await self.config.all_guilds()).items()
                      if any(h["user"] == ctx.author.id for h in (data.get("hosted") or {}).values())]
            views = [await self.my_hubs(g, ctx.author) for g in guilds if g is not None and g.get_member(ctx.author.id)]
            for view in filter(None, views):
                await ui.send_card(ctx, view)
            return None if any(views) else await ctx.send(self.NO_HUB)
        view = await self.my_hubs(ctx.guild, ctx.author)
        if view is None:
            return await ctx.send(self.NO_HUB)
        await ui.send_private(ctx, lambda in_dm: view)

    @starglance.command(name="ai")
    @commands.guild_only()
    @checks.admin_or_permissions(manage_guild=True)
    async def starglance_ai(self, ctx: commands.Context, enabled: bool):
        """Turn the AI's Starglance knowledge (docs, code and GitHub issues) on or off in this server."""
        await self.set_ai(ctx.guild, enabled)
        await ctx.send(ui.line(ui.DONE, "The AI chat knows Starglance here now." if enabled
                               else "The AI chat no longer looks Starglance up here.",
                               hint="Help channels need this on." if not enabled and self._support.get(ctx.guild.id)
                               else None))

    async def set_ai(self, guild: discord.Guild, enabled: bool):
        await self.config.guild(guild).ai.set(enabled)
        (self._on.add if enabled else self._on.discard)(guild.id)

    @starglance.group(name="support", invoke_without_command=True)
    @commands.guild_only()
    @checks.admin_or_permissions(manage_guild=True)
    async def starglance_support(self, ctx: commands.Context):
        """Help channels: the AI answers every question asked in them."""
        await ctx.send_help()

    @starglance_support.command(name="add")
    @checks.admin_or_permissions(manage_guild=True)
    async def support_add(self, ctx: commands.Context, channel: discord.abc.GuildChannel):
        """
        Make a channel a help channel. In a forum each post is answered; in a text channel each new message gets
        its own thread. The asker's follow-ups are answered without an @mention.
        """
        await ctx.send(await self.set_support(ctx.guild, channel, True))

    @starglance_support.command(name="remove")
    @checks.admin_or_permissions(manage_guild=True)
    async def support_remove(self, ctx: commands.Context, channel: discord.abc.GuildChannel):
        """Stop answering every question in a help channel (@mentions still work)."""
        await ctx.send(await self.set_support(ctx.guild, channel, False))

    async def set_support(self, guild: discord.Guild, channel, add: bool) -> str:
        if add and not isinstance(channel, (discord.ForumChannel, discord.TextChannel)):
            return ui.line(ui.FAIL, "A help channel has to be a forum or a text channel.")
        async with self.config.guild(guild).support_channels() as ids:
            if add and channel.id not in ids:
                ids.append(channel.id)
            elif not add and channel.id in ids:
                ids.remove(channel.id)
            elif add:
                return f"⚠️ {channel.mention} is already a help channel."
            else:
                return f"⚠️ {channel.mention} isn't a help channel."
            self._support[guild.id] = set(ids)
        if not add:
            return ui.line(ui.DONE, f"{channel.mention} isn't a help channel any more.")
        turned_on = not self.ai_on(guild)
        if turned_on:
            await self.set_ai(guild, True)
        how = "Each post there gets an answer." if isinstance(channel, discord.ForumChannel) else \
            "Each new message there gets its own thread and an answer."
        needs = "Create Public Threads and Send Messages in Threads" if isinstance(channel, discord.TextChannel) \
            else "Send Messages in Threads"
        hint = (f"I need {needs} there. " if not channel.permissions_for(guild.me).send_messages_in_threads else "") + \
            ("Starglance knowledge was off, so I turned it on." if turned_on else "")
        return ui.line(ui.DONE, f"{channel.mention} is a help channel. {how}", hint=hint.strip() or None)

    @starglance.group(name="issues", invoke_without_command=True)
    @commands.guild_only()
    @checks.admin_or_permissions(manage_guild=True)
    async def starglance_issues(self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None):
        """
        Where the AI's issue reports (bugs and feature requests) go for staff to review (leave the channel out to
        stop them). Staff file them as GitHub issues from there; the support role is pinged for each.
        """
        await self.config.guild(ctx.guild).issues_channel.set(channel.id if channel else None)
        if channel is None:
            self._issue_channels.pop(ctx.guild.id, None)
            return await ctx.send(ui.line(ui.DONE, "The AI doesn't send issue reports here any more."))
        self._issue_channels[ctx.guild.id] = channel.id
        hints = []
        if not self.ai_on(ctx.guild):
            hints.append("Turn Starglance knowledge on too: `starglance ai on`.")
        try:
            has_token = bool((await self.bot.get_shared_api_tokens("github")).get("token"))
        except Exception:
            has_token = False
        if not has_token:
            hints.append("Filing needs a GitHub token with Issues: write (bot owner: `set api github token,<token>`).")
        await ctx.send(ui.line(ui.DONE, f"Issue reports the AI writes up go to {channel.mention} for review.",
                               hint=" ".join(hints) or None))

    @starglance_issues.command(name="limit")
    @checks.admin_or_permissions(manage_guild=True)
    async def issues_limit(self, ctx: commands.Context, per_day: int):
        """
        How many issue reports one person can send to staff in 24 hours (0 for no limit). Support staff (the support
        role, mods and anyone with Manage Threads) are never limited.
        """
        if not 0 <= per_day <= 100:
            return await ctx.send(ui.line(ui.FAIL, "Give a number from 0 (no limit) to 100."))
        await self.config.guild(ctx.guild).issues_limit.set(per_day)
        await ctx.send(ui.line(ui.DONE, f"People can send {ui.plural(per_day, 'issue report')} a day now." if per_day
                               else "People can send as many issue reports as they like now.",
                               hint="Support staff are never limited."))

    @starglance_support.command(name="role")
    @checks.admin_or_permissions(manage_guild=True)
    async def support_role(self, ctx: commands.Context, role: Optional[discord.Role] = None):
        """The role Ask a human pings (leave it out to ping nobody)."""
        await self.config.guild(ctx.guild).human_role.set(role.id if role else None)
        await ctx.send(ui.line(ui.DONE, f"Ask a human pings {role.mention} now." if role
                               else "Ask a human pings nobody now; staff just see the message."),
                       allowed_mentions=ui.NO_PINGS)

    @starglance.command(name="refresh")
    @checks.is_owner()
    async def starglance_refresh(self, ctx: commands.Context, force: bool = False):
        """Check GitHub for new Starglance versions now (`force` downloads everything again)."""
        async with ctx.typing():
            line = await self.refresh(force=force)
        await ctx.send(line)

    # ---------- hosting settings ----------

    @starglance.group(name="hosting", invoke_without_command=True)
    @commands.guild_only()
    @checks.admin_or_permissions(manage_guild=True)
    async def starglance_hosting(self, ctx: commands.Context):
        """Hosting requests: orgs ask for a Starglance hub, staff approve, and Spaceport creates it."""
        await ui.send_card(ctx, await self.hosting_view(ctx.guild))

    @starglance_hosting.command(name="setup")
    @checks.admin_or_permissions(manage_guild=True)
    async def hosting_setup(self, ctx: commands.Context, desk: discord.TextChannel, staff: discord.TextChannel):
        """
        Post the front-desk card (Request a hub, Read the terms) in `desk`, and send requests to `staff` (a channel
        only staff can see). Make the desk read-only for members so the card stays on top.
        """
        try:
            message = await ui.send_card(desk, await self.desk_view(ctx.guild))
        except discord.HTTPException:
            return await ctx.send(ui.line(ui.FAIL, f"I can't post in {desk.mention}."))
        async with self.config.guild(ctx.guild).hosting() as conf:
            old = (conf.get("desk"), conf.get("desk_message"))
            conf.update(desk=desk.id, desk_message=message.id, staff=staff.id)
        if old[0] and old[1] and old[1] != message.id:
            channel = ctx.guild.get_channel_or_thread(old[0])
            try:
                if channel is not None:
                    await channel.get_partial_message(old[1]).delete()
            except discord.HTTPException:
                pass
        hint = "The bot owner still needs to connect Spaceport: `set api spaceport key,<key>`." \
            if await self.spaceport() is None else "Edit the terms with `starglance hosting terms`."
        await ctx.send(ui.line(ui.DONE, f"The front desk is in {desk.mention}; requests go to {staff.mention}.",
                               hint=hint))

    @starglance_hosting.command(name="role")
    @checks.admin_or_permissions(manage_guild=True)
    async def hosting_role(self, ctx: commands.Context, role: Optional[discord.Role] = None):
        """Who handles hosting requests: pinged for each one, and can approve (admins always can)."""
        async with self.config.guild(ctx.guild).hosting() as conf:
            conf["role"] = role.id if role else None
        await ctx.send(ui.line(ui.DONE, f"{role.mention} handles hosting requests now." if role
                               else "Only admins and Manage Server handle hosting requests now."),
                       allowed_mentions=ui.NO_PINGS)

    @starglance_hosting.group(name="terms", invoke_without_command=True)
    @checks.admin_or_permissions(manage_guild=True)
    async def hosting_terms(self, ctx: commands.Context):
        """Edit the hosting terms in a menu: add, change, move or remove one term at a time."""
        view = TermsView(self, ctx.guild, ctx.author.id)
        await view.load()
        view.message = await ui.send_card(ctx, view)

    @hosting_terms.command(name="show")
    @checks.admin_or_permissions(manage_guild=True)
    async def terms_show(self, ctx: commands.Context):
        """Show the hosting terms the way requesters read them."""
        for page in ui.split_text(await self.terms_text(ctx.guild), 1900):
            await ctx.send(page, allowed_mentions=ui.NO_PINGS)

    @hosting_terms.command(name="add")
    @checks.admin_or_permissions(manage_guild=True)
    async def terms_add(self, ctx: commands.Context, *, text: str):
        """Add a term at the end. Start with a title and a colon if you like: `Backups: We keep them for 14 days.`"""
        terms, term = await self.terms(ctx.guild), hostlib.split_term(text)
        if len(terms["items"]) >= hostlib.TERMS_COUNT_MAX:
            return await ctx.send(ui.line(ui.FAIL, f"There can be {hostlib.TERMS_COUNT_MAX} terms at most."))
        if len(term["text"]) > hostlib.TERM_TEXT_MAX:
            return await ctx.send(ui.line(ui.FAIL, f"A term can be {hostlib.TERM_TEXT_MAX:,} characters at most."))
        terms["items"].append(term)
        await self.save_terms(ctx.guild, terms)
        await ctx.send(ui.line(ui.DONE, f"Added term {len(terms['items'])}: "
                                        f"{discord.utils.escape_markdown(hostlib.term_name(term))}"),
                       allowed_mentions=ui.NO_PINGS)

    @hosting_terms.command(name="edit")
    @checks.admin_or_permissions(manage_guild=True)
    async def terms_edit(self, ctx: commands.Context, number: int, *, text: str):
        """Replace one term's text, by its number. It keeps its title unless you give a new one: `Title: the text`."""
        terms, term = await self.terms(ctx.guild), hostlib.split_term(text)
        if not 1 <= number <= len(terms["items"]):
            return await ctx.send(ui.line(ui.ASK, f"There's no term {number}: they go from 1 to {len(terms['items'])}."))
        if len(term["text"]) > hostlib.TERM_TEXT_MAX:
            return await ctx.send(ui.line(ui.FAIL, f"A term can be {hostlib.TERM_TEXT_MAX:,} characters at most."))
        term["title"] = term["title"] or terms["items"][number - 1].get("title") or ""
        terms["items"][number - 1] = term
        await self.save_terms(ctx.guild, terms)
        await ctx.send(ui.line(ui.DONE, f"Changed term {number}: {discord.utils.escape_markdown(hostlib.term_name(term))}"),
                       allowed_mentions=ui.NO_PINGS)

    @hosting_terms.command(name="remove")
    @checks.admin_or_permissions(manage_guild=True)
    async def terms_remove(self, ctx: commands.Context, number: int):
        """Remove one term, by its number."""
        terms = await self.terms(ctx.guild)
        if not 1 <= number <= len(terms["items"]):
            return await ctx.send(ui.line(ui.ASK, f"There's no term {number}: they go from 1 to {len(terms['items'])}."))
        if len(terms["items"]) == 1:
            return await ctx.send(ui.line(ui.FAIL, "That's the only term left, so it stays."))
        gone = terms["items"].pop(number - 1)
        await self.save_terms(ctx.guild, terms)
        await ctx.send(ui.line(ui.DONE, f"Removed term {number}: {discord.utils.escape_markdown(hostlib.term_name(gone))}",
                               hint="The ones after it moved up a number."), allowed_mentions=ui.NO_PINGS)

    @hosting_terms.command(name="import")
    @checks.admin_or_permissions(manage_guild=True)
    async def terms_import(self, ctx: commands.Context):
        """Replace all the terms with an attached .txt or .md file: numbered terms, or one per paragraph."""
        attachment = next((a for a in ctx.message.attachments if a.filename.lower().endswith((".txt", ".md"))), None)
        if attachment is None:
            return await ctx.send(ui.line(ui.ASK, "Attach a .txt or .md file with the terms."))
        text = (await attachment.read()).decode("utf-8", errors="replace").strip()
        terms = hostlib.parse_terms(text) if len(text) <= TERMS_FILE_MAX else {"items": []}
        if not terms["items"]:
            return await ctx.send(ui.line(ui.FAIL, "That file is empty or too long.", hint="Nothing was changed."))
        long = next((n for n, t in enumerate(terms["items"], 1) if len(t["text"]) > hostlib.TERM_TEXT_MAX), None)
        if long:
            return await ctx.send(ui.line(ui.FAIL, f"Term {long} in that file is over {hostlib.TERM_TEXT_MAX:,} "
                                                   "characters.", hint="Nothing was changed."))
        await self.save_terms(ctx.guild, terms)
        await ctx.send(ui.line(ui.DONE, f"Saved {ui.plural(len(terms['items']), 'term')} from the file."))

    @hosting_terms.command(name="reset")
    @checks.admin_or_permissions(manage_guild=True)
    async def terms_reset(self, ctx: commands.Context):
        """Go back to the starter draft. Your own terms are gone then."""
        await self.save_terms(ctx.guild, None)
        await ctx.send(ui.line(ui.DONE, "The terms are the starter draft again."))

    @starglance_hosting.command(name="leaving")
    @checks.admin_or_permissions(manage_guild=True)
    async def hosting_leaving(self, ctx: commands.Context, *, when: str):
        """
        What happens to a hub when the person responsible for it leaves this server: `24h` or `2 days` turns it off
        that long after, `now` at once, and `off` never (staff are told either way). Its data is always kept.
        """
        hours = hostlib.parse_leave(when)
        if hours is False:
            return await ctx.send(ui.line(ui.ASK, "Give a time like `24h` or `2 days` (30 days at most), `now` or `off`."))
        async with self.config.guild(ctx.guild).hosting() as conf:
            conf["leave_hours"] = hours
        if hours is None:   # nothing that was waiting is turned off any more
            async with self.config.guild(ctx.guild).hosted() as hubs:
                for hub in hubs.values():
                    hub["off_at"] = None
        await self._refresh_desk(ctx.guild)
        prefix, text = (await self.bot.get_valid_prefixes(ctx.guild))[0], self._leave_text(hours)
        await ctx.send(ui.line(ui.DONE, f"When a hub's owner leaves: {text[0].lower()}{text[1:]}.",
                               hint=f"Check that your terms say the same: `{prefix}starglance hosting terms`."))

    @starglance_hosting.command(name="hubs")
    @checks.admin_or_permissions(manage_guild=True)
    async def hosting_hubs(self, ctx: commands.Context):
        """
        Every hub on Spaceport and who's responsible for it, each with a button: Manage, or Remove for one that's
        gone from Spaceport.
        """
        await (await self.hubs_board(ctx.guild)).send(ctx)

    async def hubs_board(self, guild: discord.Guild) -> "HubsBoard":
        domain = await self._domain(guild)
        hubs = await self.config.guild(guild).hosted()
        orgs, problem = await self._all_orgs()
        there = {o["slug"]: o for o in orgs or []}
        names = {slug: (there.get(slug) or {}).get("name") or (hubs.get(slug) or {}).get("name") or slug
                 for slug in {*hubs, *there}}
        rows, entries, unowned = [], [], 0
        for slug in sorted(names, key=lambda k: names[k].lower()):
            hub, org = hubs.get(slug), there.get(slug)
            off = org["state"] == "paused" if org else (hub or {}).get("state") == "off"
            parts = [f"{slug}.{domain}"]
            if hub is None:
                unowned += 1
                parts.append("no owner yet")
            else:
                parts += [hub.get("who"), f"<@{hub['user']}>"]
            if off:
                parts.append("off")
            elif org and org["state"] not in ("healthy", "starting"):
                parts.append(f"⚠️ {org['state']}")
            if hub and orgs is not None and org is None:
                parts.append("not on Spaceport any more")
            elif hub and not off and hub.get("left"):
                parts.append(f"owner left, turns off <t:{hub['off_at'] // 1000}:R>" if hub.get("off_at")
                             else "owner left")
            parts.append(hostlib.version_text(org))
            entries.append((slug, bool(hub and orgs is not None and org is None)))
            rows.append(ui.row(f"**{discord.utils.escape_markdown(names[slug])}**", " · ".join(p for p in parts if p)))
        header = ui.line(ui.WARN, problem) if problem else (
            f"{ui.plural(len(rows), 'hub')}, {unowned} without an owner" if unowned else None)
        return HubsBoard(self, guild, entries, rows, header)

    async def open_hub(self, guild: discord.Guild, slug: str) -> Tuple[Optional[ui.CardView], Optional[str]]:
        """(a hub's card for staff, None), or (None, why there's none). Works for hubs without an owner too."""
        await self._sync_hub(guild, slug)
        hub = await self._hub(guild, slug)
        if hub is None and slug not in self._live:
            gone, error = await self._gone(slug)
            if gone or error:
                return None, ui.line(ui.FAIL, error or "It isn't on Spaceport any more.")
        return await self.hub_view(guild, slug, hub), None

    async def _all_orgs(self) -> Tuple[Optional[List[dict]], Optional[str]]:
        """(every org on Spaceport, None), or (None, why only the hubs with an owner can be shown)."""
        client = await self.spaceport()
        if client is None:
            return None, "Spaceport isn't connected, so this only shows hubs with an owner."
        try:
            orgs = await client.orgs()
        except hostlib.SpaceportError as e:
            return None, f"{e.text} This only shows hubs with an owner."
        if orgs is None:
            return None, "This only shows hubs with an owner. Update Spaceport to 0.10.0 to see the others."
        return orgs, None

    @starglance_hosting.command(name="hub")
    @checks.admin_or_permissions(manage_guild=True)
    async def hosting_hub(self, ctx: commands.Context, *, which: str):
        """
        One hosted hub, by its address, name or owner: message or change the owner, restart or update it, pick its
        release channel, or turn it off or on. One that was removed on Spaceport can be removed from the list.
        """
        slug, problem = await self._find_hub(ctx.guild, which)
        if problem:
            return await ctx.send(problem, allowed_mentions=ui.NO_PINGS)
        await self._sync_hub(ctx.guild, slug)
        await ui.send_card(ctx, await self.hub_view(ctx.guild, slug, await self._hub(ctx.guild, slug)))

    @starglance_hosting.command(name="link")
    @checks.admin_or_permissions(manage_guild=True)
    async def hosting_link(self, ctx: commands.Context, address: str, member: discord.Member):
        """Set who's responsible for a hosted hub. Also adds a hub that wasn't requested here."""
        slug = hostlib.normalize_slug(address)
        if not hostlib.SLUG_RE.match(slug):
            return await ctx.send(ui.line(ui.ASK, "Give the hub's address first, like `myorg`, then the member."))
        if member.bot:
            return await ctx.send(ui.line(ui.FAIL, "A bot can't be responsible for a hub."))
        await ctx.send(await self.link_owner(ctx.guild, slug, member), allowed_mentions=ui.NO_PINGS)

    async def link_owner(self, guild: discord.Guild, slug: str, member, *, message=None) -> str:
        """Make a member responsible for a hub, also one on Spaceport that had no owner. Returns the line to show."""
        await self._sync_hub(guild, slug)   # (staff may have just let the bot manage it)
        if await self._hub(guild, slug) is None and not getattr(member, "bot", False) and guild.get_member(member.id):
            client = await self.spaceport()
            if client is None:
                return ui.line(ui.FAIL, "Spaceport isn't connected, so I can't look that hub up.")
            hub = {"user": member.id, "name": slug, "at": hublib.now_ms(), "state": "on", "who": person_name(member)}
            try:
                status = self._live[slug] = await client.status(slug)
                hub["name"] = status.get("name") or slug
                if status.get("state") == "paused":
                    hub["state"] = "off"
            except hostlib.SpaceportError as e:
                if e.status == 404:
                    return ui.line(ui.ASK, f"Spaceport has no hub at `{slug}`.")
                if e.status != 403:
                    return ui.line(ui.FAIL, e.text)
                hub["hand"] = True
            async with self.config.guild(guild).hosted() as hubs:
                hubs.setdefault(slug, hub)
        return await self.set_owner(guild, slug, member, message=message)

    @starglance_hosting.command(name="unlink")
    @checks.admin_or_permissions(manage_guild=True)
    async def hosting_unlink(self, ctx: commands.Context, address: str):
        """Stop keeping track of a hub, for one that was removed on Spaceport. The hub itself isn't touched."""
        slug = hostlib.normalize_slug(address)
        gone = await self._forget_hub(ctx.guild, slug)
        if gone is None:
            return await ctx.send(ui.line(ui.ASK, f"I don't keep track of a hub at `{slug}`."))
        await ctx.send(ui.line(ui.DONE, f"I don't keep track of **{discord.utils.escape_markdown(gone.get('name') or slug)}** "
                                        "any more.", hint="The hub itself wasn't touched."))

    @starglance_hosting.command(name="queue")
    @checks.admin_or_permissions(manage_guild=True)
    async def hosting_queue(self, ctx: commands.Context):
        """Hosting requests still waiting, with links to their cards."""
        domain = await self._domain(ctx.guild)
        reqs = sorted((r for r in (await self.config.guild(ctx.guild).host_requests()).values()
                       if r.get("state") in hostlib.OPEN_STATES), key=lambda r: r.get("at") or 0)
        rows = [ui.row(f"[**{discord.utils.escape_markdown(r['name'])}**]({self._card_link(ctx.guild, r)})",
                       f"{r['slug']}.{domain} · {(r['who'] + ' · ') if r.get('who') else ''}<@{r['user']}> · asked <t:{(r.get('at') or 0) // 1000}:R>"
                       + (" · failed" if r.get("state") == "failed" else ""))
                for r in reqs]
        await ui.Board(f"{TOPIC} Hosting requests", rows, color=ui.BRAND, empty="Nothing's waiting.",
                       footer="Staff only").send(ctx)

    # ---------- hub settings ----------

    @starglance.group(name="hub", invoke_without_command=True)
    @commands.guild_only()
    @checks.admin_or_permissions(manage_guild=True)
    async def starglance_hub(self, ctx: commands.Context):
        """Connect this server to your org's Starglance hub: op cards, reminders, `[p]fleet` and fleet alerts."""
        await ui.send_card(ctx, await self.settings_view(ctx.guild))

    @starglance_hub.command(name="connect")
    @checks.admin_or_permissions(manage_guild=True)
    async def hub_connect(self, ctx: commands.Context):
        """Connect a hub: opens a private form for its address and an API key (the key never shows in chat)."""
        view = ConnectView(self, ctx.author.id)
        view.message = await ui.send_card(ctx, view)

    @starglance_hub.command(name="disconnect")
    @checks.admin_or_permissions(manage_guild=True)
    async def hub_disconnect(self, ctx: commands.Context):
        """Disconnect the hub and forget its API key."""
        await ctx.send(await self.disconnect_hub(ctx.guild))

    @starglance_hub.command(name="ops")
    @checks.admin_or_permissions(manage_guild=True)
    async def hub_ops_channel(self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None):
        """Where op cards go (leave the channel out to stop posting them)."""
        await self.config.guild(ctx.guild).ops_channel.set(channel.id if channel else None)
        if channel is None:
            return await ctx.send(ui.line(ui.DONE, "Op cards are off."))
        await ctx.send(ui.line(ui.DONE, f"Op cards go to {channel.mention}.",
                               hint="Upcoming ops show up within a few minutes." if ctx.guild.id in self._hubs
                               else "Connect a hub first: `starglance hub connect`."))

    @starglance_hub.command(name="role")
    @checks.admin_or_permissions(manage_guild=True)
    async def hub_ops_role(self, ctx: commands.Context, role: Optional[discord.Role] = None):
        """The role pinged 30 minutes before an op starts (leave it out to ping nobody then)."""
        await self.config.guild(ctx.guild).ops_role.set(role.id if role else None)
        await ctx.send(ui.line(ui.DONE, f"{role.mention} hears about ops 30 minutes before they start." if role
                               else "Nobody is pinged 30 minutes before ops now."), allowed_mentions=ui.NO_PINGS)

    @starglance_hub.command(name="alerts")
    @checks.admin_or_permissions(manage_guild=True)
    async def hub_alerts(self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None,
                         when: Optional[str] = None):
        """
        Where fleet alerts go (someone downed, or a ship lost), and when: `any` time, only while an op is running
        (`ops`), or only for the people in it (`crew`). Leave both out to turn alerts off.
        """
        conf, when = self.config.guild(ctx.guild), (when or "").lower() or None
        prefix = (await self.bot.get_valid_prefixes(ctx.guild))[0]
        if when is not None and when not in hublib.ALERT_WHEN:
            return await ctx.send(ui.line(ui.ASK, "Say when as `any`, `ops` or `crew`.",
                                          hint=f"Like `{prefix}starglance hub alerts #channel ops`. Nothing was changed."))
        if channel is None and when is not None:   # just when: the channel stays
            channel = ctx.guild.get_channel_or_thread(await conf.alerts_channel() or 0)
            if channel is None:
                return await ctx.send(ui.line(ui.ASK, "Pick a channel too.",
                                              hint=f"Like `{prefix}starglance hub alerts #channel {when}`."))
        await conf.alerts_channel.set(channel.id if channel else None)
        if channel is None:
            return await ctx.send(ui.line(ui.DONE, "Fleet alerts are off."))
        if when is not None:
            await self.set_notices(ctx.guild, alert_when=when)
        now = hublib.ALERT_WHEN[(await self.notices(ctx.guild))["alert_when"]].lower()
        await ctx.send(ui.line(ui.DONE, f"Fleet alerts go to {channel.mention}: {now}.",
                               hint=f"`{prefix}starglance hub notices` changes when, which alerts, and quiet hours."))

    @starglance_hub.command(name="notices", aliases=["notify"])
    @checks.admin_or_permissions(manage_guild=True)
    async def hub_notices(self, ctx: commands.Context):
        """
        Choose what's announced from the fleet, and when: a switch for op cards, the 30-minute reminder, the start
        ping, downed and ship-lost alerts; how early op cards appear; alerts only during ops; and quiet hours.
        """
        view = NoticesView(self, ctx.guild, ctx.author.id)
        await view.load()
        view.message = await ui.send_card(ctx, view)

    async def notices_summary(self, guild: discord.Guild) -> str:
        """One line for the settings card: what's on, and any limits on when."""
        n = await self.notices(guild)
        on = [label for key, label in (("cards", "op cards"), ("reminder", "reminders"), ("start", "starts"),
                                       ("downed", "downed"), ("lost", "ships lost")) if n[key]]
        parts = ["all" if len(on) == 5 else ", ".join(on) or "none"]
        if n["cards"] and n["card_when"] != "posted":
            parts.append(f"cards {hublib.CARD_WHEN[n['card_when']][0].lower()}")
        if (n["downed"] or n["lost"]) and n["alert_when"] != "any":
            parts.append(f"alerts {hublib.ALERT_WHEN[n['alert_when']].lower()}")
        if n["quiet"]:
            parts.append(f"quiet {' to '.join(hublib.clock_text(m) for m in n['quiet'])}")
        text = " · ".join(parts)
        return text[:1].upper() + text[1:]

    # ---------- for everyone ----------

    async def fleet_board(self, guild: discord.Guild) -> Tuple[Optional[ui.Board], Optional[str]]:
        try:
            fleet = await self.fleet(guild)
        except hublib.HubError as e:
            return None, ui.line(ui.FAIL, e.text)
        _, links = await self.who_is_who(guild)
        org = discord.utils.escape_markdown(fleet.get("org") or "The fleet")
        board = ui.Board(f"{TOPIC} {org}", [ui.row(main, detail) for main, detail in hublib.fleet_rows(fleet, links)],
                         header=hublib.fleet_header(fleet), color=ui.BRAND, empty="Nobody's on right now.",
                         footer="🟢 in game")
        return board, None

    @commands.group(name="fleet", invoke_without_command=True)
    @commands.guild_only()
    async def fleet_cmd(self, ctx: commands.Context):
        """Who's on in your org's Starglance fleet right now."""
        if ctx.guild.id not in self._hubs:
            return await ctx.send(ui.line(ui.ASK, "This server isn't connected to a Starglance hub."))
        board, problem = await self.fleet_board(ctx.guild)
        if board is None:
            return await ctx.send(problem)
        await board.send(ctx)

    @app_commands.command(name="fleet", description="Who's on in your org's Starglance fleet (only you see it)")
    @app_commands.guild_only()
    async def slash_fleet(self, interaction: discord.Interaction):
        if interaction.guild.id not in self._hubs:
            return await ui.respond(interaction, ui.line(ui.ASK, "This server isn't connected to a Starglance hub."))
        await interaction.response.defer(ephemeral=True)
        board, problem = await self.fleet_board(interaction.guild)
        if board is None:
            return await interaction.followup.send(problem, ephemeral=True)
        await board.send(interaction, ephemeral=True)

    @fleet_cmd.command(name="link")
    async def fleet_link(self, ctx: commands.Context, *, member: str):
        """
        Tell the bot which fleet member you are, so op pings and cards find you. Give your name on the fleet page,
        or your member id (the part after #m= when you open yourself there). Signing in to the fleet page with
        Discord usually does this for you.
        """
        if ctx.guild.id not in self._hubs:
            return await ctx.send(ui.line(ui.ASK, "This server isn't connected to a Starglance hub."))
        try:
            fleet = await self.fleet(ctx.guild, fresh=True)
        except hublib.HubError as e:
            return await ctx.send(ui.line(ui.FAIL, e.text))
        names, _ = await self.who_is_who(ctx.guild)
        wanted = member.strip().removeprefix("#m=").lower()
        found = [mid for mid, name in names.items() if mid.lower() == wanted or (name or "").lower() == wanted]
        if len(found) != 1:
            return await ctx.send(ui.line(ui.ASK, f"There's no fleet member called **{discord.utils.escape_markdown(member)}**."
                                          if not found else "Several fleet members have that name.",
                                          hint="Use your member id: open yourself on the fleet page and copy what's "
                                          "after #m= in the address."))
        async with self.config.guild(ctx.guild).hub_links() as links:
            links[str(ctx.author.id)] = found[0]
        await ctx.send(ui.line(ui.DONE, f"You're **{discord.utils.escape_markdown(names[found[0]] or found[0])}** "
                               "on the fleet now."))

    @fleet_cmd.command(name="unlink")
    async def fleet_unlink(self, ctx: commands.Context):
        """Forget which fleet member you said you are."""
        async with self.config.guild(ctx.guild).hub_links() as links:
            gone = links.pop(str(ctx.author.id), None)
        await ctx.send(ui.line(ui.DONE, "Forgotten.") if gone else "⚠️ You hadn't linked yourself.")

    @fleet_cmd.command(name="invite")
    @checks.admin_or_permissions(manage_guild=True)
    async def fleet_invite(self, ctx: commands.Context, member: Optional[discord.Member] = None):
        """DM someone (or yourself) a single-use invite to the fleet, good for 7 days."""
        if ctx.guild.id not in self._hubs:
            return await ctx.send(ui.line(ui.ASK, "This server isn't connected to a Starglance hub."))
        target = member or ctx.author
        try:
            invite = await self._hubs[ctx.guild.id].invite(f"Discord: {target.display_name}")
        except hublib.HubError as e:
            hint = "The hub's API key needs the invites scope." if e.status == 403 else None
            return await ctx.send(ui.line(ui.FAIL, e.text, hint=hint))
        url = invite.get("url")
        if not url:
            return await ctx.send(ui.line(ui.FAIL, "The hub didn't send an invite back."))
        org = (await self.config.guild(ctx.guild).hub()).get("org") or "the fleet"
        text = (f"🛰️ Your invite to **{discord.utils.escape_markdown(org)}**'s fleet on Starglance: {url}\n"
                + ui.hint("It works once and lasts 7 days. Don't share it."))
        name = discord.utils.escape_markdown(target.display_name)
        try:
            await target.send(text)
        except discord.HTTPException:
            if target is ctx.author:
                return await ctx.send(ui.line(ui.FAIL, "I couldn't DM you.", hint="Open your DMs and try again."))
            try:
                await ctx.author.send(f"I couldn't DM **{name}**, so here's their invite to pass on:\n{text}")
            except discord.HTTPException:
                return await ctx.send(ui.line(ui.FAIL, f"I couldn't DM **{name}** or you."))
            return await ctx.send(ui.line(ui.WARN, f"**{name}** has DMs closed, so I sent the invite to you."))
        await ctx.send(ui.line(ui.DONE, f"Sent **{name}** a fleet invite by DM." if target is not ctx.author
                               else "Sent you a fleet invite by DM."))

    @commands.command(name="ops")
    @commands.guild_only()
    async def ops_cmd(self, ctx: commands.Context):
        """Your org's upcoming and running Starglance ops, with links to sign up."""
        if ctx.guild.id not in self._hubs:
            return await ctx.send(ui.line(ui.ASK, "This server isn't connected to a Starglance hub."))
        try:
            ops = [o for o in await self._ops(ctx.guild) if o.get("state") in ("posted", "live")]
        except hublib.HubError as e:
            return await ctx.send(ui.line(ui.FAIL, e.text))
        ops.sort(key=lambda o: (o.get("state") != "live", o.get("starts_at") or 0))
        rows = []
        for op in ops:
            title = discord.utils.escape_markdown(op.get("title") or "An op")
            url = hublib.op_url(op)
            main = (f"[**{title}**]({url})" if url.startswith("http") else f"**{title}**") + \
                (" 🟢" if op.get("state") == "live" else "")
            going, places = len(hublib.signed_up(op)), sum(n for _, _, n in hublib.open_places(op))
            detail = " · ".join(p for p in (hublib.stamp(op.get("starts_at"), "f"), f"{going} going",
                                            f"{places} open" if places else "") if p)
            rows.append(ui.row(main, detail))
        org = discord.utils.escape_markdown((await self.config.guild(ctx.guild).hub()).get("org") or "Starglance")
        await ui.Board(f"{TOPIC} {org} ops", rows, color=ui.BRAND, empty="No ops are posted right now.",
                       footer="🟢 under way").send(ctx)


class HostingModal(discord.ui.Modal):
    """The hosting request form: five fields (Discord's limit), the last a tick to agree to the terms."""

    def __init__(self, cog: "Starglance", guild: discord.Guild, draft: dict, *, stay: bool = False):
        super().__init__(title="Request a Starglance hub")
        self.cog, self.guild = cog, guild
        self.name = discord.ui.TextInput(max_length=80, default=draft.get("name") or None,
                                         placeholder="Your org's name, as the hub shows it")
        self.add_item(discord.ui.Label(text="Org name", component=self.name))
        self.slug = discord.ui.TextInput(max_length=40, default=draft.get("slug") or None, placeholder="myorg")
        self.add_item(discord.ui.Label(text="Address", component=self.slug,
                                       description="The hub's address: myorg becomes myorg.starglance.app"))
        self.size = discord.ui.TextInput(max_length=40, default=draft.get("size") or None, placeholder="About 20")
        self.add_item(discord.ui.Label(text="Org size", component=self.size,
                                       description="Roughly how many members will use it"))
        self.rsi = discord.ui.TextInput(max_length=120, required=False, default=draft.get("rsi") or None,
                                        placeholder="https://robertsspaceindustries.com/orgs/YOURSID")
        self.add_item(discord.ui.Label(text="RSI org page", component=self.rsi,
                                       description="If your org has one (or just its SID)"))
        self.terms = discord.ui.CheckboxGroup(required=True, min_values=1, max_values=1, options=[
            discord.CheckboxGroupOption(label="I've read and agree to the hosting terms", value="agree")])
        self.add_item(discord.ui.Label(text="Hosting terms", component=self.terms,
                                       description="They include staying in this server. Read the terms shows them all"
                                       if stay else "Read them with the Read the terms button"))

    async def on_submit(self, interaction: discord.Interaction):
        await self.cog.submit_request(interaction, self.guild, {
            "name": self.name.value, "slug": self.slug.value, "size": self.size.value, "rsi": self.rsi.value,
            "agreed": "agree" in self.terms.values})


class ReportEditModal(discord.ui.Modal):
    """Edit a report before it's filed: title, what happened (or what's wanted), steps (or why), version, game."""

    def __init__(self, cog: "Starglance", guild: discord.Guild, draft: dict):
        r = draft["report"]
        feature = r.get("kind") == "feature"
        super().__init__(title="Edit the feature request" if feature else "Edit the bug report")
        self.cog, self.guild, self.did = cog, guild, draft["id"]
        self.fields = {}
        for key, label, style, limit in (("title", "Title", discord.TextStyle.short, 100),
                                         ("what", "What they want" if feature else "What happened",
                                          discord.TextStyle.paragraph, 2000),
                                         ("steps", "Why it would help" if feature else "How to see it",
                                          discord.TextStyle.paragraph, 1500),
                                         ("version", "Starglance version", discord.TextStyle.short, 30),
                                         ("game", "Star Citizen channel and patch", discord.TextStyle.short, 40)):
            needed = ("title", "what") if feature else ("title", "what", "version")
            field = discord.ui.TextInput(style=style, max_length=limit, required=key in needed,
                                         default=(r.get(key) or "")[:limit] or None)
            self.fields[key] = field
            self.add_item(discord.ui.Label(text=label, component=field))

    async def on_submit(self, interaction: discord.Interaction):
        await self.cog.edit_report(interaction, self.guild, self.did,
                                   {k: f.value for k, f in self.fields.items()})


class TextFormModal(discord.ui.Modal):
    """A one-field form (a question, an answer, a reason) that hands the text to a callback."""

    def __init__(self, title: str, label: str, placeholder: str, max_length: int, on_text, *, required: bool = True):
        super().__init__(title=ui.truncate(title, 45))
        self.on_text = on_text
        self.text = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=max_length,
                                         required=required, placeholder=ui.truncate(placeholder or "", 100) or None)
        self.add_item(discord.ui.Label(text=ui.truncate(label, 45), component=self.text))

    async def on_submit(self, interaction: discord.Interaction):
        await self.on_text(interaction, self.text.value)


def card_signature(view) -> str:
    """A card's text and link buttons, to tell whether a redraw would change anything."""
    parts = []
    for item in view.walk_children():
        if isinstance(item, discord.ui.TextDisplay):
            parts.append(item.content)
        elif isinstance(item, discord.ui.Button):
            parts.append(f"{item.label}|{item.url}")
    return "\n".join(parts)


class OwnerView(ui.ExpiringCard):
    """Pick who's responsible for a hosted hub (private, from its card)."""

    expired_note = "Expired. Nothing was changed."

    def __init__(self, cog: "Starglance", guild: discord.Guild, slug: str, hub: Optional[dict],
                 interaction: discord.Interaction):
        hub = hub or {"user": "nobody"}
        pick = discord.ui.UserSelect(placeholder="Pick a member", min_values=1, max_values=1)
        pick.callback = self._picked
        super().__init__(interaction.user.id, ui.card(
            ui.two_line(f"**Now: {hub.get('who') or hub['user']}**", "The new person is told by DM"), [pick],
            title=f"{TOPIC} Who's responsible for {ui.truncate(hub.get('name') or slug, 60)}?", color=ui.BRAND), timeout=600)
        self.pick, self.cog, self.guild, self.slug = pick, cog, guild, slug
        self.card, self.message = pressed_card(interaction), interaction

    async def _picked(self, interaction: discord.Interaction):
        member = self.pick.values[0]
        await interaction.response.defer()
        self.stop()
        line = await self.cog.link_owner(self.guild, self.slug, member, message=self.card)
        await interaction.edit_original_response(view=ui.CardView(ui.card(line, color=ui.BRAND)),
                                                 allowed_mentions=ui.NO_PINGS)


class HubsBoard(ui.Board):
    """Every hosted hub with a button beside it: Manage, or Remove for one that's gone from Spaceport. For staff."""

    def __init__(self, cog: "Starglance", guild: discord.Guild, entries: List[Tuple[str, bool]], rows: list,
                 header: Optional[str]):
        self.cog, self.guild, self.entries = cog, guild, entries   # (address, is it gone), one per row
        refresh = discord.ui.Button(label="Refresh")
        refresh.callback = self._refresh
        super().__init__(f"{TOPIC} Hosted hubs", rows, color=ui.BRAND, empty="No hubs yet.", header=header,
                         footer="Staff only", extra=[refresh])
        self.timeout = 900   # (a board of one page never expires, but these buttons don't outlive a reload)

    def row_item(self, index: int, text: str) -> discord.ui.Item:
        slug, gone = self.entries[index]
        button = discord.ui.Button(label="Remove" if gone else "Manage", custom_id=f"{self._key}:{slug}")

        async def press(interaction: discord.Interaction):
            await (self._remove if gone else self._manage)(interaction, slug)
        button.callback = press
        return discord.ui.Section(discord.ui.TextDisplay(text), accessory=button)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if await self.cog.is_hosting_staff(interaction.user):
            return True
        await ui.respond(interaction, "🔒 Only hosting staff can do that.")
        return False

    async def _manage(self, interaction: discord.Interaction, slug: str):
        await interaction.response.defer(ephemeral=True, thinking=True)
        view, problem = await self.cog.open_hub(self.guild, slug)
        if view is None:
            return await interaction.followup.send(problem, ephemeral=True)
        await interaction.followup.send(view=view, ephemeral=True, allowed_mentions=ui.NO_PINGS)

    async def _remove(self, interaction: discord.Interaction, slug: str):
        await interaction.response.defer()
        gone, error = await self.cog._gone(slug)
        if gone:
            await self.cog._forget_hub(self.guild, slug)
        else:
            await interaction.followup.send(
                ui.line(ui.FAIL, f"I couldn't check it's gone: {error}", hint="Nothing was removed.") if error
                else ui.line(ui.WARN, "It's on Spaceport again, so it stays on the list."), ephemeral=True)
        await self._reload(interaction)

    async def _refresh(self, interaction: discord.Interaction):
        await interaction.response.defer()
        await self._reload(interaction)

    async def _reload(self, interaction: discord.Interaction):
        board = await self.cog.hubs_board(self.guild)
        board.page = max(0, min(self.page, len(board.pages) - 1))
        board.redraw()
        board.message = self.message
        self.stop()
        await interaction.edit_original_response(view=board, allowed_mentions=ui.NO_PINGS)


class TermModal(discord.ui.Modal):
    """Add or edit one hosting term."""

    def __init__(self, view: "TermsView", index: Optional[int]):
        super().__init__(title="Add a term" if index is None else f"Edit term {index + 1}")
        self.view, self.index = view, index
        self.was = dict(view.terms["items"][index]) if index is not None else {"title": "", "text": ""}
        self.name = discord.ui.TextInput(max_length=hostlib.TERM_TITLE_MAX, required=False,
                                         default=self.was.get("title") or None, placeholder="Backups")
        self.add_item(discord.ui.Label(text="Title", component=self.name, description="A few words, shown in bold"))
        self.text = discord.ui.TextInput(
            style=discord.TextStyle.paragraph, default=self.was.get("text") or None,
            max_length=min(4000, max(hostlib.TERM_TEXT_MAX, len(self.was.get("text") or ""))),
            placeholder="What requesters agree to")
        self.add_item(discord.ui.Label(text="Term", component=self.text))

    async def on_submit(self, interaction: discord.Interaction):
        term = {"title": " ".join((self.name.value or "").split()).rstrip(".:"), "text": self.text.value.strip()}

        def change(items):
            if self.index is None:
                items.append(term)
                return len(items) - 1
            items[self.index] = term
            return self.index
        await self.view.change(interaction, change, None if self.index is None else (self.index, self.was))


class IntroModal(discord.ui.Modal, title="Text above the terms"):
    def __init__(self, view: "TermsView"):
        super().__init__()
        self.view = view
        intro = view.terms.get("intro") or ""
        self.text = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False, default=intro or None,
                                         max_length=min(4000, max(hostlib.INTRO_MAX, len(intro))),
                                         placeholder="Anything to say before the list")
        self.add_item(discord.ui.Label(text="Intro", component=self.text, description="Leave it empty for none"))

    async def on_submit(self, interaction: discord.Interaction):
        await self.view.change(interaction, None, intro=(self.text.value or "").strip())


class TermsView(ui.ExpiringCard):
    """The hosting terms editor: the numbered list, and a page per term to edit, move or remove it."""

    expired_note = "Expired. Your changes are saved."

    def __init__(self, cog: "Starglance", guild: discord.Guild, owner_id: int):
        self.cog, self.guild = cog, guild
        self.terms: dict = {"intro": "", "items": []}
        self.picked: Optional[int] = None
        self.removing = False
        self.note: Optional[str] = None
        super().__init__(owner_id, timeout=840)

    async def load(self):
        self.terms = await self.cog.terms(self.guild)
        if self.picked is not None and self.picked >= len(self.terms["items"]):
            self.picked = None
        self.redraw()

    @staticmethod
    def _button(label: str, run, *, style=discord.ButtonStyle.secondary, disabled: bool = False):
        button = discord.ui.Button(label=label, style=style, disabled=disabled)
        button.callback = run
        return button

    async def _close(self, interaction: discord.Interaction):
        """Take the menu away (everything's saved already)."""
        self.stop()
        await interaction.response.defer()
        try:
            await interaction.message.delete()
        except discord.HTTPException:
            pass

    async def _show(self, interaction: discord.Interaction, picked: Optional[int], removing: bool = False):
        self.picked, self.removing, self.note = picked, removing, None
        await self.load()
        await interaction.response.edit_message(view=self, allowed_mentions=ui.NO_PINGS)

    async def change(self, interaction: discord.Interaction, edit, expect: Optional[tuple] = None, *, intro=None):
        """Apply a change to the saved terms. `expect` is (index, the term as it was shown): if someone else changed
        the list meanwhile, nothing is saved."""
        terms = await self.cog.terms(self.guild)
        items = terms["items"]
        self.removing = False
        if expect is not None and (expect[0] >= len(items) or items[expect[0]] != expect[1]):
            self.picked, self.note = None, ui.line(ui.WARN, "Someone else changed the terms just now, so nothing was "
                                                            "saved. Here they are.")
        elif edit is not None and expect is None and len(items) >= hostlib.TERMS_COUNT_MAX:
            self.note = ui.line(ui.FAIL, f"There can be {hostlib.TERMS_COUNT_MAX} terms at most.")
        else:
            if edit is not None:
                self.picked = edit(items)
            else:
                terms["intro"] = intro
            await self.cog.save_terms(self.guild, terms)
            self.note = ui.line(ui.DONE, "Saved.")
        await self.load()
        await interaction.response.edit_message(view=self, allowed_mentions=ui.NO_PINGS)

    def build(self) -> discord.ui.Container:
        return self._list() if self.picked is None else self._one(self.picked)

    def _list(self) -> discord.ui.Container:
        items, esc = self.terms["items"], discord.utils.escape_markdown
        room = max(30, min(140, 2600 // max(1, len(items)) - 70))
        rows = [ui.two_line(f"**{n}. {esc(hostlib.term_name(t))}**",
                            esc(ui.truncate(" ".join(t["text"].split()), room)) if t.get("title") else None)
                for n, t in enumerate(items, 1)]
        blocks = rows if len(rows) <= 12 else ["\n".join(rows)]
        pick = None
        if items:
            pick = discord.ui.Select(placeholder="Pick a term to edit, move or remove", options=[
                discord.SelectOption(label=ui.truncate(f"{n}. {hostlib.term_name(t)}", 100), value=str(n - 1))
                for n, t in enumerate(items, 1)])

            async def picked(interaction: discord.Interaction):
                value = ((getattr(interaction, "data", None) or {}).get("values") or ["0"])[0]
                await self._show(interaction, int(value))
            pick.callback = picked

        async def add(interaction: discord.Interaction):
            await interaction.response.send_modal(TermModal(self, None))

        async def intro(interaction: discord.Interaction):
            await interaction.response.send_modal(IntroModal(self))

        async def preview(interaction: discord.Interaction):
            pages = ui.split_text(await self.cog.terms_text(self.guild), 1900)
            await interaction.response.send_message(pages[0], ephemeral=True, allowed_mentions=ui.NO_PINGS)
            for page in pages[1:]:
                await interaction.followup.send(page, ephemeral=True, allowed_mentions=ui.NO_PINGS)
        full = len(items) >= hostlib.TERMS_COUNT_MAX
        return ui.card(self.note, *blocks, ui.SEPARATOR, [pick] if pick else None,
                       [self._button("Add a term", add, style=discord.ButtonStyle.primary, disabled=full),
                        self._button("Edit the intro", intro), self._button("Preview", preview),
                        self._button("Close", self._close)],
                       title=f"{TOPIC} Hosting terms", color=ui.BRAND, footer="Changes are live as soon as you save them")

    def _one(self, n: int) -> discord.ui.Container:
        items, term = self.terms["items"], self.terms["items"][n]
        expect = (n, dict(term))

        async def edit(interaction: discord.Interaction):
            await interaction.response.send_modal(TermModal(self, n))

        def move(step: int):
            async def run(interaction: discord.Interaction):
                def swap(current):
                    if not 0 <= n + step < len(current):
                        return n
                    current[n], current[n + step] = current[n + step], current[n]
                    return n + step
                await self.change(interaction, swap, expect)
            return run

        async def ask(interaction: discord.Interaction):
            await self._show(interaction, n, removing=True)

        async def remove(interaction: discord.Interaction):
            await self.change(interaction, lambda current: current.pop(n) and None, expect)

        async def back(interaction: discord.Interaction):
            await self._show(interaction, None)

        async def keep(interaction: discord.Interaction):
            await self._show(interaction, n)
        if self.removing:
            buttons = [self._button("Remove it", remove, style=discord.ButtonStyle.danger), self._button("Keep it", keep)]
        else:
            buttons = [self._button("Edit", edit, style=discord.ButtonStyle.primary, disabled=len(term["text"]) > 4000),
                       self._button("Move up", move(-1), disabled=n == 0),
                       self._button("Move down", move(1), disabled=n == len(items) - 1),
                       self._button("Remove", ask, disabled=len(items) == 1), self._button("All terms", back)]
        return ui.card(self.note, f"**{discord.utils.escape_markdown(term['title'])}**" if term.get("title") else None,
                       ui.truncate(term["text"], 3000), ui.line(ui.WARN, "Remove this term?") if self.removing else None,
                       ui.SEPARATOR, buttons, title=f"{TOPIC} Hosting term {n + 1} of {len(items)}",
                       color=ui.DANGER if self.removing else ui.BRAND, footer="Changes are live as soon as you save them")


class HubModal(discord.ui.Modal, title="Connect a Starglance hub"):
    url = discord.ui.TextInput(label="Hub address", placeholder="https://yourorg.starglance.app", max_length=200)
    key = discord.ui.TextInput(label="API key", placeholder="ftk_… (fleet page: your name → Admin → Integrations)",
                               max_length=200)

    def __init__(self, cog: "Starglance", view: "ConnectView"):
        super().__init__()
        self.cog, self.view = cog, view

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        line = await self.cog.connect_hub(interaction.guild, self.url.value, self.key.value)
        await interaction.followup.send(line, ephemeral=True)
        if line.startswith(ui.DONE):
            self.view.stop()
            try:
                await self.view.message.edit(view=ui.CardView(ui.card(line, title=f"{TOPIC} Hub link",
                                                                       color=ui.BRAND)))
            except (discord.HTTPException, AttributeError):
                pass


class QuietModal(discord.ui.Modal):
    """Quiet hours: from and to, in the server's timezone. Both empty turns them off."""

    def __init__(self, view: "NoticesView"):
        super().__init__(title="Quiet hours")
        self.view = view
        quiet = view.notices["quiet"] or [None, None]
        self.start, self.end = (discord.ui.TextInput(
            required=False, max_length=10, placeholder=example,
            default=hublib.clock_text(value) if value is not None else None)
            for value, example in zip(quiet, ("11 PM", "8 AM")))
        self.add_item(discord.ui.Label(text="From", component=self.start,
                                       description=ui.truncate(f"In the server's timezone ({view.zone})", 100)))
        self.add_item(discord.ui.Label(text="To", component=self.end, description="Leave both empty for none"))

    async def on_submit(self, interaction: discord.Interaction):
        await self.view.save_quiet(interaction, self.start.value or "", self.end.value or "")


class NoticesView(ui.ExpiringCard):
    """What the fleet announces here, and when (only the admin who opened it can use it)."""

    expired_note = "Expired. Your changes are saved."

    def __init__(self, cog: "Starglance", guild: discord.Guild, owner_id: int):
        super().__init__(owner_id, timeout=840)
        self.cog, self.guild = cog, guild
        self.notices, self.zone, self.ops, self.alerts, self.prefix = dict(hublib.NOTICES), "UTC", False, False, "!"

    async def load(self):
        conf = self.cog.config.guild(self.guild)
        self.notices = await self.cog.notices(self.guild)
        self.zone = (await self.cog.server_zone(self.guild))[1]
        self.ops, self.alerts = bool(await conf.ops_channel()), bool(await conf.alerts_channel())
        self.prefix = (await self.cog.bot.get_valid_prefixes(self.guild))[0]
        self.redraw()

    def _switch(self, key: str, label: str, explain: str, ready: bool, needs: str) -> discord.ui.Section:
        on = self.notices[key] and ready
        button = discord.ui.Button(label="Turn off" if on else "Turn on", disabled=not ready)

        async def flip(interaction: discord.Interaction):
            await self._save(interaction, **{key: not self.notices[key]})
        button.callback = flip
        text = ui.two_line(f"**{label}** · {'On' if on else 'Off'}",
                           explain if ready else f"Pick a channel first: `{self.prefix}starglance hub {needs} #channel`")
        return discord.ui.Section(discord.ui.TextDisplay(text), accessory=button)

    def _select(self, key: str, options: dict) -> discord.ui.Select:
        select = discord.ui.Select(options=[discord.SelectOption(label=label, value=value,
                                                                 default=value == self.notices[key])
                                            for value, label in options.items()])

        async def pick(interaction: discord.Interaction):
            value = ((getattr(interaction, "data", None) or {}).get("values") or [None])[0]
            await self._save(interaction, **({key: value} if value in options else {}))
        select.callback = pick
        return select

    def build(self) -> discord.ui.Container:
        quiet = self.notices["quiet"]
        hours = discord.ui.Button(label="Set hours")

        async def ask(interaction: discord.Interaction):
            await interaction.response.send_modal(QuietModal(self))
        hours.callback = ask
        span = " to ".join(hublib.clock_text(m) for m in quiet) + f" ({self.zone})" if quiet else "Off"
        return ui.card(
            self._switch("cards", "Op cards", "A card for each op, kept up to date", self.ops, "ops"),
            self._switch("reminder", "30-minute reminder", "Pings the ops role and the players going", self.ops, "ops"),
            self._switch("start", "Op starting", "Pings the players going when it forms up", self.ops, "ops"),
            self._switch("downed", "Someone's downed", "A line in the alerts channel, no ping", self.alerts, "alerts"),
            self._switch("lost", "A ship's lost", "A line in the alerts channel, no ping", self.alerts, "alerts"),
            ui.SEPARATOR,
            ui.two_line("**Op cards appear**", "A live op always gets its card right away"),
            [self._select("card_when", {k: v[0] for k, v in hublib.CARD_WHEN.items()})],
            ui.two_line("**Downed and ship-lost alerts**", "When those lines are posted"),
            [self._select("alert_when", hublib.ALERT_WHEN)],
            discord.ui.Section(discord.ui.TextDisplay(ui.two_line(
                f"**Quiet hours** · {span}",
                "No alerts, and new op cards wait until after. Op reminders and starts still ping."
                + (f" Set the server's timezone with `{self.prefix}games admin timezone`."
                   if quiet and self.zone == "UTC" else ""))),
                accessory=hours),
            title=f"{TOPIC} Fleet notices", color=ui.BRAND, footer="Changes save as soon as you make them · Staff only")

    async def _save(self, interaction: discord.Interaction, **changes):
        if changes:
            await self.cog.set_notices(self.guild, **changes)
        await self.load()
        await interaction.response.edit_message(view=self, allowed_mentions=ui.NO_PINGS)

    async def save_quiet(self, interaction: discord.Interaction, start: str, end: str):
        if not start.strip() and not end.strip():
            return await self._save(interaction, quiet=None)
        times = [hublib.parse_clock(start), hublib.parse_clock(end)]
        if None in times or times[0] == times[1]:
            return await ui.respond(interaction, ui.line(ui.ASK, "I need two different times, like 11 PM and 8 AM.",
                                                         hint="Nothing was changed."))
        await self._save(interaction, quiet=times)


class ConnectView(ui.ExpiringCard):
    """Connect a hub: a button that opens the private form (only the admin who asked can use it)."""

    expired_note = "Expired. Nothing was saved."

    def __init__(self, cog: "Starglance", owner_id: int):
        button = discord.ui.Button(label="Enter hub details", style=discord.ButtonStyle.primary)
        button.callback = self._open
        super().__init__(owner_id, ui.card(
            "Connect this server to your org's Starglance hub for op cards and reminders, `fleet`, and fleet alerts.",
            ui.hint("You'll need the hub's address and an API key with the read scope (add invites for fleet "
                    "invites). Make the key on the fleet page: your name → Admin → Integrations."),
            [button], title=f"{TOPIC} Hub link", color=ui.BRAND), timeout=600)
        self.cog = cog

    async def _open(self, interaction: discord.Interaction):
        await interaction.response.send_modal(HubModal(self.cog, self))


"""
Starglance cog for Red-DiscordBot: ButlerBot as the product expert for Starglance, an open-source Star Citizen
companion app (https://www.starglance.app, source at github.com/bradqui/starglance).

Support (2026-12-04). In servers that switch it on (`[p]starglance ai on`), the AI chat gets three lookups:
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
"""

import asyncio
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
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import aiohttp
import discord
from discord.ext import tasks
from redbot.core import Config, checks, commands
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


ui = _load_butlerui()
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
        self.config.register_guild(ai=False, support_channels=[], human_role=None, threads={})
        self.root = cog_data_path(self) / "source"
        self.index: dict = {}                   # what's on disk: {"releases": [...], "main": {...}, "checked": iso}
        self.docs: Dict[str, Page] = {}
        self._trees: Dict[str, Snapshot] = {}
        self._enabled: Set[int] = set()
        self._support: Dict[int, Set[int]] = {}
        self._refresh_lock = asyncio.Lock()
        self._issue_cache: Dict[str, Tuple[float, str]] = {}
        self.refresh_error: Optional[str] = None

    async def cog_load(self):
        self.bot.add_dynamic_items(HelpButton)
        for gid, data in (await self.config.all_guilds()).items():
            if data.get("ai"):
                self._enabled.add(gid)
            if data.get("support_channels"):
                self._support[gid] = set(data["support_channels"])
        await asyncio.to_thread(self._load_local)
        self.refresh_loop.start()

    async def cog_unload(self):
        self.refresh_loop.cancel()
        self.bot.remove_dynamic_items(HelpButton)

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
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
            async with session.get(url, params=params, headers=await self._github_headers()) as resp:
                if resp.status >= 400:
                    raise RuntimeError(f"GitHub answered {resp.status} for {url}")
                return await resp.json(content_type=None)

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

    def guide_tools(self, guild: Optional[discord.Guild] = None) -> List[dict]:
        if guild is None or guild.id not in self._enabled:
            return []
        return [DOCS_TOOL, CODE_TOOL, ISSUES_TOOL]

    async def guide_prompt_lines(self, guild: discord.Guild) -> List[str]:
        """What Starglance is, how to look things up, and a map of the docs (stable between refreshes, for the cache)."""
        if guild.id not in self._enabled:
            return []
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
            "- For anything about Starglance, look it up in the same turn and answer only from what the lookups "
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

    async def guide_call_tool(self, name: str, args: dict, asker: discord.Member) -> str:
        if asker.guild is None or asker.guild.id not in self._enabled:
            return "Starglance lookups aren't on in this server."
        if name == "starglance_docs":
            return self.docs_lookup(args.get("pages") or [], str(args.get("search") or ""))
        if name == "starglance_code":
            return await self.code_lookup(args)
        if name == "starglance_issues":
            return await self.issues_lookup(args)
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
            return "GitHub didn't answer. Say you couldn't check the issues just now."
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
        if message.guild is None or message.author.bot or message.guild.id not in self._enabled:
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
        if guild is None or message.author.bot or guild.id not in self._enabled:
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
        ]
        prefix = (await self.bot.get_valid_prefixes(guild))[0]
        return ui.CardView(ui.card(ui.settings_text(rows), ui.SEPARATOR,
                                   title=f"{TOPIC} Starglance settings", color=ui.BRAND,
                                   footer=f"`{prefix}help starglance` shows how to change these · Staff only"))

    @commands.group(name="starglance", aliases=["sg"], invoke_without_command=True)
    @commands.guild_only()
    @checks.admin_or_permissions(manage_guild=True)
    async def starglance(self, ctx: commands.Context):
        """Starglance help: what the AI knows about Starglance, and the help channels it answers in."""
        await ui.send_card(ctx, await self.settings_view(ctx.guild))

    @starglance.command(name="ai")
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
        (self._enabled.add if enabled else self._enabled.discard)(guild.id)

    @starglance.group(name="support", invoke_without_command=True)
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
        turned_on = guild.id not in self._enabled
        if turned_on:
            await self.set_ai(guild, True)
        how = "Each post there gets an answer." if isinstance(channel, discord.ForumChannel) else \
            "Each new message there gets its own thread and an answer."
        needs = "Create Public Threads and Send Messages in Threads" if isinstance(channel, discord.TextChannel) \
            else "Send Messages in Threads"
        hint = (f"I need {needs} there. " if not channel.permissions_for(guild.me).send_messages_in_threads else "") + \
            ("Starglance knowledge was off, so I turned it on." if turned_on else "")
        return ui.line(ui.DONE, f"{channel.mention} is a help channel. {how}", hint=hint.strip() or None)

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

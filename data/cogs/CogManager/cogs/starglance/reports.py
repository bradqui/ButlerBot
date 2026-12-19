"""
Starglance issue reports: bug reports and feature requests the AI drafts from a conversation (the
starglance_report_issue tool), cleaned of anything that mustn't be public, shown to staff as a card, and filed as a
GitHub issue once staff approve it: bugs in the shape of Starglance's own bug form
(.github/ISSUE_TEMPLATE/bug_report.yml, label `bug`), feature requests as a short request (label `enhancement`).
The cog (starglance.py) does the rest.
"""

import re
from typing import Dict, List, Optional

# The bug form's "Where" dropdown, word for word.
PARTS = [
    "The app or cockpit view (on my PC)",
    "The fleet (cards, roster, fleet header)",
    "Another device (Show on other devices)",
    "The hub (running it, signing in, invites)",
    "Updating",
    "Something else",
]
KINDS = {"bug": ("Bug report", "bug"), "feature": ("Feature request", "enhancement")}   # name, GitHub label
LIMITS = {"title": 100, "what": 2000, "steps": 1500, "version": 30, "game": 40, "logs": 3000, "evidence": 2000}

# Issues are public: no keys, invite links, hub addresses, IPs, Discord mentions or Windows user names.
_SITES = r"(?:(?:www\.)?starglance\.app|github\.com|(?:www\.)?robertsspaceindustries\.com)"
REDACTIONS = [
    (re.compile(r"\b(?:ftk|spk|ghp|gho|github_pat|sk-ant|xox[bp])[_-][A-Za-z0-9_\-]{8,}"), "[key removed]"),
    (re.compile(r"https?://[^\s)>\]]+/join/[^\s)>\]]+"), "[invite link removed]"),
    (re.compile(r"https?://(?!" + _SITES + r"(?:[/:?#\s)>\]]|$))[^\s)>\]]+"), "[link removed]"),
    (re.compile(r"\b[a-z0-9-]+\.starglance\.app\b(?<!www\.starglance\.app)"), "[hub address removed]"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "[address removed]"),
    (re.compile(r"<@[!&]?\d+>"), "[someone]"),
    (re.compile(r"(?i)\b([A-Z]:\\Users\\)[^\\\s]+"), r"\1[user]"),
]


def redact(text: str) -> str:
    for pattern, replacement in REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


def clean_report(args: dict) -> Dict[str, str]:
    """The AI's draft: trimmed to the form's sizes, a known "Where", and nothing private."""
    out = {}
    for key, limit in LIMITS.items():
        value = str(args.get(key) or "").strip()
        if key in ("title", "version", "game"):
            value = " ".join(value.split())
        value = redact(value)
        out[key] = value if len(value) <= limit else value[:limit - 1] + "…"
    out["kind"] = "feature" if str(args.get("kind") or "").strip().lower() == "feature" else "bug"
    part = str(args.get("part") or "").strip()
    found = part if part in PARTS else next((p for p in PARTS if part and part.lower() in p.lower()), "")
    out["part"] = found or ("Something else" if out["kind"] == "bug" else "")   # the bug form requires one
    return out


def kind_name(report: dict) -> str:
    """'Bug report' or 'Feature request'."""
    return KINDS.get(report.get("kind") or "bug", KINDS["bug"])[0]


def kind_label(report: dict) -> str:
    """The GitHub label it's filed with."""
    return KINDS.get(report.get("kind") or "bug", KINDS["bug"])[1]


def issue_body(report: dict) -> str:
    """The issue's text, laid out like an issue made with the bug form, plus the AI's notes and where it came from."""
    def section(label: str, value: str, code: bool = False) -> str:
        if not value:
            return f"### {label}\n\n_No response_"
        return f"### {label}\n\n```\n{value}\n```" if code else f"### {label}\n\n{value}"

    if report.get("kind") == "feature":
        parts = [section("What's wanted", report.get("what", "")),
                 section("Why it would help", report.get("steps", ""))]
        if report.get("part"):
            parts.append(section("Where", report["part"]))
        if report.get("version"):
            parts.append(section("Starglance version", report["version"]))
        if report.get("evidence"):
            parts.append(section("What the support assistant found", report["evidence"]))
        parts.append("---\n<sub>Requested in the Starglance Discord. Written up by ButlerBot's AI from the "
                     "conversation and reviewed by staff before filing.</sub>")
        return "\n\n".join(parts)
    parts = [
        section("What happened", report.get("what", "")),
        section("How to see it", report.get("steps", "")),
        section("Starglance version", report.get("version", "")),
        section("Where", report.get("part", "")),
        section("Star Citizen channel and patch", report.get("game", "")),
        section("Log or recording", report.get("logs", ""), code=True),
    ]
    if report.get("evidence"):
        parts.append(section("What the support assistant found", report["evidence"]))
    parts.append("---\n<sub>Reported in the Starglance Discord. Drafted by ButlerBot's AI from the support "
                 "conversation and reviewed by staff before filing. The reporter can add a problem report "
                 "(Report a problem in Starglance) as a comment.</sub>")
    return "\n\n".join(parts)


def _short(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


def draft_blocks(draft: dict, source_link: Optional[str]) -> List[str]:
    """The staff card's body: where and which version, what happened, how, the log, the AI's notes, who, matches."""
    r = draft["report"]
    feature = r.get("kind") == "feature"
    where = r.get("part") or "Anywhere in Starglance"
    facts = [f"Version {r['version']}" if r.get("version") else ("" if feature else "Version ?"), r.get("game") or ""]
    facts = " · ".join(f for f in facts if f)
    blocks = [f"**{where}**" + (f"\n-# {facts}" if facts else "")]
    blocks.append(f"**{'What they want' if feature else 'What happened'}**\n{_short(r['what'], 700)}")
    if r.get("steps"):
        blocks.append(f"**{'Why it would help' if feature else 'How to see it'}**\n{_short(r['steps'], 500)}")
    if r.get("logs"):
        blocks.append(f"**Log**\n```\n{_short(r['logs'], 700)}\n```")
    if r.get("evidence"):
        blocks.append(f"**What the AI found**\n-# {_short(' '.join(r['evidence'].split()), 600)}")
    # The name as text too: a mention shows as @unknown-user until the reader's Discord has loaded that member.
    mention = f"<@{draft['user']}>"
    who = f"**From {draft['who']}** ({mention})" if draft.get("who") else f"**From {mention}**"
    blocks.append(who + (f"\n-# [The conversation](<{source_link}>)" if source_link else ""))
    similar = draft.get("similar") or []
    if similar:
        blocks.append("**Maybe already reported**\n-# " + " · ".join(
            f"[#{s['number']}](<{s['url']}>) {_short(s['title'], 60)} ({s['state']})" for s in similar[:3]))
    state = draft.get("state")
    if state == "filed":
        blocks.append(f"✅ **Filed as #{draft['number']} by <@{draft['by']}>**\n-# {draft['issue_url']}")
    elif state == "rejected":
        blocks.append(f"**Not filed** (<@{draft['by']}>)" + (f"\n-# {_short(draft['reason'], 300)}" if draft.get("reason")
                                                           else ""))
    return blocks

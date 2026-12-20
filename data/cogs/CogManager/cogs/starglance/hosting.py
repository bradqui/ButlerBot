"""
Starglance hosting requests: the client for Spaceport's provisioning API (its README, "Provisioning"), the checks a
request goes through, the hosting terms, the staff card, and the card of a hosted hub (who's responsible for it). The cog (starglance.py) does the Discord side:
the front-desk card, the request form, staff buttons, and delivering the setup link.

Spaceport's API (on its own Docker network, Bearer key): `GET /api/provision/check?slug=` (ok, reason, orgs, max,
full, domain), `POST /api/provision/orgs` {slug, name, note} (202; 409 while another action runs; 507 when full;
400 with a reason), `GET /api/provision/orgs/<slug>` (creating | failed + error | starting | ready | paused |
switching, url, claimed, link while nobody has used it; 403 for an org made by hand), and from 0.9.0
`POST /api/provision/orgs/<slug>/pause` and `/resume` {note} (202; 200 when it's that way already; 409; 403), and
from 0.10.0 `GET /api/provision/orgs` (every org: slug, name, url, state, mine). From 0.11.0 also `/restart`,
`/update` (to the newest release on its channel, backed up first) and `/channel` {channel, by}, and orgs and statuses
say `tag`, `channel`, `update` (a newer release, or None) and `last` {ok, error}: how the last action went.
"""

import re
from typing import List, Optional, Tuple

import aiohttp

DEFAULT_SPACEPORT_URL = "http://spaceport-web:8200"
API_TIMEOUT = 20
# The same rules as Spaceport's check_slug, so the form can say what's wrong at once.
SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$")
RESERVED = {"www", "api", "app", "docs", "mail", "status", "admin", "traefik", "spaceport", "names"}
RSI_ORG_RE = re.compile(r"^(?:https?://)?(?:www\.)?robertsspaceindustries\.com/(?:en/)?orgs/([A-Za-z0-9_-]{1,20})/?(?:[?#].*)?$")
RSI_SID_RE = re.compile(r"^[A-Za-z0-9_-]{1,20}$")
OPEN_STATES = ("pending", "creating", "failed")

# The terms are a list of {title, text}, kept as {"intro", "items"} in the cog's `hosting` config, so staff can add,
# edit, move and remove one at a time. Before 2026-12-19 they were one text: load_terms reads those too.
TERMS_HEAD = "**Starglance hub hosting: terms**"
TERM_TITLE_MAX = 80
TERM_TEXT_MAX = 1500
INTRO_MAX = 500
TERMS_COUNT_MAX = 25              # a select menu's options

MEMBER_TERM = {
    "title": "Stay in our Discord server",
    "text": "Whoever is responsible for the hub must stay in this Discord server: it's how we reach you about it. If "
            "they leave, the hosting ends and the hub is turned off. If someone else in your org should take it over, "
            "ask staff to change that first."}
DEFAULT_TERMS = [
    {"title": "What you get", "text": "Your org gets its own Starglance hub at its own address, run on our server. "
     "It's free, offered by volunteers, and comes with no promise of uptime or support hours."},
    {"title": "Who can ask", "text": "One hub per Star Citizen org. Whoever asks becomes the hub's first admin and is "
     "responsible for it."},
    MEMBER_TERM,
    {"title": "Using it", "text": "Keep it to Starglance and your org. Nothing illegal, hateful or harassing, and "
     "nothing that breaks Discord's, RSI's or CIG's rules."},
    {"title": "Your data", "text": "The hub keeps what Starglance sends it (members' names, what they share from the "
     "game, ops and reports). We back it up and only look at it to keep the hub running or when the law requires it. "
     "We don't sell or share it."},
    {"title": "Inactive hubs", "text": "A hub nobody has signed in to for 90 days may be removed after we've tried to "
     "reach its admins."},
    {"title": "Leaving", "text": "Your admins can ask us to close the hub at any time (Admin → Settings on the hub). "
     "We can give you an export first, so you can run it yourselves."},
    {"title": "Removal", "text": "We may suspend or remove a hub that breaks these terms. Where we can, we'll tell its "
     "admins first."},
    {"title": "Changes", "text": "We may change these terms; we'll post the new version here before it applies."},
]
# Does a text already say the owner has to stay in the server?
MEMBER_RE = re.compile(r"\b(?:discord|server)\b[^.\n]*\b(?:leav\w*|left|stay\w*|remain\w*|member)\b"
                       r"|\b(?:leav\w*|left|stay\w*|remain\w*|member)\b[^.\n]*\b(?:discord|server)\b", re.I)
_TERM_START = re.compile(r"^\s*\d{1,2}[.)]\s+(.*)$")
_BOLD_TITLE = re.compile(r"^\*\*(.+?)\*\*[.:]?\s*(.*)$", re.S)
_PLAIN_TITLE = re.compile(r"^([^.:!?\n]{2,60}):\s+(\S.*)$", re.S)


def split_term(text: str) -> dict:
    """One term from text: `**Title.** The rest` or `Title: the rest`; otherwise it has no title."""
    text = (text or "").strip()
    m = _BOLD_TITLE.match(text)
    if m is None or not m.group(2):
        m = _PLAIN_TITLE.match(text)
    if m is None:
        return {"title": "", "text": text}
    return {"title": m.group(1).strip().rstrip(".:")[:TERM_TITLE_MAX], "text": m.group(2).strip()}


def parse_terms(text: str) -> dict:
    """A whole text as terms: numbered ones, or else a term per paragraph. What's above the first is the intro."""
    intro: List[str] = []
    items: List[str] = []
    for line in (text or "").strip().splitlines():
        m = _TERM_START.match(line)
        if m:
            items.append(m.group(1))
        elif items:
            items[-1] += "\n" + line
        else:
            intro.append(line)
    if not items:
        items, intro = [p for p in re.split(r"\n\s*\n", text or "") if p.strip()], []
    above = "\n".join(intro).strip()
    if above.startswith(TERMS_HEAD):   # our own heading, with the starter draft's note
        above = above[len(TERMS_HEAD):].strip()
        above = re.sub(r"^\(a starting draft:[^\n]*\)", "", above).strip()
    if items and items[0].strip().startswith(TERMS_HEAD) and len(items) > 1:
        items = items[1:]
    if len(items) > TERMS_COUNT_MAX:   # nothing is dropped: the last one holds the rest
        items = items[:TERMS_COUNT_MAX - 1] + ["\n\n".join(items[TERMS_COUNT_MAX - 1:])]
    return {"intro": above, "items": [split_term(i) for i in items]}


def load_terms(raw) -> dict:
    """The saved terms: None is the starter draft; a text from before they were a list gets the server rule added."""
    if isinstance(raw, dict):
        return {"intro": raw.get("intro") or "", "items": [dict(t) for t in raw.get("items") or []]}
    if not raw:
        return {"intro": "", "items": [dict(t) for t in DEFAULT_TERMS]}
    terms = parse_terms(str(raw))
    if not MEMBER_RE.search(str(raw)) and len(terms["items"]) < TERMS_COUNT_MAX:
        terms["items"].append(dict(MEMBER_TERM))
    return terms


def term_name(term: dict, limit: int = 60) -> str:
    """What to call a term in a list: its title, or how it starts."""
    text = term.get("title") or " ".join((term.get("text") or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def terms_markdown(terms: dict) -> str:
    """The terms as members read them."""
    lines = [TERMS_HEAD]
    if terms.get("intro"):
        lines += ["", terms["intro"]]
    lines.append("")
    for n, term in enumerate(terms["items"], 1):
        title = term.get("title") or ""
        head = f"**{title}{'' if title[-1:] in '.!?' else '.'}** " if title else ""
        lines.append(f"{n}. {head}{term.get('text') or ''}")
    return "\n".join(lines)


def normalize_slug(text: str) -> str:
    """What someone typed for the address: `myorg`, `MyOrg`, `myorg.starglance.app` or `https://myorg…` → `myorg`."""
    text = (text or "").strip().lower()
    text = re.sub(r"^https?://", "", text).split("/")[0]
    return text.split(".")[0] if "." in text else text


def slug_problem(slug: str) -> Optional[str]:
    """Why an address can't be used (Spaceport's rules), or None."""
    if not SLUG_RE.match(slug):
        return "An address is 1 to 32 letters, digits and dashes (not at the start or end)."
    if slug in RESERVED:
        return f"`{slug}` is reserved. Pick another address."
    return None


def normalize_rsi(text: str) -> Tuple[Optional[str], Optional[str]]:
    """(the org's RSI page, a problem): a page link or the org's SID. Empty is fine: (None, None)."""
    text = (text or "").strip()
    if not text:
        return None, None
    m = RSI_ORG_RE.match(text)
    sid = m.group(1) if m else (text if RSI_SID_RE.match(text) else None)
    if sid is None:
        return None, "The RSI org page is a link like https://robertsspaceindustries.com/orgs/YOURSID, or the SID."
    return f"https://robertsspaceindustries.com/orgs/{sid.upper()}", None


def clean_line(text: str, limit: int) -> str:
    return " ".join((text or "").split())[:limit]


class SpaceportError(Exception):
    """A provisioning request that failed: `status` (0 when Spaceport couldn't be reached) and a sentence."""

    def __init__(self, status: int, text: str):
        super().__init__(text)
        self.status, self.text = status, text


def org_gone(error: SpaceportError) -> bool:
    """Does Spaceport say it has no such org? Its other 404s mean provisioning is off, or it's an older version."""
    return error.status == 404 and error.text == "No such org."


class SpaceportClient:
    def __init__(self, url: str, key: str):
        self.url, self.key = (url or DEFAULT_SPACEPORT_URL).rstrip("/"), key

    async def _call(self, method: str, path: str, *, params=None, json=None, ok_statuses=(200, 202)):
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=API_TIMEOUT)) as session:
                async with session.request(method, self.url + path, params=params, json=json,
                                           headers={"Authorization": f"Bearer {self.key}"}) as resp:
                    try:
                        data = await resp.json(content_type=None)
                    except ValueError:
                        data = None
                    data = data if isinstance(data, dict) else {}
                    if resp.status in ok_statuses:
                        return resp.status, data
                    error = data.get("error") or f"Spaceport answered {resp.status}."
                    if resp.status == 401:
                        error = "Spaceport refused the provisioning key."
                    elif resp.status == 404 and path.startswith("/api/provision/check"):
                        error = "Provisioning is off in Spaceport (spaceport provision-key)."
                    raise SpaceportError(resp.status, error)
        except SpaceportError:
            raise
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            raise SpaceportError(0, "I couldn't reach Spaceport.") from e

    async def check(self, slug: str) -> dict:
        return (await self._call("GET", "/api/provision/check", params={"slug": slug}))[1]

    async def create(self, slug: str, name: str, note: str) -> dict:
        return (await self._call("POST", "/api/provision/orgs", json={"slug": slug, "name": name, "note": note}))[1]

    async def status(self, slug: str) -> dict:
        return (await self._call("GET", f"/api/provision/orgs/{slug}"))[1]

    async def orgs(self) -> Optional[List[dict]]:
        """Every org on Spaceport, also those made by hand: slug, name, url, state, mine (made through this API).
        None when Spaceport is older than 0.10.0 and can't say."""
        try:
            return (await self._call("GET", "/api/provision/orgs"))[1].get("orgs") or []
        except SpaceportError as e:
            if e.status == 404:
                return None
            raise

    async def switch(self, slug: str, what: str, note: str, **more) -> dict:
        """Ask for a `pause`, `resume`, `restart`, `update` or `channel`. It's done when status() stops saying
        `switching`."""
        try:
            return (await self._call("POST", f"/api/provision/orgs/{slug}/{what}", json={"note": note, **more}))[1]
        except SpaceportError as e:
            if e.status == 404 and e.text == "Not found.":   # no such route
                raise SpaceportError(501, "Spaceport needs version 0.9.0 to turn hubs off and on. Update it first."
                                     if what in ("pause", "resume") else
                                     "Spaceport needs version 0.11.0 for that. Update it first.")
            if e.status == 403:
                raise SpaceportError(403, "It was added by hand on Spaceport, so I can't: let me manage it there "
                                          "first (the hub's Settings).")
            raise


# ==========================================
#              THE STAFF CARD
# ==========================================

def request_blocks(req: dict, domain: str, member, joined_at=None) -> List[str]:
    """The staff card's body: the address, who asked, the questions and answers, and where it's at."""
    address = f"{req['slug']}.{domain}"
    detail = [f"{req['size']} members" if req.get("size") else "", f"[RSI page](<{req['rsi']}>)" if req.get("rsi") else
              "No RSI page given"]
    blocks = [f"**{address}**\n-# " + " · ".join(p for p in detail if p)]
    # The name as text too: a mention shows as @unknown-user until the reader's Discord has loaded that member.
    asker = f"<@{req['user']}>"
    about = [asker] if req.get("who") else []
    created = getattr(member, "created_at", None)
    if created is not None:
        about.append(f"account made <t:{int(created.timestamp())}:R>")
    if joined_at is not None:
        about.append(f"joined the server <t:{int(joined_at.timestamp())}:R>")
    if req.get("earlier"):
        about.append(f"{req['earlier']} earlier {'request' if req['earlier'] == 1 else 'requests'}")
    blocks.append(f"**Asked by {req.get('who') or asker}**" + (f"\n-# {' · '.join(about)}" if about else ""))
    for qa in (req.get("qa") or [])[-4:]:
        answer = qa.get("a")
        blocks.append(f"**Q: {clean_line(qa['q'], 300)}**\n-# "
                      + (f"A: {clean_line(answer, 600)}" if answer else f"Asked by <@{qa['by']}>; waiting for an answer"))
    state = req.get("state")
    if state == "creating":
        blocks.append("⏳ **Creating the hub…**")
    elif state == "failed":
        blocks.append(f"❌ **Creating it failed**\n-# {clean_line(req.get('error') or 'Spaceport gave no reason.', 300)}")
    elif state == "approved":
        sent = {"dm": "setup link sent by DM", "thread": "setup link sent in a private thread"}.get(
            req.get("delivered"), "couldn't send the setup link: give it to them by hand (Show setup link)")
        blocks.append(f"✅ **Approved by <@{req['by']}>**\n-# {req.get('url') or address} · {sent}")
    elif state == "denied":
        blocks.append(f"**Denied by <@{req['by']}>**" + (f"\n-# {clean_line(req['reason'], 300)}" if req.get("reason") else ""))
    elif state == "cancelled":
        blocks.append("**Withdrawn**" + (f"\n-# {clean_line(req['reason'], 300)}" if req.get("reason") else ""))
    return blocks


# ==========================================
#               A HOSTED HUB
# ==========================================

LEAVE_HOURS = 24                  # from the owner leaving the server to the hub being turned off


def hours_text(hours: int) -> str:
    if hours % 24 == 0 and hours > 24:
        return f"{hours // 24} days"
    return "1 hour" if hours == 1 else f"{hours} hours"


def parse_leave(text: str):
    """When a hub is turned off after its owner leaves: hours (0: at once), None for never, or False if unreadable."""
    text = (text or "").strip().lower()
    if text in ("off", "never", "no"):
        return None
    if text in ("now", "at once", "immediately"):
        return 0
    m = re.fullmatch(r"(\d{1,3})\s*(h|hour|hours|d|day|days)?", text)
    if m is None:
        return False
    hours = int(m.group(1)) * (24 if (m.group(2) or "h").startswith("d") else 1)
    return hours if hours <= 30 * 24 else False


def version_name(tag: str) -> str:
    """1.6.0b1 the way Starglance writes it: 1.6.0 beta 1."""
    return re.sub(r"^(\d+\.\d+\.\d+)b(\d+)$", r"\1 beta \2", str(tag))


def is_beta(tag: Optional[str]) -> bool:
    return bool(re.match(r"^\d+\.\d+\.\d+b\d+$", str(tag or "")))


def version_text(live: Optional[dict]) -> str:
    """What a hub runs, from what Spaceport says about it ("" before Spaceport 0.11.0)."""
    if not (live or {}).get("tag"):
        return ""
    channel = ("Beta channel" if live.get("channel") == "beta" else "going back to Stable" if is_beta(live["tag"])
               else "Stable channel")
    out = f" · {version_name(live['update'])} is out" if live.get("update") else ""
    return f"Starglance {version_name(live['tag'])} · {channel}{out}"


BY_HAND = "Added by hand on Spaceport: open its Settings there to let me manage it."


def hub_blocks(hub: Optional[dict], slug: str, domain: str, present: bool, busy: Optional[str] = None,
               live: Optional[dict] = None) -> List[str]:
    """A hosted hub's card: where it is, whether it's on, what it runs (`live`, from Spaceport), who's responsible,
    and what happens if they left. `hub` is None for one on Spaceport that nobody is responsible for (then no `live`
    means it was added there by hand)."""
    if hub is None:
        detail = BY_HAND if live is None else " · ".join(
            p for p in ("Off" if live.get("state") == "paused" else "On", version_text(live)) if p)
        return [f"**{slug}.{domain}**\n-# {detail}", "**No owner yet**\n-# Set one so there's someone to reach"] + (
            [f"⏳ **{busy}**"] if busy else [])
    at = lambda ms, style="R": f"<t:{int(ms) // 1000}:{style}>"  # noqa: E731
    on = hub.get("state") != "off"
    if hub.get("missing"):
        detail = "Not on Spaceport any more"
    elif on:
        detail = "On"
    else:
        detail = "Off" + (f" since {at(hub['off_since'], 'f')}" if hub.get("off_since") else "")
        if hub.get("reason"):
            detail += f" · {clean_line(hub['reason'], 300)}"
    if version_text(live) and not hub.get("missing"):
        detail += f" · {version_text(live)}"
    blocks = [f"**{slug}.{domain}**\n-# {detail}"]
    where = "in the server" if present else (f"left the server {at(hub['left'])}" if hub.get("left")
                                             else "not in the server")
    blocks.append(f"**Owner: {hub.get('who') or hub['user']}**\n-# <@{hub['user']}> · {where}")
    if busy:
        blocks.append(f"⏳ **{busy}**")
    elif hub.get("missing"):
        return blocks   # nothing to turn off or on
    elif hub.get("error"):
        again = f" Trying again {at(hub['off_at'])}." if hub.get("off_at") else ""
        blocks.append(f"❌ **That didn't work**\n-# {clean_line(hub['error'], 300)}{again}")
    elif on and hub.get("left") and hub.get("off_at"):
        blocks.append(f"⚠️ **Turns off {at(hub['off_at'])}**\n-# Unless they come back, or someone else takes it over")
    elif on and hub.get("left"):
        blocks.append("**Staying on without its owner**\n-# Change the owner so there's someone to reach")
    if hub.get("hand"):
        blocks.append(f"-# {BY_HAND}")
    return blocks

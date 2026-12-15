"""
Starglance hub link: a client for a hub's integration API (Starglance's docs/HUB_API.md) and the pure helpers that
turn its answers into Discord cards, rows and plain text. The cog (starglance.py) does the Discord side: settings,
following the event stream, op cards and pings.

API summary (v1; fields may be added, never removed): `GET /api/health` (no key), `GET /api/v1/fleet` (read: the
roster of members with a linked PC, wings, ranks), `GET /api/v1/ops` (read: posted, live and recent ops, whole),
`GET /api/v1/events?since=&limit=` (read: history, oldest first), the `/api/v1/events/stream` WebSocket (read), and
`POST /api/v1/invites` (invites scope: member invites only). Ops events have `member: null` and the op's summary as
`data.op`, with `data.op.url` opening it on the fleet page.
"""

import re
import time
from typing import Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit

import aiohttp
import discord

API_TIMEOUT = 15
# Hub members who signed in with Discord (and have their own avatar) carry their Discord ID in the avatar URL.
AVATAR_ID = re.compile(r"^https://cdn\.discordapp\.com/avatars/(\d{15,22})/")
OP_KINDS = {"event_scheduled", "op_invited", "op_command", "op_join_request", "event_starting", "op_slots_open",
            "event_started", "op_objective", "op_phase", "op_ready_check", "event_ended", "event_cancelled"}
ALERT_KINDS = {"incapacitated": "🚑", "ship_lost": "💥"}
OP_KIND_NAMES = {"cargo": "Cargo", "mining": "Mining", "salvage": "Salvage", "bounty": "Bounty hunting",
                 "combat": "Combat", "rescue": "Rescue", "training": "Training", "social": "Social"}
PRESENCE_ORDER = {"live": 0, "idle": 1, "stale": 2}
ROLE_NAMES = {"pilot": "pilot", "copilot": "co-pilot", "gunner": "gunner", "crew": "crew"}


def now_ms() -> int:
    return int(time.time() * 1000)


def stamp(ms: Optional[int], style: str = "f") -> str:
    """A Discord timestamp from the hub's milliseconds."""
    return f"<t:{int(ms // 1000)}:{style}>" if ms else ""


def normalize_url(url: str) -> Optional[str]:
    """A hub's base address: https (or http for this machine), no path, query or fragment. None if it isn't one."""
    url = (url or "").strip()
    if "://" not in url:
        url = "https://" + url
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if not host or "." not in host and host != "localhost":
        return None
    local = host in ("localhost", "127.0.0.1") or host.startswith("172.") or host.startswith("10.")
    if parts.scheme not in ("https", "http") or parts.scheme == "http" and not local:
        return None
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{host}{port}"


def mask_key(key: str) -> str:
    return f"{key[:4]}…{key[-4:]}" if key and len(key) > 10 else "set"


# ==========================================
#       NOTICES (what's announced, and when)
# ==========================================

# The defaults announce everything, at once. A server's own choices are laid over them.
NOTICES = {"cards": True, "reminder": True, "start": True, "downed": True, "lost": True,
           "card_when": "posted", "alert_when": "any", "quiet": None}   # quiet: [from, to] in minutes of the day
CARD_WHEN = {"posted": ("As soon as it's posted", None), "day": ("A day before it starts", 24 * 3_600_000),
             "hour": ("An hour before it starts", 3_600_000)}
ALERT_WHEN = {"any": "Any time", "ops": "Only while an op is running", "crew": "Only for people in a running op"}
ALERT_SWITCH = {"incapacitated": "downed", "ship_lost": "lost"}
CLOCK_RE = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$", re.I)


def parse_clock(text: str) -> Optional[int]:
    """A time of day in minutes: 11pm, 8:30 am, 23:00, 7. None if it isn't one."""
    m = CLOCK_RE.match((text or "").strip())
    if not m:
        return None
    hour, minute, half = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
    if half:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if half == "pm" else 0)
    return hour * 60 + minute if hour < 24 and minute < 60 else None


def clock_text(minutes: int) -> str:
    hour, minute = divmod(minutes, 60)
    return f"{hour % 12 or 12}" + (f":{minute:02d}" if minute else "") + (" AM" if hour < 12 else " PM")


def in_quiet(quiet: Optional[list], minute: int) -> bool:
    """Whether a minute of the day falls in the quiet hours (which may run past midnight)."""
    if not quiet:
        return False
    start, end = quiet
    return start <= minute < end if start <= end else minute >= start or minute < end


def card_due(op: dict, when: str, now: int) -> bool:
    """Whether an op's card should be up yet: always once it's live, else within the chosen time of its start."""
    lead = CARD_WHEN.get(when, CARD_WHEN["posted"])[1]
    return lead is None or op.get("state") == "live" or not op.get("starts_at") or op["starts_at"] - now <= lead


def in_op(op: dict, mid: str) -> bool:
    """Whether a member is part of an op: its commander or deputy, or signed up (unless they can't come)."""
    return mid in (op.get("commander"), op.get("deputy")) or any(
        s.get("member") == mid and s.get("answer") != "cant" for s in op.get("signups") or [])


# ==========================================
#                 THE CLIENT
# ==========================================

class HubError(Exception):
    """A request that failed: `status` (0 when the hub couldn't be reached) and a sentence for people."""

    def __init__(self, status: int, text: str):
        super().__init__(text)
        self.status, self.text = status, text


class HubClient:
    def __init__(self, url: str, key: str):
        self.url, self.key = url.rstrip("/"), key
        self._session: Optional[aiohttp.ClientSession] = None
        self._stream_session: Optional[aiohttp.ClientSession] = None

    def session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
                headers={"Authorization": f"Bearer {self.key}", "User-Agent": "ButlerBot-Starglance"})
        return self._session

    async def close(self):
        for session in (self._session, self._stream_session):
            if session is not None and not session.closed:
                await session.close()

    async def _request(self, method: str, path: str, *, params=None, json=None):
        try:
            async with self.session().request(method, self.url + path, params=params, json=json) as resp:
                try:
                    data = await resp.json(content_type=None)
                except ValueError:
                    data = None
                if resp.status == 401:
                    raise HubError(401, "The hub doesn't know this API key. It may have been deleted.")
                if resp.status == 403:
                    error = (data or {}).get("error") if isinstance(data, dict) else None
                    raise HubError(403, f"The hub refused: {error}." if error else "The hub refused that.")
                if resp.status >= 400:
                    raise HubError(resp.status, f"The hub answered with an error ({resp.status}).")
                return data
        except HubError:
            raise
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            raise HubError(0, "I couldn't reach the hub.") from e

    async def health(self) -> dict:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=API_TIMEOUT)) as session:
            try:
                async with session.get(self.url + "/api/health") as resp:
                    data = await resp.json(content_type=None)
                    if resp.status >= 400 or not isinstance(data, dict) or not data.get("ok"):
                        raise HubError(resp.status, "That address doesn't answer like a Starglance hub.")
                    return data
            except HubError:
                raise
            except (aiohttp.ClientError, TimeoutError, ValueError) as e:
                raise HubError(0, "I couldn't reach a Starglance hub at that address.") from e

    async def fleet(self) -> dict:
        return await self._request("GET", "/api/v1/fleet") or {}

    async def ops(self) -> List[dict]:
        return list(await self._request("GET", "/api/v1/ops") or [])

    async def events(self, since: int, limit: int = 500) -> List[dict]:
        return list(await self._request("GET", "/api/v1/events", params={"since": since, "limit": limit}) or [])

    async def invite(self, note: str, uses: Optional[int] = 1, days: Optional[int] = 7) -> dict:
        return await self._request("POST", "/api/v1/invites", json={"uses": uses, "days": days, "note": note[:80]}) or {}

    def stream_url(self) -> str:
        return ("wss://" + self.url[len("https://"):] if self.url.startswith("https://")
                else "ws://" + self.url[len("http://"):]) + "/api/v1/events/stream"

    def connect_stream(self):
        """
        The event stream's WebSocket (an async context manager). The hub pings every 25 s. It has a session of its
        own, with no total timeout (that would cut a long-lived socket off).
        """
        if self._stream_session is None or self._stream_session.closed:
            self._stream_session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=None, sock_connect=API_TIMEOUT),
                headers={"Authorization": f"Bearer {self.key}", "User-Agent": "ButlerBot-Starglance"})
        return self._stream_session.ws_connect(self.stream_url(), heartbeat=30)


# ==========================================
#          WHO'S WHO (hub ↔ Discord)
# ==========================================

def discord_links(members: Iterable[dict], manual: Dict[str, str], guild_members=()) -> Dict[str, int]:
    """
    {hub member id: Discord user id}: from avatars (members who signed in with Discord), then names that match one
    Discord member exactly, then links people made themselves (`[p]fleet link`), which win.
    """
    links: Dict[str, int] = {}
    names: Dict[str, List[int]] = {}
    for m in guild_members:
        for n in {getattr(m, "display_name", ""), getattr(m, "name", "")}:
            if n:
                names.setdefault(n.lower(), []).append(m.id)
    for m in members:
        mid = m.get("id")
        if not mid:
            continue
        found = AVATAR_ID.match(m.get("avatar") or "")
        if found:
            links[mid] = int(found.group(1))
            continue
        same = list(dict.fromkeys(names.get((m.get("name") or "").lower(), [])))
        if len(same) == 1:
            links[mid] = same[0]
    for uid, mid in manual.items():
        links[mid] = int(uid)
    return links


def who(mid: Optional[str], name: Optional[str], links: Dict[str, int], bold: bool = True) -> str:
    """A member as a mention (when linked; cards never ping) or their hub name (bold, unless it's inside bold)."""
    if mid and mid in links:
        return f"<@{links[mid]}>"
    name = discord.utils.escape_markdown(name or "someone")
    return f"**{name}**" if bold else name


def op_people(op: dict) -> List[dict]:
    """Everyone an op names, as {id, name}: its signups and invitations (the roster only has members with a PC)."""
    people = [{"id": s.get("member"), "name": s.get("name")} for s in op.get("signups") or []]
    people += [{"id": i.get("member"), "name": i.get("name")} for i in op.get("invited") or []]
    commander = (op.get("summary") or {}).get("commander")
    if op.get("commander") and commander:
        people.append({"id": op["commander"], "name": commander})
    return [p for p in people if p["id"]]


# ==========================================
#                 THE FLEET
# ==========================================

def wing_names(fleet: dict) -> Dict[int, str]:
    return {w.get("id"): w.get("name") or w.get("tag") or "a wing" for w in fleet.get("wings") or []}


def online(fleet: dict) -> List[dict]:
    """Members not offline, in game first, then by name."""
    members = [m for m in fleet.get("members") or [] if m.get("presence") in PRESENCE_ORDER]
    return sorted(members, key=lambda m: (PRESENCE_ORDER[m["presence"]], (m.get("name") or "").lower()))


def member_detail(m: dict, wings: Dict[int, str]) -> str:
    """What someone's doing, in one line: ship and seat, where, mission, wing."""
    parts = []
    ship = m.get("ship")
    if m.get("presence") == "idle":
        parts.append("Starglance on, not in game")
    elif m.get("presence") == "stale":
        parts.append("not heard from lately")
    if ship:
        seat = ROLE_NAMES.get(m.get("role") or "")
        state = " in quantum" if ship.get("quantum") else (" landed" if ship.get("landed") else "")
        parts.append(f"{ship.get('model') or 'a ship'}" + (f" ({seat})" if seat else "") + state)
    elif m.get("presence") == "live":
        parts.append({"on_foot": "on foot", "eva": "in EVA"}.get(m.get("locomotion"), "in game"))
    loc = m.get("location") or {}
    route = loc.get("route") or {}
    if route.get("destination"):
        parts.append(f"heading to {route['destination']}")
    elif loc.get("jurisdiction"):
        parts.append(loc["jurisdiction"])
    mission = (m.get("mission") or {}).get("title")
    if mission:
        parts.append(mission)
    if m.get("wing") in wings:
        parts.append(f"{wings[m['wing']]} wing")
    if m.get("channel") and m.get("channel") != "LIVE":
        parts.append(m["channel"])
    text = " · ".join(p for p in parts if p)
    return text[:1].upper() + text[1:] if text else ""


def fleet_rows(fleet: dict, links: Dict[str, int]) -> List[Tuple[str, Optional[str]]]:
    wings = wing_names(fleet)
    rows = []
    for m in online(fleet):
        marker = " 🟢" if m.get("presence") == "live" else ""
        rows.append((who(m.get("id"), m.get("name"), links) + marker, member_detail(m, wings) or None))
    return rows


def fleet_header(fleet: dict) -> str:
    members = online(fleet)
    live = sum(1 for m in members if m.get("presence") == "live")
    if not members:
        return f"**Nobody's on** in {fleet.get('org') or 'the fleet'} right now."
    return (f"**{len(members)} on** · {live} in game" if live != len(members) else f"**{live} in game**")


def fleet_text(fleet: dict, search: str = "") -> str:
    """The roster as plain text, for the AI chat."""
    wings = wing_names(fleet)
    search = search.strip().lower()
    members = fleet.get("members") or []
    if search:
        members = [m for m in members if search in (m.get("name") or "").lower()
                   or search in (m.get("handle") or "").lower()]
        if not members:
            return f"No fleet member is called {search!r}."
    else:
        members = online(fleet)
        if not members:
            return f"Nobody in {fleet.get('org') or 'the fleet'} is on right now."
    lines = [f"{fleet.get('org') or 'The fleet'}: {len(online(fleet))} on now."]
    for m in members:
        detail = member_detail(m, wings)
        seen = f", last seen {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(m['last_seen'] / 1000))}" \
            if m.get("presence") in ("stale", "offline") and m.get("last_seen") else ""
        lines.append(f"- {m.get('name')} ({m.get('presence')}{seen})" + (f": {detail}" if detail else ""))
    return "\n".join(lines)


# ==========================================
#                   OPS
# ==========================================

def open_places(op: dict) -> List[Tuple[str, str, int]]:
    """(team, role, how many places are open) for each slot with room, from its count and who's going."""
    teams = {w.get("id"): w.get("name") or w.get("tag") or "a team" for w in op.get("wings") or []}
    going: Dict[int, int] = {}
    for s in op.get("signups") or []:
        if s.get("answer") == "going" and s.get("slot") is not None and not s.get("waitlist"):
            going[s["slot"]] = going.get(s["slot"], 0) + 1
    out = []
    for slot in op.get("slots") or []:
        left = (slot.get("count") or 0) - going.get(slot.get("id"), 0)
        if left > 0:
            out.append((teams.get(slot.get("wing"), "the op"), slot.get("role") or "a place", left))
    return out


def signed_up(op: dict, answer: str = "going") -> List[dict]:
    return [s for s in op.get("signups") or [] if s.get("answer") == answer]


def fmt_minutes(minutes: Optional[int]) -> str:
    if not minutes:
        return ""
    h, m = divmod(int(minutes), 60)
    return f"{h} h {m} min" if h and m else (f"{h} h" if h else f"{m} min")


def op_totals(totals: dict) -> str:
    if not totals:
        return ""
    parts = []
    if totals.get("flew"):
        parts.append(f"{totals['flew']} flew")
    if totals.get("objectives_of"):
        parts.append(f"{totals.get('objectives') or 0}/{totals['objectives_of']} objectives")
    for key, one, many in (("kills", "kill", "kills"), ("lost", "ship lost", "ships lost"),
                           ("downed", "downed", "downed"), ("contracts", "contract", "contracts")):
        n = totals.get(key) or 0
        if n:
            parts.append(f"{n} {one if n == 1 else many}")
    if totals.get("earned"):
        parts.append(f"{int(totals['earned']):,} aUEC")
    return " · ".join(parts)


def op_url(op: dict) -> str:
    return (op.get("summary") or {}).get("url") or op.get("url") or ""


def op_blocks(op: dict, links: Dict[str, int], names: Dict[str, str]) -> List[str]:
    """The op card's body: when, who leads, who's going, open places, the notes, and how it went."""
    from_ = lambda mid: who(mid, names.get(mid) or (op.get("summary") or {}).get("commander"), links,  # noqa: E731
                            bold=False)
    state = op.get("state") or "posted"
    blocks = []
    starts = op.get("starts_at")
    where = " · ".join(p for p in (stamp(starts, "R") if state == "posted" else "",
                                   fmt_minutes(op.get("length_min")), op.get("meeting"), op.get("region")) if p)
    blocks.append(f"**{stamp(starts, 'F') or 'No start time'}**" + (f"\n-# {where}" if where else ""))
    lead = from_(op.get("commander")) if op.get("commander") else "No commander yet"
    deputy = who(op["deputy"], names.get(op["deputy"]), links, bold=False) if op.get("deputy") else ""
    kind = OP_KIND_NAMES.get(op.get("kind") or "", "")
    blocks.append(f"**Led by {lead}**" if op.get("commander") else f"**{lead}**")
    extra = " · ".join(p for p in (f"Deputy {deputy}" if deputy else "", kind) if p)
    if extra:
        blocks[-1] += f"\n-# {extra}"
    going, maybe = signed_up(op, "going"), signed_up(op, "maybe")
    if state in ("posted", "live"):
        people = ", ".join(who(s.get("member"), s.get("name"), links) for s in going[:25])
        if len(going) > 25:
            people += f" and {len(going) - 25} more"
        head = f"**{len(going)} going**" + (f" · {len(maybe)} maybe" if maybe else "") if going or maybe \
            else "**Nobody's signed up yet**"
        blocks.append(head + (f"\n-# {people}" if people else ""))
        places = open_places(op)
        if places:
            total = sum(n for _, _, n in places)
            listing = " · ".join(f"{team}: {role}" + (f" ×{n}" if n > 1 else "") for team, role, n in places[:8])
            blocks.append(f"**{total} {'place' if total == 1 else 'places'} open**\n-# {listing}")
    if state == "live":
        phase = "Under way" if op.get("phase") == "running" else "Forming up"
        blocks.append(f"**{phase}**")
    elif state == "ended":
        report = op.get("report") or {}
        minutes = report.get("minutes")
        totals = op_totals(report.get("totals") or {})
        blocks.append(f"**Ended{' after ' + fmt_minutes(minutes) if minutes else ''}**" + (f"\n-# {totals}" if totals else ""))
    elif state == "cancelled":
        blocks.append("**Cancelled**")
    if op.get("notes") and state in ("posted", "live"):
        notes = str(op["notes"]).strip()
        blocks.append(notes if len(notes) <= 500 else notes[:500] + "…")
    return blocks


def op_text(op: dict, names: Dict[str, str]) -> str:
    """One op as plain text, for the AI chat."""
    going, maybe = signed_up(op, "going"), signed_up(op, "maybe")
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(op["starts_at"] / 1000)) if op.get("starts_at") else "no time"
    parts = [f"#{op.get('id')} {op.get('title')} [{op.get('state')}{', ' + op['phase'] if op.get('phase') else ''}]",
             f"starts {when}" + (f" (Discord: {stamp(op.get('starts_at'), 'F')})" if op.get("starts_at") else ""),
             OP_KIND_NAMES.get(op.get("kind") or "", ""), fmt_minutes(op.get("length_min")),
             f"meet at {op['meeting']}" if op.get("meeting") else "",
             f"commander {names.get(op.get('commander')) or (op.get('summary') or {}).get('commander') or '?'}",
             f"going: {', '.join(s.get('name') or '?' for s in going) or 'nobody'}",
             f"maybe: {', '.join(s.get('name') or '?' for s in maybe)}" if maybe else "",
             "open: " + "; ".join(f"{t} {r} x{n}" for t, r, n in open_places(op)) if open_places(op) else "",
             op_totals((op.get("report") or {}).get("totals") or {}), op_url(op)]
    return " · ".join(p for p in parts if p)

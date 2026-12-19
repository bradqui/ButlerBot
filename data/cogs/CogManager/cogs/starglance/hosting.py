"""
Starglance hosting requests: the client for Spaceport's provisioning API (its README, "Provisioning"), the checks a
request goes through, the starter hosting terms, and the staff card. The cog (starglance.py) does the Discord side:
the front-desk card, the request form, staff buttons, and delivering the setup link.

Spaceport's API (on its own Docker network, Bearer key): `GET /api/provision/check?slug=` (ok, reason, orgs, max,
full, domain), `POST /api/provision/orgs` {slug, name, note} (202; 409 while another action runs; 507 when full;
400 with a reason), `GET /api/provision/orgs/<slug>` (creating | failed + error | starting | ready, url, claimed,
link while nobody has used it).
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

DEFAULT_TERMS = """**Starglance hub hosting: terms** (a starting draft: staff, edit these with `[p]starglance hosting terms`)

1. **What you get.** Your org gets its own Starglance hub at its own address, run on our server. It's free, offered by volunteers, and comes with no promise of uptime or support hours.
2. **Who can ask.** One hub per Star Citizen org. Whoever asks becomes the hub's first admin and is responsible for it.
3. **Using it.** Keep it to Starglance and your org. Nothing illegal, hateful or harassing, and nothing that breaks Discord's, RSI's or CIG's rules.
4. **Your data.** The hub keeps what Starglance sends it (members' names, what they share from the game, ops and reports). We back it up and only look at it to keep the hub running or when the law requires it. We don't sell or share it.
5. **Inactive hubs.** A hub nobody has signed in to for 90 days may be removed after we've tried to reach its admins.
6. **Leaving.** Your admins can ask us to close the hub at any time (Admin → Settings on the hub). We can give you an export first, so you can run it yourselves.
7. **Removal.** We may suspend or remove a hub that breaks these terms. Where we can, we'll tell its admins first.
8. **Changes.** We may change these terms; we'll post the new version here before it applies."""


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
        blocks.append("**Withdrawn**")
    return blocks

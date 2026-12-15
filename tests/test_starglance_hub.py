"""
Starglance hub link: connecting a hub (checked first, key never shown), op cards from the event stream (posted,
redrawn as signups change, ended with the after-action totals, never posted when already finished), the pings
(the ops role 30 minutes before, the players at the start, never twice, never for old events), fleet alerts,
catching up after a reconnect, `fleet` / `ops` / `fleet link` / `fleet invite`, and the AI lookups. The hub is faked.
"""
import asyncio
import copy

from harness import FakeGuild, FakeInteraction, FakeMessage, TestBot, card_buttons, card_color, card_text, enable_dms, load

import discord   # (the harness puts the test libraries on the path)

sg_mod = load("starglance", "starglance")
hub = sg_mod.hublib
ui = sg_mod.ui
FakeMessage._state = None
results = []


def check(cond, label):
    results.append((bool(cond), label))
    if not cond:
        print("FAIL:", label)


NOW = hub.now_ms()
T = NOW + 3 * 3600 * 1000            # the op starts in three hours
ALEX_ID = 123456789012345678         # a Discord id long enough to be one


def make_fleet():
    return {"t": NOW, "org": "Example Org", "members": [
        {"id": "m_ace", "name": "Ace", "presence": "live", "wing": 1, "role": "pilot",
         "avatar": f"https://cdn.discordapp.com/avatars/{ALEX_ID}/abc.png?size=64",
         "ship": {"model": "M80", "quantum": False, "landed": False},
         "location": {"jurisdiction": "Hurston Dynamics", "route": {"destination": "Bounty Beacon"}},
         "mission": {"title": "Combat Gauntlet"}, "channel": "LIVE"},
        {"id": "m_vale", "name": "Vale", "presence": "idle", "avatar": None, "channel": "LIVE"},
        {"id": "m_kes", "name": "Kestrel", "presence": "offline", "last_seen": NOW - 3_600_000},
    ], "wings": [{"id": 1, "name": "Blackjack", "members": [{"id": "m_ace", "name": "Ace"},
                                                           {"id": "m_tal", "name": "Talon"}]}]}


def make_op(oid=7, state="posted", **kw):
    summary = {"id": oid, "title": "Cargo night", "state": state, "starts_at": T, "commander": "Vale",
               "url": f"https://hub.example.org/#op={oid}"}
    op = {"id": oid, "title": "Cargo night", "kind": "cargo", "state": state, "phase": None, "starts_at": T,
          "length_min": 120, "meeting": "Seraphim Station", "region": "US", "notes": "Bring a big ship.",
          "commander": "m_vale", "deputy": None, "wings": [{"id": 1, "name": "Escort"}],
          "slots": [{"id": 4, "wing": 1, "role": "Fighter pilot", "count": 2}],
          "signups": [{"member": "m_ace", "name": "Ace", "slot": 4, "answer": "going"}], "summary": summary}
    op.update(kw)
    return op


def event(kind, op=None, t=None, member=None, **data):
    if op is not None:
        data["op"] = op["summary"]
    return {"member": member, "t": t or hub.now_ms(), "kind": kind, "data": data}


class FakeHub:
    def __init__(self):
        self.fleet_data, self.ops_data, self.events_data, self.invites = make_fleet(), [], [], []
        self.fail = self.invite_fail = None

    async def health(self):
        if self.fail:
            raise self.fail
        return {"ok": True}

    async def fleet(self):
        if self.fail:
            raise self.fail
        return copy.deepcopy(self.fleet_data)

    async def ops(self):
        return copy.deepcopy(self.ops_data)

    async def events(self, since, limit=500):
        return [e for e in self.events_data if e["t"] > since]

    async def invite(self, note, uses=1, days=7):
        if self.invite_fail:
            raise self.invite_fail
        self.invites.append(note)
        return {"url": "https://hub.example.org/join/abc123"}

    async def close(self):
        pass


async def main():
    # ================= pure helpers =================
    check(hub.normalize_url("myorg.example.org/") == "https://myorg.example.org"
          and hub.normalize_url("https://fleet.example.org/#op=7") == "https://fleet.example.org"
          and hub.normalize_url("http://127.0.0.1:8100") == "http://127.0.0.1:8100"
          and hub.normalize_url("http://fleet.example.org") is None and hub.normalize_url("not a url") is None,
          "hub addresses: https, or http only on this machine")
    check(hub.mask_key("ftk_abcdefghijklmnop") == "ftk_…mnop", hub.mask_key("ftk_abcdefghijklmnop"))
    guild = FakeGuild()
    guild.self_role = None
    brad = guild.add(1, "Brad", admin=True)
    alex = guild.add(ALEX_ID, "Alex")
    vale = guild.add(3, "Vale")
    guild.add(4, "Talon")
    guild.add(5, "Talon")
    fleet = make_fleet()
    fleet["members"].append({"id": "m_tal", "name": "Talon", "presence": "offline"})
    links = hub.discord_links(fleet["members"], {"99": "m_kes"}, guild.members)
    check(links == {"m_ace": ALEX_ID, "m_vale": 3, "m_kes": 99},
          f"avatar ids, unique same names, then self-links; two Talons: nobody: {links}")
    check(hub.who("m_ace", "Ace", links) == f"<@{ALEX_ID}>" and hub.who("m_x", "K*", links) == "**K\\*\\***"
          or hub.who("m_x", "K*", links) == "**K\\***", hub.who("m_x", "K*", links))
    rows = hub.fleet_rows(make_fleet(), links)
    check(rows[0] == (f"<@{ALEX_ID}> 🟢", "M80 (pilot) · heading to Bounty Beacon · Combat Gauntlet · Blackjack wing")
          and rows[1] == ("<@3>", "Starglance on, not in game") and len(rows) == 2,
          f"in game first, offline left out: {rows}")
    check(hub.fleet_header(make_fleet()) == "**2 on** · 1 in game", hub.fleet_header(make_fleet()))
    op = make_op()
    check(hub.open_places(op) == [("Escort", "Fighter pilot", 1)], hub.open_places(op))
    blocks = hub.op_blocks(op, links, {"m_vale": "Vale"})
    text = "\n".join(blocks)
    check(f"**<t:{T // 1000}:F>**\n-# <t:{T // 1000}:R> · 2 h · Seraphim Station · US" in text
          and "**Led by <@3>**\n-# Cargo" in text and f"**1 going**\n-# <@{ALEX_ID}>" in text
          and "**1 place open**\n-# Escort: Fighter pilot" in text and "Bring a big ship." in text, text)
    ended = make_op(state="ended", report={"minutes": 95, "totals": {"flew": 6, "objectives": 3, "objectives_of": 4,
                                                                      "kills": 4, "lost": 1, "earned": 120000}})
    text = "\n".join(hub.op_blocks(ended, links, {}))
    check("**Ended after 1 h 35 min**\n-# 6 flew · 3/4 objectives · 4 kills · 1 ship lost · 120,000 aUEC" in text
          and "going" not in text and "Bring" not in text, text)
    check("**Cancelled**" in "\n".join(hub.op_blocks(make_op(state="cancelled"), {}, {})), "cancelled")
    check(hub.op_people(op) == [{"id": "m_ace", "name": "Ace"}, {"id": "m_vale", "name": "Vale"}],
          "an op's people: signups, invitations and the commander (who may have no PC)")
    check("**Led by Vale**" in "\n".join(hub.op_blocks(op, {}, {})), "no bold inside bold")
    line = hub.op_text(op, {"m_vale": "Vale"})
    check(line.startswith("#7 Cargo night [posted]") and "commander Vale" in line and "going: Ace" in line
          and "open: Escort Fighter pilot x1" in line and "https://hub.example.org/#op=7" in line, line)

    # ================= connecting =================
    enable_dms()
    bot = TestBot(guild)
    sg = sg_mod.Starglance(bot)
    await bot.add_cog(sg)
    sg.refresh_loop.cancel()
    sg.ops_loop.cancel()
    fake = FakeHub()

    async def no_follow(gid):
        return
    sg._follow = no_follow
    sg_mod.hublib.HubClient = lambda url, key: fake
    await sg.set_ai(guild, True)
    check(sg.guide_tools(guild) and "starglance_fleet" not in [t["name"] for t in sg.guide_tools(guild)],
          "no fleet lookups before a hub is connected")
    check((await sg.connect_hub(guild, "not a url", "ftk_abcdefghijk")).startswith("❌ That isn't a hub address."),
          "bad address")
    check((await sg.connect_hub(guild, "fleet.example.org", "short")).startswith("❌ That isn't an API key."), "bad key")
    fake.fail = hub.HubError(401, "The hub doesn't know this API key. It may have been deleted.")
    line = await sg.connect_hub(guild, "fleet.example.org", "ftk_abcdefghijklmnop")
    check(line.startswith("❌ The hub doesn't know this API key.") and guild.id not in sg._hubs, line)
    fake.fail = None
    line = await sg.connect_hub(guild, "https://fleet.example.org/", "ftk_abcdefghijklmnop")
    conf = sg.config.guild(guild)
    check(line.startswith("✅ Connected to **Example Org**: 3 members with a linked PC.")
          and "`!starglance hub ops #channel`" in line and guild.id in sg._hubs, line)
    saved = await conf.hub()
    check(saved["url"] == "https://fleet.example.org" and saved["key"] == "ftk_abcdefghijklmnop"
          and await conf.hub_last_t() == NOW, "saved, and only events from now on count")
    card = card_text(await sg.settings_view(guild))
    check("**Hub** · Example Org · https://fleet.example.org · key ftk_…mnop" in card and "abcdefghijklmnop" not in card
          and "**Op cards** · Off" in card, card)

    # ================= op cards =================
    channel = guild.channel
    await conf.ops_channel.set(channel.id)
    helpers = discord.Object(55)
    helpers.mention = "<@&55>"
    guild.get_role = lambda rid: helpers if rid == 55 else None
    await conf.ops_role.set(55)
    fake.ops_data = [make_op()]
    await sg._hub_event(guild, event("event_scheduled", make_op()))
    card = channel.sent[-1]
    rec = (await conf.hub_ops())["7"]
    check(ui.is_card(card) and "### 🛰️ Cargo night" in card_text(card) and card_color(card) == ui.SUCCESS
          and rec["message_id"] == card.id and "Sign up on the fleet page" in card_text(card), card_text(card))
    link = card_buttons(card)[-1]
    check(link.url == "https://hub.example.org/#op=7" and link.label == "Open on the fleet page", "a link to the op")
    check(card.kw.get("allowed_mentions") is None or card.kw["allowed_mentions"].users is False,
          "the card itself pings nobody")
    sent = len(channel.sent)
    await sg._hub_event(guild, event("event_scheduled", make_op()))   # the same op again: no second card
    check(len(channel.sent) == sent, "one card per op")

    # signups change with no event: the poll redraws, and only when something changed
    edits = len(card.edits)
    await sg.ops_loop.coro(sg)
    check(len(card.edits) == edits, "nothing changed: no redraw")
    fake.ops_data[0]["signups"].append({"member": "m_vale", "name": "Vale", "slot": 4, "answer": "going"})
    await sg.ops_loop.coro(sg)
    check(len(card.edits) == edits + 1 and "**2 going**" in card_text(card) and "place open" not in card_text(card),
          card_text(card))

    # 30 minutes before: the role and the linked players going
    start_event = event("event_starting", fake.ops_data[0])
    await sg._hub_event(guild, start_event)
    ping = channel.sent[-1]
    check(ping.content.startswith(f"⏰ <@&55> <@{ALEX_ID}> <@3> **Cargo night** starts <t:{T // 1000}:R>: "
                                  f"https://discord.com/channels/{guild.id}/{channel.id}/{card.id}"),
          ping.content)
    am = ping.kw["allowed_mentions"]
    check(am.roles == [helpers] and {u.id for u in am.users} == {ALEX_ID, 3} and am.everyone is False,
          "pings exactly the role and those players")
    sent = len(channel.sent)
    await sg._hub_event(guild, start_event)
    await sg._hub_event(guild, event("event_starting", fake.ops_data[0]))   # replayed with another time
    check(len(channel.sent) == sent, "never pinged twice")

    # an old event (caught up after a restart) updates the card but doesn't ping
    fake.ops_data.append(make_op(8, title="Mining run"))
    fake.ops_data[1]["summary"]["title"] = "Mining run"
    await sg._hub_event(guild, event("event_scheduled", fake.ops_data[1], t=NOW - 3_600_000))
    await sg._hub_event(guild, event("event_starting", fake.ops_data[1], t=NOW - 3_600_000 + 1))
    check("Mining run" in card_text(channel.sent[-1]) and not any(
        "Mining run** starts" in (m.content or "") for m in channel.sent), "late events never ping")

    # it starts: the players going are pinged (no role)
    fake.ops_data[0].update(state="live", phase="forming")
    await sg._hub_event(guild, event("event_started", fake.ops_data[0]))
    ping2 = channel.sent[-1]
    check(ping2.content.startswith(f"🚀 <@{ALEX_ID}> <@3> **Cargo night** is forming up:")
          and ping2.kw["allowed_mentions"].roles is False and "**Forming up**" in card_text(card),
          ping2.content)

    # it ends: the card shows the totals, the ping lines go
    fake.ops_data[0].update(state="ended", phase=None, report={"minutes": 95, "totals": {"flew": 2, "kills": 4}})
    await sg._hub_event(guild, event("event_ended", fake.ops_data[0], going=2, minutes=95))
    check("**Ended after 1 h 35 min**\n-# 2 flew · 4 kills" in card_text(card) and card_color(card) == ui.MUTED
          and ping.id in channel.deleted and ping2.id in channel.deleted, card_text(card))

    # a cancelled op that's gone from the hub's list: the event's summary is enough
    fake.ops_data = [o for o in fake.ops_data if o["id"] != 8]
    mining = next(m for m in channel.sent if "Mining run" in card_text(m))
    await sg._hub_event(guild, event("event_cancelled", make_op(8, title="Mining run") | {
        "summary": {"id": 8, "title": "Mining run", "state": "cancelled", "url": "https://hub.example.org/#op=8"}}))
    check("**Cancelled**" in card_text(mining) and card_color(mining) == ui.MUTED, card_text(mining))
    sent = len(channel.sent)
    await sg._hub_event(guild, event("event_cancelled", make_op(9)))
    check(len(channel.sent) == sent, "an op that ended before it had a card gets none")

    # ================= alerts =================
    alerts = type(channel)(guild, 501)
    guild.text_channels.append(alerts)
    await conf.alerts_channel.set(501)
    await sg._hub_event(guild, event("incapacitated", member="m_ace"))
    check(alerts.sent[-1].content == f"🚑 <@{ALEX_ID}> is down." and alerts.sent[-1].kw["allowed_mentions"] == ui.NO_PINGS,
          alerts.sent[-1].content)
    await sg._hub_event(guild, event("incapacitated", member="m_ace"))
    check(len(alerts.sent) == 1, "the same alert at most every two minutes")
    await sg._hub_event(guild, event("ship_lost", member="m_kes", ship="Cutlass Black", by="a Vanguard"))
    check(alerts.sent[-1].content == "💥 **Kestrel** lost Cutlass Black to a Vanguard.", alerts.sent[-1].content)
    await sg._hub_event(guild, event("ship_lost", member="m_vale", t=NOW - 3_600_000, ship="Aurora"))
    check(len(alerts.sent) == 2, "old alerts aren't posted")
    await sg._hub_event(guild, event("warning_on", member="m_ace", light="hit"))
    check(len(alerts.sent) == 2, "other member events are left alone")

    # ================= notices: what's announced, and when =================
    check([hub.parse_clock(t) for t in ("11pm", "8:30 AM", "23:00", "12am", "12 pm", "25", "13pm", "x", "9:75")]
          == [1380, 510, 1380, 0, 720, None, None, None, None], "times of day")
    check([hub.in_quiet([1380, 480], m) for m in (1379, 1380, 0, 479, 480)] == [False, True, True, True, False]
          and hub.in_quiet([60, 120], 90) and not hub.in_quiet(None, 90), "quiet hours, past midnight too")
    check(await sg.notices(guild) == hub.NOTICES and "**Notices** · All" in card_text(await sg.settings_view(guild)),
          "everything is on until someone changes it")

    async def downed(mid="m_ace", kind="incapacitated"):
        """Whether an alert gets posted now."""
        sg._alerted.clear()
        before = len(alerts.sent)
        await sg._hub_event(guild, event(kind, member=mid, n=len(sg._hub_seen[guild.id])))
        return len(alerts.sent) > before

    await sg.set_notices(guild, downed=False)
    check(not await downed() and await downed(kind="ship_lost"), "each alert has its own switch")
    await sg.set_notices(guild, downed=True, alert_when="ops")
    fake.ops_data = []
    sg._live_ops.clear()
    check(not await downed(), "only during ops: none is running")
    fake.ops_data = [make_op(20, state="live")]
    sg._live_ops.clear()
    check(await downed("m_kes"), "an op is running: anyone's alert")
    await sg.set_notices(guild, alert_when="crew")
    check(not await downed("m_kes") and await downed("m_ace") and await downed("m_vale"),
          "only people in the op: signed up, or its commander")
    sg._live_ops.clear()
    real_ops, fake.ops = fake.ops, None

    async def broken():
        raise hub.HubError(0, "down")
    fake.ops = broken
    check(not await downed(), "can't tell whether an op is running: stays quiet")
    fake.ops = real_ops
    await sg.set_notices(guild, alert_when="any")

    minute = (hub.now_ms() // 60000) % 1440
    quiet = [(minute - 60) % 1440, (minute + 60) % 1440]
    await sg.set_notices(guild, quiet=quiet)
    check(not await downed(), "no alerts in quiet hours")
    sent = len(channel.sent)
    fake.ops_data = [make_op(21)]
    await sg._hub_event(guild, event("event_scheduled", make_op(21)))
    check(len(channel.sent) == sent and "21" not in await conf.hub_ops(), "a new op's card waits for quiet hours to end")
    await sg.set_notices(guild, quiet=None)
    await sg.ops_loop.coro(sg)
    check("Cargo night" in card_text(channel.sent[-1]) and (await conf.hub_ops())["21"]["message_id"], "then it's posted")

    await sg.set_notices(guild, card_when="hour")   # the op starts in three hours
    sent = len(channel.sent)
    fake.ops_data = [make_op(22)]
    await sg._hub_event(guild, event("event_scheduled", make_op(22)))
    check(len(channel.sent) == sent, "cards an hour before: too early")
    fake.ops_data[0]["starts_at"] = hub.now_ms() + 50 * 60_000
    await sg.ops_loop.coro(sg)
    check(len(channel.sent) == sent + 1 and ui.is_card(channel.sent[-1]), "posted once it's within the hour")
    check(hub.card_due({"state": "live", "starts_at": NOW + 10 ** 9}, "hour", NOW), "a live op's card is always due")

    await sg.set_notices(guild, cards=False, card_when="posted")
    sent = len(channel.sent)
    fake.ops_data = [make_op(23)]
    await sg._hub_event(guild, event("event_scheduled", make_op(23)))
    await sg.ops_loop.coro(sg)
    check(len(channel.sent) == sent, "no op cards")
    await sg._hub_event(guild, event("event_starting", make_op(23)))
    check(channel.sent[-1].content.endswith(": https://hub.example.org/#op=23") and len(channel.sent) == sent + 1,
          f"the reminder links to the fleet page: {channel.sent[-1].content}")
    lone = channel.sent[-1].id
    await sg.set_notices(guild, start=False)
    fake.ops_data = [make_op(23, state="live")]
    await sg._hub_event(guild, event("event_started", make_op(23)))
    check(len(channel.sent) == sent + 1, "start pings off")
    fake.ops_data = [make_op(23, state="ended")]
    await sg._hub_event(guild, event("event_ended", make_op(23)))
    check(lone in channel.deleted and len(channel.sent) == sent + 1, "its reminder is still cleaned up")
    await sg.set_notices(guild, reminder=False)
    fake.ops_data = [make_op(24)]
    await sg._hub_event(guild, event("event_starting", make_op(24)))
    check(len(channel.sent) == sent + 1, "reminders off")

    # the menu
    ctx = await bot.get_context(FakeMessage(channel, "!starglance hub notices", author=brad))
    await sg.hub_notices.callback(sg, ctx)
    message = channel.sent[-1]
    menu = message.view
    text = card_text(menu)
    check("### 🛰️ Fleet notices" in text and "**Op cards** · Off" in text and "**Someone's downed** · On" in text
          and "**Quiet hours** · Off" in text and [b.label for b in card_buttons(menu)] == [
              "Turn on", "Turn on", "Turn on", "Turn off", "Turn off", "Set hours"], text)

    def click(member=brad):
        return FakeInteraction(bot, guild, member, channel, message=message)
    check(await menu.interaction_check(click()) and not await menu.interaction_check(click(alex)),
          "only the admin who opened it")
    await card_buttons(menu)[0].callback(click())
    check((await sg.notices(guild))["cards"] and "**Op cards** · On" in card_text(menu), "a switch saves and redraws")
    selects = [i for i in menu.walk_children() if isinstance(i, discord.ui.Select)]
    i = click()
    i.data = {"values": ["crew"]}
    await selects[1].callback(i)
    chosen = [o.value for s in menu.walk_children() if isinstance(s, discord.ui.Select) for o in s.options if o.default]
    check((await sg.notices(guild))["alert_when"] == "crew" and chosen == ["posted", "crew"], f"a choice: {chosen}")
    i = click()
    await card_buttons(menu)[-1].callback(i)
    check(isinstance(i.response.calls[-1][1], sg_mod.QuietModal), "Set hours opens a form")
    i = click()
    await menu.save_quiet(i, "late", "8am")
    check(i.response.calls[-1][1].startswith("❓ I need two different times") and (await sg.notices(guild))["quiet"] is None,
          "bad times change nothing")
    await menu.save_quiet(click(), "11pm", "8:30")
    check((await sg.notices(guild))["quiet"] == [1380, 510] and "**Quiet hours** · 11 PM to 8:30 AM (UTC)" in card_text(menu)
          and "games admin timezone" in card_text(menu), card_text(menu))
    check("**Notices** · Op cards, downed, ships lost · alerts only for people in a running op · quiet 11 PM to 8:30 AM"
          in card_text(await sg.settings_view(guild)), await sg.notices_summary(guild))
    await menu.save_quiet(click(), "", "")
    check((await sg.notices(guild))["quiet"] is None, "empty: no quiet hours")
    await conf.alerts_channel.set(None)
    await menu.load()
    check("Pick a channel first: `!starglance hub alerts #channel`" in card_text(menu)
          and card_buttons(menu)[3].disabled and not card_buttons(menu)[0].disabled, "no alerts channel: says so")
    await conf.notices.set({})

    # ================= catching up after a reconnect =================
    last = await conf.hub_last_t()
    fake.ops_data = [make_op(10, title="Bounty night")]
    fake.ops_data[0]["summary"]["title"] = "Bounty night"
    fake.events_data = [event("event_scheduled", fake.ops_data[0], t=last + 5), event("warning_on", t=last + 6)]
    await sg._catch_up(guild)
    check("Bounty night" in card_text(channel.sent[-1]) and await conf.hub_last_t() == last + 5,
          "missed events are caught up, and remembered")

    # ================= commands =================
    async def run(author, content):
        message = FakeMessage(channel, content, author=author)
        await bot.invoke(await bot.get_context(message))

    await run(alex, "!fleet")
    text = card_text(channel.sent[-1])
    check("### 🛰️ Example Org" in text and "**2 on** · 1 in game" in text and f"<@{ALEX_ID}> 🟢" in text
          and "Kestrel" not in text, text)
    await run(alex, "!ops")
    text = card_text(channel.sent[-1])
    check("[**Bounty night**](https://hub.example.org/#op=10)" in text and "1 going" in text, text)
    await run(vale, "!fleet link Kestrel")
    check(channel.sent[-1].content == "✅ You're **Kestrel** on the fleet now."
          and (await conf.hub_links())["3"] == "m_kes", channel.sent[-1].content)
    await run(vale, "!fleet link Nobody")
    check(channel.sent[-1].content.startswith("❓ There's no fleet member called **Nobody**."), channel.sent[-1].content)
    await run(vale, "!fleet unlink")
    check(channel.sent[-1].content == "✅ Forgotten." and "3" not in await conf.hub_links(), "unlinked")

    ctx = await bot.get_context(FakeMessage(channel, "!fleet invite", author=brad))
    await sg.fleet_invite.callback(sg, ctx, vale)
    check(vale.dms[-1].content.startswith("🛰️ Your invite to **Example Org**'s fleet on Starglance: "
                                          "https://hub.example.org/join/abc123")
          and channel.sent[-1].content == "✅ Sent **Vale** a fleet invite by DM."
          and "join/abc123" not in channel.sent[-1].content and fake.invites == ["Discord: Vale"], "invite by DM")
    vale.dms_closed = True
    await sg.fleet_invite.callback(sg, ctx, vale)
    check(brad.dms[-1].content.startswith("I couldn't DM **Vale**, so here's their invite to pass on:")
          and channel.sent[-1].content.startswith("⚠️ **Vale** has DMs closed"), "closed DMs: to the asker")
    fake.invite_fail = hub.HubError(403, "The hub refused: this key lacks the 'invites' scope.")
    await sg.fleet_invite.callback(sg, ctx, None)
    check(channel.sent[-1].content.startswith("❌ The hub refused: this key lacks the 'invites' scope.")
          and "needs the invites scope" in channel.sent[-1].content, channel.sent[-1].content)

    # ================= the AI chat =================
    names = [t["name"] for t in sg.guide_tools(guild)]
    check({"starglance_fleet", "starglance_ops"} <= set(names), names)
    lines = "\n".join(await sg.guide_prompt_lines(guild))
    check("connected to Example Org's Starglance hub" in lines and "Never share invite links" in lines, "prompt")
    who_on = await sg.guide_call_tool("starglance_fleet", {}, alex)
    check(who_on.startswith("Example Org: 2 on now.") and "- Ace (live): M80 (pilot)" in who_on
          and "Kestrel" not in who_on, who_on)
    one = await sg.guide_call_tool("starglance_fleet", {"member": "kest"}, alex)
    check("- Kestrel (offline, last seen" in one, one)
    ops_text = await sg.guide_call_tool("starglance_ops", {}, alex)
    check(ops_text.startswith("#10 Bounty night [posted]"), ops_text)
    await sg.set_ai(guild, False)
    check([t["name"] for t in sg.guide_tools(guild)] == ["starglance_fleet", "starglance_ops"]
          and "connected to Example Org" in "\n".join(await sg.guide_prompt_lines(guild)),
          "the fleet lookups work with docs knowledge off")

    # ================= disconnecting =================
    line = await sg.disconnect_hub(guild)
    check(line.startswith("✅ Disconnected from the hub.") and guild.id not in sg._hubs
          and await conf.hub() == {}, line)
    await run(alex, "!fleet")
    check(channel.sent[-1].content.startswith("❓ This server isn't connected to a Starglance hub."), "not connected")

    passed = sum(ok for ok, _ in results)
    print(f"{passed}/{len(results)} checks passed")


asyncio.run(main())

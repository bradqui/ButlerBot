"""
Looking after hosted hubs from Discord (Spaceport 0.11.0): the list's button beside each hub (Manage, Remove, Refresh),
restart, update and release channel on staff's card, also for hubs nobody owns, and the same for an owner's own hub
(`starglance myhub` and the front desk's My hub): who may press what, the wait between two, what's said when it fails,
and saved buttons beside a row, through discord.py's own handling. Spaceport is faked.
"""
import asyncio

from harness import (FakeChannel, FakeGuild, FakeInteraction, FakeMessage, TestBot, card_buttons, card_text,
                     enable_dms, load)

import discord   # (the harness puts the test libraries on the path)
from discord.components import _component_factory

sg_mod = load("starglance", "starglance")
host = sg_mod.hostlib
ui = sg_mod.ui
FakeMessage._state = None
results = []


def check(cond, label):
    results.append((bool(cond), label))
    if not cond:
        print("FAIL:", label)


class FakeSpaceport:
    """Spaceport 0.11.0: `hubs` is {address: status}. An action is `switching` for one status(), then done."""

    def __init__(self):
        self.hubs, self.hand, self.calls = {}, set(), []
        self.running, self.refuse, self.broken, self.off = {}, None, None, False

    def add(self, slug, name, **more):
        self.hubs[slug] = {"slug": slug, "name": name, "state": "ready", "url": f"https://{slug}.example.org",
                           "claimed": True, "link": None, "tag": "1.5.0", "channel": "stable", "update": None, **more}

    async def orgs(self):
        return [{"slug": s, "name": h["name"], "url": h["url"], "state": "healthy", "mine": s not in self.hand,
                 "tag": h["tag"], "channel": h["channel"], "update": h["update"]} for s, h in self.hubs.items()]

    async def check(self, slug):
        return {"orgs": len(self.hubs), "max": 650, "full": False}

    async def status(self, slug):
        if self.off:
            raise host.SpaceportError(0, "I couldn't reach Spaceport.")
        if slug not in self.hubs:
            raise host.SpaceportError(404, "No such org.")
        if slug in self.hand:
            raise host.SpaceportError(403, "That org wasn't made through provisioning.")
        if slug in self.running:
            self.running.pop(slug)()
            return {"slug": slug, "state": "switching"}
        return dict(self.hubs[slug])

    async def switch(self, slug, what, note, **more):
        self.calls.append((slug, what, note, more))
        if self.refuse:
            raise self.refuse
        hub = self.hubs[slug]

        def done():
            hub["last"] = {"ok": self.broken is None, "error": self.broken}
            if self.broken:
                return
            if what == "update":
                hub["tag"], hub["update"] = hub["update"], None
            elif what == "channel":
                hub["channel"] = more["channel"]
                hub["update"] = "1.6.0b1" if more["channel"] == "beta" and hub["tag"] == "1.5.0" else None
            elif what in ("pause", "resume"):
                hub["state"] = "paused" if what == "pause" else "ready"
        if what == "update" and not hub["update"]:
            return dict(hub)
        self.running[slug] = done
        return {"slug": slug, "state": "switching"}


async def main():
    enable_dms()
    guild = FakeGuild()
    guild.self_role = None
    brad = guild.add(1, "Brad", admin=True)
    alex, kim = guild.add(2, "Alex"), guild.add(3, "Kim")
    bot = TestBot(guild)
    sg = sg_mod.Starglance(bot)
    await bot.add_cog(sg)
    for loop in (sg.refresh_loop, sg.ops_loop, sg.hosting_loop):
        loop.cancel()
    sg_mod.PROVISION_POLL_SECONDS = 0
    fake = FakeSpaceport()

    async def spaceport():
        return fake
    sg.spaceport = spaceport
    desk, staff, chat = FakeChannel(guild, 600), FakeChannel(guild, 601), FakeChannel(guild, 602)
    guild.text_channels += [desk, staff, chat]
    conf = sg.config.guild(guild)
    ctx = await bot.get_context(FakeMessage(staff, "!starglance hosting", author=brad))
    await sg.hosting_setup.callback(sg, ctx, desk, staff)
    fake.add("alpha", "Alpha Wing", update="1.6.0")
    fake.add("bravo", "Bravo Org")
    fake.add("hand", "Handmade")
    fake.hand.add("hand")
    await sg.hosting_link.callback(sg, ctx, "alpha", alex)

    async def hub(slug="alpha"):
        return (await conf.hosted()).get(slug)

    def labels(target):
        return [b.label for b in card_buttons(target)]

    def button(view, label, nth=0):
        return [b for b in card_buttons(view) if b.label == label][nth]

    def act(msg, who=brad, where=staff, private=False):
        if msg is not None and private:
            msg.flags.ephemeral = True
        return FakeInteraction(bot, guild if where.guild else None, who, where, message=msg)

    async def press(action, msg, slug="alpha", **kw):
        i = act(msg, **kw)
        await sg.on_hub_button(i, action, guild.id, slug)
        return i

    # ================= the list =================
    await conf.hosted.set({**await conf.hosted(), "old": {"user": kim.id, "name": "Old Org", "who": "Kim (@kim)",
                                                          "at": 1, "state": "on"}})
    await sg.hosting_hubs.callback(sg, ctx)
    listed = staff.sent[-1]
    check(labels(listed) == ["Manage", "Manage", "Manage", "Remove", "Refresh"], str(labels(listed)))
    text = card_text(listed)
    check("· <@2> · Starglance 1.5.0 · Stable channel · 1.6.0 is out" in text
          and "**Old Org**\n-# old.starglance.app · Kim (@kim) · <@3> · not on Spaceport any more" in text, text)
    check(listed.view.timeout == 900, "its buttons expire")
    i = act(listed, kim)
    check(not await listed.view.interaction_check(i) and i.response.calls[-1][1].startswith("🔒"), "only staff")
    check(await listed.view.interaction_check(act(listed)), "staff may")
    i = act(listed)
    await button(listed, "Remove").callback(i)
    check(await hub("old") is None and labels(listed) == ["Manage", "Manage", "Manage", "Refresh"]
          and "Old Org" not in card_text(listed), "removed, and the list redrawn")
    await conf.hosted.set({**await conf.hosted(), "late": {"user": kim.id, "name": "Late Org", "at": 1, "state": "on"}})
    await button(listed, "Refresh").callback(act(listed))
    check("Late Org" in card_text(listed), "refreshed")
    fake.add("late", "Late Org")   # it's back by the time Remove is pressed
    i = act(listed)
    await button(listed, "Remove").callback(i)
    check(await hub("late") and "It's on Spaceport again" in i.followup.calls[-1][0] and "Remove" not in labels(listed),
          "one that's there stays")
    await sg._forget_hub(guild, "late")
    del fake.hubs["late"]

    # many hubs: the button beside a hub is that hub's, on every page
    for n in range(50):
        fake.add(f"org{n:02}", f"Org {n:02}")
    board = await sg.hubs_board(guild)
    await board.send(staff)   # (the harness checks it against Discord's limits)
    board.page = 3
    board.redraw()
    shown = board.pages[3]
    ids = [b.custom_id.rsplit(":", 1)[1] for b in card_buttons(board) if b.label == "Manage"]
    check(len(ids) == 8 and all(f"{slug}.starglance.app" in text for slug, text in zip(ids, shown)), f"{ids} {shown}")
    for n in range(50):
        del fake.hubs[f"org{n:02}"]

    # Manage: the hub's own card, privately
    await button(listed, "Refresh").callback(act(listed))
    i = act(listed)
    await button(listed, "Manage", 0).callback(i)   # alpha, by name
    card = FakeMessage(staff, view=i.followup.calls[-1][1]["view"])
    check(i.followup.calls[-1][1]["ephemeral"] and labels(card) ==
          ["Message owner", "Restart", "Update", "Release channel", "Turn off", "Change owner"], str(labels(card)))
    check("On · Starglance 1.5.0 · Stable channel · 1.6.0 is out" in card_text(card), card_text(card))

    # ================= staff: restart and update =================
    i = await press("restart", card, private=True)
    check("**Restart it now?**" in card_text(card) and labels(card) == ["Restart it", "Back"] and not fake.calls,
          "asks first")
    await press("back", card, private=True)
    check("Update" in labels(card), "and back")
    await press("update", card, private=True)
    check("**From 1.5.0 to 1.6.0?**" in card_text(card), card_text(card))
    seen = []
    real = sg._spaceport_do

    async def watched(*a, **k):
        seen.append((card_text(card), labels(card)))
        return await real(*a, **k)
    sg._spaceport_do = watched
    i = await press("doupdate", card, private=True)
    check("⏳ **Updating…**" in seen[0][0] and seen[0][1] == [], "says so while it runs, with nothing to press")
    check(fake.calls[-1] == ("alpha", "update", "Brad (@Brad)", {}) and "✅ Updated to 1.6.0." in card_text(card)
          and "Update" not in labels(card) and not sg._hub_busy, card_text(card))
    await press("restart", card, private=True)
    await press("dorestart", card, private=True)
    await press("dorestart", card, private=True)
    check(fake.calls[-1][1] == "restart" and len(fake.calls) == 3 and "✅ Restarted." in card_text(card),
          "staff don't wait between two")
    fake.broken = "Not all healthy: see spaceport logs <slug>."
    sent = len(staff.sent)
    await press("dorestart", card, private=True)
    check("❌ That didn't work: Not all healthy" in card_text(card) and len(staff.sent) == sent, card_text(card))
    fake.broken = None
    await press("dorestart", card, private=True)
    check("✅ Restarted." in card_text(card), "an earlier failure isn't this one's")

    # a hub nobody is responsible for
    view, problem = await sg.open_hub(guild, "bravo")
    card = await ui.send_card(staff, view)
    check(labels(card) == ["Restart", "Release channel", "Set owner"] and "**No owner yet**" in card_text(card)
          and "### 🛰️ Hosted hub: Bravo Org" in card_text(card), card_text(card))
    await press("dorestart", card, "bravo")
    check(fake.calls[-1][:2] == ("bravo", "restart") and "✅ Restarted." in card_text(card), card_text(card))
    i = await press("own", card, "bravo")
    picker = i.response.calls[-1][2]["view"]
    check("**Now: nobody**" in card_text(picker), card_text(picker))
    picker.pick._values = [alex]
    await picker._picked(act(None))
    check((await hub("bravo"))["user"] == alex.id and "**Owner: Alex" in card_text(card), card_text(card))
    i = await press("message", card, "nope")
    check(i.response.calls[-1][1].startswith("❓"), "other buttons need an owner")

    # added by hand: Spaceport won't let the bot touch it until someone says so there
    view, _ = await sg.open_hub(guild, "hand")
    check(labels(view) == ["Set owner"] and "open its Settings there to let me manage it" in card_text(view),
          card_text(view))
    await sg.hosting_link.callback(sg, ctx, "hand", kim)
    check((await hub("hand"))["hand"], "linked as one made by hand")
    check("myhub" not in kim.dms[-1].content and "If this is a mistake, press Reply." in kim.dms[-1].content,
          "nothing promised that can't be done yet")
    check("Restart or update it with `!starglance myhub`." in alex.dms[-1].content, alex.dms[-1].content)
    view = await sg.my_hubs(guild, kim)
    check("The hosting staff haven't let me manage this one yet" in card_text(view) and labels(view) == ["Ask the staff"],
          card_text(view))
    async with conf.hosted() as hosted:
        hosted["hand"]["user"] = brad.id
    check("open its Settings there to let me manage it. Then open this again" in card_text(await sg.my_hubs(guild, brad)),
          "an owner who's staff is told what to do")
    async with conf.hosted() as hosted:
        hosted["hand"]["user"] = kim.id
    view, _ = await sg.open_hub(guild, "hand")
    check(labels(view) == ["Message owner", "Change owner"], str(labels(view)))
    fake.hand.clear()
    view, _ = await sg.open_hub(guild, "hand")
    check(not (await hub("hand"))["hand"] and "Restart" in labels(view) and "Turn off" in labels(view), "let in")
    view, problem = await sg.open_hub(guild, "ghost")
    check(view is None and "isn't on Spaceport any more" in problem, str(problem))

    # ================= an owner's own hubs =================
    async def run(who, command="starglance myhub", where=chat):
        c = await bot.get_context(FakeMessage(where, f"!{command}", author=who))
        check(c.command is not None and await c.command.can_run(c, check_all_parents=True)
              if hasattr(c.command, "requires") else c.command is not None, f"{command} is for everyone")
        ticks = []
        c.tick = lambda: ticks.append(1) or asyncio.sleep(0)
        await c.command.callback(sg, c)
        return c
    group = sg_mod.Starglance.starglance
    check(not group.checks, "nothing on the group that would also stop members or DMs at myhub")
    check(all(c.checks for c in group.commands if c.name not in ("myhub", "refresh")), "the rest have their own")
    lee = guild.add(4, "Lee")
    for command in ("starglance myhub", "starglance"):
        await run(lee, command, lee.dm_channel)
        check(lee.dms[-1].content.startswith("❓ You don't have a hub hosted here."), "by DM, without one")
        await run(kim, command, kim.dm_channel)
        check("Your hub: Handmade" in card_text(kim.dms[-1]) and "Restart" in labels(kim.dms[-1]), "by DM, theirs")
    await run(lee)
    check(chat.sent[-1].content.startswith("❓ You don't have a hub hosted here."), chat.sent[-1].content)
    await run(lee, "starglance")
    check(chat.sent[-1].content.startswith("❓ You don't have a hub hosted here."), "no settings for members")
    await run(brad, "starglance")
    check("Starglance settings" in card_text(chat.sent[-1]), "admins get them")

    await run(kim)
    card = kim.dms[-1]
    check("### 🛰️ Your hub: Handmade" in card_text(card) and labels(card) ==
          ["Restart", "Release channel", "Ask the staff"], card_text(card))
    dm = {"who": kim, "where": kim.dm_channel}
    i = await press("mydorestart", card, "hand", who=alex)
    check(i.response.calls[-1][1].startswith("🔒"), "nobody else's")
    i = await press("dorestart", card, "hand", **dm)
    check(i.response.calls[-1][1].startswith("🔒 Only hosting staff"), "an owner isn't staff")
    await press("myrestart", card, "hand", **dm)
    check(labels(card) == ["Restart it", "Back"] and card_buttons(card)[0].custom_id ==
          f"sg:hub:mydorestart:{guild.id}:hand", "asks first")
    calls = len(fake.calls)
    await press("mydorestart", card, "hand", **dm)
    check(len(fake.calls) == calls + 1 and "✅ Restarted." in card_text(card) and "Your hub" in card_text(card)
          and "Staff only" not in card_text(card), card_text(card))
    i = await press("mydorestart", card, "hand", **dm)
    check(len(fake.calls) == calls + 1 and "You can again in 5 minutes." in i.response.calls[-1][1],
          str(i.response.calls[-1]))

    # its release channel
    await press("mychannel", card, "hand", **dm)
    check("**On Stable. Switch to Beta?**" in card_text(card) and labels(card) == ["Switch to Beta", "Back"],
          card_text(card))
    await press("mydobeta", card, "hand", **dm)
    check(fake.calls[-1] == ("hand", "channel", "Kim (@Kim)", {"channel": "beta", "by": "Kim (Discord)"})
          and "✅ On Beta now. Press Update to move to 1.6.0 beta 1." in card_text(card) and "Update" in labels(card),
          card_text(card))
    await press("mydoupdate", card, "hand", **dm)
    check("Starglance 1.6.0 beta 1 · Beta channel" in card_text(card), card_text(card))
    await press("mychannel", card, "hand", **dm)
    check("It stays on 1.6.0 beta 1 until a Stable release is newer." in card_text(card), card_text(card))
    sg._upkeep_at.clear()
    await press("mydostable", card, "hand", **dm)
    check("✅ Going back to Stable." in card_text(card) and "going back to Stable" in card_text(card), card_text(card))

    # when it goes wrong: staff hear of it, unless waiting fixes it, and an owner never reads about someone else's hub
    sg._upkeep_at.clear()
    fake.broken = "Not all healthy: see spaceport logs <slug>."
    sent = len(staff.sent)
    await press("mydorestart", card, "hand", **dm)
    check("❌ That didn't work. I told the hosting staff." in card_text(card) and "healthy" not in card_text(card)
          and "Kim (@Kim) tried to restart the hub **Handmade**, and it didn't work: Not all healthy" in
          staff.sent[-1].content, staff.sent[-1].content)
    fake.broken, sent = None, len(staff.sent)
    fake.refuse = host.SpaceportError(409, "Wait for “Restart alpha (the bot: Alex)” to finish.")
    sg_mod.SWITCH_BUSY_TRIES = 1
    await press("mydorestart", card, "hand", **dm)
    check("⏳ The hosting server is busy" in card_text(card) and "alpha" not in card_text(card)
          and len(staff.sent) == sent, card_text(card))
    fake.refuse = None
    await press("mydorestart", card, "hand", **dm)
    check("✅ Restarted." in card_text(card), "a try that failed doesn't count for the wait")
    fake.off = True
    sg._live.clear()
    await run(kim)
    check("I can't reach the hosting server right now." in card_text(kim.dms[-1])
          and labels(kim.dms[-1]) == ["Ask the staff"], card_text(kim.dms[-1]))
    fake.off = False

    # a message to the staff; turned off by them; gone
    i = await press("myask", card, "hand", **dm)
    await i.response.calls[-1][1].on_text(FakeInteraction(bot, None, kim, kim.dm_channel), "Can you rename it?")
    check("**Kim (@Kim)** wrote about the hub **Handmade** (`hand`):\n> Can you rename it?" in staff.sent[-1].content,
          staff.sent[-1].content)
    await sg.switch_hub(guild, "hand", False, reason="Maintenance")
    await press("myback", card, "hand", **dm)
    check("Off · Maintenance" in card_text(card) and labels(card) == ["Ask the staff"], card_text(card))
    calls = len(fake.calls)
    await press("myrestart", card, "hand", **dm)
    check(labels(card) == ["Ask the staff"] and len(fake.calls) == calls, "an old button can't turn it on")
    await sg.switch_hub(guild, "hand", True)
    guild.members.remove(kim)
    i = await press("myrestart", card, "hand", **dm)
    check(i.response.calls[-1][1].startswith("🔒"), "not after leaving the server")
    guild.members.append(kim)

    # several hubs: the list, one of them, and back; the front desk's button
    await run(alex)
    card = alex.dms[-1]
    check("### 🛰️ Your hubs" in card_text(card) and labels(card) == ["Manage", "Manage"], card_text(card))
    dm = {"who": alex, "where": alex.dm_channel}
    await press("myopen", card, "bravo", **dm)
    check("Your hub: Bravo Org" in card_text(card) and labels(card)[-1] == "All my hubs", str(labels(card)))
    await press("mylist", card, "bravo", **dm)
    check(labels(card) == ["Manage", "Manage"], "back to the list")
    check(labels(desk.sent[-1]) == ["Request a hub", "Read the terms", "My hub"], str(labels(desk.sent[-1])))
    i = act(desk.sent[-1], kim, desk)
    await sg.on_host_button(i, "mine", guild.id, None)
    check("Your hub: Handmade" in card_text(i.followup.calls[-1][1]["view"]) and i.followup.calls[-1][1]["ephemeral"],
          "at the front desk, privately")
    i = act(desk.sent[-1], lee, desk)
    await sg.on_host_button(i, "mine", guild.id, None)
    check(i.followup.calls[-1][0].startswith("❓ You don't have a hub"), "none")

    # a saved button beside a row, the way discord.py handles a press after a restart
    sent_view = await sg.my_hubs(guild, alex)

    class Sent:
        id, flags = 77, discord.MessageFlags()
        components = [_component_factory(c) for c in sent_view.to_components()]
    Sent.flags.components_v2 = True
    pressed = []

    async def on_hub_button(interaction, action, gid, slug):
        pressed.append((action, gid, slug))
    real_press, sg.on_hub_button = sg.on_hub_button, on_hub_button
    i = FakeInteraction(bot, None, alex, alex.dm_channel, message=Sent())
    i.data = {"custom_id": f"sg:hub:myopen:{guild.id}:bravo", "component_type": 2}
    bot._connection._view_store.dispatch_dynamic_items(2, i.data["custom_id"], i)
    for _ in range(5):
        await asyncio.sleep(0)
    sg.on_hub_button = real_press
    check(pressed == [("myopen", guild.id, "bravo")], f"the press arrives: {pressed}")

    # ================= when fleet alerts are posted =================
    async def alerts(*args):
        await sg.hub_alerts.callback(sg, ctx, *args)
        return staff.sent[-1].content
    check((await alerts(chat)).startswith(f"✅ Fleet alerts go to {chat.mention}: any time."), staff.sent[-1].content)
    check("only while an op is running." in await alerts(chat, "OPS")
          and (await sg.notices(guild))["alert_when"] == "ops", staff.sent[-1].content)
    check("only for people in a running op." in await alerts(None, "crew") and await conf.alerts_channel() == chat.id,
          "just when: the channel stays")
    check((await alerts(desk, "sometimes")).startswith("❓ Say when as") and await conf.alerts_channel() == chat.id,
          "nothing changed")
    check(await alerts() == "✅ Fleet alerts are off." and await conf.alerts_channel() is None, "off")
    check((await alerts(None, "ops")).startswith("❓ Pick a channel too."), staff.sent[-1].content)

    ok = sum(1 for r, _ in results if r)
    print(f"{ok}/{len(results)} checks passed")


asyncio.run(main())

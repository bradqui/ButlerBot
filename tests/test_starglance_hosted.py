"""
Starglance hosting after a hub is approved: the terms as a list (reading the old single text, the editor menu, the
add/edit/remove commands, importing a file), who's responsible for each hub, messages to them and their replies,
turning a hub off and on through Spaceport, and what happens when its owner leaves the server: the countdown, coming
back, someone else taking over, staff keeping it on, Spaceport refusing, and leaving while the bot was away.
Spaceport is faked.
"""
import asyncio

from harness import (FakeChannel, FakeGuild, FakeInteraction, FakeMessage, TestBot, card_buttons, card_color,
                     card_text, enable_dms, load)

import discord   # (the harness puts the test libraries on the path)

sg_mod = load("starglance", "starglance")
host = sg_mod.hostlib
ui = sg_mod.ui
FakeMessage._state = None
results = []

OLD_TERMS = """**Starglance hub hosting: terms** (a starting draft: staff, edit these with `!starglance hosting terms`)

1. **What you get.** Your org gets its own hub, run on our server.
2. **Who can ask.** One hub per org.
It's for real orgs.
3. Be nice."""


def check(cond, label):
    results.append((bool(cond), label))
    if not cond:
        print("FAIL:", label)


class Response:
    """What discord.py's exceptions want to read."""
    status, reason = 404, "Not Found"


class FakeSpaceport:
    def __init__(self):
        self.states = {"bravo": "ready", "echo": "ready"}
        self.by_hand = {"handmade"}
        self.calls, self.fail, self.busy, self.during = [], None, 0, None
        self.listed = None   # what the list of every org says (None: a Spaceport from before it could)

    async def orgs(self):
        return self.listed

    async def check(self, slug):
        return {"orgs": 2, "max": 650, "full": False, "domain": "example.org"}

    async def switch(self, slug, what, note):
        self.calls.append((slug, what, note))
        if self.busy:
            self.busy -= 1
            raise host.SpaceportError(409, "Wait for “Back up every org” to finish.")
        if self.fail:
            raise self.fail
        self.states[slug] = ("switching", "paused" if what == "pause" else "ready")
        return {"slug": slug, "state": "switching"}

    async def status(self, slug):
        if slug in self.by_hand:
            raise host.SpaceportError(403, "That org wasn't made through provisioning.")
        if slug not in self.states:
            raise host.SpaceportError(404, "No such org.")
        state = self.states[slug]
        if isinstance(state, tuple):
            self.states[slug] = state[1]
            if self.during:
                during, self.during = self.during, None
                await during()
            return {"slug": slug, "state": state[0]}
        return {"slug": slug, "name": slug.title() + " Org", "state": state, "url": f"https://{slug}.example.org",
                "claimed": True, "link": None}


def button(view, label):
    """A button in a view, by its label (a section's accessory included)."""
    return next(i for i in view.walk_children() if isinstance(i, discord.ui.Button) and i.label == label)


async def main():
    # ================= the terms as a list =================
    old = host.load_terms(OLD_TERMS)
    check([t["title"] for t in old["items"]] == ["What you get", "Who can ask", "", "Stay in our Discord server"]
          and old["items"][1]["text"] == "One hub per org.\nIt's for real orgs." and old["items"][2]["text"] == "Be nice."
          and old["intro"] == "", f"a text from before they were a list, with the server rule added: {old}")
    check(len(host.load_terms(OLD_TERMS + "\n4. Stay in the Starglance Discord.")["items"]) == 4,
          "not added when it says so already")
    default = host.load_terms(None)
    check(default["items"][2]["title"] == "Stay in our Discord server"
          and host.parse_terms(host.terms_markdown(default))["items"] == default["items"],
          "the starter draft has the rule, and reads back the same")
    check(host.parse_terms("Hello there.\n\n1) One\n2) Two")["intro"] == "Hello there."
          and len(host.parse_terms("First.\n\nSecond.")["items"]) == 2, "an intro; paragraphs without numbers")
    check(host.split_term("Backups: We keep them 14 days.") == {"title": "Backups", "text": "We keep them 14 days."}
          and host.split_term("No cheating. Or: else.")["title"] == "", "titles in typed terms")
    many = host.parse_terms("\n".join(f"{n}. Rule {n}" for n in range(1, 41)))["items"]
    check(len(many) == host.TERMS_COUNT_MAX and "Rule 40" in many[-1]["text"], "a long list loses nothing")
    check([host.parse_leave(t) for t in ("24h", "2 days", "now", "off", "soon", "90 days")] ==
          [24, 48, 0, None, False, False], "times for the leaving rule")

    # ================= setup =================
    enable_dms()
    guild = FakeGuild()
    guild.self_role = None
    brad = guild.add(1, "Brad", admin=True)
    alex = guild.add(2, "Alex")
    kim = guild.add(3, "Kim")
    gone_error = [discord.NotFound(Response(), "Unknown Member")]

    async def fetch_member(uid):
        raise gone_error[0]
    guild.fetch_member = fetch_member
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
    desk, staff = FakeChannel(guild, 600), FakeChannel(guild, 601)
    guild.text_channels += [desk, staff]
    helpers = discord.Object(77)
    helpers.mention = "<@&77>"
    guild.get_role = lambda rid: helpers if rid == 77 else None
    conf = sg.config.guild(guild)
    ctx = await bot.get_context(FakeMessage(staff, "!starglance hosting", author=brad))
    await sg.hosting_setup.callback(sg, ctx, desk, staff)
    await sg.hosting_role.callback(sg, ctx, helpers)
    desk_card = desk.sent[-1]
    check("stay in this server for as long as the hub is hosted" in card_text(desk_card), "the front desk says so")

    async def hub(slug="bravo"):
        return (await conf.hosted()).get(slug)

    # ================= the editor =================
    async with conf.hosting() as c:
        c["terms"] = OLD_TERMS
    await sg.hosting_terms.callback(sg, ctx)
    menu = staff.sent[-1]
    view = menu.kw["view"]
    text = card_text(menu)
    check("### 🛰️ Hosting terms" in text and "**1. What you get**\n-# Your org gets its own hub, run on our server."
          in text and "**3. Be nice.**" in text and "**4. Stay in our Discord server**" in text, text)

    def act(msg=menu, who=brad):
        return FakeInteraction(bot, guild, who, staff, message=msg)

    async def pick(n):
        i = act()
        i.data = {"values": [str(n)]}
        await next(x for x in view.walk_children() if isinstance(x, discord.ui.Select)).callback(i)

    async def submit(modal, title, body):
        modal.name._value, modal.text._value = title, body
        i = act()
        await modal.on_submit(i)
        return i
    i = act()
    await button(view, "Add a term").callback(i)
    await submit(i.response.calls[-1][1], "Backups.", "We keep them for 14 days.")
    terms = await sg.terms(guild)
    check(terms["items"][-1] == {"title": "Backups", "text": "We keep them for 14 days."} and len(terms["items"]) == 5
          and "✅ Saved." in card_text(menu) and "Hosting term 5 of 5" in card_text(menu), card_text(menu))
    await button(view, "Move up").callback(act())
    check([t["title"] for t in (await sg.terms(guild))["items"]][3:] == ["Backups", "Stay in our Discord server"]
          and "Hosting term 4 of 5" in card_text(menu), "moved up")
    i = act()
    await button(view, "Edit").callback(i)
    modal = i.response.calls[-1][1]
    check(modal.name.default == "Backups" and modal.text.default == "We keep them for 14 days.", "what's there is filled in")
    await submit(modal, "Backups", "We keep them for 30 days.")
    check((await sg.terms(guild))["items"][3]["text"] == "We keep them for 30 days.", "edited")
    i = act()
    await button(view, "Edit").callback(i)   # someone else edits it meanwhile
    await sg.terms_edit.callback(sg, ctx, 4, text="We keep them for a week.")
    check((await sg.terms(guild))["items"][3] == {"title": "Backups", "text": "We keep them for a week."}
          and staff.sent[-1].content == "✅ Changed term 4: Backups", "the command keeps the title")
    await submit(i.response.calls[-1][1], "Backups", "Overwritten?")
    check((await sg.terms(guild))["items"][3]["text"] == "We keep them for a week."
          and "⚠️ Someone else changed the terms just now" in card_text(menu), card_text(menu))
    await pick(2)
    await button(view, "Remove").callback(act())
    check("⚠️ Remove this term?" in card_text(menu) and len((await sg.terms(guild))["items"]) == 5, "asks first")
    await button(view, "Remove it").callback(act())
    check([t["title"] for t in (await sg.terms(guild))["items"]] ==
          ["What you get", "Who can ask", "Backups", "Stay in our Discord server"]
          and "### 🛰️ Hosting terms" in card_text(menu), "removed, back to the list")
    i = act()
    await button(view, "Edit the intro").callback(i)
    modal = i.response.calls[-1][1]
    modal.text._value = "Please read these."
    await modal.on_submit(act())
    i = act()
    await button(view, "Preview").callback(i)
    shown = i.response.calls[-1][1]
    check(shown.startswith("**Starglance hub hosting: terms**\n\nPlease read these.\n\n1. **What you get.** Your org")
          and "4. **Stay in our Discord server.** Whoever" in shown, shown)

    await button(view, "Close").callback(act())
    check(menu.id in staff.deleted and view.is_finished(), "Close takes the menu away")

    # commands: what the AI chat can run for staff
    await sg.terms_add.callback(sg, ctx, text="Size: One hub holds about 100 people.")
    check(staff.sent[-1].content == "✅ Added term 5: Size", staff.sent[-1].content)
    await sg.terms_remove.callback(sg, ctx, 9)
    check(staff.sent[-1].content.startswith("❓ There's no term 9: they go from 1 to 5."), staff.sent[-1].content)
    await sg.terms_remove.callback(sg, ctx, 5)
    check(staff.sent[-1].content.startswith("✅ Removed term 5: Size") and len((await sg.terms(guild))["items"]) == 4,
          staff.sent[-1].content)

    class File:
        filename = "terms.txt"

        def __init__(self, text):
            self.text = text

        async def read(self):
            return self.text.encode()
    ctx.message.attachments = [File("1. A: first\n2. " + "x" * 1600)]
    await sg.terms_import.callback(sg, ctx)
    check(staff.sent[-1].content.startswith("❌ Term 2 in that file is over 1,500") and
          len((await sg.terms(guild))["items"]) == 4, staff.sent[-1].content)
    ctx.message.attachments = [File("1. Cost: free\n2. Size: 100 people")]
    await sg.terms_import.callback(sg, ctx)
    check((await sg.terms(guild))["items"] == [{"title": "Cost", "text": "free"}, {"title": "Size", "text": "100 people"}],
          "a file replaces them all")
    ctx.message.attachments = []
    await sg.save_terms(guild, {"items": [{"title": f"Term {n}", "text": "x" * 300} for n in range(25)]})
    full = sg_mod.TermsView(sg, guild, brad.id)
    await full.load()
    await ui.send_card(staff, full)   # (the harness checks it against Discord's limits)
    check(button(full, "Add a term").disabled, "25 terms fit in the menu; no more than that")
    await sg.terms_reset.callback(sg, ctx)
    check((await sg.terms(guild))["items"] == host.DEFAULT_TERMS, "reset")

    # ================= who's responsible =================
    async with conf.host_requests() as reqs:
        reqs["0000aaaa"] = {"id": "0000aaaa", "user": alex.id, "name": "Bravo Squadron", "slug": "bravo", "state": "approved"}
        reqs["0000bbbb"] = {"id": "0000bbbb", "user": kim.id, "name": "Nope", "slug": "nope", "state": "denied"}
    await sg._adopt_requests(guild)
    check((await hub())["user"] == alex.id and (await hub())["who"] == "Alex (@Alex)" and await hub("nope") is None,
          "hubs approved before are picked up")
    await sg.hosting_unlink.callback(sg, ctx, "bravo")
    await sg._adopt_requests(guild)
    check(await hub() is None, "only once: an unlinked hub stays unlinked")
    await sg.hosting_link.callback(sg, ctx, "bravo.example.org", alex)
    check((await hub())["name"] == "Bravo Org" and staff.sent[-1].content.startswith(
        "✅ <@2> is responsible for **Bravo Org** now."), staff.sent[-1].content)
    check(alex.dms[-1].content.startswith("🛰️ You're now the person we contact about the Starglance hub **Bravo Org**: "
                                          "https://bravo.") and "if you leave, the hub is turned off" in
          alex.dms[-1].content, alex.dms[-1].content)
    await sg.hosting_link.callback(sg, ctx, "missing", alex)
    check(staff.sent[-1].content == "❓ Spaceport has no hub at `missing`.", staff.sent[-1].content)
    await sg.hosting_link.callback(sg, ctx, "handmade", kim)
    check((await hub("handmade"))["hand"], "a hub added by hand can be linked too")

    for which in ("bravo", "https://bravo.example.org", "<@2>", "alex", "Bravo Org"):
        check((await sg._find_hub(guild, which))[0] == "bravo", f"found by {which}")
    check((await sg._find_hub(guild, "zulu"))[0] is None, "not found")
    await sg.hosting_hubs.callback(sg, ctx)
    text = card_text(staff.sent[-1])
    check("**Bravo Org**\n-# bravo.starglance.app · Alex (@Alex) · <@2>" in text
          and "⚠️ This only shows hubs with an owner. Update Spaceport to 0.10.0" in text, text)
    fake.listed = [
        {"slug": "bravo", "name": "Bravo Renamed", "url": "", "state": "paused", "mine": True},
        {"slug": "test", "name": "Test Wing", "url": "", "state": "healthy", "mine": False},
        {"slug": "zeta", "name": "Zeta", "url": "", "state": "unhealthy", "mine": False}]
    await sg.hosting_hubs.callback(sg, ctx)
    text = card_text(staff.sent[-1])
    check("4 hubs, 2 without an owner" in text and "**Bravo Renamed**\n-# bravo.starglance.app · Alex (@Alex) · <@2> · off"
          in text and "**Test Wing**\n-# test.starglance.app · no owner yet\n" in text
          and "**Zeta**\n-# zeta.starglance.app · no owner yet · ⚠️ unhealthy" in text
          and "**handmade**\n-# handmade.starglance.app · Kim (@Kim) · <@3> · not on Spaceport any more" in text
          and [b.label for b in card_buttons(staff.sent[-1])] == ["Manage", "Remove", "Manage", "Manage", "Refresh"], text)
    fake.listed.append({"slug": "handmade", "name": "Handmade", "url": "", "state": "healthy", "mine": False})
    await sg.hosting_hubs.callback(sg, ctx)
    check("Remove" not in [b.label for b in card_buttons(staff.sent[-1])], "none gone")
    await sg.hosting_hub.callback(sg, ctx, which="Test Wing")
    check(staff.sent[-1].content == "❓ **Test Wing** has no owner yet.\n-# Set one first: "
                                    "`!starglance hosting link test @member`", staff.sent[-1].content)
    fake.listed = None
    await sg.hosting_hub.callback(sg, ctx, which="bravo")
    card = staff.sent[-1]
    check("**Owner: Alex (@Alex)**\n-# <@2> · in the server" in card_text(card)
          and [b.label for b in card_buttons(card)] == ["Message owner", "Turn off", "Change owner"], card_text(card))
    await sg.hosting_hub.callback(sg, ctx, which="handmade")
    check([b.label for b in card_buttons(staff.sent[-1])] == ["Message owner", "Change owner"]
          and "Added by hand on Spaceport" in card_text(staff.sent[-1]), "nothing to turn off there")

    # ================= messages both ways =================
    i = act(card, kim)
    await sg.on_hub_button(i, "message", guild.id, "bravo")
    check(i.response.calls[-1][1].startswith("🔒"), "only hosting staff")
    i = act(card)
    await sg.on_hub_button(i, "message", guild.id, "bravo")
    i2 = act(card)
    await i.response.calls[-1][1].on_text(i2, "Your hub is nearly full.\nCan you tidy up?")
    dm = alex.dms[-1]
    check(dm.content.startswith("🛰️ A message from the hosting staff about your hub **Bravo Org**:\n"
                                "> Your hub is nearly full.\n> Can you tidy up?")
          and dm.kw["view"].children[0].item.custom_id == f"sg:hub:reply:{guild.id}:bravo"
          and i2.followup.calls[-1][0].startswith("✅ Sent by DM."), dm.content)
    i = FakeInteraction(bot, None, kim, kim.dm_channel)
    await sg.on_hub_button(i, "reply", guild.id, "bravo")
    check(i.response.calls[-1][1].startswith("🔒"), "only its owner replies")
    i = FakeInteraction(bot, None, alex, alex.dm_channel)
    await sg.on_hub_button(i, "reply", guild.id, "bravo")
    await i.response.calls[-1][1].on_text(FakeInteraction(bot, None, alex, alex.dm_channel), "Will do @everyone")
    said = staff.sent[-1]
    check(said.content == f"💬 <@{brad.id}> **Alex (@Alex)** answered about the hub **Bravo Org** (`bravo`):\n"
                          "> Will do @everyone" and said.kw["allowed_mentions"].everyone is False, said.content)

    # ================= staff turn it off and on =================
    i = act(card)
    await sg.on_hub_button(i, "off", guild.id, "bravo")
    i2 = act(card)
    fake.busy = 1
    real_sleep = asyncio.sleep

    async def quick(seconds, *a, **k):
        await real_sleep(0)
    sg_mod.asyncio.sleep = quick
    try:
        await i.response.calls[-1][1].on_text(i2, "Maintenance")
    finally:
        sg_mod.asyncio.sleep = real_sleep
    check(fake.calls[-1] == ("bravo", "pause", "Maintenance") and fake.states["bravo"] == "paused"
          and (await hub())["state"] == "off" and "· Maintenance" in card_text(card) and card_color(card) == ui.MUTED
          and [b.label for b in card_buttons(card)] == ["Message owner", "Turn on", "Change owner"], card_text(card))
    check("has been turned off by the hosting staff.\n> Maintenance" in alex.dms[-1].content
          and i2.followup.calls[-1][0] == "✅ It's off now. I told its owner.", i2.followup.calls[-1][0])
    guild.members.remove(alex)
    await sg.on_member_remove(alex)
    check("It's off already." in staff.sent[-1].content and (await hub())["off_at"] is None, staff.sent[-1].content)
    guild.members.append(alex)
    await sg.on_member_join(alex)
    check((await hub())["state"] == "off", "coming back doesn't undo what staff did")
    card = next(m for m in reversed(staff.sent) if ui.is_card(m))
    await sg.on_hub_button(act(card), "on", guild.id, "bravo")
    check((await hub())["state"] == "on" and fake.calls[-1][:2] == ("bravo", "resume")
          and "is on again: https://bravo." in alex.dms[-1].content, "on again")

    # ================= the owner leaves =================
    calls = len(fake.calls)
    guild.members.remove(alex)
    await sg.on_member_remove(alex)
    h = await hub()
    line = staff.sent[-1]
    card = staff.messages[h["card"]["message"]]
    check(line.content.startswith("🛰️ <@&77> Alex (@Alex) left the server, and is responsible for the hub **Bravo Org**. "
                                  "It's turned off <t:") and line.kw["allowed_mentions"].roles == [helpers], line.content)
    check(h["off_at"] - h["left"] == 24 * 3_600_000 and len(fake.calls) == calls and card_color(card) == ui.ATTENTION
          and "⚠️ **Turns off <t:" in card_text(card) and
          [b.label for b in card_buttons(card)] == ["Keep it on", "Turn off now", "Change owner"], card_text(card))
    await sg._check_hub(guild, "bravo")
    check(len(fake.calls) == calls, "not before the time is up")

    # coming back in time
    guild.members.append(alex)
    await sg.on_member_join(alex)
    h = await hub()
    check(h["left"] is None and h["off_at"] is None and "stays as it was." in staff.sent[-1].content
          and len(fake.calls) == calls, staff.sent[-1].content)

    # the time runs out; then they come back
    async def leave_and_expire(slug="bravo", who=alex):
        guild.members.remove(who)
        await sg.on_member_remove(who)
        await sg._update_hub(guild, slug, off_at=1)
        await sg._check_hub(guild, slug)
    await leave_and_expire()
    h = await hub()
    check(h["state"] == "off" and fake.states["bravo"] == "paused" and "is off now: its owner left the server."
          in staff.sent[-1].content, staff.sent[-1].content)
    guild.members.append(alex)
    await sg._check_hub(guild, "bravo")   # the loop notices, even if the bot missed them joining
    check((await hub())["state"] == "on" and fake.states["bravo"] == "ready" and "is on again." in staff.sent[-1].content
          and alex.dms[-1].content.startswith("🛰️ Welcome back."), staff.sent[-1].content)

    # Spaceport refuses: told once, tried again later
    fake.fail = host.SpaceportError(501, "Spaceport needs version 0.9.0 to turn hubs off and on. Update it first.")
    await leave_and_expire()
    h = await hub()
    card = staff.messages[h["card"]["message"]]
    check(h["state"] == "on" and h["off_at"] > sg_mod.hublib.now_ms() and "I couldn't turn off the hub **Bravo Org**: "
          "Spaceport needs version 0.9.0" in staff.sent[-1].content and "Trying again <t:" in card_text(card),
          card_text(card))
    sent = len(staff.sent)
    await sg._update_hub(guild, "bravo", off_at=1)
    await sg._check_hub(guild, "bravo")
    check(len(staff.sent) == sent, "the same problem isn't posted twice")
    fake.fail = None

    # someone else takes it over
    i = act(card)
    await sg.on_hub_button(i, "owner", guild.id, "bravo")
    owner_view = i.response.calls[-1][2]["view"]
    owner_view.pick._values = [kim]
    await owner_view._picked(act(None))
    h = await hub()
    check(h["user"] == kim.id and h["left"] is None and h["off_at"] is None and h["state"] == "on"
          and "**Owner: Kim (@Kim)**" in card_text(card) and "You're now the person we contact" in kim.dms[-1].content,
          card_text(card))

    # staff keep it on
    guild.members.remove(kim)
    await sg.on_member_remove(kim)
    card = staff.messages[(await hub())["card"]["message"]]
    await sg.on_hub_button(act(card), "keep", guild.id, "bravo")
    await sg._check_hub(guild, "bravo")
    check((await hub())["state"] == "on" and (await hub())["off_at"] is None
          and "**Staying on without its owner**" in card_text(card), card_text(card))
    guild.members.append(kim)
    await sg.on_member_join(kim)

    # they come back while it's being turned off
    async def back():
        guild.members.append(kim)
        await sg.on_member_join(kim)
    fake.during = back
    await leave_and_expire(who=kim)
    check((await hub())["state"] == "on" and fake.states["bravo"] == "ready", "back in the middle of it: on again")

    # by hand on Spaceport: staff are told, nothing is turned off
    guild.members.remove(kim)
    calls = len(fake.calls)
    await sg.on_member_remove(kim)
    h = await hub("handmade")
    check(h["left"] and h["off_at"] is None and len(fake.calls) == calls, "a hub added by hand is left alone")
    guild.members.append(kim)
    await sg.on_member_join(kim)

    # leaving while the bot was away, and Discord not answering
    guild.members.remove(kim)
    gone_error[0] = discord.HTTPException(Response(), "Server error")
    await sg._check_hub(guild, "bravo")
    check((await hub())["left"] is None, "when Discord doesn't say, nothing is done")
    gone_error[0] = discord.NotFound(Response(), "Unknown Member")
    await sg._check_hub(guild, "bravo")
    check((await hub())["left"], "noticed later")

    # ================= the rule =================
    await sg.hosting_leaving.callback(sg, ctx, when="off")
    check((await hub())["off_at"] is None and staff.sent[-1].content.startswith(
        "✅ When a hub's owner leaves: the hub stays on; staff are told."), staff.sent[-1].content)
    check("stay in this server" not in card_text(desk_card), "the front desk follows")
    await sg.hosting_leaving.callback(sg, ctx, when="now")
    guild.members.append(kim)
    await sg.on_member_join(kim)
    guild.members.remove(kim)
    await sg.on_member_remove(kim)
    check((await hub())["state"] == "off", "at once")
    text = card_text(await sg.hosting_view(guild))
    check("**When a hub's owner leaves** · The hub is turned off at once" in text and "**Terms** · 9 terms (the starter draft)"
          in text and "**Hosted hubs** · 2" in text, text)
    await sg.hosting_leaving.callback(sg, ctx, when="whenever")
    check(staff.sent[-1].content.startswith("❓ Give a time"), staff.sent[-1].content)

    # ================= removed on Spaceport =================
    sue = guild.add(5, "Sue")
    await sg.hosting_leaving.callback(sg, ctx, when="24h")

    async def labels(slug="echo"):
        await sg.hosting_hub.callback(sg, ctx, which=slug)
        return [b.label for b in card_buttons(staff.sent[-1])]
    await sg.hosting_link.callback(sg, ctx, "echo", sue)
    check(await labels() == ["Message owner", "Turn off", "Change owner"], "there")
    old_card = staff.sent[-1]
    real_status = fake.status

    async def provisioning_off(slug):
        raise host.SpaceportError(404, "Not found.")
    fake.status = provisioning_off
    check(await labels() == ["Message owner", "Turn off", "Change owner"], "provisioning being off isn't a removed hub")
    fake.status = real_status
    del fake.states["echo"]
    check(await labels() == ["Remove from list", "Message owner"], str(await labels()))
    card = staff.sent[-1]
    check("**echo.starglance.app**\n-# Not on Spaceport any more" in card_text(card) and card_color(card) == ui.MUTED,
          card_text(card))
    i = act(card, kim)
    await sg.on_hub_button(i, "forget", guild.id, "echo")
    check(i.response.calls[-1][1].startswith("🔒") and await hub("echo"), "only hosting staff")
    fake.status = provisioning_off
    i = act(card)
    await sg.on_hub_button(i, "forget", guild.id, "echo")
    check(i.followup.calls[-1][0].startswith("❌ I couldn't check it's gone: Not found.") and await hub("echo"),
          i.followup.calls[-1][0])
    fake.status = real_status
    fake.states["echo"] = "ready"
    i = act(card)
    await sg.on_hub_button(i, "forget", guild.id, "echo")
    check("It's on Spaceport again" in i.followup.calls[-1][0] and await hub("echo")
          and "Turn off" in [b.label for b in card_buttons(card)], "back again: it stays")
    del fake.states["echo"]
    await sg._sync_hub(guild, "echo")
    i = act(card)
    await sg.on_hub_button(i, "forget", guild.id, "echo")
    check(i.followup.calls[-1][0] == "✅ Removed **Echo Org** from the list." and await hub("echo") is None
          and not card_buttons(card) and "Removed from the list" in card_text(card), card_text(card))
    i = act(old_card)
    await sg.on_hub_button(i, "off", guild.id, "echo")
    check(i.response.calls[-1][1].startswith("❓ I don't keep track of that hub any more."), "an older card")

    # its owner leaves, and turning it off finds out it's gone: said once, not tried again
    fake.states["echo"] = "ready"
    await sg.hosting_link.callback(sg, ctx, "echo", sue)
    switch = fake.switch

    async def no_such(slug, what, note):
        raise host.SpaceportError(404, "No such org.")
    fake.switch = no_such
    del fake.states["echo"]
    await leave_and_expire("echo", sue)
    h = await hub("echo")
    card = staff.messages[h["card"]["message"]]
    check(h["missing"] and h["off_at"] is None and "isn't on Spaceport any more, so there's nothing to turn off."
          in staff.sent[-1].content and [b.label for b in card_buttons(card)] == ["Remove from list"],
          staff.sent[-1].content)
    sent = len(staff.sent)
    await sg._check_hub(guild, "echo")
    check(len(staff.sent) == sent, "not again")
    fake.switch = switch

    # a new hub approved at that address belongs to whoever asked for it
    async def create(slug, name, note):
        fake.states[slug] = "ready"
    fake.create = create
    async with conf.host_requests() as reqs:
        reqs["0000cccc"] = {"id": "0000cccc", "user": kim.id, "name": "Echo Two", "slug": "echo", "state": "creating"}
    guild.members.append(kim)
    await sg._provision(guild.id, "0000cccc")
    h = await hub("echo")
    check(h["user"] == kim.id and h["name"] == "Echo Two" and not h.get("missing") and not h.get("left"), str(h))
    check("Removed from the list" in card_text(card), "the old one's card says so")

    # a request still waiting is withdrawn
    lee = guild.add(4, "Lee")
    await sg.submit_request(FakeInteraction(bot, guild, lee, desk), guild,
                            {"name": "Lee Co", "slug": "leeco", "size": "", "rsi": "", "agreed": True})
    guild.members.remove(lee)
    await sg.on_member_remove(lee)
    req = next(r for r in (await conf.host_requests()).values() if r["slug"] == "leeco")
    card = staff.messages[req["card"]["message"]]
    check(req["state"] == "cancelled" and "**Withdrawn**\n-# They left the server" in card_text(card)
          and not card_buttons(card), card_text(card))

    passed = sum(ok for ok, _ in results)
    print(f"{passed}/{len(results)} checks passed")


asyncio.run(main())

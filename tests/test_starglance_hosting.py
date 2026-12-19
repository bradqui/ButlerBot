"""
Starglance hosting requests: the front desk, the request form (checked against Spaceport's rules and what's taken,
what was typed kept when it's refused), the staff card, Approve (Spaceport creates the hub; the setup link goes by
DM, or a private thread when DMs are closed), failures and Try again, a busy Spaceport, questions and answers,
Deny, Get a new link, picking up after a restart, and the settings. Spaceport is faked.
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


def check(cond, label):
    results.append((bool(cond), label))
    if not cond:
        print("FAIL:", label)


class FakeSpaceport:
    def __init__(self):
        self.orgs = {"alpha": {"via": ""}}
        self.created, self.fail_create, self.busy = [], None, 0
        self.polls_until_ready = 1
        self.claimed = False

    async def check(self, slug):
        reason = host.slug_problem(slug)
        if reason is None and slug in self.orgs:
            reason = f"{slug}.example.org is taken."
        return {"slug": slug, "ok": reason is None, "reason": reason, "orgs": len(self.orgs), "max": 650,
                "full": False, "domain": "example.org"}

    async def create(self, slug, name, note):
        if self.busy:
            self.busy -= 1
            raise host.SpaceportError(409, "Wait for “Add bravo” to finish.")
        if self.fail_create:
            raise self.fail_create
        self.orgs[slug] = {"via": "provision", "polls": 0}
        self.created.append((slug, name, note))
        return {"slug": slug, "state": "creating"}

    async def status(self, slug):
        org = self.orgs.get(slug)
        if org is None:
            raise host.SpaceportError(404, "No such org.")
        org["polls"] = org.get("polls", 0) + 1
        if org["polls"] <= self.polls_until_ready:
            return {"slug": slug, "state": "creating"}
        return {"slug": slug, "state": "ready", "url": f"https://{slug}.example.org", "claimed": self.claimed,
                "link": None if self.claimed else f"https://{slug}.example.org/join/setup123"}


class FakeThread:
    def __init__(self, name):
        self.name, self.sent, self.added = name, [], []

    async def add_user(self, member):
        self.added.append(member.id)

    async def send(self, content=None, **kw):
        msg = FakeMessage(FakeChannel(FakeGuild()), content, **kw)
        self.sent.append(msg)
        return msg


async def main():
    # ================= helpers =================
    check(host.normalize_slug("https://MyOrg.starglance.app/") == "myorg" and host.normalize_slug(" Bravo ") == "bravo",
          "addresses typed any way")
    check(host.slug_problem("admin").startswith("`admin` is reserved") and host.slug_problem("-x").startswith("An address")
          and host.slug_problem("bravo-wing") is None, "Spaceport's address rules")
    check(host.normalize_rsi("https://robertsspaceindustries.com/orgs/bravo") ==
          ("https://robertsspaceindustries.com/orgs/BRAVO", None) and host.normalize_rsi("BRV") ==
          ("https://robertsspaceindustries.com/orgs/BRV", None) and host.normalize_rsi("") == (None, None)
          and host.normalize_rsi("https://evil.example/orgs/x")[1], "RSI pages or SIDs")

    # ================= setup =================
    enable_dms()
    guild = FakeGuild()
    guild.self_role = None
    brad = guild.add(1, "Brad", admin=True)
    alex = guild.add(2, "Alex")
    kim = guild.add(3, "Kim")
    bot = TestBot(guild)
    sg = sg_mod.Starglance(bot)
    await bot.add_cog(sg)
    sg.refresh_loop.cancel()
    sg.ops_loop.cancel()
    sg_mod.PROVISION_POLL_SECONDS = 0
    fake = FakeSpaceport()

    async def spaceport():
        return fake
    sg.spaceport = spaceport
    desk = FakeChannel(guild, 600)
    staff = FakeChannel(guild, 601)
    guild.text_channels += [desk, staff]
    helpers = discord.Object(77)
    helpers.mention = "<@&77>"
    guild.get_role = lambda rid: helpers if rid == 77 else None

    i = FakeInteraction(bot, guild, alex, desk)
    await sg.on_host_button(i, "request", guild.id, None)
    check(i.response.calls[-1][1].startswith("⚠️ Hosting requests aren't set up yet."), "not set up yet")

    ctx = await bot.get_context(FakeMessage(staff, "!starglance hosting setup", author=brad))
    await sg.hosting_setup.callback(sg, ctx, desk, staff)
    card = desk.sent[-1]
    check(ui.is_card(card) and "### 🛰️ Host your org's Starglance hub" in card_text(card)
          and [b.label for b in card_buttons(card)] == ["Request a hub", "Read the terms"]
          and card_buttons(card)[0].custom_id == f"sg:host:request:{guild.id}", card_text(card))
    check(staff.sent[-1].content.startswith(f"✅ The front desk is in <#600>; requests go to <#601>."), "set up")
    await sg.hosting_role.callback(sg, ctx, helpers)

    i = FakeInteraction(bot, guild, alex, desk)
    await sg.on_host_button(i, "terms", guild.id, None)
    check(i.response.calls[-1][1].startswith("**Starglance hub hosting: terms**") and "`!starglance hosting terms`"
          in i.response.calls[-1][1] and i.response.calls[-1][2]["ephemeral"], "the terms, privately, real prefix")

    # ================= the form =================
    i = FakeInteraction(bot, guild, alex, desk)
    await sg.on_host_button(i, "request", guild.id, None)
    modal = i.response.calls[-1][1]
    labels = [c.text for c in modal.children]
    check(i.response.calls[-1][0] == "modal" and labels == ["Org name", "Address", "Org size", "RSI org page",
                                                             "Hosting terms"], f"five fields: {labels}")
    form = {"name": "Bravo Squadron", "slug": "admin", "size": "About 20", "rsi": "BRV", "agreed": True}
    i = FakeInteraction(bot, guild, alex, desk)
    await sg.submit_request(i, guild, form)
    refused = i.followup.calls[-1][1]["view"]
    check("❌ `admin` is reserved" in card_text(refused) and "What you typed is kept" in card_text(refused), card_text(refused))
    i = FakeInteraction(bot, guild, alex, desk)
    await sg.on_host_button(i, "request", guild.id, None)
    check(i.response.calls[-1][1].slug.default == "admin" and i.response.calls[-1][1].name.default == "Bravo Squadron",
          "trying again keeps what was typed")
    i = FakeInteraction(bot, guild, alex, desk)
    await sg.submit_request(i, guild, form | {"slug": "alpha"})
    check("alpha.example.org is taken. Pick another address." in card_text(i.followup.calls[-1][1]["view"]),
          "taken addresses come from Spaceport")
    i = FakeInteraction(bot, guild, alex, desk)
    await sg.submit_request(i, guild, form | {"slug": "bravo", "agreed": False})
    check("agree to the hosting terms" in card_text(i.followup.calls[-1][1]["view"]), "the terms must be agreed")
    i = FakeInteraction(bot, guild, alex, desk)
    await sg.submit_request(i, guild, form | {"slug": "Bravo.starglance.app"})
    reqs = await sg.config.guild(guild).host_requests()
    rid, req = next(iter(reqs.items()))
    check(i.followup.calls[-1][0].startswith("✅ Request sent for **Bravo Squadron** at **bravo.example.org**."),
          i.followup.calls[-1][0])
    check(req["slug"] == "bravo" and req["rsi"] == "https://robertsspaceindustries.com/orgs/BRV"
          and req["state"] == "pending" and req["user"] == alex.id, req)
    card = staff.messages[req["card"]["message"]]
    text = card_text(card)
    check("### 🛰️ Hosting request: Bravo Squadron" in text and "**bravo.example.org**\n-# About 20 members · [RSI page]"
          in text and f"**Asked by Alex (@Alex)**\n-# <@{alex.id}>" in text and card_color(card) == ui.ATTENTION
          and [b.label for b in card_buttons(card)] == ["Approve", "Ask a question", "Deny"], text)
    ping = staff.messages[req["ping"]]
    check(ping.content.startswith("🛰️ <@&77> New hosting request: **Bravo Squadron**") and
          ping.kw["allowed_mentions"].roles == [helpers], "staff are pinged")

    i = FakeInteraction(bot, guild, alex, desk)
    await sg.on_host_button(i, "request", guild.id, None)
    check(i.response.calls[-1][1].startswith("⏳ Your request for **Bravo Squadron** is still waiting."), "one at a time")
    i = FakeInteraction(bot, guild, kim, desk)
    await sg.submit_request(i, guild, form | {"name": "Other", "slug": "bravo"})
    check("Someone has already asked for bravo.example.org" in card_text(i.followup.calls[-1][1]["view"]),
          "two requests can't ask for one address")

    # ================= a question =================
    i = FakeInteraction(bot, guild, kim, staff, message=card)
    await sg.on_host_button(i, "approve", guild.id, rid)
    check(i.response.calls[-1][1].startswith("🔒"), "only hosting staff")
    i = FakeInteraction(bot, guild, brad, staff, message=card)
    await sg.on_host_button(i, "ask", guild.id, rid)
    ask = i.response.calls[-1][1]
    await ask.on_text(FakeInteraction(bot, guild, brad, staff), "How many of you fly together?")
    dm = alex.dms[-1]
    check(dm.content.startswith("🛰️ Staff have a question about your hosting request for **Bravo Squadron**:\n> How many")
          and dm.kw["view"].children[0].item.custom_id == f"sg:host:reply:{guild.id}:{rid}", dm.content)
    check("**Q: How many of you fly together?**" in card_text(card) and "waiting for an answer" in card_text(card),
          "the question shows on the card")
    i = FakeInteraction(bot, None, alex, alex.dm_channel)
    await sg.on_host_button(i, "reply", guild.id, rid)
    await i.response.calls[-1][1].on_text(FakeInteraction(bot, None, alex, alex.dm_channel), "About 20, most Fridays.")
    check("-# A: About 20, most Fridays." in card_text(card), card_text(card))
    check(staff.sent[-1].content.startswith(f"💬 <@{brad.id}> **Alex** answered about **Bravo Squadron**:"),
          staff.sent[-1].content)

    # ================= approve: Spaceport creates it, the link goes by DM =================
    i = FakeInteraction(bot, guild, brad, staff, message=card)
    await sg.on_host_button(i, "approve", guild.id, rid)
    check("⏳ **Creating the hub…**" in card_text(card), "the card says it's being made")
    await sg._provisioning[(guild.id, rid)]
    req = (await sg.config.guild(guild).host_requests())[rid]
    check(fake.created == [("bravo", "Bravo Squadron", "Discord: Alex")] and req["state"] == "approved"
          and req["delivered"] == "dm", req)
    dm = alex.dms[-1]
    check(dm.content.startswith("🛰️ Your Starglance hub **Bravo Squadron** is ready: https://bravo.example.org\n"
                                "Open this link to make yourself its admin: https://bravo.example.org/join/setup123")
          and dm.kw["view"].children[0].item.custom_id == f"sg:host:link:{guild.id}:{rid}", dm.content)
    check(f"✅ **Approved by <@{brad.id}>**\n-# https://bravo.example.org · setup link sent by DM" in card_text(card)
          and card_color(card) == ui.SUCCESS and not card_buttons(card) and ping.id in staff.deleted, card_text(card))
    check("setup123" not in card_text(card), "the link itself never shows on the staff card")

    # Get a new link (from the DM; only the requester)
    i = FakeInteraction(bot, None, kim, kim.dm_channel)
    await sg.on_host_button(i, "link", guild.id, rid)
    check(i.response.calls[-1][1].startswith("🔒"), "the link is only for the requester")
    i = FakeInteraction(bot, None, alex, alex.dm_channel)
    await sg.on_host_button(i, "link", guild.id, rid)
    check(i.followup.calls[-1][0].startswith("Setup link for **Bravo Squadron**: https://bravo.example.org/join/"),
          i.followup.calls[-1][0])
    fake.claimed = True
    i = FakeInteraction(bot, None, alex, alex.dm_channel)
    await sg.on_host_button(i, "link", guild.id, rid)
    check(i.followup.calls[-1][0] == "✅ It's set up already: sign in at https://bravo.example.org", "used: sign in")
    fake.claimed = False

    # ================= closed DMs: a private thread; a failure; Try again; a busy Spaceport =================
    kim.dms_closed = True
    threads = []

    async def create_thread(name, type=None, invitable=True):
        t = FakeThread(name)
        threads.append((t, type, invitable))
        return t
    desk.create_thread = create_thread
    i = FakeInteraction(bot, guild, kim, desk)
    await sg.submit_request(i, guild, {"name": "Charlie Co", "slug": "charlie", "size": "5", "rsi": "", "agreed": True})
    rid2 = next(r for r, v in (await sg.config.guild(guild).host_requests()).items() if v["slug"] == "charlie")
    req2 = (await sg.config.guild(guild).host_requests())[rid2]
    card2 = staff.messages[req2["card"]["message"]]
    check("No RSI page given" in card_text(card2), "no RSI page is fine")
    fake.fail_create = host.SpaceportError(507, "Spaceport is full: it holds as many orgs as it may.")
    await sg.on_host_button(FakeInteraction(bot, guild, brad, staff, message=card2), "approve", guild.id, rid2)
    await sg._provisioning[(guild.id, rid2)]
    check("❌ **Creating it failed**\n-# Spaceport is full" in card_text(card2)
          and [b.label for b in card_buttons(card2)] == ["Try again", "Deny"], card_text(card2))
    fake.fail_create = None
    fake.busy = 1
    real_sleep = asyncio.sleep

    async def quick(seconds, *a, **k):
        await real_sleep(0)
    sg_mod.asyncio.sleep = quick
    try:
        await sg.on_host_button(FakeInteraction(bot, guild, brad, staff, message=card2), "retry", guild.id, rid2)
        await sg._provisioning[(guild.id, rid2)]
    finally:
        sg_mod.asyncio.sleep = real_sleep
    req2 = (await sg.config.guild(guild).host_requests())[rid2]
    check(req2["state"] == "approved" and req2["delivered"] == "thread" and fake.busy == 0, f"busy, then made: {req2}")
    thread, kind, invitable = threads[-1]
    check(kind == discord.ChannelType.private_thread and invitable is False and thread.added == [kim.id]
          and thread.sent[-1].content.startswith(f"<@{kim.id}> 🛰️ Your Starglance hub **Charlie Co** is ready")
          and "setup link sent in a private thread" in card_text(card2), "closed DMs: a private thread")

    # ================= deny =================
    i = FakeInteraction(bot, guild, alex, desk)
    alex_open = [r for r in (await sg.config.guild(guild).host_requests()).values() if r["user"] == alex.id
                 and r["state"] in host.OPEN_STATES]
    check(not alex_open, "Alex's request is done, so they could ask again")
    await sg.submit_request(i, guild, {"name": "Delta", "slug": "delta", "size": "", "rsi": "", "agreed": True})
    rid3 = next(r for r, v in (await sg.config.guild(guild).host_requests()).items() if v["slug"] == "delta")
    card3 = staff.messages[(await sg.config.guild(guild).host_requests())[rid3]["card"]["message"]]
    check(f"1 earlier request" in card_text(card3), "staff see earlier requests")
    i = FakeInteraction(bot, guild, brad, staff, message=card3)
    await sg.on_host_button(i, "deny", guild.id, rid3)
    await i.response.calls[-1][1].on_text(FakeInteraction(bot, guild, brad, staff), "One hub per org: you have Bravo.")
    check(alex.dms[-1].content.startswith("🛰️ Your hosting request for **Delta** wasn't approved.\n> One hub per org")
          and f"**Denied by <@{brad.id}>**\n-# One hub per org" in card_text(card3) and card_color(card3) == ui.MUTED,
          card_text(card3))

    # ================= picking up after a restart =================
    async with sg.config.guild(guild).host_requests() as reqs:
        reqs["0000beef"] = {"id": "0000beef", "user": alex.id, "name": "Echo", "slug": "echo", "size": "", "rsi": None,
                            "at": 0, "state": "creating", "qa": [], "by": brad.id,
                            "card": {"channel": staff.id, "message": card3.id}}
    sg2 = sg_mod.Starglance(bot)
    sg2.config, sg2.spaceport = sg.config, spaceport
    await sg2.cog_load()
    sg2.refresh_loop.cancel()
    sg2.ops_loop.cancel()
    await sg2._provisioning[(guild.id, "0000beef")]
    check((await sg.config.guild(guild).host_requests())["0000beef"]["state"] == "approved"
          and ("echo", "Echo", "Discord: Alex") in fake.created, "a hub being made when the bot restarted is finished")

    # ================= names on the staff side =================
    blocks = "\n".join(host.request_blocks({"slug": "x", "user": 5, "who": "Alex (@alex99)"}, "example.org", None))
    check("**Asked by Alex (@alex99)**\n-# <@5>" in blocks, "named even when the member isn't known")
    blocks = "\n".join(host.request_blocks({"slug": "x", "user": 5}, "example.org", None))
    check("**Asked by <@5>**" in blocks, "a request from before names were kept")
    old = {"id": "0000aaaa", "user": alex.id, "name": "Old", "slug": "old", "state": "pending"}
    check("**Asked by Alex (@Alex)**" in card_text(await sg.request_view(guild, old)), "filled in from the server")

    # ================= the AI knows these are its own settings =================
    lines = "\n".join(await sg.guide_prompt_lines(guild))
    check("look up your `starglance hosting` commands" in lines and "replaces the whole text" in lines, lines)
    other = FakeGuild(guild.id + 1)
    check("hosting requests" not in "\n".join(await sg.guide_prompt_lines(other)), "only where hosting is set up")

    # ================= settings =================
    text = card_text(await sg.hosting_view(guild))
    check("**Front desk** · <#600>" in text and "**Staff channel** · <#601>" in text and "**Staff role** · <@&77>" in text
          and "**Terms** · The starter draft (edit it)" in text and "**Spaceport** · Connected · " in text
          and "of 650 orgs" in text, text)
    await sg.hosting_terms.callback(sg, ctx, text="Be excellent to each other.")
    check((await sg.terms_text(guild)) == "Be excellent to each other.", "own terms")
    await sg.hosting_terms.callback(sg, ctx, text="reset")
    check((await sg.terms_text(guild)).startswith("**Starglance hub hosting: terms**"), "reset to the draft")

    async def no_spaceport():
        return None
    sg.spaceport = no_spaceport
    check("Not connected (bot owner: `!set api spaceport key,<key>`)" in card_text(await sg.hosting_view(guild)),
          "how to connect Spaceport")

    passed = sum(ok for ok, _ in results)
    print(f"{passed}/{len(results)} checks passed")


asyncio.run(main())

"""
Starglance bug reports: the AI drafts a report (starglance_report_issue, only where a review channel is set), cleaned
of anything private and shaped like Starglance's bug form; staff file it as a GitHub issue, edit it or reject it;
the reporter hears back where they asked. GitHub is faked.
"""
import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

from harness import FakeChannel, FakeGuild, FakeInteraction, FakeMessage, TestBot, card_buttons, card_color, card_text, load

import discord   # (the harness puts the test libraries on the path)

sg_mod = load("starglance", "starglance")
claude_mod = load("claude", "claude")
bugs = sg_mod.bugslib
ui = sg_mod.ui
FakeMessage._state = None
results = []


def check(cond, label):
    results.append((bool(cond), label))
    if not cond:
        print("FAIL:", label)


class Block:
    _n = 0

    def __init__(self, type, text=None, name=None, input=None):
        self.type, self.text, self.name, self.input = type, text, name, input
        Block._n += 1
        self.id = f"toolu_{Block._n}"


def response(blocks, stop):
    r = MagicMock()
    r.model, r.stop_reason, r.content = "claude-sonnet-5-5", stop, blocks
    r.usage = MagicMock(input_tokens=100, output_tokens=20, cache_read_input_tokens=0,
                        cache_creation_input_tokens=0, server_tool_use=None)
    return r


class Client:
    def __init__(self):
        self.queue, self.calls = [], []
        outer = self

        class Messages:
            async def create(self, **kw):
                outer.calls.append(kw)
                return outer.queue.pop(0)
        self.beta = SimpleNamespace(messages=Messages())


REPORT = {"title": "Cockpit stays on Waiting for Star Citizen after the patch",
          "what": "It never connects. My hub tfnc.starglance.app shows me offline. Key ftk_abcdefgh12345678.",
          "steps": "Start the game, load into Area18.", "version": "1.4.0", "part": "The app or cockpit view (on my PC)",
          "game": "LIVE 4.2", "logs": r"C:\Users\Alex\AppData\Local\Starglance\logs\starglance.log: grpc refused",
          "evidence": "agent/starglance/telemetry.py:120 retries only on port 8740."}


async def main():
    # ================= cleaning and the issue's text =================
    clean = bugs.clean_report(REPORT | {"part": "cockpit"})
    check(clean["part"] == "The app or cockpit view (on my PC)", f"a loose 'Where' maps to the form's: {clean['part']}")
    check("[hub address removed]" in clean["what"] and "[key removed]" in clean["what"] and "Alex" not in clean["logs"]
          and r"C:\Users\[user]" in clean["logs"], clean)
    check(bugs.clean_report({"part": "nonsense"})["part"] == "Something else", "unknown 'Where'")
    check(len(bugs.clean_report({"what": "x" * 5000})["what"]) == bugs.LIMITS["what"], "trimmed to the form's size")
    body = bugs.issue_body(clean)
    check(body.startswith("### What happened\n\n") and "### Starglance version\n\n1.4.0" in body
          and "### Where\n\nThe app or cockpit view (on my PC)" in body and "### Log or recording\n\n```\n" in body
          and "### What the support assistant found" in body and "Reported in the Starglance Discord" in body, body)
    check("### How to see it\n\n_No response_" in bugs.issue_body(bugs.clean_report({"what": "x", "version": "1"})),
          "empty fields read like the form's")

    # ================= setup =================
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
    cc = claude_mod.ClaudeChat(bot)
    await bot.add_cog(cc)
    client = Client()

    async def get_client():
        return client
    cc._get_client = get_client
    searches = []

    async def http_json(url, params=None):
        searches.append(params)
        return {"items": [{"number": 42, "title": "Cockpit stuck waiting", "state": "open",
                           "html_url": "https://github.com/bradqui/starglance/issues/42"}]}
    sg._http_json = http_json
    await sg.set_ai(guild, True)
    review = FakeChannel(guild, 700)
    thread = FakeChannel(guild, 701)
    guild.text_channels += [review, thread]
    helpers = discord.Object(55)
    helpers.mention = "<@&55>"
    guild.get_role = lambda rid: helpers if rid == 55 else None
    await sg.config.guild(guild).human_role.set(55)

    check("starglance_report_issue" not in [t["name"] for t in sg.guide_tools(guild)]
          and "Bug reports:" not in "\n".join(await sg.guide_prompt_lines(guild)), "off until a review channel is set")
    ctx = await bot.get_context(FakeMessage(review, "!starglance issues", author=brad))
    await sg.starglance_issues.callback(sg, ctx, review)
    check(review.sent[-1].content.startswith("✅ Issue reports the AI writes up go to <#700> for review.")
          and "Issues: write" in review.sent[-1].content, "set, with the GitHub token hint")
    check("starglance_report_issue" in [t["name"] for t in sg.guide_tools(guild)]
          and "Issues: when anyone asks you to open" in "\n".join(await sg.guide_prompt_lines(guild)), "on")

    # ================= the AI drafts it (the channel reaches the cog) =================
    session = claude_mod.Session()
    session.messages.append({"role": "user", "content": "Alex: yes please, send it to the team"})
    client.queue.append(response([Block("tool_use", name="starglance_report_issue", input=REPORT)], "tool_use"))
    client.queue.append(response([Block("text", "Sent. Staff will review it.")], "end_turn"))
    turn = await cc._call_claude(client, "claude-sonnet-5-5", session, alex, channel=thread)
    told = client.calls[-1]["messages"][-1]["content"][0]["content"]
    check(turn.text == "Sent. Staff will review it." and told.startswith('Sent to staff for review as a bug report, "Cockpit stays'),
          told)
    drafts = await sg.config.guild(guild).issue_drafts()
    did, draft = next(iter(drafts.items()))
    card = review.messages[draft["card"]["message"]]
    text = card_text(card)
    check("### 🛰️ Bug report: Cockpit stays on Waiting for Star Citizen after the patch" in text
          and "**The app or cockpit view (on my PC)**\n-# Version 1.4.0 · LIVE 4.2" in text
          and "[hub address removed]" in text and "ftk_" not in text and f"**From Alex (@Alex)** (<@{alex.id}>)" in text
          and f"[The conversation](<https://discord.com/channels/{guild.id}/701>)" in text
          and "[#42](<https://github.com/bradqui/starglance/issues/42>) Cockpit stuck waiting (open)" in text
          and card_color(card) == ui.ATTENTION and [b.label for b in card_buttons(card)] == ["File it", "Edit", "Reject"],
          text)
    ping = review.messages[draft["ping"]]
    check(ping.content.startswith("🛰️ <@&55> A bug report to review:") and ping.kw["allowed_mentions"].roles == [helpers],
          "the support role is pinged")

    # at most three a day (the server can change it); support staff aren't limited
    for n in range(2):
        await sg.draft_report(alex, thread, REPORT | {"title": f"Another {n}"})
    line = await sg.draft_report(alex, thread, REPORT | {"title": "One too many"})
    check(line.startswith("Not sent: they've sent the most reports allowed in a day."), line)
    for n in range(4):
        line = await sg.draft_report(brad, thread, REPORT | {"title": f"Staff report {n}"})
    check(line.startswith("Sent to staff for review"), f"staff aren't limited: {line}")
    await sg.issues_limit.callback(sg, ctx, 5)
    check(review.sent[-1].content.startswith("✅ People can send 5 issue reports a day now."), review.sent[-1].content)
    line = await sg.draft_report(alex, thread, REPORT | {"title": "Fourth, now allowed"})
    check(line.startswith("Sent to staff for review"), f"a higher limit lets more through: {line}")
    await sg.issues_limit.callback(sg, ctx, 101)
    check(review.sent[-1].content.startswith("❌ Give a number from 0"), "the limit is checked")
    await sg.issues_limit.callback(sg, ctx, 0)
    said = review.sent[-1].content
    line = await sg.draft_report(alex, thread, REPORT | {"title": "No limit now"})
    check(line.startswith("Sent to staff for review") and said.startswith(
        "✅ People can send as many issue reports as they like now."), f"0: no limit: {said} / {line}")
    await sg.issues_limit.callback(sg, ctx, 3)

    # ================= staff: edit, file, reject =================
    i = FakeInteraction(bot, guild, kim, review, message=card)
    await sg.on_bug_button(i, "file", did)
    check(i.response.calls[-1][1].startswith("🔒"), "only support staff")
    i = FakeInteraction(bot, guild, brad, review, message=card)
    await sg.on_bug_button(i, "edit", did)
    modal = i.response.calls[-1][1]
    check(modal.fields["title"].default.startswith("Cockpit stays") and modal.fields["version"].default == "1.4.0",
          "Edit starts from the draft")
    for key, value in (("title", "Cockpit waits forever on LIVE 4.2"), ("what", "It never connects."),
                       ("steps", "Load in."), ("version", "1.4.0"), ("game", "LIVE 4.2")):
        modal.fields[key]._value = value
    await modal.on_submit(FakeInteraction(bot, guild, brad, review, message=card))
    check("Bug report: Cockpit waits forever on LIVE 4.2" in card_text(card), card_text(card))

    i = FakeInteraction(bot, guild, brad, review, message=card)
    await sg.on_bug_button(i, "file", did)
    check(i.response.calls[-1][1].startswith("⚠️ There's no GitHub token to file with.")
          and "`!set api github token,<token>`" in i.response.calls[-1][1], "no token: says how")

    async def tokens(name):
        return {"token": "github_pat_test"} if name == "github" else {}
    bot.get_shared_api_tokens = tokens
    posted = []

    async def github_post(url, payload):
        posted.append((url, payload))
        return {"number": 151, "html_url": "https://github.com/bradqui/starglance/issues/151"}
    sg._github_post = github_post
    i = FakeInteraction(bot, guild, brad, review, message=card)
    await sg.on_bug_button(i, "file", did)
    url, payload = posted[-1]
    check(url == "https://api.github.com/repos/bradqui/starglance/issues" and payload["labels"] == ["bug"]
          and payload["title"] == "Cockpit waits forever on LIVE 4.2" and payload["body"].startswith(
              "### What happened\n\nIt never connects."), payload)
    check(f"✅ **Filed as #151 by <@{brad.id}>**" in card_text(card) and card_color(card) == ui.SUCCESS
          and not card_buttons(card) and ping.id in review.deleted, card_text(card))
    note = thread.sent[-1]
    check(note.content == f"🛰️ <@{alex.id}> The team filed your bug report: "
                          "https://github.com/bradqui/starglance/issues/151"
          and [u.id for u in note.kw["allowed_mentions"].users] == [alex.id], note.content)
    i = FakeInteraction(bot, guild, brad, review, message=card)
    await sg.on_bug_button(i, "reject", did)
    check(i.response.calls[-1][1].startswith("⚠️ It's filed already."), "decided once")

    did2 = next(d for d, v in (await sg.config.guild(guild).issue_drafts()).items() if v["report"]["title"] == "Another 0")
    card2 = review.messages[(await sg.config.guild(guild).issue_drafts())[did2]["card"]["message"]]
    i = FakeInteraction(bot, guild, brad, review, message=card2)
    await sg.on_bug_button(i, "reject", did2)
    await i.response.calls[-1][1].on_text(FakeInteraction(bot, guild, brad, review), "Already known: #42.")
    check("**Not filed**" in card_text(card2) and card_color(card2) == ui.MUTED
          and thread.sent[-1].content == f"🛰️ <@{alex.id}> The team decided not to file your bug report as an issue."
                                         "\n> Already known: #42.", thread.sent[-1].content)

    # ================= a feature request, asked for by staff in a private crew channel =================
    crew = FakeChannel(guild, 702)
    guild.text_channels.append(crew)
    check("feature request" in sg_mod.REPORT_TOOL["description"]
          and "never refuse because of its kind" in "\n".join(await sg.guide_prompt_lines(guild)),
          "the AI is told to send what it's asked to, bugs and features alike")
    feature = {"kind": "feature", "title": "Setting for what closing the window does",
               "what": "Choose: taskbar only (closing quits), tray only, or both (today's behaviour).",
               "steps": "Some people expect the close button to quit."}
    session = claude_mod.Session()
    session.messages.append({"role": "user", "content": "Brad: open this as an issue on GitHub"})
    client.queue.append(response([Block("tool_use", name="starglance_report_issue", input=feature)], "tool_use"))
    client.queue.append(response([Block("text", "Sent to the team for review.")], "end_turn"))
    await cc._call_claude(client, "claude-sonnet-5-5", session, brad, channel=crew)
    told = client.calls[-1]["messages"][-1]["content"][0]["content"]
    check(told.startswith('Sent to staff for review as a feature request, "Setting for what closing'), told)
    fdid, fdraft = next((d, v) for d, v in (await sg.config.guild(guild).issue_drafts()).items()
                        if v["report"]["kind"] == "feature")
    fcard = review.messages[fdraft["card"]["message"]]
    text = card_text(fcard)
    check("### 🛰️ Feature request: Setting for what closing the window does" in text
          and "**Anywhere in Starglance**" in text and "**What they want**\nChoose: taskbar only" in text
          and "**Why it would help**" in text and "Version ?" not in text
          and f"[The conversation](<https://discord.com/channels/{guild.id}/702>)" in text, text)
    check(review.messages[fdraft["ping"]].content.startswith("🛰️ <@&55> A feature request to review:"), "the ping says so")
    i = FakeInteraction(bot, guild, brad, review, message=fcard)
    await sg.on_bug_button(i, "edit", fdid)
    check(i.response.calls[-1][1].title == "Edit the feature request"
          and not i.response.calls[-1][1].fields["version"].required, "its edit form fits a feature request")
    await sg.on_bug_button(FakeInteraction(bot, guild, brad, review, message=fcard), "file", fdid)
    url, payload = posted[-1]
    check(payload["labels"] == ["enhancement"] and payload["body"].startswith("### What's wanted\n\nChoose: taskbar")
          and "### Why it would help\n\nSome people expect" in payload["body"] and "What happened" not in payload["body"]
          and "Requested in the Starglance Discord" in payload["body"], payload)
    check(crew.sent[-1].content == f"🛰️ <@{brad.id}> The team filed your feature request: "
                                   "https://github.com/bradqui/starglance/issues/151", crew.sent[-1].content)
    check(bugs.clean_report({"kind": "feature", "what": "x"})["part"] == ""
          and bugs.clean_report({"what": "x"})["part"] == "Something else", "only bugs need a 'Where'")

    async def token_ok():
        return "Works"
    real_status, sg.token_status = sg.token_status, token_ok
    view = card_text(await sg.settings_view(guild))
    check("**Issue reports go to** · <#700>" in view and "**Issue reports per person** · 3 a day (staff: no limit)" in view
          and "**GitHub token** · Works" in view, "on the settings card")
    sg.token_status = real_status

    # ================= a token GitHub refuses: reads go on without it =================
    class FakeResp:
        def __init__(self, status, data):
            self.status, self.data = status, data

        async def json(self, content_type=None):
            return self.data

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    seen = []

    class FakeSession:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def get(self, url, params=None, headers=None):
            seen.append("Authorization" in (headers or {}))
            if "Authorization" in (headers or {}):
                return FakeResp(401, {"message": "Bad credentials"})
            return FakeResp(200, {"items": []})

    real_session = sg_mod.aiohttp.ClientSession
    sg_mod.aiohttp.ClientSession = FakeSession
    try:
        sg2 = sg_mod.Starglance(bot)
        data = await sg2._http_json("https://api.github.com/search/issues", {"q": "x"})
        status = await sg2.token_status()
    finally:
        sg_mod.aiohttp.ClientSession = real_session
    check(data == {"items": []} and seen[:2] == [True, False] and "refused the token" in sg2.token_problem,
          f"a refused token: the read is tried again without it: {seen}")
    check(status.startswith("⚠️ GitHub refused it (401)"), status)
    await sg.starglance_issues.callback(sg, ctx, None)
    check("starglance_report_issue" not in [t["name"] for t in sg.guide_tools(guild)], "switched off again")

    passed = sum(ok for ok, _ in results)
    print(f"{passed}/{len(results)} checks passed")


asyncio.run(main())

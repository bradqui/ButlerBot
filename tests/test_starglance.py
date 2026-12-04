"""
Starglance help: the docs and code lookups (downloaded from GitHub, faked here), GitHub issues, the AI chat hooks
(lookups and prompt only where switched on, more lookup rounds, product questions count toward the limit), help
channels (a forum post is answered; a text channel message gets a thread; the asker's follow-ups need no @mention;
Solved and Ask a human), and the AI chat reading zips and the end of long logs.
"""
import asyncio
import io
import tarfile
import zipfile
from types import SimpleNamespace
from unittest.mock import MagicMock

from harness import FakeGuild, FakeInteraction, FakeMessage, TestBot, card_text, dcommands, load

import discord   # (the harness puts the test libraries on the path)

sg_mod = load("starglance", "starglance")
claude_mod = load("claude", "claude")
FakeMessage._state = None
results = []


def check(cond, label):
    results.append((bool(cond), label))
    if not cond:
        print("FAIL:", label)


# ---------------- fakes ----------------

FAQ = '''# FAQ and troubleshooting

## It says "Waiting for Star Citizen"

- Is the game's telemetry switched on? **Settings → Agent → Game telemetry** should say **On**.

```sh
# not a heading
starglance installs
```

## My antivirus flagged it {#antivirus}

Report it as a false positive.
'''
GETTING_STARTED = '''---
title: Getting started
---
Starglance runs on the Windows PC you play on.

## Install it

Open `starglance.exe`.
'''
HUB_API = '''# Hub API

## Bot API (v1)

`GET /api/v1/fleet` lists members.
'''
AGENT = "\n".join([
    "import logging",
    "",
    "def wait_for_game():",
    "    log.info('Waiting for Star Citizen')",
    "    return TELEMETRY_PORT",
    "",
    "TELEMETRY_PORT = 8740",
] + [f"# filler line {n}" for n in range(300)])


def tarball(files, top="starglance-abc123"):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        for path, text in files.items():
            data = text.encode() if isinstance(text, str) else text
            info = tarfile.TarInfo(f"{top}/{path}" if not path.startswith("/") else path)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        link = tarfile.TarInfo(f"{top}/agent/link.py")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        tar.addfile(link)
    return raw.getvalue()


def source(version_note):
    return {
        "site/faq.md": FAQ, "site/guide/getting-started.md": GETTING_STARTED, "site/index.md": "# Starglance\n\nHi.",
        "docs/HUB_API.md": HUB_API, "README.md": "# Starglance\n\nA companion app.",
        "CHANGELOG.md": "# Changelog\n\n## 1.3.0\n\n- New things.",
        "agent/starglance/agent.py": AGENT + f"\n# {version_note}",
        "hub/starglance_hub/app.py": "def refresh_setup():\n    return '/join/abc'\n",
        "web/node_modules/x/index.js": "skip me", "fixtures/big.json": "{}", "brand/logo.png": "png",
        "uv.lock": "lock", "agent/huge.py": "x" * (500 * 1024),
        "../evil.py": "nope",
    }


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
        self.messages = Messages()
        self.beta = SimpleNamespace(messages=Messages())


class FakeForum(discord.ForumChannel):
    def __init__(self, guild, cid, tags=()):
        self.guild, self.id, self.name = guild, cid, "help"
        self._tags = list(tags)

    mention = property(lambda s: f"<#{s.id}>")
    available_tags = property(lambda s: s._tags)

    def permissions_for(self, member):
        return discord.Permissions.all()


class FakeText(discord.TextChannel):
    def __init__(self, guild, cid):
        self.guild, self.id, self.name = guild, cid, "support"
        self.sent = []

    mention = property(lambda s: f"<#{s.id}>")

    def permissions_for(self, member):
        return discord.Permissions.all()


class FakeThread(discord.Thread):
    def __init__(self, guild, tid, parent, owner_id):
        self.guild, self.id, self.name = guild, tid, "a question"
        self.parent_id, self.owner_id, self._parent = parent.id, owner_id, parent
        self.sent, self.edits, self._tags = [], [], []

    parent = property(lambda s: s._parent)
    applied_tags = property(lambda s: s._tags)
    mention = property(lambda s: f"<#{s.id}>")

    async def send(self, content=None, **kw):
        msg = FakeMessage(self, content, author=self.guild.me, **kw)
        self.sent.append(msg)
        return msg

    def typing(self):
        return self.guild.channel.typing()

    def history(self, **kw):
        async def gen():
            return
            yield
        return gen()

    async def edit(self, **kw):
        self.edits.append(kw)


def labels(view):
    return [getattr(b, "item", b).label for b in view.children]


def tag(tid, name):
    t = discord.ForumTag(name=name)
    t.id = tid
    return t


async def main():
    # ================= pure helpers =================
    check(sg_mod.vitepress_slug('It says "Waiting for Star Citizen"') == "it-says-waiting-for-star-citizen",
          sg_mod.vitepress_slug('It says "Waiting for Star Citizen"'))
    check(sg_mod.github_slug("Bot API (v1)") == "bot-api-v1", sg_mod.github_slug("Bot API (v1)"))
    page = sg_mod.parse_page("faq", FAQ, "https://www.starglance.app/faq", site=True)
    heads = [s.heading for s in page.sections]
    check(page.title == "FAQ and troubleshooting" and heads == ["FAQ and troubleshooting",
          'It says "Waiting for Star Citizen"', "My antivirus flagged it"], f"sections, not code comments: {heads}")
    check(page.sections[1].url.endswith("/faq#it-says-waiting-for-star-citizen")
          and page.sections[2].url.endswith("#antivirus"), "section links, custom anchors too")
    gs = sg_mod.parse_page("guide/getting-started", GETTING_STARTED, "u", site=True)
    check(gs.title == "Getting started" and not gs.text.startswith("---"), "front matter title")
    check(sg_mod.site_page("site/guide/cockpit.md") == ("guide/cockpit", "https://www.starglance.app/guide/cockpit")
          and sg_mod.site_page("site/index.md") == ("home", "https://www.starglance.app/"), "site page links")

    files = {"agent/starglance/agent.py": AGENT, "hub/app.py": "x = 1\nwait_for_game()\n", "agent/other/agent.py": ""}
    found = sg_mod.code_search(files, "waiting for star citizen")
    check("agent/starglance/agent.py:4:" in found and "1 matching lines" in found, found)
    check("hub/app.py:2:" in sg_mod.code_search(files, "wait_for_game", under="hub")
          and "agent/" not in sg_mod.code_search(files, "wait_for_game", under="hub"), "search under a folder")
    check("agent/starglance/agent.py:7:" in sg_mod.code_search(files, r"PORT\s*=\s*\d+", regex=True), "regex search")
    check(sg_mod.code_search(files, "(", regex=True).startswith("That regular expression"), "bad regex explained")
    read = sg_mod.code_read(files, "starglance/agent.py", 3, 5)
    check(read.startswith("agent/starglance/agent.py (lines 3-5 of 307)") and "3  def wait_for_game():" in read, read)
    check(sg_mod.code_read(files, "agent.py", None, None).startswith("Several files match"), "ambiguous file")
    check(sg_mod.code_read(files, "agent/starglance/agent.py", 1, 900).count("\n") == sg_mod.READ_LINES,
          "reads at most 250 lines")
    check("starglance/ (1 files)" in sg_mod.code_list(files, "agent") and "hub/ (1 files)" in sg_mod.code_list(files, ""),
          sg_mod.code_list(files, "agent"))

    # Downloads are read to the end, chunk by chunk (content.read(n) stops after the first chunk), and capped.
    class Content:
        def __init__(self, chunks):
            self.chunks = chunks

        async def iter_chunked(self, size):
            for c in self.chunks:
                yield c
    check(await sg_mod.read_all(Content([b"ab", b"cd", b"e"]), 10) == b"abcde", "every chunk is read")
    try:
        await sg_mod.read_all(Content([b"x" * 6, b"y" * 6]), 10)
        check(False, "too large: refused")
    except RuntimeError:
        check(True, "too large: refused")

    # ================= downloading from GitHub (faked) =================
    guild = FakeGuild()
    guild.self_role = None
    brad, alex, sam = guild.add(1, "Brad", admin=True), guild.add(2, "Alex"), guild.add(3, "Sam")
    other = FakeGuild(2)
    other.self_role = None
    bot = TestBot(guild)
    sg = sg_mod.Starglance(bot)
    await bot.add_cog(sg)
    sg.refresh_loop.cancel()
    sg.ops_loop.cancel()
    gh = {"releases": [{"tag_name": "v1.3.0", "published_at": "2026-12-01T10:00:00Z", "html_url": "r130"},
                       {"tag_name": "v1.2.4", "published_at": "2026-11-20T10:00:00Z"},
                       {"tag_name": "v1.2.0-draft", "draft": True},
                       {"tag_name": "v1.2.3", "published_at": "2026-11-10T10:00:00Z"},
                       {"tag_name": "v1.2.2", "published_at": "2026-11-01T10:00:00Z"}],
          "sha": "abc123"}
    downloads, api = [], []

    async def http_json(url, params=None):
        api.append((url, params))
        if url.endswith("/releases"):
            return gh["releases"]
        if url.endswith("/commits/main"):
            return {"sha": gh["sha"]}
        if url.endswith("/search/issues"):
            return {"total_count": 1, "items": [{"number": 42, "state": "open", "title": "Cockpit stuck waiting",
                                                 "labels": [{"name": "bug"}], "updated_at": "2026-12-02T00:00:00Z",
                                                 "html_url": "https://github.com/bradqui/starglance/issues/42",
                                                 "body": "It never connects.\n\nSteps..."}]}
        if url.endswith("/issues/42"):
            return {"number": 42, "title": "Cockpit stuck waiting", "state": "closed", "comments": 1, "labels": [],
                    "html_url": "u42", "created_at": "2026-11-30", "closed_at": "2026-12-02", "body": "It never connects."}
        if url.endswith("/issues/42/comments"):
            return [{"created_at": "2026-12-02", "body": "Fixed in 1.3.0."}]
        raise AssertionError(url)

    async def http_bytes(url):
        downloads.append(url)
        ref = url.rsplit("/", 1)[-1]
        return tarball(source(f"version {ref}"))
    sg._http_json, sg._http_bytes = http_json, http_bytes

    line = await sg.refresh()
    check(line.startswith("✅ Downloaded 4 versions: 1.3.0, 1.2.4, 1.2.3, main"), line)
    check(any(u.endswith("tar.gz/refs/tags/v1.3.0") for u in downloads) and downloads[-1].endswith("tar.gz/abc123"),
          downloads)
    check(sg.versions() == ["1.3.0", "1.2.4", "1.2.3", "main"], f"newest releases, no drafts: {sg.versions()}")
    tree, _ = sg.snapshot(None)
    check(tree.label == "1.3.0" and "agent/starglance/agent.py" in tree.files and "version v1.3.0" in
          tree.files["agent/starglance/agent.py"], "latest release by default")
    kept = set(tree.files)
    check(not any(p.startswith(("web/node_modules", "fixtures", "brand")) or p in ("uv.lock", "agent/huge.py",
                                                                                   "agent/link.py")
                  for p in kept) and not any("evil" in p for p in kept), f"skipped junk, links and escapes: {kept}")
    check(sg.snapshot("v1.2.4")[0].label == "1.2.4" and sg.snapshot("main")[0].label == "main", "versions by name")
    tree, problem = sg.snapshot("1.1.0")
    check(tree is None and "1.3.0, 1.2.4, 1.2.3, main" in problem, problem)
    check(set(sg.docs) >= {"faq", "guide/getting-started", "home", "readme", "changelog", "hub-api"}, list(sg.docs))

    downloads.clear()
    check((await sg.refresh()) == "✅ Already up to date." and not downloads, "nothing new: nothing downloaded")
    gh["releases"].insert(0, {"tag_name": "v1.3.1", "published_at": "2026-12-03T10:00:00Z"})
    gh["sha"] = "def456"
    line = await sg.refresh()
    check(line.startswith("✅ Downloaded 2 versions: 1.3.1, main") and sg.versions()[-1] == "main"
          and not (sg.root / "1.2.3").exists() and (sg.root / "1.2.4").exists(), f"old release dropped: {line}")

    # A restart reads what's on disk without asking GitHub.
    sg2 = sg_mod.Starglance(bot)
    sg2._load_local()
    check(sg2.versions() == sg.versions() and set(sg2.docs) == set(sg.docs), "a restart reads the disk")

    # ================= lookups =================
    found = sg.docs_lookup([], "waiting for star citizen telemetry")
    check(found.startswith("## FAQ and troubleshooting › It says \"Waiting for Star Citizen\"\n"
                           "https://www.starglance.app/faq#it-says-waiting-for-star-citizen"), found[:200])
    found = sg.docs_lookup(["guide/getting-started", "nope"], "")
    check("# Getting started\nhttps://www.starglance.app/guide/getting-started" in found and "no page 'nope'" in found,
          found[:300])
    check("Bot API (v1)" in sg.docs_lookup(["hub-api"], "") and
          "blob/main/docs/HUB_API.md#bot-api-v1" in sg.docs_lookup([], "api v1 fleet members"), "repo docs too")
    code = await sg.code_lookup({"action": "search", "query": "Waiting for Star Citizen", "version": "1.2.4"})
    check(code.startswith("[Starglance 1.2.4]\n") and "agent/starglance/agent.py:4:" in code, code[:200])
    code = await sg.code_lookup({"action": "read", "path": "hub/starglance_hub/app.py"})
    check("[Starglance 1.3.1]" in code and "1  def refresh_setup():" in code, code)
    issues = await sg.issues_lookup({"search": "cockpit waiting"})
    check("#42 [open issue] Cockpit stuck waiting (labels: bug)" in issues and "It never connects." in issues, issues)
    calls = len(api)
    await sg.issues_lookup({"search": "cockpit waiting"})
    check(len(api) == calls, "issue searches are cached")
    issue = await sg.issues_lookup({"number": 42})
    check(issue.startswith("Issue #42: Cockpit stuck waiting [closed]") and "Fixed in 1.3.0." in issue, issue)

    # ================= the AI chat: only where it's on =================
    cc = claude_mod.ClaudeChat(bot)
    await bot.add_cog(cc)
    cc._reply_cooldown = dcommands.CooldownMapping.from_cooldown(1000, 1, dcommands.BucketType.user)
    client = Client()

    async def get_client():
        return client
    cc._get_client = get_client
    check(sg.guide_tools(guild) == [] and "starglance_docs" not in cc._lookup_tools(guild), "off by default")
    check(not await sg.guide_prompt_lines(guild), "no prompt section while off")
    await sg.set_ai(guild, True)
    check({"starglance_docs", "starglance_code", "starglance_issues"} <= set(cc._lookup_tools(guild))
          and "starglance_docs" not in cc._lookup_tools(other), "only in servers that switch it on")
    sg2 = sg_mod.Starglance(bot)
    sg2.config = sg.config
    await sg2.cog_load()
    sg2.refresh_loop.cancel()
    sg2.ops_loop.cancel()
    check(sg2.ai_on(guild) and not sg2.ai_on(other), "switched on stays on after a reload")
    prompt = await cc._system_prompt(guild, False, False, lookups=True)
    check("Starglance:" in prompt and "1.3.1 (the latest, released 2026-12-03)" in prompt
          and "- faq: FAQ and troubleshooting; It says \"Waiting for Star Citizen\" · My antivirus flagged it" in prompt
          and prompt.rstrip().splitlines()[-1].startswith("Today's date"), "prompt: product, versions, docs map")
    check("You're also the expert on Starglance" not in await cc._system_prompt(other, False, False),
          "not in other servers")
    check(await sg.guide_call_tool("starglance_docs", {"search": "x"}, SimpleNamespace(guild=other))
          == "Starglance lookups aren't on in this server.", "lookups refuse other servers")

    # Reading code takes more rounds than the usual 3; product lookups count toward the daily limit.
    session = claude_mod.Session()
    session.messages.append({"role": "user", "content": "Alex: why does it say waiting?"})
    for n in range(5):
        client.queue.append(response([Block("tool_use", name="starglance_code",
                                            input={"action": "search", "query": "waiting"})], "tool_use"))
    client.queue.append(response([Block("text", "It's waiting for the telemetry stream: agent.py line 4.")], "end_turn"))
    turn = await cc._call_claude(client, "claude-sonnet-5-5", session, alex)
    check(turn.text.startswith("It's waiting") and not client.queue, "six rounds of lookups are allowed here")
    check(not turn.about_bot and turn.looked_up, "counts toward the daily limit, links without previews")
    results_sent = client.calls[-1]["messages"][-1]["content"][0]["content"]
    check(results_sent.startswith("[Starglance 1.3.1]"), "the code lookup's result went back")

    # ================= a forum help channel =================
    solved_tag = tag(77, "Solved")
    forum = FakeForum(guild, 600, tags=[tag(76, "Bug"), solved_tag])
    guild.forums.append(forum)
    threads = {}
    base_lookup = guild.get_channel_or_thread
    guild.get_channel_or_thread = lambda cid: threads.get(cid) or base_lookup(cid)
    helper = discord.Object(55)
    helper.mention, helper.name = "<@&55>", "Support"
    guild.get_role = lambda rid: helper if rid == 55 else None
    await sg.set_ai(guild, False)
    line = await sg.set_support(guild, forum, True)
    check(line.startswith("✅ <#600> is a help channel. Each post there gets an answer.")
          and "turned it on" in line and sg.ai_on(guild), line)
    check((await sg.set_support(guild, forum, True)).startswith("⚠️"), "already a help channel")
    check((await sg.set_support(guild, guild.channel, True)).startswith("❌"), "only forums and text channels")
    await sg.config.guild(guild).human_role.set(55)

    post = FakeThread(guild, 700, forum, owner_id=alex.id)
    threads[700] = post
    question = FakeMessage(post, "My cockpit says Waiting for Star Citizen", author=alex)
    client.queue.append(response([Block("tool_use", name="starglance_docs", input={"pages": ["faq"]})], "tool_use"))
    client.queue.append(response([Block("text", "Switch on the game's telemetry: https://www.starglance.app/faq")],
                                 "end_turn"))
    calls = len(client.calls)
    await cc.on_message_without_command(question)
    answer = post.sent[-1] if post.sent else None
    check(len(client.calls) == calls + 2 and answer is not None and answer.content.startswith("Switch on"),
          "a forum post is answered without an @mention")
    check(answer.kw.get("suppress_embeds") and labels(answer.view) == ["Solved", "Ask a human"],
          f"no preview card; Solved and Ask a human on the first answer: {answer.view}")
    custom = [getattr(b, 'item', b).custom_id for b in answer.view.children]
    check(custom == ["sg:help:solved:700", "sg:help:human:700"], custom)

    client.queue.append(response([Block("text", "Then restart the game.")], "end_turn"))
    await cc.on_message_without_command(FakeMessage(post, "I switched it on, still waiting", author=alex))
    check(post.sent[-1].content == "Then restart the game." and post.sent[-1].view is None,
          "the asker's follow-up is answered; buttons only on the first answer")
    calls = len(client.calls)
    await cc.on_message_without_command(FakeMessage(post, "same here lol", author=sam))
    check(len(client.calls) == calls, "someone else chatting isn't answered")
    pinged = FakeMessage(post, "is this a bug?", author=sam)
    pinged.mentions = [guild.me]
    client.queue.append(response([Block("text", "Not a bug.")], "end_turn"))
    await cc.on_message_without_command(pinged)
    check(len(client.calls) == calls + 1, "anyone who @mentions the bot is answered")

    # Ask a human: staff are pinged; the bot then answers only @mentions
    i = FakeInteraction(bot, guild, sam, post, message=answer)
    await sg.on_help_button(i, "human", 700)
    check(i.response.calls[-1][1].startswith("🔒"), "only the asker or staff")
    i = FakeInteraction(bot, guild, alex, post, message=answer)
    await sg.on_help_button(i, "human", 700)
    ping = post.sent[-1]
    check(ping.content.startswith("🙋 <@&55> **Alex** would like a person to help with this.")
          and ping.kw["allowed_mentions"].roles == [helper] and not ping.kw["allowed_mentions"].users,
          f"pings just the support role: {ping.content}")
    check(labels(answer.view) == ["Solved"], "Ask a human is gone from the answer")
    calls = len(client.calls)
    await cc.on_message_without_command(FakeMessage(post, "still broken", author=alex))
    check(len(client.calls) == calls, "after Ask a human, the asker's messages are left to people")
    i = FakeInteraction(bot, guild, alex, post, message=answer)
    await sg.on_help_button(i, "human", 700)
    check(i.response.calls[-1][1].startswith("⚠️"), "asked once")

    i = FakeInteraction(bot, guild, alex, post, message=answer)
    await sg.on_help_button(i, "solved", 700)
    check(post.sent[-1].content == "✅ **Alex** marked this solved." and answer.view is None
          and post.edits[-1] == {"archived": True, "applied_tags": [solved_tag]}, f"solved: {post.edits}")
    check((await sg.config.guild(guild).threads())["700"]["solved"], "remembered")

    # ================= a text help channel: each question gets a thread =================
    text_help = FakeText(guild, 610)
    guild.text_channels.append(text_help)
    line = await sg.set_support(guild, text_help, True)
    check("Each new message there gets its own thread" in line, line)
    asked = FakeMessage(text_help, "How do I link a second PC?", author=sam)
    made = []

    async def create_thread(name, auto_archive_duration=None):
        t = FakeThread(guild, 701, text_help, owner_id=None)
        t.name = name
        threads[701] = t
        made.append(t)
        return t
    asked.create_thread = create_thread
    calls = len(client.calls)
    await cc.on_message_without_command(asked)
    check(len(client.calls) == calls, "the AI chat's own listener leaves it to Starglance")
    client.queue.append(response([Block("text", "See Other devices.")], "end_turn"))
    await sg.on_message_without_command(asked)
    check(made and made[0].name == "How do I link a second PC?" and made[0].sent
          and made[0].sent[-1].content == "See Other devices." and made[0].sent[-1].view is not None,
          "a thread named after the question, answered there with the buttons")
    check((await sg.config.guild(guild).threads())["701"]["owner"] == sam.id, "the asker owns the thread")
    client.queue.append(response([Block("text", "Yes, the same invite.")], "end_turn"))
    await cc.on_message_without_command(FakeMessage(made[0], "same invite?", author=sam))
    check(made[0].sent[-1].content == "Yes, the same invite.", "follow-ups in that thread are answered")
    check("How do I link" in client.calls[-2]["messages"][0]["content"][-1]["text"]
          and "same invite?" in client.calls[-1]["messages"][-1]["content"][-1]["text"]
          and len(client.calls[-1]["messages"]) == 3, "one conversation per thread")

    view = await sg.settings_view(guild)
    text = card_text(view)
    check("**AI knows Starglance** · On" in text and "**Help channels** · <#600>, <#610>" in text
          and "**Ask a human pings** · <@&55>" in text and "1.3.1, 1.2.4, 1.3.0, main" not in text
          and "**Docs and code** · 1.3.1, 1.3.0, 1.2.4, main · checked <t:" in text, text)

    # ================= the AI chat reads zips and long logs =================
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as z:
        z.writestr("logs/starglance.log", "\n".join(f"line {n}" for n in range(20000)))
        z.writestr("report.json", '{"version": "1.3.1"}')
        z.writestr("shot.png", b"\x89PNG")
    text = claude_mod.zip_text(raw.getvalue(), "Starglance-report.zip")
    check(text.startswith("Contents of attached zip Starglance-report.zip (3 files):") and "- shot.png" in text
          and "logs/starglance.log (only its last part):" in text and "line 19999" in text and "line 1\n" not in text
          and '"version": "1.3.1"' in text and "\x89PNG" not in text, text[:300])
    check(claude_mod.zip_text(b"not a zip", "x.zip") is None, "not a zip")

    def attachment(name, data, ctype=""):
        async def read():
            return data
        return SimpleNamespace(filename=name, content_type=ctype, size=len(data), read=read)
    block, note = await cc._attachment_block(attachment("Starglance-report.zip", raw.getvalue(), "application/zip"))
    check(block["type"] == "text" and "line 19999" in block["text"] and note is None, "a zip attachment is read")
    big_log = ("\n".join(f"entry {n}" for n in range(40000))).encode()
    block, note = await cc._attachment_block(attachment("starglance.log", big_log))
    check(block and "starglance.log (only its last part)" in block["text"] and "entry 39999" in block["text"]
          and "entry 0\n" not in block["text"], "a long log is read from the end")
    block, note = await cc._attachment_block(attachment("data.json", b"x" * 200_000))
    check(block is None and "too large" in note, "other big text files are still refused")

    passed = sum(ok for ok, _ in results)
    print(f"{passed}/{len(results)} checks passed")


asyncio.run(main())

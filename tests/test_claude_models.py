"""
The AI chat's models come from Anthropic's list, so a new release shows up without a bot update: newer models than
the price table knows are priced like their family's newest known one, older ones aren't offered, and `sonnet`, `opus`
and `haiku` always mean the newest of each. Settings that named the newest model before follow its family from now
on. Also: a strict tool's call that doesn't match its schema (Sonnet and Opus 5.6) is asked again, never acted on.
"""
import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

from harness import FakeGuild, FakeMessage, TestBot, card_text, load

claude_mod = load("claude", "claude")
FakeMessage._state = None
results = []


def check(cond, label):
    results.append((bool(cond), label))
    if not cond:
        print("FAIL:", label)


def listed(mid, name, effort=True):
    """A model the way the SDK gives it: typed fields, or (older releases) capabilities as a plain dict."""
    return SimpleNamespace(id=mid, display_name=name, capabilities={"effort": {"supported": effort}})


LIST = [listed("claude-sonnet-5-7", "Claude Sonnet 5.7"), listed("claude-sonnet-5-6", "Claude Sonnet 5.6"),
        listed("claude-opus-5-6", "Claude Opus 5.6"), listed("claude-opus-5-5", "Claude Opus 5.5"),
        listed("claude-opus-4-8", "Claude Opus 4.8"), listed("claude-haiku-5-5", "Claude Haiku 5.5"),
        listed("claude-haiku-6", "Claude Haiku 6", effort=False), listed("claude-haiku-4-5-20251001", "Haiku 4.5"),
        listed("claude-fable-5-2", "Claude Fable 5.2")]


class Block:
    def __init__(self, type, text=None, name=None, input=None):
        self.type, self.text, self.name, self.input, self.citations = type, text, name, input, None


def response(blocks, stop):
    r = MagicMock()
    r.model, r.stop_reason, r.content = "claude-sonnet-5-6", stop, blocks
    r.usage = MagicMock(input_tokens=100, output_tokens=20, cache_read_input_tokens=0,
                        cache_creation_input_tokens=0, server_tool_use=None)
    return r


class Client:
    def __init__(self, models=None, fail=None):
        self.queue, self.calls, self.model_reads = [], [], 0
        outer = self

        class Messages:
            async def create(self, **kw):
                outer.calls.append(kw)
                return outer.queue.pop(0)

        class Models:
            async def _items(self):
                outer.model_reads += 1
                if fail:
                    raise fail
                for m in models or []:
                    yield m

            def list(self, **kw):
                return self._items()
        self.messages, self.models = Messages(), Models()
        self.beta = SimpleNamespace(messages=Messages())


async def main():
    m = claude_mod
    # ---- reading what people type ----
    for typed, want in (("sonnet", "sonnet"), ("Sonnet 5.6", "claude-sonnet-5-6"), ("sonnet-5.5", "claude-sonnet-5-5"),
                        ("claude-opus-5-6", "claude-opus-5-6"), ("opus5.5", "claude-opus-5-5"), ("  HAIKU ", "haiku"),
                        ("sonnet 4.6", None), ("gpt5", None), ("fable", None)):
        check(m.parse_model(typed) == want, f"{typed!r} -> {m.parse_model(typed)!r}")
    check(m.model_id("sonnet") == "claude-sonnet-5-6" and m.model_id("opus") == "claude-opus-5-6"
          and m.model_id("claude-sonnet-5-5") == "claude-sonnet-5-5" and m.model_id("claude-nope") is None,
          "a family is its newest model")
    check(m.short_name("claude-sonnet-5-6") == "sonnet" and m.short_name("claude-sonnet-5-5") == "sonnet-5.5",
          "the name to type")

    # ---- Anthropic's list ----
    found = m.models_from_list([(x.id, x.display_name, (x.capabilities or {}).get("effort", {}).get("supported"))
                                for x in LIST if hasattr(x, "capabilities")] + [("claude-sonnet-6", None, None)])
    check(list(found) == ["claude-sonnet-6", "claude-sonnet-5-7", "claude-sonnet-5-6", "claude-opus-5-6",
                          "claude-opus-5-5", "claude-haiku-5-5"], f"newest first, family by family: {list(found)}")
    new = found["claude-sonnet-5-7"]
    check(new.name == "Sonnet 5.7" and new.assumed and (new.input, new.output, new.cache_read, new.fallback)
          == (2.0, 10.0, 0.10, True), "a new Sonnet is priced like the newest known one")
    check(found["claude-sonnet-6"].name == "Sonnet 6" and not found["claude-sonnet-5-6"].assumed,
          "no display name: one from its ID")
    check("claude-sonnet-5-5" not in found and "claude-opus-4-8" not in found and "claude-haiku-6" not in found,
          "gone from the list, older than the table, or without effort: not offered")

    guild = FakeGuild()
    brad, alex = guild.add(1, "Brad", admin=True), guild.add(2, "Alex")
    channel = guild.channel
    bot = TestBot(guild)
    bot.loop = asyncio.get_running_loop()
    cc = m.ClaudeChat(bot)
    client = Client(LIST)

    async def get_client():
        return client
    cc._get_client = get_client

    # ---- settings from before follow each family's newest ----
    await cc.config.default_model.set("claude-sonnet-5-5")
    await cc.config.guide_model.set("claude-haiku-5-5")
    await cc.config.allowed_models.set(["claude-sonnet-5-5", "claude-opus-5-5", "sonnet", "claude-opus-4-8"])
    await cc.config.channel(channel).model.set("claude-opus-5-5")
    await bot.add_cog(cc)
    await asyncio.sleep(0)
    check(await cc.config.default_model() == "sonnet" and await cc.config.guide_model() == "haiku"
          and await cc.config.allowed_models() == ["sonnet", "opus", "claude-opus-4-8"]
          and await cc.config.channel(channel).model() == "opus", "followed")
    await cc.config.default_model.set("claude-sonnet-5-5")
    await cc._follow_newest()
    check(await cc.config.default_model() == "claude-sonnet-5-5", "only once: a model picked since stays picked")
    await cc.config.default_model.set("sonnet")

    check(client.model_reads == 1 and "claude-sonnet-5-7" in m.MODELS and "claude-sonnet-5-5" not in m.MODELS,
          f"read at load ({client.model_reads})")
    check(await cc._model_for("CHANNEL_1", alex, channel) == "claude-opus-5-6", "the channel's opus is the newest")
    await cc.config.channel(channel).model.set("claude-sonnet-5-5")   # a model that's gone from the list
    check(await cc._model_for("CHANNEL_1", alex, channel) == "claude-sonnet-5-7", "gone: the default")

    async def run(author, content):
        ctx = await bot.get_context(FakeMessage(channel, content, author=author))
        await bot.invoke(ctx)
        return channel.sent[-1]

    text = card_text(await run(alex, "!claude models"))
    check(client.model_reads == 1 and "**Sonnet 5.7**\n-# `sonnet` · $2 in, $10 out per 1M tokens (assumed) · allowed · "
          "default" in text and "**Sonnet 5.6**\n-# `sonnet-5.6` · $2 in, $10 out per 1M tokens · not allowed" in text
          and "**Opus 5.6**\n-# `opus` · $4 in, $20 out per 1M tokens · allowed" in text
          and "**Haiku 5.5**\n-# `haiku` · $0.1 in, $0.5 out per 1M tokens · not allowed · no web search" in text
          and "⚠️" not in text, text)
    out = (await run(alex, "!claude channelmodel sonnet 5.6")).content
    check(out.startswith("❌ That model isn't available."), out)
    out = (await run(alex, "!claude channelmodel opus")).content
    check(out == f"✅ {channel.mention} now uses Newest Opus (now Opus 5.6).", out)
    out = (await run(brad, "!claude allowmodel sonnet 5.6")).content
    check(out.startswith("✅ Sonnet 5.6 (`claude-sonnet-5-6`) can now be chosen."), out)
    out = (await run(brad, "!claude disallowmodel opus 5.6")).content
    check(out.startswith("✅") and "opus" not in await cc.config.allowed_models(), "the same model, by either name")
    out = (await run(brad, "!claude defaultmodel opus 5.5")).content
    check(out == "✅ Default model is now Opus 5.5 (`claude-opus-5-5`).", out)
    await cc.config.default_model.set("sonnet")

    # the list can't be read: what was known stays, and the board says so
    cc._models_at = float("-inf")
    client.models = Client(fail=RuntimeError("no")).models
    text = card_text(await run(alex, "!claude models"))
    check(text.startswith("### 🤖 AI models\n⚠️ I couldn't read Anthropic's list of models just now")
          and "Sonnet 5.7" in text, text)

    # ---- a strict tool's call that doesn't match its schema ----
    session = m.Session()
    session.messages.append({"role": "user", "content": "Alex: what can I do here?"})
    bad = response([Block("tool_use", name="bot_commands", input={"sections": ["Half"]})], "schema_enforcement_failed")
    client.queue = [bad, response([Block("text", "Plenty.")], "end_turn")]
    turn = await cc._call_claude(client, "claude-sonnet-5-7", session, alex)
    check(turn.text == "Plenty." and len(client.calls) == 2 and not turn.looked_up, "asked again, the bad call unused")
    client.calls.clear()
    client.queue = [bad, bad]
    turn = await cc._call_claude(client, "claude-sonnet-5-7", session, alex)
    check(turn.text == "" and turn.stop_reason == "schema_enforcement_failed" and len(client.calls) == 2,
          "twice: no answer, nothing run")
    usage = await cc.config.member(alex).usage()
    check(usage["requests"] == 2 and abs(usage["cost"] - 4 * (100 * 2 + 20 * 10) / 1e6) < 1e-9,
          f"every try is paid for, at the assumed price: {usage}")

    print(f"{sum(ok for ok, _ in results)}/{len(results)} checks passed")


asyncio.run(main())

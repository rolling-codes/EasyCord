"""Offline regressions for AI orchestration and conversation lifetimes."""
import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from easycord.conversation_memory import ConversationMemory
from easycord.orchestrator import FallbackStrategy, Orchestrator, RunContext
from easycord.tool_limits import RateLimit
from easycord.tools import ToolCall, ToolRegistry, ToolSafety


class ScriptedProvider:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.prompts = []

    async def query(self, prompt):
        self.prompts.append(prompt)
        return next(self.responses)


def context():
    return SimpleNamespace(user=SimpleNamespace(id=1), guild=None)


@pytest.mark.parametrize("ctx", [None, context()])
async def test_rejected_tools_respect_step_budget(ctx):
    provider = ScriptedProvider(
        [SimpleNamespace(tool_call=ToolCall("missing"))] * 10 + ["unexpected"]
    )
    result = await Orchestrator(FallbackStrategy([provider]), ToolRegistry()).run(
        RunContext(messages=[], ctx=ctx, max_steps=3)
    )
    assert result.text == "Max steps reached"
    assert len(provider.prompts) == 3


async def test_tool_rate_limit_is_charged_once_per_execution():
    registry = ToolRegistry()
    calls = []

    async def lookup(ctx):
        calls.append(ctx.user.id)
        return "found"

    registry.register("lookup", lookup, "Look up", ToolSafety.SAFE,
                      require_guild=False, rate_limit=RateLimit(max_calls=1))
    provider = ScriptedProvider([SimpleNamespace(tool_call=ToolCall("lookup")), "done"])
    await Orchestrator(FallbackStrategy([provider]), registry).run(
        RunContext(messages=[], ctx=context())
    )
    assert calls == [1]
    assert "tool:lookup: found" in provider.prompts[1]
    assert registry._limiter.get_stats()["total_calls"] == 1


async def test_failed_tool_error_is_sent_back_to_provider():
    registry = ToolRegistry()

    async def lookup(ctx):
        raise ValueError("record is unavailable")

    registry.register("lookup", lookup, "Look up", ToolSafety.SAFE, require_guild=False)
    provider = ScriptedProvider([SimpleNamespace(tool_call=ToolCall("lookup")), "done"])
    await Orchestrator(FallbackStrategy([provider]), registry).run(
        RunContext(messages=[], ctx=context())
    )
    assert "record is unavailable" in provider.prompts[1]


async def test_provider_timeout_falls_back_and_cancels_pending_query():
    cancelled = asyncio.Event()

    class SlowProvider:
        async def query(self, prompt):
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

    backup = ScriptedProvider(["backup reply"])
    result = await asyncio.wait_for(
        Orchestrator(FallbackStrategy([SlowProvider(), backup]), ToolRegistry()).run(
            RunContext(messages=[], ctx=None, timeout_ms=10)
        ), timeout=1,
    )
    assert result.text == "backup reply"
    assert cancelled.is_set()


async def test_slotted_provider_does_not_need_mutable_attributes():
    class Provider:
        __slots__ = ()

        async def query(self, prompt):
            return "reply"

    result = await Orchestrator(FallbackStrategy([Provider()]), ToolRegistry()).run(
        RunContext(messages=[], ctx=None)
    )
    assert result.text == "reply"


def test_active_conversation_does_not_return_expired_turns():
    memory = ConversationMemory(default_max_age_minutes=60)
    memory.add_user_message(1, "old")
    conversation = memory.get_or_create(1)
    memory.add_assistant_message(1, "recent")
    # The older turn can expire while a newer turn keeps the conversation alive.
    conversation.turns[0].timestamp = datetime.now(timezone.utc) - timedelta(minutes=61)
    assert memory.get_messages(1) == [{"role": "assistant", "content": "recent"}]


async def test_malformed_response_text_falls_back():
    broken = ScriptedProvider([SimpleNamespace(text={"unexpected": "payload"})])
    backup = ScriptedProvider(["valid reply"])
    result = await Orchestrator(FallbackStrategy([broken, backup]), ToolRegistry()).run(
        RunContext(messages=[], ctx=None)
    )
    assert result.text == "valid reply"


async def test_external_cancellation_propagates_without_querying_backup():
    started = asyncio.Event()
    cancelled = asyncio.Event()

    class WaitingProvider:
        async def query(self, prompt):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

    backup = ScriptedProvider(["must not be queried"])
    task = asyncio.create_task(
        Orchestrator(FallbackStrategy([WaitingProvider(), backup]), ToolRegistry()).run(
            RunContext(messages=[], ctx=None)
        )
    )
    await asyncio.wait_for(started.wait(), timeout=1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert cancelled.is_set()
    assert backup.prompts == []


async def test_openclaw_preserves_disabled_tools_and_permission_requirements(tmp_path):
    from easycord.plugins.openclaw import OpenClawPlugin

    registry = ToolRegistry()

    async def lookup(ctx):
        return "found"

    registry.register("disabled", lookup, "Disabled", ToolSafety.SAFE, require_guild=False)
    registry.disable("disabled")
    registry.register("permitted", lookup, "Permission gated", ToolSafety.SAFE,
                      permissions=["manage_messages"])
    ctx = context()
    ctx.guild = SimpleNamespace(id=100)
    ctx.member = SimpleNamespace(guild_permissions=SimpleNamespace(manage_messages=True))
    plugin = OpenClawPlugin(
        orchestrator=Orchestrator(FallbackStrategy([]), registry),
        store_path=str(tmp_path / "openclaw"),
    )
    sandbox, _ = await plugin._build_sandbox(ctx)
    assert {tool.name for tool in sandbox.list_available(ctx)} == {"permitted"}
    ctx.member.guild_permissions.manage_messages = False
    result = await sandbox.execute(ctx, ToolCall("permitted"))
    assert not result.success
    assert "manage_messages" in result.error
    ctx.member.guild_permissions.manage_messages = True
    registry.disable("permitted")
    assert not (await sandbox.execute(ctx, ToolCall("permitted"))).success


async def test_openclaw_filtering_does_not_charge_or_reset_tool_quota(tmp_path):
    from easycord.plugins.openclaw import OpenClawPlugin

    registry = ToolRegistry()

    async def lookup(ctx):
        return "found"

    registry.register("lookup", lookup, "Look up", ToolSafety.CONTROLLED,
                      require_guild=False, rate_limit=RateLimit(max_calls=1))
    plugin = OpenClawPlugin(
        orchestrator=Orchestrator(FallbackStrategy([]), registry),
        max_safety=ToolSafety.CONTROLLED,
        store_path=str(tmp_path / "openclaw"),
    )
    ctx = context()
    sandbox, _ = await plugin._build_sandbox(ctx)
    assert registry._limiter.get_stats()["total_calls"] == 0
    assert (await sandbox.execute(ctx, ToolCall("lookup"))).success
    next_sandbox, _ = await plugin._build_sandbox(ctx)
    result = await next_sandbox.execute(ctx, ToolCall("lookup"))
    assert not result.success
    assert "Rate limit exceeded" in result.error


@pytest.mark.parametrize("output, expected", [
    ("plain reply", "plain reply"),
    ("", ""),
    (SimpleNamespace(text="structured reply"), "structured reply"),
])
@pytest.mark.parametrize("guild_id", [None, 100])
async def test_final_response_normalization_preserves_metadata_memory_and_logging(
    output, expected, guild_id, caplog,
):
    memory = ConversationMemory()
    ctx = context()
    ctx.guild = SimpleNamespace(id=guild_id) if guild_id is not None else None
    memory.add_user_message(ctx.user.id, "hello", guild_id)
    provider = ScriptedProvider([output])
    with caplog.at_level("DEBUG", logger="easycord.orchestrator"):
        result = await Orchestrator(FallbackStrategy([provider]), ToolRegistry()).run(
            RunContext(messages=[{"role": "user", "content": "hello"}], ctx=ctx,
                       conversation_memory=memory)
        )
    assert result.text == expected
    assert result.provider is provider
    assert result.steps == 0
    assert memory.get_messages(ctx.user.id, guild_id) == [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": expected},
    ]
    assert len([record for record in caplog.records
                if "handled by provider" in record.message]) == 1


async def test_empty_structured_text_still_falls_back():
    broken = ScriptedProvider([SimpleNamespace(text="")])
    backup = ScriptedProvider(["reply"])
    result = await Orchestrator(FallbackStrategy([broken, backup]), ToolRegistry()).run(
        RunContext(messages=[], ctx=None)
    )
    assert result.text == "reply"
    assert result.provider is backup


async def test_tool_response_takes_precedence_over_structured_text_and_saves_only_final():
    registry = ToolRegistry()

    async def lookup(ctx):
        return "found"

    registry.register("lookup", lookup, "Look up", ToolSafety.SAFE, require_guild=False)
    provider = ScriptedProvider([
        SimpleNamespace(tool_call=ToolCall("lookup"), text="intermediate text"),
        SimpleNamespace(text="final text"),
    ])
    memory = ConversationMemory()
    result = await Orchestrator(FallbackStrategy([provider]), registry).run(
        RunContext(messages=[], ctx=context(), conversation_memory=memory)
    )
    assert result.text == "final text"
    assert result.provider is provider
    assert result.steps == 1
    assert "tool:lookup: found" in provider.prompts[1]
    assert "intermediate text" not in provider.prompts[1]
    assert memory.get_messages(1) == [{"role": "assistant", "content": "final text"}]

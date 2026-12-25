"""Behavior contracts for consolidated form preparation and member moves."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from easycord._context_moderation import ModerationMixin
from easycord.builders.modal import ModalBuilder


@pytest.mark.parametrize("channel_type", [discord.VoiceChannel, discord.StageChannel])
@pytest.mark.parametrize("reason", [None, "Move to meeting"])
async def test_move_member_resolves_cached_voice_target(channel_type, reason):
    channel = MagicMock(spec=channel_type)
    client = SimpleNamespace(get_channel=MagicMock(return_value=channel))
    ctx = ModerationMixin()
    ctx.interaction = SimpleNamespace(client=client)
    member = SimpleNamespace(edit=AsyncMock(return_value=object()))

    assert await ctx.move_member(member, 123, reason=reason) is None
    client.get_channel.assert_called_once_with(123)
    member.edit.assert_awaited_once_with(voice_channel=channel, reason=reason)


async def test_move_member_disconnect_skips_channel_resolution():
    ctx = ModerationMixin()
    member = SimpleNamespace(edit=AsyncMock())
    assert await ctx.move_member(member, None) is None
    member.edit.assert_awaited_once_with(voice_channel=None, reason=None)


@pytest.mark.parametrize("channel", [None, MagicMock(spec=discord.TextChannel)])
async def test_move_member_rejects_missing_or_non_voice_target(channel):
    ctx = ModerationMixin()
    client = SimpleNamespace(get_channel=MagicMock(return_value=channel))
    ctx.interaction = SimpleNamespace(client=client)
    member = SimpleNamespace(edit=AsyncMock())
    with pytest.raises(ValueError, match="^Channel 0 is not a voice or stage channel, or was not found$"):
        await ctx.move_member(member, 0)
    client.get_channel.assert_called_once_with(0)
    member.edit.assert_not_awaited()


async def test_move_member_propagates_discord_failure():
    ctx = ModerationMixin()
    failure = RuntimeError("Discord failure")
    member = SimpleNamespace(edit=AsyncMock(side_effect=failure))
    with pytest.raises(RuntimeError) as exc:
        await ctx.move_member(member, None)
    assert exc.value is failure


async def test_modal_preserves_field_arguments_order_and_duplicate_overwrite():
    ctx = SimpleNamespace(ask_form=AsyncMock(return_value={"answer": "yes"}))
    builder = ModalBuilder()
    assert builder.title("") is builder
    assert builder.field("first", "Old", placeholder="old") is builder
    builder.field("second", "Second", placeholder="", required=False)
    builder.field("first", "New", placeholder=None)
    assert await builder.send(ctx) == {"answer": "yes"}
    ctx.ask_form.assert_awaited_once_with(
        "", first={"label": "New", "required": True},
        second={"label": "Second", "required": False, "placeholder": ""},
    )
    assert list(ctx.ask_form.await_args.kwargs) == ["first", "second"]


async def test_modal_fresh_configs_on_repeated_sends():
    received = []

    async def ask_form(title, **fields):
        received.append(fields["answer"].copy())
        fields["answer"]["label"] = "Changed by receiver"
        return None

    ctx = SimpleNamespace(ask_form=ask_form)
    builder = ModalBuilder().title("Question").field("answer", "Answer")
    assert await builder.send(ctx) is None
    assert await builder.send(ctx) is None
    assert received == [{"label": "Answer", "required": True}] * 2


async def test_modal_missing_title_and_empty_form():
    ctx = SimpleNamespace(ask_form=AsyncMock(return_value={}))
    with pytest.raises(ValueError, match="^ModalBuilder requires a title$"):
        await ModalBuilder().send(ctx)
    ctx.ask_form.assert_not_awaited()
    assert await ModalBuilder().title("Empty").send(ctx) == {}
    ctx.ask_form.assert_awaited_once_with("Empty")


async def test_modal_propagates_receiver_failure():
    failure = RuntimeError("Discord failure")
    ctx = SimpleNamespace(ask_form=AsyncMock(side_effect=failure))
    with pytest.raises(RuntimeError) as exc:
        await ModalBuilder().title("Question").send(ctx)
    assert exc.value is failure

"""Behavioral regressions at Discord response and localization boundaries."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest

from easycord.composer import Composer
from easycord.context import Context
from easycord.i18n import LocalizationManager
from easycord.middleware import catch_errors


def interaction(*, done=False):
    return SimpleNamespace(
        response=SimpleNamespace(
            is_done=Mock(return_value=done),
            send_message=AsyncMock(),
            defer=AsyncMock(),
        ),
        followup=SimpleNamespace(send=AsyncMock()),
        edit_original_response=AsyncMock(),
    )


async def test_failed_initial_response_can_be_retried():
    raw = interaction()
    raw.response.send_message.side_effect = [RuntimeError("send failed"), None]
    ctx = Context(raw)
    with pytest.raises(RuntimeError, match="send failed"):
        await ctx.respond("hello")
    await ctx.respond("retry")
    assert raw.response.send_message.await_count == 2
    raw.followup.send.assert_not_awaited()


async def test_failed_defer_can_be_retried():
    raw = interaction()
    raw.response.defer.side_effect = [RuntimeError("defer failed"), None]
    ctx = Context(raw)
    with pytest.raises(RuntimeError, match="defer failed"):
        await ctx.defer()
    await ctx.defer()
    assert raw.response.defer.await_count == 2


def duplicate_callback():
    return discord.HTTPException(
        SimpleNamespace(status=400, reason="Bad Request"),
        {"code": 40060, "message": "Interaction has already been acknowledged"},
    )


async def test_middleware_completes_defer_when_discords_first_reply_is_lost():
    raw = interaction()
    raw.command = None
    raw.response.defer.side_effect = OSError("reply lost")
    raw.response.send_message.side_effect = duplicate_callback()
    ctx = Context(raw)

    await catch_errors("command failed")(ctx, ctx.defer)
    await ctx.respond("another followup")

    raw.response.send_message.assert_awaited_once()
    assert [call.kwargs["content"] for call in raw.followup.send.await_args_list] == [
        "command failed", "another followup",
    ]


async def test_duplicate_defer_records_existing_acknowledgment():
    raw = interaction()
    raw.response.defer.side_effect = duplicate_callback()
    ctx = Context(raw)

    await ctx.defer()
    await ctx.respond("done")

    raw.response.send_message.assert_not_awaited()
    raw.followup.send.assert_awaited_once_with(content="done", ephemeral=False)


async def test_external_acknowledgment_uses_followup_and_defers_noop():
    raw = interaction(done=True)
    ctx = Context(raw)
    await ctx.defer()
    await ctx.respond("followup")
    raw.response.defer.assert_not_awaited()
    raw.response.send_message.assert_not_awaited()
    raw.followup.send.assert_awaited_once_with(content="followup", ephemeral=False)


async def test_forced_ephemeral_applies_to_defer():
    raw = interaction()
    ctx = Context(raw)
    ctx._force_ephemeral = True
    await ctx.defer()
    raw.response.defer.assert_awaited_once_with(ephemeral=True)


async def test_edit_response_preserves_omitted_fields_and_can_explicitly_clear():
    raw = interaction()
    ctx = Context(raw)
    await ctx.edit_response(content="updated")
    raw.edit_original_response.assert_awaited_once_with(content="updated")
    raw.edit_original_response.reset_mock()
    await ctx.edit_response(embed=None)
    raw.edit_original_response.assert_awaited_once_with(embed=None)


@pytest.mark.parametrize("guard", ["admin_only", "allowed_roles", "channel_only", "catch_errors"])
async def test_composer_middleware_uses_localized_defaults(guard):
    composer = Composer()
    args = (123,) if guard in {"allowed_roles", "channel_only"} else ()
    getattr(composer, guard)(*args)
    ctx = SimpleNamespace(
        guild=SimpleNamespace(get_member=lambda _: None),
        user=SimpleNamespace(id=1), channel=None, command_name="test",
        respond=AsyncMock(), t=Mock(return_value="localized"),
    )
    proceed = AsyncMock(side_effect=RuntimeError("command failed"))
    await composer._middleware[0](ctx, proceed)
    ctx.respond.assert_awaited_once_with("localized", ephemeral=True)
    ctx.t.assert_called_once()


def test_system_locale_precedes_default_but_follows_user_and_guild(monkeypatch):
    monkeypatch.setattr("easycord.i18n.detect_os_locale", lambda: "de-DE")
    manager = LocalizationManager(
        auto_detect_system_locale=True,
        translations={
            "de": {"hello": "Hallo"}, "en-US": {"hello": "Hello"},
            "fr": {"hello": "Bonjour"},
        },
    )
    assert manager.get("hello") == "Hallo"
    assert manager.get("hello", locale="fr-FR") == "Bonjour"
    assert manager.get("hello", guild_locale="fr-FR") == "Bonjour"
    assert manager.get("hello", locale="es") == "Hallo"
    assert manager.auto_detect_locale("es", "fr-FR") == "fr"
    assert manager.auto_detect_locale("es", "it") == "de"
    assert manager.resolve_chain("es") == ["es", "de-DE", "de", "en-US", "en"]


def test_system_locale_detection_does_not_treat_encoding_as_country(monkeypatch):
    from easycord._i18n_locale import detect_os_locale

    monkeypatch.setattr("easycord._i18n_locale.stdlib_locale.getdefaultlocale", lambda: ("de_DE", "UTF-8"))
    assert detect_os_locale() == "de-DE"


async def test_concurrent_responses_wait_for_initial_acknowledgment():
    import asyncio

    raw = interaction()
    started = asyncio.Event()
    release = asyncio.Event()

    async def send_initial(**kwargs):
        started.set()
        await release.wait()

    raw.response.send_message.side_effect = send_initial
    ctx = Context(raw)
    first = asyncio.create_task(ctx.respond("first"))
    await started.wait()
    second = asyncio.create_task(ctx.respond("second"))
    # Let the second coroutine run while Discord has not acknowledged the first.
    await asyncio.sleep(0)
    raw.followup.send.assert_not_awaited()
    release.set()
    await asyncio.gather(first, second)
    raw.response.send_message.assert_awaited_once_with(content="first", ephemeral=False)
    raw.followup.send.assert_awaited_once_with(content="second", ephemeral=False)


@pytest.mark.parametrize("guard", ["admin_only", "allowed_roles", "channel_only", "catch_errors"])
async def test_composer_middleware_preserves_explicit_message(guard):
    composer = Composer()
    args = (123,) if guard in {"allowed_roles", "channel_only"} else ()
    getattr(composer, guard)(*args, message="custom")
    ctx = SimpleNamespace(
        guild=SimpleNamespace(get_member=lambda _: None),
        user=SimpleNamespace(id=1), channel=None, command_name="test",
        respond=AsyncMock(), t=Mock(),
    )
    await composer._middleware[0](ctx, AsyncMock(side_effect=RuntimeError("failed")))
    ctx.respond.assert_awaited_once_with("custom", ephemeral=True)
    ctx.t.assert_not_called()


@pytest.mark.parametrize("helper", ["confirm", "choose", "paginate"])
async def test_interactive_views_only_accept_invoking_user(helper):
    import asyncio

    raw = interaction()
    raw.user = SimpleNamespace(id=1)
    ctx = Context(raw)
    shown = asyncio.Event()
    captured = {}

    async def capture(*args, **kwargs):
        captured["view"] = kwargs["view"]
        shown.set()

    ctx.respond = capture
    args = {
        "confirm": ("Continue?",), "choose": ("Pick", ["Green"]),
        "paginate": (["First", "Second"],),
    }[helper]
    pending = asyncio.create_task(getattr(ctx, helper)(*args))
    try:
        await shown.wait()
        view = captured["view"]
        other = interaction()
        other.user = SimpleNamespace(id=2)
        assert await view.interaction_check(other) is False
        if helper != "paginate":
            assert not pending.done()
        owner = interaction()
        owner.user = SimpleNamespace(id=1)
        owner.response.edit_message = AsyncMock()
        assert await view.interaction_check(owner) is True
        if helper == "choose":
            view.children[0]._values = ["Green"]
        item = view.children[1] if helper == "paginate" else view.children[0]
        await item.callback(owner)
        result = await pending
        if helper == "confirm":
            assert result is True
        elif helper == "choose":
            assert result == "Green"
        else:
            assert owner.response.edit_message.await_args.kwargs["content"] == "Second"
        view.stop()
    finally:
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)

"""Behavioral regressions for bundled plugin lifecycle and channel support."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from easycord.plugins.giveaway import GiveawayPlugin
from easycord.plugins.polls import PollsPlugin
from easycord.plugins.reminder import ReminderPlugin


async def _seed(plugin, kind, *, seconds=3600):
    end = (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()
    cfg = await plugin._store.load(100)
    if kind == 'reminder':
        data = {'reminders': [{'id': 77, 'user_id': 1, 'channel_id': 55,
                              'message': 'Remember me', 'fire_at': end, 'done': False}]}
        cfg.set_other('reminders', data)
    elif kind == 'polls':
        cfg.set_other('polls', {'77': {'status': 'active', 'question': 'Lunch?',
            'options': ['Soup', 'Pizza'], 'votes': {}, 'channel_id': 55, 'end_time': end}})
    else:
        cfg.set_other('giveaways', {'77': {'status': 'active', 'prize': 'Book',
            'winner_count': 1, 'entries': [1], 'channel_id': 55, 'end_time': end}})
    await plugin._store.save(cfg)


@pytest.mark.parametrize('kind,cls', [('reminder', ReminderPlugin), ('polls', PollsPlugin), ('giveaway', GiveawayPlugin)])
async def test_reconnect_reuses_pending_task_and_unload_cancels_it(tmp_path, kind, cls):
    plugin = cls(store_path=str(tmp_path / kind))
    plugin._bot = MagicMock()
    await _seed(plugin, kind)
    first = second = None
    try:
        await plugin.on_ready()
        tasks = plugin._tasks if kind == 'reminder' else plugin._timers
        first = tasks[100][77]
        await plugin.on_ready()
        second = tasks[100][77]
        assert second is first, 'reconnect must not orphan the previously scheduled task'
        await plugin.on_unload()
        await asyncio.sleep(0)
        assert first.done()
    finally:
        for task in {first, second} - {None}:
            task.cancel()
        await asyncio.gather(*(t for t in {first, second} if t is not None), return_exceptions=True)


@pytest.mark.parametrize('kind,cls', [('reminder', ReminderPlugin), ('polls', PollsPlugin), ('giveaway', GiveawayPlugin)])
async def test_scheduled_message_delivers_to_thread_after_restart(tmp_path, kind, cls):
    plugin = cls(store_path=str(tmp_path / kind))
    await _seed(plugin, kind)
    thread = MagicMock(spec=discord.Thread)
    thread.send = AsyncMock()
    message = MagicMock()
    message.edit = AsyncMock()
    thread.fetch_message = AsyncMock(return_value=message)
    guild = MagicMock(spec=discord.Guild)
    guild.get_channel.return_value = None  # Discord excludes threads from get_channel.
    guild.get_thread.return_value = thread
    plugin._bot = MagicMock()
    plugin._bot.get_guild.return_value = guild
    if kind == 'reminder':
        await plugin._deliver_reminder(100, 77)
        thread.send.assert_awaited_once()
    elif kind == 'polls':
        await plugin._close_poll(100, 77)
        message.edit.assert_awaited_once()
    else:
        await plugin._end_giveaway(100, 77)
        message.edit.assert_awaited_once()
        thread.send.assert_awaited_once()


@pytest.mark.parametrize('kind,cls', [('polls', PollsPlugin), ('giveaway', GiveawayPlugin)])
async def test_overdue_jobs_are_tracked_and_reused_until_unload(tmp_path, kind, cls):
    plugin = cls(store_path=str(tmp_path / kind))
    plugin._bot = MagicMock()
    await _seed(plugin, kind, seconds=-60)
    key = 'polls' if kind == 'polls' else 'giveaways'
    cfg = await plugin._store.load(100)
    records = cfg.get_other(key)
    records['78'] = dict(records['77'])
    cfg.set_other(key, records)
    await plugin._store.save(cfg)
    entered = asyncio.Event()
    closed = []

    async def blocked_close(guild_id, message_id):
        closed.append(message_id)
        entered.set()
        await asyncio.Event().wait()

    setattr(plugin, '_close_poll' if kind == 'polls' else '_end_giveaway', blocked_close)
    startup = asyncio.create_task(plugin.on_ready())
    await entered.wait()
    first = plugin._timers[100][77]
    reconnect = asyncio.create_task(plugin.on_ready())
    await asyncio.sleep(0)
    assert plugin._timers[100][77] is first
    await plugin.on_unload()
    await asyncio.gather(startup, reconnect)
    assert first.done()
    assert closed == [77]
    assert not plugin._timers


@pytest.mark.parametrize('kind,cls', [('polls', PollsPlugin), ('giveaway', GiveawayPlugin)])
async def test_on_ready_finishes_overdue_record_before_returning(tmp_path, kind, cls):
    plugin = cls(store_path=str(tmp_path / kind))
    plugin._bot = MagicMock()
    plugin._bot.get_guild.return_value = None
    await _seed(plugin, kind, seconds=-60)
    await plugin.on_ready()
    cfg = await plugin._store.load(100)
    data = cfg.get_other('polls' if kind == 'polls' else 'giveaways')['77']
    assert data['status'] == ('closed' if kind == 'polls' else 'ended')
    assert not plugin._timers.get(100)


@pytest.mark.parametrize('kind,cls', [('polls', PollsPlugin), ('giveaway', GiveawayPlugin)])
async def test_expired_interaction_does_not_mutate_votes_or_entries(tmp_path, kind, cls):
    from easycord.plugins.giveaway import _GiveawayView
    from easycord.plugins.polls import _PollView

    plugin = cls(store_path=str(tmp_path / kind))
    await _seed(plugin, kind, seconds=-60)
    interaction = MagicMock()
    interaction.user.id = 2
    interaction.response.send_message = AsyncMock()
    interaction.response.edit_message = AsyncMock()
    interaction.followup.send = AsyncMock()
    if kind == 'polls':
        view = _PollView(plugin, 100, 77, 'Lunch?', ['Soup', 'Pizza'])
        await view.children[0].callback(interaction)
    else:
        view = _GiveawayView(plugin, 100, 77)
        await view._toggle(interaction)
    cfg = await plugin._store.load(100)
    data = cfg.get_other('giveaways' if kind == 'giveaway' else kind)['77']
    assert data.get('votes', {}) == {}
    assert data.get('entries', [1]) == [1]
    interaction.response.send_message.assert_awaited_once()
    interaction.response.edit_message.assert_not_awaited()


@pytest.mark.parametrize('name', ['giveaway_end', 'giveaway_reroll'])
@pytest.mark.parametrize('allowed', [False, True])
async def test_giveaway_management_commands_enforce_manage_guild(tmp_path, name, allowed):
    from types import SimpleNamespace

    from easycord._command_callbacks import build_slash_callback

    plugin = GiveawayPlugin(store_path=str(tmp_path))
    command = getattr(plugin, name)
    invoked = AsyncMock()

    async def handler(ctx, message_id: str):
        await invoked(ctx, message_id)

    ctx = MagicMock()
    ctx.guild.get_member.return_value.guild_permissions = discord.Permissions(manage_guild=allowed)
    ctx.respond = AsyncMock()
    ctx.t.side_effect = lambda key, *, default, **values: default.format(**values)
    bot = SimpleNamespace(_middleware=[], registry=None)
    callback = build_slash_callback(
        bot, handler, context_factory=lambda _: ctx,
        chain_builder=lambda ctx, invoke, middleware: invoke,
        guild_only=command._slash_guild_only, permissions=command._slash_permissions,
    )
    await callback(MagicMock(), message_id='77')
    if allowed:
        invoked.assert_awaited_once_with(ctx, '77')
        ctx.respond.assert_not_awaited()
    else:
        invoked.assert_not_awaited()
        assert 'manage_guild' in ctx.respond.call_args.args[0]
        assert ctx.respond.call_args.kwargs['ephemeral'] is True


@pytest.mark.parametrize('kind,cls', [('polls', PollsPlugin), ('giveaway', GiveawayPlugin)])
async def test_failed_overdue_close_does_not_delay_next_restored_record(
    tmp_path, kind, cls, monkeypatch, caplog,
):
    plugin = cls(store_path=str(tmp_path / kind))
    plugin._bot = MagicMock()
    await _seed(plugin, kind, seconds=-60)
    now = datetime.now(timezone.utc)
    key = 'polls' if kind == 'polls' else 'giveaways'
    cfg = await plugin._store.load(100)
    records = cfg.get_other(key)
    records['78'] = dict(records['77'], end_time=(now + timedelta(seconds=30)).isoformat())
    cfg.set_other(key, records)
    await plugin._store.save(cfg)

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return now

    closed = []

    async def close(guild_id, message_id):
        nonlocal now
        closed.append(message_id)
        if message_id == 77:
            # The next record expires while this overdue close is in progress.
            now += timedelta(seconds=45)
            raise RuntimeError("save failed")

    monkeypatch.setattr(f"easycord.plugins.{kind}.datetime", Clock)
    setattr(plugin, '_close_poll' if kind == 'polls' else '_end_giveaway', close)
    try:
        await plugin.on_ready()
        assert closed == [77, 78]
        assert "save failed" in caplog.text
        assert not plugin._timers.get(100)
    finally:
        await plugin.on_unload()

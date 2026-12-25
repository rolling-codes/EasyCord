"""Behavioral coverage for shared plugin timer policies."""
from __future__ import annotations

import asyncio
import logging
from unittest.mock import AsyncMock

import pytest

from easycord.plugins._shared import _cancel_guild_timers, _schedule_guild_timer


async def test_timer_runs_once_and_unregisters_after_reconnect_scheduling():
    timers = {}
    callback = AsyncMock()
    first = _schedule_guild_timer(timers, 100, 77, 0, callback)
    reconnect = _schedule_guild_timer(timers, 100, 77, 0, callback)
    assert reconnect is first
    await first
    callback.assert_awaited_once_with(100, 77)
    assert not timers[100]


async def test_unload_cancels_pending_work_without_delivering():
    timers = {}
    callback = AsyncMock()
    task = _schedule_guild_timer(timers, 100, 77, 3600, callback)
    await asyncio.sleep(0)  # Start the delay, as during a connected bot session.
    _cancel_guild_timers(timers)
    await task
    assert not timers
    callback.assert_not_awaited()


async def test_old_timer_completion_does_not_unregister_replacement():
    timers = {}
    started = asyncio.Event()
    release = asyncio.Event()

    async def old_callback(guild_id, item_id):
        started.set()
        await release.wait()

    original = _schedule_guild_timer(timers, 100, 77, 0, old_callback)
    await started.wait()
    timers[100].pop(77)  # A force-ended job no longer owns the registration.
    replacement_callback = AsyncMock()
    replacement = _schedule_guild_timer(timers, 100, 77, 3600, replacement_callback)
    try:
        release.set()
        await original
        assert timers[100][77] is replacement
    finally:
        _cancel_guild_timers(timers)
        await asyncio.gather(replacement, return_exceptions=True)
    replacement_callback.assert_not_awaited()


@pytest.mark.parametrize('logged', [False, True])
async def test_failure_policy_and_cleanup_are_preserved(logged, caplog):
    timers = {}
    callback = AsyncMock(side_effect=RuntimeError('delivery failed'))
    logger = logging.getLogger('easycord.plugins.reminder')
    policy = (logger, 'ReminderPlugin _fire_after failed for reminder %d in guild %d') if logged else None
    task = _schedule_guild_timer(timers, 100, 77, 0, callback, error_log=policy)
    if logged:
        with caplog.at_level(logging.ERROR):
            await task
        record = caplog.records[-1]
        assert record.getMessage() == 'ReminderPlugin _fire_after failed for reminder 77 in guild 100'
        assert record.exc_info[0] is RuntimeError
    else:
        with pytest.raises(RuntimeError, match='delivery failed'):
            await task
    assert not timers[100]

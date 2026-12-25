"""Offline regressions for resource ownership during plugin and bot shutdown."""
from __future__ import annotations

import asyncio

import pytest

from easycord import Bot, Plugin, SlashGroup, on, slash, task


async def test_close_cancels_timed_out_guild_sync_before_closing_database() -> None:
    bot = Bot(auto_sync=False, db_backend="memory", guild_sync_timeout=0.001)
    sync_started = asyncio.Event()
    sync_stopped = asyncio.Event()
    sync_task = None

    async def sync_guilds(guild_ids):
        nonlocal sync_task
        sync_task = asyncio.current_task()
        sync_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            sync_stopped.set()

    async def close_database():
        assert sync_stopped.is_set(), "database closed while guild sync still owns it"

    bot.db.sync_guilds = sync_guilds
    bot.db.close = close_database
    try:
        await bot._sync_guilds_with_timeout()
        assert sync_started.is_set()
        assert not sync_stopped.is_set()  # timeout allows the sync to continue
        await bot.close()
        assert sync_task.done()
    finally:
        if sync_task is not None and not sync_task.done():
            sync_task.cancel()
            await asyncio.gather(sync_task, return_exceptions=True)


@pytest.mark.parametrize("plugin_base", [Plugin, SlashGroup])
@pytest.mark.parametrize("swallow_cancellation", [False, True])
async def test_removing_plugin_during_on_load_cannot_restart_its_tasks(
    swallow_cancellation, plugin_base,
) -> None:
    bot = Bot(auto_sync=False, db_backend="memory")
    bot.is_ready = lambda: True
    loading = asyncio.Event()
    release = asyncio.Event()
    ran = asyncio.Event()
    unload_observed_load_stopped = []
    load_stopped = asyncio.Event()

    class SlowPlugin(plugin_base):
        async def on_load(self):
            loading.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                if not swallow_cancellation:
                    raise
            finally:
                load_stopped.set()

        async def on_unload(self):
            unload_observed_load_stopped.append(load_stopped.is_set())

        @task(seconds=3600)
        async def work(self):
            ran.set()

    plugin = SlowPlugin()
    bot.add_plugin(plugin)
    try:
        await loading.wait()
        await bot.remove_plugin(plugin)
        release.set()
        # Drain the previously scheduled startup and any task it might create.
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert unload_observed_load_stopped == [True]
        assert not ran.is_set(), "an unloaded plugin's task was resurrected"
        assert id(plugin) not in bot._task_handles
    finally:
        release.set()
        await bot.close()


async def test_cancelling_task_between_iterations_reports_stopped() -> None:
    bot = Bot(auto_sync=False, db_backend="memory")
    first_run = asyncio.Event()

    class Worker(Plugin):
        @task(seconds=3600)
        async def work(self):
            first_run.set()

    plugin = Worker()
    bot.add_plugin(plugin)
    bot._start_plugin_tasks(plugin)
    await first_run.wait()
    await bot.close()
    assert bot.task_statuses()[f"{plugin._instance_id}.work"]["state"] == "stopped"


@pytest.mark.parametrize("source", ["event", "plugin_task"])
def test_tracked_callback_can_close_bot_without_cancelling_itself(source) -> None:
    # The old implementation recursively cancels/awaits its own task. Isolate
    # that failure so it cannot corrupt pytest's event loop during regression.
    import subprocess
    import sys
    from pathlib import Path
    from textwrap import dedent

    script = dedent('''
        import asyncio
        from easycord import Bot, Plugin, task
        import sys

        async def main():
            bot = Bot(auto_sync=False, db_backend="memory")
            await bot._async_setup_hook()
            finished = asyncio.Event()

            async def shutdown():
                await bot.close()
                finished.set()

            if sys.argv[1] == "event":
                bot.on("shutdown")(shutdown)
                bot.dispatch("shutdown")
            else:
                class Closer(Plugin):
                    @task(seconds=3600)
                    async def stop(self):
                        await shutdown()

                plugin = Closer()
                bot.add_plugin(plugin)
                bot._start_plugin_tasks(plugin)
            await asyncio.wait_for(finished.wait(), timeout=1)
            await asyncio.sleep(0)
            assert bot.is_closed()
            assert not bot._background_tasks
            assert not bot._task_handles
            assert all(item["state"] == "stopped" for item in bot.task_statuses().values())
            assert not (asyncio.all_tasks() - {asyncio.current_task()})

        asyncio.run(main())
    ''')
    result = subprocess.run(
        [sys.executable, "-c", script, source],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("plugin_base", [Plugin, SlashGroup])
@pytest.mark.parametrize("startup", ["ready", "initial"])
@pytest.mark.parametrize("close_from", ["load", "load_hook"])
async def test_closing_during_plugin_load_cannot_restart_work(
    plugin_base, startup, close_from,
) -> None:
    from unittest.mock import AsyncMock

    bot = Bot(auto_sync=True, db_backend="memory")
    bot.tree.sync = AsyncMock()
    ran = asyncio.Event()

    class ClosingPlugin(plugin_base):
        async def on_load(self):
            if close_from == "load":
                await self.bot.close()

        @task(seconds=3600)
        async def work(self):
            ran.set()

    async def close_from_hook(**kwargs):
        await bot.close()

    if close_from == "load_hook":
        bot.hooks.register("on_plugin_load", close_from_hook)
    if startup == "ready":
        bot.is_ready = lambda: True
    plugin = ClosingPlugin()
    bot.add_plugin(plugin)
    try:
        if startup == "initial":
            await bot.setup_hook()
        else:
            await asyncio.gather(*list(bot._background_tasks))
        await asyncio.sleep(0)
        assert bot.is_closed()
        assert not ran.is_set(), "plugin work started after its startup closed the bot"
        assert not bot._task_handles
        assert not bot._background_tasks
        bot.tree.sync.assert_not_awaited()
    finally:
        await bot.close()


async def test_cancelled_removal_waits_for_load_and_deregisters_plugin():
    bot = Bot(auto_sync=False, db_backend="memory")
    bot.is_ready = lambda: True
    started, stopping, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    order = []

    class SlowPlugin(Plugin):
        async def on_load(self):
            started.set()
            try:
                await asyncio.Future()
            finally:
                stopping.set()
                await release.wait()
                order.append("load stopped")

        async def on_unload(self):
            order.append("unloaded")

        @slash(description="Test command")
        async def cancellation_test(self, ctx):
            pass

        @on("message")
        async def receive(self, message):
            pass

    plugin = SlowPlugin()
    bot.add_plugin(plugin)
    await asyncio.wait_for(started.wait(), timeout=1)
    removal = asyncio.create_task(bot.remove_plugin(plugin))
    try:
        await asyncio.wait_for(stopping.wait(), timeout=1)
        removal.cancel()
        await asyncio.sleep(0)
        assert not removal.done()
        removal.cancel()
    finally:
        release.set()
        try:
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(removal, timeout=1)
            assert order == ["load stopped", "unloaded"]
            assert bot.tree.get_command("cancellation_test") is None
            assert plugin.receive not in bot._event_handlers.get("message", [])
        finally:
            await bot.close()


async def test_teardown_can_close_bot_from_a_tracked_removal_caller():
    bot = Bot(auto_sync=False, db_backend="memory")
    bot.is_ready = lambda: True

    class SelfRemoving(Plugin):
        async def on_load(self):
            await bot.remove_plugin(self)

        async def on_unload(self):
            await bot.close()

    plugin = SelfRemoving()
    bot.add_plugin(plugin)
    loading = bot._plugin_load_tasks[id(plugin)]
    # Shield the load so a bounded test can recover if the two tasks deadlock.
    try:
        await asyncio.wait_for(asyncio.shield(loading), timeout=1)
        assert bot.is_closed()
    finally:
        for teardown in list(bot._plugin_teardown_callers):
            teardown.cancel()
        await bot.close()

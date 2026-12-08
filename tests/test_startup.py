"""Exercise the public startup helper without a Discord connection."""
from __future__ import annotations

import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from easycord import Bot, MemoryDatabase, run_bot
from easycord import startup
from easycord.startup import _lock_data_dir
from easycord.testing import invoke


@pytest.fixture(autouse=True)
def launch_environment(monkeypatch):
    for key in tuple(os.environ):
        if key.startswith(("DISCORD_", "EASYCORD_")):
            monkeypatch.delenv(key)
    monkeypatch.setenv("DISCORD_TOKEN", "offline-test-token")
    monkeypatch.setenv("DISCORD_GUILD_ID", "123456789")
    monkeypatch.setenv("EASYCORD_DB_BACKEND", "memory")


@pytest.mark.parametrize("auto_sync", [True, False])
async def test_startup_launches_configured_factory_commands_once(
    tmp_path, monkeypatch, capsys, auto_sync,
):
    monkeypatch.setenv("EASYCORD_AUTO_SYNC", str(auto_sync).lower())
    launch = MagicMock()
    monkeypatch.setattr(Bot, "run", launch)
    instances = []
    directories = []

    def factory(*, data_dir, **options):
        directories.append(data_dir)
        bot = Bot(**options)
        instances.append(bot)

        @bot.slash(description="Check the app factory")
        async def hello(ctx):
            await ctx.respond("Factory command is available")

        return bot

    data_dir = str(tmp_path / "live")
    try:
        run_bot(factory, data_dir=data_dir)
        launch.assert_called_once_with("offline-test-token")
        assert directories == [data_dir]
        assert len(instances) == 1
        bot = instances[0]
        assert isinstance(bot.db, MemoryDatabase)
        assert bot._sync_guild_id == 123456789
        assert bot._auto_sync is auto_sync
        (await invoke(bot, "hello")).assert_content("Factory command is available")
        output = capsys.readouterr().out
        assert ("test server 123456789" if auto_sync else "command sync disabled") in output
        assert "offline-test-token" not in output
    finally:
        for bot in instances:
            await bot.close()


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("DISCORD_TOKEN", "", "token is required"),
        ("DISCORD_GUILD_ID", "", "Set DISCORD_GUILD_ID"),
        ("DISCORD_GUILD_ID", "invalid", "must be an integer"),
        ("DISCORD_GUILD_ID", "0", "positive Discord server ID"),
        ("DISCORD_GUILD_ID", str(2**64), "positive Discord server ID"),
    ],
)
def test_startup_rejects_invalid_configuration_before_factory_or_storage(
    tmp_path, monkeypatch, key, value, message,
):
    monkeypatch.setenv(key, value)
    factory = MagicMock()
    data_dir = tmp_path / "live"
    with pytest.raises(SystemExit, match=message):
        run_bot(factory, data_dir=str(data_dir))
    factory.assert_not_called()
    assert not data_dir.exists()


@pytest.mark.parametrize("blocked_path", ["live", "live/.live.lock"])
def test_startup_reports_unusable_lock_storage_before_factory(tmp_path, blocked_path):
    blocked = tmp_path / blocked_path
    blocked.parent.mkdir(parents=True, exist_ok=True)
    if blocked.name == ".live.lock":
        blocked.mkdir()
    else:
        blocked.write_text("not a directory")
    factory = MagicMock()
    with pytest.raises(SystemExit, match="Could not open bot storage"):
        run_bot(factory, data_dir=str(tmp_path / "live"))
    factory.assert_not_called()


def test_startup_preserves_lock_contention_diagnostic(tmp_path):
    data_dir = str(tmp_path / "live")
    factory = MagicMock()
    with _lock_data_dir(data_dir):
        with pytest.raises(SystemExit, match="Another live bot"):
            run_bot(factory, data_dir=data_dir)
    factory.assert_not_called()


@pytest.mark.parametrize("outcome", ["success", "factory_failure", "launch_failure"])
def test_startup_holds_lock_during_launch_and_releases_it_on_exit(tmp_path, outcome):
    data_dir = str(tmp_path / "live")
    app = MagicMock()

    def factory(**options):
        if outcome == "factory_failure":
            raise RuntimeError("factory failed")
        return app

    def launch(token):
        with pytest.raises(SystemExit, match="Another live bot"):
            with _lock_data_dir(data_dir):
                pass
        if outcome == "launch_failure":
            raise OSError("Discord connection failed")

    app.run.side_effect = launch
    if outcome == "success":
        run_bot(factory, data_dir=data_dir)
        app.run.assert_called_once_with("offline-test-token")
    elif outcome == "factory_failure":
        with pytest.raises(RuntimeError, match="factory failed"):
            run_bot(factory, data_dir=data_dir)
        app.run.assert_not_called()
    else:
        with pytest.raises(OSError, match="Discord connection failed"):
            run_bot(factory, data_dir=data_dir)
        app.run.assert_called_once_with("offline-test-token")

    # A new launch must acquire storage after either a clean stop or a failure.
    with _lock_data_dir(data_dir):
        pass


@pytest.mark.parametrize("occupied", [False, True])
def test_windows_lock_protocol_and_handle_cleanup(tmp_path, monkeypatch, occupied):
    """Exercise the Windows API contract with a real file and a fake CRT boundary."""
    descriptors = []

    def locking(fd, mode, size):
        assert mode == 1
        assert size == 1
        assert os.fstat(fd).st_size == 0
        descriptors.append(fd)
        if occupied:
            raise OSError("lock is occupied")

    monkeypatch.setattr(startup, "os", SimpleNamespace(
        name="nt", makedirs=os.makedirs, path=os.path,
    ))
    monkeypatch.setitem(sys.modules, "msvcrt", SimpleNamespace(LK_NBLCK=1, locking=locking))
    data_dir = str(tmp_path / "live")
    if occupied:
        with pytest.raises(SystemExit, match="Another live bot"):
            with _lock_data_dir(data_dir):
                pytest.fail("An occupied lock must not be acquired")
    else:
        with _lock_data_dir(data_dir) as handle:
            assert descriptors == [handle.fileno()]
    assert len(descriptors) == 1
    with pytest.raises(OSError):
        os.fstat(descriptors[0])

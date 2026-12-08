"""Regressions for persisted configuration and database update isolation."""
from __future__ import annotations

import asyncio
import copy
import threading
from pathlib import Path

import pytest

from easycord.config_schema import ConfigSchema
from easycord.database import SQLiteDatabase
from easycord.plugins._config_manager import PluginConfigManager


@pytest.mark.parametrize("stamp", ["1", None, True, 0, -1])
async def test_schema_repairs_invalid_version_once_across_restart(tmp_path: Path, stamp) -> None:
    manager = PluginConfigManager(str(tmp_path))
    await manager.update(123, "feature", enabled=True, _v=stamp)
    schema = ConfigSchema(key="feature", version=1, defaults={"enabled": True})

    healed = await manager.get_schema(123, schema)
    restarted = PluginConfigManager(str(tmp_path))
    persisted = await restarted.get_schema(123, schema)

    assert type(healed["_v"]) is int
    assert healed["_v"] == 1
    assert persisted == healed
    assert schema.apply(persisted)[1] == []


def test_nested_migration_does_not_modify_source_on_failure() -> None:
    schema = ConfigSchema(key="feature", version=2, defaults={"items": []})

    @schema.migration(from_version=1)
    def migrate(section):
        section["items"].append("migrated")
        raise ValueError("migration failed")

    original = {"_v": 1, "items": ["original"]}
    snapshot = copy.deepcopy(original)
    with pytest.raises(ValueError, match="migration failed"):
        schema.apply(original)
    assert original == snapshot


async def test_cancelled_sqlite_writer_keeps_connection_serialized(tmp_path: Path) -> None:
    path = str(tmp_path / "guilds.db")
    db = SQLiteDatabase(path)
    fetched = threading.Event()
    resume = threading.Event()
    finished = threading.Event()
    original_fetch = db._fetch_guild_sync
    first_fetch = True

    def paused_fetch(guild_id):
        nonlocal first_fetch
        result = original_fetch(guild_id)
        if first_fetch:
            first_fetch = False
            fetched.set()
            assert resume.wait(5), "test did not release writer"
        return result

    original_set = db._set_sync

    def tracked_set(*args):
        try:
            return original_set(*args)
        finally:
            finished.set()

    db._fetch_guild_sync = paused_fetch
    db._set_sync = tracked_set
    first = asyncio.create_task(db.set(123, "first", 1))
    second = None
    try:
        assert await asyncio.to_thread(fetched.wait, 5)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        second = asyncio.create_task(db.set(123, "second", 2))
        # Give the second writer an opportunity to run while the cancelled
        # worker still holds the previously read guild payload.
        try:
            await asyncio.wait_for(asyncio.shield(second), 0.1)
        except asyncio.TimeoutError:
            pass
        resume.set()
        assert await asyncio.to_thread(finished.wait, 5)
        await second
    finally:
        resume.set()
        await asyncio.gather(first, *([second] if second else []), return_exceptions=True)
        await db.close()

    reopened = SQLiteDatabase(path)
    try:
        record = await reopened.get_guild(123)
        assert record is not None
        assert record.data == {"first": 1, "second": 2}
    finally:
        await reopened.close()


@pytest.mark.parametrize("operation", ["set", "delete"])
async def test_sqlite_handles_preserve_each_others_keys(tmp_path: Path, operation: str) -> None:
    path = str(tmp_path / "shared.db")
    first_db = SQLiteDatabase(path)
    second_db = SQLiteDatabase(path)
    await first_db.set(123, "old", 0)
    fetched = threading.Event()
    resume = threading.Event()
    original_fetch = first_db._fetch_guild_sync

    def paused_fetch(guild_id):
        result = original_fetch(guild_id)
        fetched.set()
        assert resume.wait(5), "test did not release writer"
        return result

    first_db._fetch_guild_sync = paused_fetch
    first = asyncio.create_task(
        first_db.set(123, "first", 1) if operation == "set" else first_db.delete(123, "old")
    )
    second = None
    try:
        assert await asyncio.to_thread(fetched.wait, 5)
        second = asyncio.create_task(second_db.set(123, "second", 2))
        try:
            await asyncio.wait_for(asyncio.shield(second), 0.1)
        except asyncio.TimeoutError:
            pass
        resume.set()
        await asyncio.gather(first, second)
    finally:
        resume.set()
        await asyncio.gather(first, *([second] if second else []), return_exceptions=True)
        await first_db.close()
        await second_db.close()

    reopened = SQLiteDatabase(path)
    try:
        record = await reopened.get_guild(123)
        assert record is not None
        expected = {"old": 0, "first": 1, "second": 2} if operation == "set" else {"second": 2}
        assert record.data == expected
    finally:
        await reopened.close()

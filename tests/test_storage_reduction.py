"""Public configuration behavior preserved by section-flow consolidation."""
from pathlib import Path

import pytest

from easycord._plugin_config_helper import PluginConfigHelper
from easycord.helpers.config import ConfigHelpers
from easycord.plugins._config_manager import PluginConfigManager
from easycord.server_config import ServerConfig, ServerConfigStore


@pytest.mark.parametrize("existing", [None, {}, {"existing": True}])
async def test_legacy_default_wrappers_preserve_empty_section_behavior(tmp_path: Path, existing) -> None:
    for wrapper in (ConfigHelpers.load_or_default, ConfigHelpers.get_or_create):
        directory = str(tmp_path / wrapper.__name__)
        store = ServerConfigStore(directory)
        config = ServerConfig(1)
        if existing is not None:
            config.set_other("config", existing)
        await store.save(config)
        defaults = {"nested": ["default"]}
        if wrapper is ConfigHelpers.load_or_default:
            result = await ConfigHelpers.load_or_default(1, directory, defaults)
        else:
            result = await ConfigHelpers.get_or_create(1, directory, "config", defaults)
        assert result == (existing or defaults)
        assert (await ServerConfigStore(directory).load(1)).get_other("config") == result
        if not existing:
            # Legacy helpers deliberately return a shallow default copy.
            assert result is not defaults
            assert result["nested"] is defaults["nested"]

    manager = PluginConfigManager(str(tmp_path / "manager"))
    if existing is not None:
        await manager.update(1, "config", **existing)
    assert await manager.get(1, "config", {"default": True}) == (
        {"default": True} if existing is None else existing
    )


class ConfiguredPlugin(PluginConfigHelper):
    name = "feature"

    def __init__(self, directory: str):
        self._store = ServerConfigStore(directory)


async def test_section_callback_failure_preserves_disk_and_cache(tmp_path: Path) -> None:
    directory = str(tmp_path)
    plugin = ConfiguredPlugin(directory)
    await plugin.config_update(1, {"items": ["original"]})

    def fail(section):
        section["items"].append("uncommitted")
        raise ValueError("stop mutation")

    with pytest.raises(ValueError, match="stop mutation"):
        await plugin.config_mutate(1, fail)
    assert await plugin.config_get(1, "items") == ["original"]
    restarted = ConfiguredPlugin(directory)
    assert await restarted.config_get(1, "items") == ["original"]


async def test_section_clear_can_replace_a_malformed_section(tmp_path: Path) -> None:
    plugin = ConfiguredPlugin(str(tmp_path))
    config = ServerConfig(1)
    config.set_other("feature", None)
    await plugin._store.save(config)
    assert await plugin.config_clear(1) is None
    assert await plugin.config_get(1, "missing", default="fallback") == "fallback"


async def test_store_get_or_create_persists_without_mutating_defaults(tmp_path: Path) -> None:
    defaults = {"nested": ["default"]}
    store = ServerConfigStore(str(tmp_path))
    result = await store.get_or_create(1, "feature", defaults)
    assert defaults == {"nested": ["default"]}
    assert result is not defaults
    assert result["nested"] is defaults["nested"]  # Preserve shallow creation copy.
    result["transient"] = True
    cached = await store.get_or_create(1, "feature")
    cached["nested"].append("transient")
    assert await store.get_or_create(1, "feature") == defaults
    restarted = ServerConfigStore(str(tmp_path))
    assert await restarted.get_or_create(1, "feature") == defaults
    assert await restarted.get_or_create(2, "feature") == {}
    assert (await restarted.load(1)).get_other("feature") == defaults


@pytest.mark.parametrize("existing", [None, {}, False, 0, "", []])
@pytest.mark.parametrize("empty_is_missing", [False, True])
async def test_store_get_or_create_has_explicit_empty_policy(
    tmp_path: Path, existing, empty_is_missing: bool,
) -> None:
    store = ServerConfigStore(str(tmp_path))
    config = ServerConfig(1)
    config.set_other("feature", existing)
    await store.save(config)
    defaults = {"enabled": True}
    expected = defaults if existing is None or empty_is_missing else existing
    assert await store.get_or_create(
        1, "feature", defaults, empty_is_missing=empty_is_missing,
    ) == expected
    assert (await ServerConfigStore(str(tmp_path)).load(1)).get_other("feature") == expected


async def test_store_get_or_create_existing_section_does_not_rewrite_file(tmp_path: Path) -> None:
    import os

    store = ServerConfigStore(str(tmp_path))
    await store.get_or_create(1, "feature", {"first": True})
    path = tmp_path / "1.json"
    # A fixed old mtime distinguishes an actual rewrite even on coarse clocks.
    os.utime(path, (1, 1))
    before = path.stat()
    content = path.read_bytes()
    assert await store.get_or_create(1, "feature", {"replacement": True}) == {"first": True}
    assert path.stat().st_mtime_ns == before.st_mtime_ns
    assert path.read_bytes() == content
    assert not list(tmp_path.glob("*.tmp"))


async def test_store_get_or_create_preserves_concurrent_sections_and_first_defaults(tmp_path: Path) -> None:
    import asyncio

    store = ServerConfigStore(str(tmp_path))
    results = await asyncio.gather(*[
        store.get_or_create(1, f"section_{index}", {"value": index})
        for index in range(20)
    ])
    assert results == [{"value": index} for index in range(20)]
    competing = await asyncio.gather(*[
        store.get_or_create(1, "competing", {"winner": index})
        for index in range(20)
    ])
    assert all(result == competing[0] for result in competing)
    restarted = ServerConfigStore(str(tmp_path))
    config = await restarted.load(1)
    assert config.get_other("competing") == competing[0]
    for index in range(20):
        assert config.get_other(f"section_{index}") == {"value": index}

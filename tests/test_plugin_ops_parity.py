"""Behavioral parity for shared reaction-role target resolution."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from easycord.plugins.reaction_roles import ReactionRolesPlugin


@pytest.fixture
def reaction_setup(tmp_path):
    plugin = ReactionRolesPlugin()
    plugin._bot = MagicMock()
    plugin._bot.user.id = 999
    guild = plugin._bot.get_guild.return_value
    guild.id = 1
    member = guild.get_member.return_value
    member.add_roles = AsyncMock()
    member.remove_roles = AsyncMock()
    role = guild.get_role.return_value
    role.name = "Contributor"
    plugin._get_mappings = AsyncMock(return_value={"👍": 42})
    payload = SimpleNamespace(guild_id=1, user_id=2, message_id=3, emoji="👍")
    return plugin, guild, member, role, payload


@pytest.mark.parametrize("operation", ["add", "remove"])
async def test_reaction_role_resolves_target_and_preserves_reason(reaction_setup, operation):
    plugin, guild, member, role, payload = reaction_setup
    await getattr(plugin, f"_on_reaction_{operation}")(payload)
    plugin._get_mappings.assert_awaited_once_with(1, 3)
    guild.get_member.assert_called_once_with(2)
    guild.get_role.assert_called_once_with(42)
    getattr(member, f"{operation}_roles").assert_awaited_once_with(role, reason="ReactionRolesPlugin")
    getattr(member, "remove_roles" if operation == "add" else "add_roles").assert_not_awaited()


@pytest.mark.parametrize("operation", ["add", "remove"])
@pytest.mark.parametrize("missing", ["dm", "self", "guild", "mappings", "emoji", "member", "role"])
async def test_reaction_role_target_gates(reaction_setup, operation, missing, caplog):
    plugin, guild, member, role, payload = reaction_setup
    if missing == "dm":
        payload.guild_id = None
    elif missing == "self":
        payload.user_id = 999
    elif missing == "guild":
        plugin._bot.get_guild.return_value = None
    elif missing == "mappings":
        plugin._get_mappings.return_value = {}
    elif missing == "emoji":
        payload.emoji = "👎"
    elif missing == "member":
        guild.get_member.return_value = None
    else:
        guild.get_role.return_value = None
    await getattr(plugin, f"_on_reaction_{operation}")(payload)
    member.add_roles.assert_not_awaited()
    member.remove_roles.assert_not_awaited()
    assert ("Role 42 not found in guild 1" in caplog.text) == (missing == "role" and operation == "add")
    if missing in ("dm", "self", "guild"):
        plugin._get_mappings.assert_not_awaited()


@pytest.mark.parametrize("operation", ["add", "remove"])
@pytest.mark.parametrize("error_type", [discord.Forbidden, discord.HTTPException])
async def test_reaction_role_failures_preserve_action_logs(reaction_setup, operation, error_type, caplog):
    plugin, guild, member, role, payload = reaction_setup
    response = SimpleNamespace(status=403 if error_type is discord.Forbidden else 500, reason="test")
    getattr(member, f"{operation}_roles").side_effect = error_type(response, "test")
    await getattr(plugin, f"_on_reaction_{operation}")(payload)
    verb = "add" if operation == "add" else "remove"
    expected = f"No permission to {verb} role" if error_type is discord.Forbidden else f"Failed to {verb} role"
    assert expected in caplog.text

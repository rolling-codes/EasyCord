"""Behavior parity for consolidated command guard and menu registration paths."""
from unittest.mock import sentinel

import discord
import pytest
from discord import app_commands

from easycord import Bot, Plugin, message_command, user_command
from easycord.testing import FakeInteraction, invoke


@pytest.mark.parametrize("guards,blocked", [
    ({}, False),
    ({"permissions": [], "bot_permissions": []}, False),
    ({"guild_only": True}, True),
    ({"require_admin": True}, True),
    ({"permissions": ["manage_messages"]}, True),
    ({"bot_permissions": ["send_messages"]}, True),
    ({"permissions": ["manage_messages"], "bot_permissions": ["send_messages"]}, True),
])
async def test_guild_prerequisite_keeps_dm_guard_behavior(guards, blocked):
    bot = Bot(auto_sync=False, db_backend="memory")
    calls = []
    try:
        @bot.slash(description="Example", **guards)
        async def example(ctx):
            calls.append(ctx.guild)
            await ctx.respond("done")

        result = await invoke(bot, "example", guild_id=None)
        assert calls == ([] if blocked else [None])
        assert result.last_response == ("This command can only be used inside a server." if blocked else "done")
        assert result.responses[0].ephemeral is blocked
    finally:
        await bot.close()


@pytest.mark.parametrize("guild_id", [None, 123])
async def test_scanned_context_menus_keep_types_scope_metadata_and_dispatch(guild_id):
    bot = Bot(auto_sync=False, db_backend="memory")
    contexts = app_commands.AppCommandContext(guild=True, dm_channel=False)
    installs = app_commands.AppInstallationType(guild=True, user=False)
    calls = []

    class Menus(Plugin):
        @user_command("Profile", guild_id=guild_id, nsfw=True,
                      allowed_contexts=contexts, allowed_installs=installs)
        async def profile(self, ctx, member):
            calls.append(("user", member))
            await ctx.respond("profile")

        @message_command("Quote", guild_id=guild_id, nsfw=True,
                         allowed_contexts=contexts, allowed_installs=installs)
        async def quote(self, ctx, message):
            calls.append(("message", message))
            await ctx.respond("quote")

    plugin = Menus()
    try:
        bot.add_plugin(plugin)
        guild = discord.Object(id=guild_id) if guild_id is not None else None
        for name, kind, target in (
            ("Profile", discord.AppCommandType.user, sentinel.member),
            ("Quote", discord.AppCommandType.message, sentinel.message),
        ):
            menu = bot.tree.get_command(name, guild=guild, type=kind)
            assert menu.type is kind
            assert menu.nsfw is True
            assert menu.allowed_contexts is contexts
            assert menu.allowed_installs is installs
            raw = FakeInteraction(client=bot, command=menu, guild_id=guild_id)
            await menu.callback(raw, target)
            assert raw._responses[0].content == ("profile" if kind is discord.AppCommandType.user else "quote")
        assert calls == [("user", sentinel.member), ("message", sentinel.message)]
        inventory = bot.inspect_interactions()["context_menu"]
        assert {entry["name"] for entry in inventory} == {"Profile", "Quote"}
        assert {entry["guild_id"] for entry in inventory} == {guild_id}
        assert {entry["source"] for entry in inventory} == {plugin._instance_id}
    finally:
        await bot.close()

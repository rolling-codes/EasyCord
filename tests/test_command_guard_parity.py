"""Both public slash decorators retain the same stacked guard precedence."""
from unittest.mock import patch

import pytest
from discord import app_commands

from easycord import (
    Bot,
    Plugin,
    cooldown,
    install_type,
    premium_required,
    require_permissions,
    slash,
)


@pytest.mark.parametrize("route", ["bot", "plugin"])
@pytest.mark.parametrize("mode", ["defaults", "stacked", "explicit"])
async def test_slash_guard_metadata_parity(route, mode):
    bot = Bot(auto_sync=False, db_backend="memory")
    contexts = app_commands.AppCommandContext(guild=False, dm_channel=True)
    installs = app_commands.AppInstallationType(guild=False, user=True)
    explicit = {}
    if mode == "explicit":
        explicit = {
            "permissions": [], "bot_permissions": [], "cooldown": 3,
            "allowed_contexts": contexts, "allowed_installs": installs,
        }

    def decorate(function):
        if mode != "defaults":
            function = require_permissions("manage_messages")(function)
            function = cooldown(rate=2, per=10, bucket="guild")(function)
            function = premium_required(function)
            function = install_type(guild=True, user=False)(function)
        return function

    try:
        with patch.object(bot, "_register_slash", wraps=bot._register_slash) as register:
            if route == "bot":
                @bot.slash(description="Example", **explicit)
                @decorate
                async def command(ctx, query: str):
                    pass
            else:
                class Commands(Plugin):
                    @slash(description="Example", **explicit)
                    @decorate
                    async def command(self, ctx, query: str):
                        pass

                bot.add_plugin(Commands())
        registered = register.call_args.kwargs
        assert registered["permissions"] == ([] if mode == "explicit" else ["manage_messages"] if mode == "stacked" else None)
        assert registered["bot_permissions"] == ([] if mode == "explicit" else None)
        assert registered["cooldown"] == (3 if mode == "explicit" else 10 if mode == "stacked" else None)
        assert registered["cooldown_rate"] == (1 if mode == "defaults" else 2)
        assert registered["cooldown_bucket"] == ("user" if mode == "defaults" else "guild")
        assert registered["premium_required"] is (mode != "defaults")
        if mode == "explicit":
            assert registered["allowed_contexts"] is contexts
            assert registered["allowed_installs"] is installs
        elif mode == "stacked":
            assert registered["allowed_contexts"].guild is True
            assert registered["allowed_installs"].user is False
        else:
            assert registered["allowed_contexts"] is None
            assert registered["allowed_installs"] is None
        command = bot.tree.get_command("command")
        assert command.description == "Example"
        assert [parameter.name for parameter in command.parameters] == ["query"]
    finally:
        await bot.close()

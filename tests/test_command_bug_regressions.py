"""Behavior regressions for public command registration and dispatch."""
from types import SimpleNamespace

import discord
import pytest

from easycord import Bot, Plugin, SlashGroup, autocomplete, describe, slash
from easycord.testing import FakeInteraction


@pytest.fixture
async def bot():
    instance = Bot(auto_sync=False, db_backend="memory")
    try:
        yield instance
    finally:
        await instance.close()


async def test_describe_reaches_discord_registered_option(bot):
    class Search(Plugin):
        @slash(description="Search")
        @describe(query="The words to search for")
        async def search(self, ctx, query: str):
            pass

    bot.add_plugin(Search())
    assert bot.tree.get_command("search").parameters[0].description == "The words to search for"


async def test_groups_can_autocomplete_same_leaf_command(bot):
    class First(SlashGroup, name="first"):
        @autocomplete("query", command="search")
        async def suggest(self, current):
            return ["first"]

        @slash()
        async def search(self, ctx, query: str):
            pass

    class Second(SlashGroup, name="second"):
        @autocomplete("query", command="search")
        async def suggest(self, current):
            return ["second"]

        @slash()
        async def search(self, ctx, query: str):
            pass

    bot.add_group(First())
    bot.add_group(Second())
    inventory = bot.inspect_interactions()["autocomplete"]
    assert {entry["metadata"]["command_name"] for entry in inventory} == {"first search", "second search"}
    for group_name in ("first", "second"):
        command = bot.tree.get_command(group_name).get_command("search")
        interaction = FakeInteraction(client=bot, command=command)
        result = await command._params["query"].autocomplete(interaction, "")
        assert [choice.value for choice in result] == [group_name]


async def test_guild_group_inventory_inherits_group_scope(bot):
    class Local(SlashGroup, name="local", guild_id=123):
        @slash()
        async def ping(self, ctx):
            pass

    bot.add_group(Local())
    assert [entry.name for entry in bot.registry.iter_syncable(guild_id=123)] == ["local ping"]
    assert bot.registry.iter_syncable() == []
    assert bot.tree.get_command("local", guild=discord.Object(id=123)) is not None


async def test_disabled_group_does_not_dispatch_child(bot):
    called = []

    class Utility(SlashGroup, name="utility"):
        @slash()
        async def ping(self, ctx):
            called.append(True)

    group = Utility()
    bot.add_group(group)
    bot.disable_plugin(group.name, 100)
    command = bot.tree.get_command("utility").get_command("ping")
    interaction = FakeInteraction(client=bot, command=command)
    await command.callback(interaction)
    assert called == []
    assert "disabled" in interaction._responses[0].content


def test_nested_autocomplete_options_extracts_current_leaf():
    from easycord._bot_commands import _CommandsMixin

    interaction = SimpleNamespace(data={"options": [{"name": "settings", "type": 2, "options": [
        {"name": "search", "type": 1, "options": [
            {"name": "query", "type": 3, "value": "ap", "focused": True},
            {"name": "limit", "type": 4, "value": 5},
        ]},
    ]}]})
    assert _CommandsMixin._autocomplete_options(interaction) == {"query": "ap", "limit": 5}

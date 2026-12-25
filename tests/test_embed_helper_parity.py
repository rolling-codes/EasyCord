"""Behavioral contracts for the overlapping public embed helpers."""
import datetime

import discord
import pytest

from easycord import EasyEmbed, EmbedCard, ErrorEmbed, InfoEmbed, SuccessEmbed, WarningEmbed
from easycord.builders.embed import EmbedBuilder as FluentEmbedBuilder
from easycord.helpers.embed import EmbedBuilder


@pytest.mark.parametrize(
    "name,emoji,color,helper_color",
    [
        ("success", "✅", 0x2ECC71, 0x2ECC71),
        ("error", "❌", 0xE74C3C, 0xE74C3C),
        ("info", "ℹ️", 0x3498DB, 0x3498DB),
        ("warning", "⚠️", 0xF39C12, 0xE67E22),
    ],
)
@pytest.mark.parametrize("message", ["", "hello\nworld", "✅ already marked"])
def test_status_factories_keep_colors_text_and_independent_results(name, emoji, color, helper_color, message):
    template = getattr(EasyEmbed, name)
    result = template(message)
    assert result.to_dict() == discord.Embed(description=f"{emoji} {message}", color=color).to_dict()
    assert template(message) is not result
    assert result.title is None
    preset = getattr(EmbedBuilder, name)
    stamp = datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc)
    assert preset("title", message, url="https://example.com", timestamp=stamp).to_dict() == discord.Embed(
        title="title", description=message, color=helper_color, url="https://example.com", timestamp=stamp
    ).to_dict()
    assert preset("title").description == ""
    with pytest.raises(TypeError):
        preset("title", color=discord.Color.purple())


@pytest.mark.parametrize(
    "card_type,color",
    [(EmbedCard, None), (InfoEmbed, 0x5865F2), (SuccessEmbed, 0x2ECC71), (WarningEmbed, 0xE67E22), (ErrorEmbed, 0xE74C3C)],
)
def test_cards_preserve_default_color_and_wrapped_embed_identity(card_type, color):
    expected = discord.Embed(color=color)
    card = card_type()
    assert card.build()[0].to_dict() == expected.to_dict()
    assert card.build()[1] is None
    empty = discord.Embed()
    assert card_type(empty).build()[0].to_dict() == expected.to_dict()
    supplied = discord.Embed(title="prepared", color=0x123456)
    wrapped = card_type.from_embed(supplied)
    assert wrapped.build()[0] is supplied
    assert wrapped.to_kwargs() == {"embed": supplied}
    first, second = card_type().build()[0], card_type().build()[0]
    first.color = 0x123456
    assert second.to_dict() == expected.to_dict()
    if color is not None:
        first, second = card_type().build()[0], card_type().build()[0]
        first.color.value = 0x123456
        assert second.to_dict() == expected.to_dict()


def test_builders_keep_distinct_state_and_build_semantics():
    fluent = FluentEmbedBuilder()
    with pytest.raises(ValueError, match="EmbedBuilder requires a title"):
        fluent.build()
    fluent.title("title").description("body").field("score", "1", False).footer("")
    first, second = fluent.build(), fluent.build()
    assert first is not second
    assert first.to_dict() == second.to_dict()
    assert first.color == discord.Color.blue()
    helper = EmbedBuilder("title", "body").add_field("score", "1", False).set_footer("")
    assert helper.build() is helper.build()
    assert helper.build().color == discord.Color.default()
    helper.set_color(discord.Color.blue())
    assert helper.build().to_dict() == first.to_dict()

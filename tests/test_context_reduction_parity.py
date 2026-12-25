"""Public localization behavior protected while shared lookup code is reduced."""
from unittest.mock import Mock

import pytest

from easycord._i18n_locale import build_locale_chain
from easycord.i18n import LocalizationManager


@pytest.mark.parametrize(
    "translations,default,count,expected_source",
    [
        ({"en-US": {"items": "base", "items_other": "plural"}}, None, 2, ("plural", "en-US")),
        ({"en-US": {"items": "base"}}, None, 2, ("base", "en-US")),
        ({"en": {"items": "language"}}, "explicit", None, ("language", "en")),
        ({"en-US": {"items": ""}}, "explicit", None, ("", "en-US")),
        ({"de": {"items": "foreign"}}, "explicit", None, ("explicit", "en-US")),
        ({"de": {"items": "foreign"}}, "", None, ("", "en-US")),
        ({"de": {"items": "foreign"}, "ar": {"items": "first"}}, None, None, ("first", "ar")),
        ({"en-US": {}, "ar": {}, "de": {"items_other": "foreign plural"}}, None, 2, ("foreign plural", "de")),
    ],
)
def test_auto_translation_preserves_source_precedence_and_target_plural_cache(
    translations, default, count, expected_source
):
    translate = Mock(return_value="translated")
    manager = LocalizationManager(translations=translations, auto_translator=translate)
    assert manager.get("items", locale="ru", default=default, count=count) == "translated"
    translate.assert_called_once_with(*expected_source, "ru")
    # The target plural category may differ from the source category.
    target_key = "items_few" if count is not None else "items"
    assert manager.get(target_key, locale="ru") == "translated"
    assert manager.get("items", locale="ru", count=count) == "translated"
    assert translate.call_count == 1


def test_missing_auto_translation_source_does_not_call_translator():
    translate = Mock(return_value="translated")
    manager = LocalizationManager(translations={"en-US": {}, "de": {}}, auto_translator=translate)
    assert manager.get("missing", locale="fr") == "missing"
    translate.assert_not_called()


@pytest.mark.parametrize(
    "locale,guild_locale,expected_key,expected_chain",
    [
        (None, None, (None, None, True), ["en-US", "en"]),
        ("pt_BR", "pt", ("pt-BR", "pt", False), ["pt-BR", "pt", "en-US", "en"]),
        ("zh_Hant_TW", "fr-CA", ("zh-Hant-TW", "fr-CA", False), ["zh-Hant-TW", "zh-Hant", "zh", "fr-CA", "fr", "en-US", "en"]),
        ("en-US", "en", ("en-US", "en", False), ["en-US", "en"]),
        (" ", "fr", (None, "fr", False), ["fr", "en-US", "en"]),
    ],
)
def test_locale_chain_preserves_cache_key_order_and_deduplication(
    locale, guild_locale, expected_key, expected_chain
):
    assert build_locale_chain("en-US", locale=locale, guild_locale=guild_locale) == (
        expected_key, expected_chain,
    )


def test_locale_chain_preserves_verbatim_default_locale():
    assert build_locale_chain("en_US")[1] == ["en_US"]

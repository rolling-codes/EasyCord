"""Contract coverage for translation validation report assembly."""
from __future__ import annotations

import pytest

from easycord.i18n import TranslationValidationReport


@pytest.mark.parametrize(
    ("keys", "preview"),
    [([], ""), (["a"], "a"), (["c", "a", "b"], "a, b, c"),
     (["d", "c", "a", "b"], "a, b, c...")],
)
@pytest.mark.parametrize("kind", ["missing", "orphaned"])
def test_report_key_preview_contract(keys, preview, kind):
    report = TranslationValidationReport("en-US")
    original = keys.copy()
    missing = keys if kind == "missing" else []
    orphaned = keys if kind == "orphaned" else []
    report.add_locale("fr-FR", missing, orphaned, 0.5)
    status = "✗" if missing else "✓"
    expected = (
        "Translation Validation Report (base: en-US)\n\n"
        f"{status} fr-FR: 50.0% coverage ({len(missing)} missing)"
    )
    if preview:
        expected += f"\n  {kind.title()}: {preview}"
    assert report.report_text() == expected
    assert keys == original


def test_report_locale_and_category_order_and_summary():
    report = TranslationValidationReport("en-US")
    report.add_locale("fr-FR", ["z", "a"], ["y", "b"], 0.25)
    report.add_locale("de-DE", [], ["extra"], 1.0)
    assert report.report_text() == (
        "Translation Validation Report (base: en-US)\n\n"
        "✓ de-DE: 100.0% coverage (0 missing)\n"
        "  Orphaned: extra\n"
        "✗ fr-FR: 25.0% coverage (2 missing)\n"
        "  Missing: a, z\n"
        "  Orphaned: b, y"
    )
    assert not report.is_valid()
    assert report.summary() == {
        "base_locale": "en-US", "total_locales": 2, "fully_translated": 1,
        "coverage_by_locale": {"fr-FR": 0.25, "de-DE": 1.0},
    }


def test_empty_and_replaced_locale_report():
    report = TranslationValidationReport("en-US")
    assert report.is_valid()
    assert report.report_text() == "Translation Validation Report (base: en-US)\n"
    report.add_locale("fr-FR", ["a"], [], 0.0)
    report.add_locale("fr-FR", [], [], 1.0)
    assert report.is_valid()
    assert report.summary()["total_locales"] == 1

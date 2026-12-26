#!/usr/bin/env python3
"""Hermetic fixtures for the l10n placeholder guards in l10n.py."""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location("l10n", Path(__file__).with_name("l10n.py"))
assert _SPEC and _SPEC.loader
l10n = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(l10n)


class RequirePlaceholdersKeptTest(unittest.TestCase):
    def test_translation_keeping_every_placeholder_passes(self) -> None:
        l10n.require_placeholders_kept("ETA: {time}", "Estimeret tid: {time}", "da", "etaLabel")

    def test_reordered_placeholders_pass(self) -> None:
        l10n.require_placeholders_kept("{count} of {total}", "{total}中 {count}", "zh", "progress")

    def test_dropped_placeholder_is_rejected(self) -> None:
        with self.assertRaises(l10n.L10nError) as raised:
            l10n.require_placeholders_kept("ETA: {time}", "Estimeret tid", "da", "etaLabel")
        self.assertIn("'etaLabel' drops placeholders ['time']", str(raised.exception))

    def test_plural_and_select_messages_are_exempt(self) -> None:
        l10n.require_placeholders_kept(
            "{count, plural, =1{1 item} other{{count} items}}",
            "{count, plural, other{Elemente}}",
            "de",
            "items",
        )
        l10n.require_placeholders_kept(
            "{gender, select, male{He} other{They}}", "{gender, select, other{Sie}}", "de", "pronoun"
        )

    def test_quoted_plural_literal_does_not_exempt_with_escaping(self) -> None:
        english = "'{count, plural, other{item}}' ETA: {time}"
        with self.assertRaises(l10n.L10nError):
            l10n.require_placeholders_kept(english, "'{count, plural, other{x}}' ETA", "da", "eta", use_escaping=True)
        l10n.require_placeholders_kept(english, "'{count, plural, other{x}}' ETA: {time}", "da", "eta", use_escaping=True)


class CheckCommandTest(unittest.TestCase):
    def _run_check(self, translated: str | None, *, allow_fallback: bool = False, partial: bool = False) -> int:
        with tempfile.TemporaryDirectory() as tmp:
            arb_dir = Path(tmp)
            english = {"@@locale": "en", "eta": "ETA: {time}", "@eta": {"placeholders": {"time": {}}}}
            if allow_fallback:
                english["@eta"][l10n.ENGLISH_FALLBACK] = True
            danish = {"@@locale": "da"}
            if translated is not None:
                danish["eta"] = translated
            (arb_dir / "app_en.arb").write_text(json.dumps(english), encoding="utf-8")
            (arb_dir / "app_da.arb").write_text(json.dumps(danish), encoding="utf-8")
            if partial:
                (arb_dir / "app_de.arb").write_text(
                    json.dumps({"@@locale": "de", "eta": "Ankunft: {time}"}), encoding="utf-8"
                )
            return l10n.main(["--arb-dir", str(arb_dir), "--app-dir", str(arb_dir), "check"])

    def test_check_accepts_complete_translation(self) -> None:
        self.assertEqual(self._run_check("Estimeret tid: {time}"), 0)

    def test_check_rejects_dropped_placeholder(self) -> None:
        self.assertNotEqual(self._run_check("Estimeret tid"), 0)

    def test_only_marked_english_only_strings_may_omit_translations(self) -> None:
        self.assertEqual(self._run_check(None, allow_fallback=True), 0)
        self.assertNotEqual(self._run_check(None), 0)
        self.assertNotEqual(self._run_check(None, allow_fallback=True, partial=True), 0)

    def test_filling_translations_removes_fallback_marker(self) -> None:
        loaded = {"en": {"title": "Title", "@title": {"description": "Heading", l10n.ENGLISH_FALLBACK: True}}, "da": {}}
        updated = l10n.apply_set(loaded, "title", {"en": "Title", "da": "Titel"}, None, False)
        self.assertEqual(updated["en"]["@title"], {"description": "Heading"})
        self.assertEqual(updated["da"]["title"], "Titel")


class RemoteCopySeamTest(unittest.TestCase):
    def _render(self) -> str:
        english = {
            "@@locale": "en",
            "title": "Title",
            "eta": "ETA: {time}",
            "@eta": {"placeholders": {"time": {"type": "String"}}},
            "items": "{count, plural, =1{1 item} other{{count} items}}",
            "@items": {"placeholders": {"count": {"type": "int"}}},
            "price": "Costs {amount}",
            "@price": {"placeholders": {"amount": {"type": "double", "format": "compactCurrency"}}},
            "since": "Since {day}",
            "@since": {"placeholders": {"day": {"type": "DateTime"}}},
        }
        abstract = (
            "abstract class AppLocalizations {\n"
            "  String get title;\n\n"
            "  String eta(String time);\n\n"
            "  String items(int count);\n\n"
            "  String price(double amount);\n\n"
            "  String since(DateTime day);\n"
            "}\n\n"
            "class _AppLocalizationsDelegate {}\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            arb_dir = Path(tmp)
            (arb_dir / "app_en.arb").write_text(json.dumps(english), encoding="utf-8")
            (arb_dir / "app_localizations.dart").write_text(abstract, encoding="utf-8")
            for code, name in (("en", "En"), ("da", "Da")):
                (arb_dir / f"app_localizations_{code}.dart").write_text(
                    f"class AppLocalizations{name} extends AppLocalizations {{\n}}\n", encoding="utf-8"
                )
            return l10n.render_remote_copy(arb_dir)

    def test_plain_and_placeholder_messages_get_an_override(self) -> None:
        seam = self._render()
        self.assertIn("String get title => RemoteCopy.active?.text('title', localeName) ?? super.title;", seam)
        self.assertIn(
            "String eta(String time) => RemoteCopy.active?.format('eta', localeName, [time]) ?? super.eta(time);", seam
        )
        self.assertIn("plain: {'title'},", seam)
        self.assertIn("placeholders: {'eta': ['time']},", seam)

    def test_plural_formatted_and_typed_messages_keep_their_built_in_text(self) -> None:
        seam = self._render()
        self.assertIn("excluded: {'items', 'price', 'since'},", seam)
        for key in ("items", "price", "since"):
            self.assertNotIn(f"super.{key}(", seam)

    def test_every_locale_class_is_wrapped(self) -> None:
        seam = self._render()
        self.assertIn("class _Da extends AppLocalizationsDa with RemoteCopyOverrides {}", seam)
        self.assertIn("'en' => _En(),", seam)
        self.assertIn("_ => lookupAppLocalizations(locale),", seam)


if __name__ == "__main__":
    unittest.main()

// Shared matching for the primary speech language in onboarding and Settings.
// Search aliases and saved locale variants never add options to the served catalog.

import 'dart:ui' show Locale;

import 'package:omi/providers/locale_provider.dart';

String _tag(String code) => code.trim().replaceAll('_', '-').toLowerCase();

/// Resolve only to a row the picker actually offers. Prefer a matching script
/// over a generic language when a device also supplies a region.
MapEntry<String, String>? primaryLanguageOption(Map<String, String> options, String code,
    {Map<String, String> fallback = const {}}) {
  final tag = _tag(code);
  final parts = tag.split('-');
  for (final candidate in {
    tag,
    if (parts.length > 2 && parts[1].length == 4) '${parts.first}-${parts[1]}',
    parts.first
  }) {
    for (final catalog in [options, fallback]) {
      for (final entry in catalog.entries) {
        if (_tag(entry.value) == candidate) return entry;
      }
    }
  }
  return null;
}

/// Search the served labels and codes, plus the native names used by App Language.
bool matchesPrimaryLanguage(MapEntry<String, String> option, String query) {
  final text = query.trim().toLowerCase();
  if (text.isEmpty) return true;
  final code = _tag(option.value);
  final queryTag = _tag(text);
  final native = LocaleProvider.getDisplayName(Locale(code.split('-').first));
  return option.key.toLowerCase().contains(text) ||
      code.contains(queryTag) ||
      native.toLowerCase().contains(text) ||
      queryTag.startsWith('$code-');
}

/// Remote copy: text for built-in l10n messages, served as the payload of one Omi flag.
///
/// Payload: `{"<l10n key>": {"<locale>": "<text>", ...}}`. An entry may also carry `variants`
/// (`{"<arm>": {"<locale>": "<text>"}}`), `percent`, `test`, `max_chars` and `en_fallback`.
/// Anything this file refuses leaves the built-in message in place. Runbook: `docs/remote-copy.md`.
library;

import 'dart:convert';

import 'package:crypto/crypto.dart';

/// The l10n messages a payload may replace, and the `{name}` placeholders each one takes.
class RemoteCopyCatalog {
  const RemoteCopyCatalog({required this.plain, required this.placeholders, this.excluded = const {}});

  /// Messages without placeholders.
  final Set<String> plain;

  /// Messages with placeholders, in the order the generated method takes them.
  final Map<String, List<String>> placeholders;

  /// Real messages that cannot be replaced (plural, select or formatted placeholders).
  final Set<String> excluded;

  List<String>? placeholdersOf(String key) => plain.contains(key) ? const [] : placeholders[key];
}

/// Why part of a payload was refused. The wire names are the fallback event's closed reason set.
enum RemoteCopyRejection {
  parseError('parse_error'),
  unknownKey('unknown_key'),
  notOverridable('not_overridable'),
  wrongType('wrong_type'),
  empty('empty'),
  tooLong('too_long'),
  placeholderMismatch('placeholder_mismatch');

  const RemoteCopyRejection(this.wireName);
  final String wireName;
}

/// Records that [arm] of [test] was shown. Returns false while it cannot be recorded yet.
typedef RemoteCopyExposure = bool Function(String test, String arm);

/// One account's parsed payload.
final class RemoteCopy {
  RemoteCopy._(this.owner, this._entries, this.rejections);

  static const flag = 'mobile-remote-copy';
  static const defaultMaxChars = 200;
  static const maxCharsCeiling = 2000;
  static const maxEntries = 500;
  static const maxVariants = 8;
  static const control = 'control';

  /// What the app's localizations consult. Null costs each message one read.
  static RemoteCopy? active;

  static RemoteCopyExposure? onExposure;

  /// The account the arms were computed for.
  final String owner;
  final Map<String, _Entry> _entries;

  /// What was refused, by reason.
  final Map<RemoteCopyRejection, int> rejections;

  bool get isEmpty => _entries.isEmpty;

  static final _placeholder = RegExp(r'\{([A-Za-z_][A-Za-z0-9_]*)\}');
  static final _locale = RegExp(r'^[a-z]{2,3}(_[A-Za-z0-9]{2,8})?$');
  static final _testName = RegExp(r'^[a-z0-9][a-z0-9_.-]{1,63}$');
  static final _armName = RegExp(r'^[a-z0-9][a-z0-9_-]{0,31}$');

  /// The exposure key of a test that names none.
  static String defaultTest(String key) => '$flag.$key';

  /// `sha256("<seed>:<uid>")`: the first 4 bytes enroll [percent] of accounts, the next 4 pick the arm.
  static ({bool enrolled, int arm}) bucket(String seed, String uid, num percent, int arms) {
    final digest = sha256.convert(utf8.encode('$seed:$uid')).bytes;
    int word(int at) => (digest[at] << 24) | (digest[at + 1] << 16) | (digest[at + 2] << 8) | digest[at + 3];
    return (enrolled: word(0) % 10000 < (percent * 100).round(), arm: word(4) % arms);
  }

  static RemoteCopy parse(Object? payload, {required String uid, required RemoteCopyCatalog catalog}) {
    final rejections = <RemoteCopyRejection, int>{};
    void reject(RemoteCopyRejection reason) => rejections[reason] = (rejections[reason] ?? 0) + 1;
    if (payload is String) {
      try {
        payload = jsonDecode(payload);
      } on FormatException {
        payload = null;
      }
    }
    final entries = <String, _Entry>{};
    if (payload is! Map || payload.length > maxEntries || uid.isEmpty) {
      reject(RemoteCopyRejection.parseError);
      return RemoteCopy._(uid, entries, rejections);
    }
    payload.forEach((key, value) {
      if (key is! String) return reject(RemoteCopyRejection.wrongType);
      final names = catalog.placeholdersOf(key);
      if (names == null) {
        return reject(
            catalog.excluded.contains(key) ? RemoteCopyRejection.notOverridable : RemoteCopyRejection.unknownKey);
      }
      final entry = _Entry.parse(key, value, names, uid, reject);
      if (entry != null) entries[key] = entry;
    });
    return RemoteCopy._(uid, entries, rejections);
  }

  /// The override for a message without placeholders, or null for the built-in one.
  String? text(String key, String locale) {
    final entry = _entries[key];
    return entry?.resolve(locale);
  }

  /// The override for a message with placeholders; [values] in the generated method's order.
  String? format(String key, String locale, List<Object?> values) {
    final entry = _entries[key];
    final text = entry?.resolve(locale);
    if (entry == null || text == null || values.length != entry.names.length) return null;
    return text.replaceAllMapped(_placeholder, (match) => '${values[entry.names.indexOf(match[1]!)]}');
  }

  static RemoteCopyRejection? _refusal(Object? text, List<String> names, int maxChars) {
    if (text is! String) return RemoteCopyRejection.wrongType;
    if (text.trim().isEmpty) return RemoteCopyRejection.empty;
    if (text.length > maxChars) return RemoteCopyRejection.tooLong;
    final found = {for (final match in _placeholder.allMatches(text)) match[1]!};
    final rest = text.replaceAll(_placeholder, '');
    if (rest.contains('{') || rest.contains('}') || found.length != names.length || !found.containsAll(names)) {
      return RemoteCopyRejection.placeholderMismatch;
    }
    return null;
  }
}

final class _Entry {
  _Entry(this.names, this.texts, this.enFallback, {this.test, this.arm, this.armTexts, this.testLocales});

  final List<String> names;

  /// Locale to text for everyone the payload reaches.
  final Map<String, String> texts;
  final bool enFallback;

  /// Set when the account is in the test: its exposure key, arm and that arm's text.
  final String? test;
  final String? arm;
  final Map<String, String>? armTexts;
  final Set<String>? testLocales;
  bool exposed = false;

  static _Entry? parse(
      String key, Object? value, List<String> names, String uid, void Function(RemoteCopyRejection) reject) {
    if (value is! Map) {
      reject(RemoteCopyRejection.wrongType);
      return null;
    }
    var maxChars = RemoteCopy.defaultMaxChars;
    var enFallback = true;
    String? test;
    num? percent;
    Map<Object?, Object?>? variants;
    final raw = <String, Object?>{};
    for (final field in value.entries) {
      final name = field.key;
      final v = field.value;
      final ok = switch (name) {
        'max_chars' => v is int && v >= 1 && v <= RemoteCopy.maxCharsCeiling,
        'en_fallback' => v is bool,
        'test' => v is String && RemoteCopy._testName.hasMatch(v),
        'percent' => v is num && v >= 0 && v <= 100,
        'variants' => v is Map && v.isNotEmpty && v.length <= RemoteCopy.maxVariants,
        _ => name is String && RemoteCopy._locale.hasMatch(name.replaceAll('-', '_')),
      };
      // A misspelt field must not silently widen a test, so it voids the entry.
      if (!ok) {
        reject(RemoteCopyRejection.wrongType);
        return null;
      }
      switch (name) {
        case 'max_chars':
          maxChars = v as int;
        case 'en_fallback':
          enFallback = v as bool;
        case 'test':
          test = v as String;
        case 'percent':
          percent = v as num;
        case 'variants':
          variants = v as Map;
        default:
          raw[(name as String).replaceAll('-', '_')] = v;
      }
    }
    if (variants == null) {
      if (test != null || percent != null) {
        reject(RemoteCopyRejection.wrongType);
        return null;
      }
      // Without a test, one bad locale only loses that locale.
      final texts = <String, String>{};
      raw.forEach((locale, text) {
        final refusal = RemoteCopy._refusal(text, names, maxChars);
        refusal == null ? texts[locale] = text as String : reject(refusal);
      });
      return texts.isEmpty ? null : _Entry(names, texts, enFallback);
    }
    // In a test, a refused text would show the built-in message under the arm's name: void it all.
    final arms = <String, Map<String, String>>{};
    for (final variant in variants.entries) {
      final arm = variant.key;
      final value = variant.value;
      if (arm is! String || !RemoteCopy._armName.hasMatch(arm) || value is! Map) {
        reject(RemoteCopyRejection.wrongType);
        return null;
      }
      arms[arm] = {};
      for (final text in value.entries) {
        final locale = text.key;
        if (locale is! String || !RemoteCopy._locale.hasMatch(locale.replaceAll('-', '_'))) {
          reject(RemoteCopyRejection.wrongType);
          return null;
        }
        raw['$arm\n${locale.replaceAll('-', '_')}'] = text.value;
      }
    }
    final texts = <String, String>{};
    for (final text in raw.entries) {
      final refusal = RemoteCopy._refusal(text.value, names, maxChars);
      if (refusal != null) {
        reject(refusal);
        return null;
      }
      final split = text.key.indexOf('\n');
      if (split < 0) {
        texts[text.key] = text.value as String;
      } else {
        arms[text.key.substring(0, split)]![text.key.substring(split + 1)] = text.value as String;
      }
    }
    final order = [RemoteCopy.control, ...arms.keys.where((arm) => arm != RemoteCopy.control).toList()..sort()];
    final draw = RemoteCopy.bucket(test ?? key, uid, percent ?? 100, order.length);
    if (!draw.enrolled) return texts.isEmpty ? null : _Entry(names, texts, enFallback);
    final arm = order[draw.arm];
    return _Entry(
      names,
      texts,
      enFallback,
      test: test ?? RemoteCopy.defaultTest(key),
      arm: arm,
      armTexts: arms[arm],
      testLocales: {for (final texts in arms.values) ...texts.keys},
    );
  }

  String? resolve(String locale) {
    // A reader whose language no arm covers sees the same text in every arm: not part of the test.
    final inTest = arm != null && _covers(locale);
    if (inTest && !exposed) exposed = RemoteCopy.onExposure?.call(test!, arm!) ?? false;
    return (inTest ? _pick(armTexts, locale) : null) ?? _pick(texts, locale);
  }

  static String? _language(String locale) {
    final cut = locale.indexOf('_');
    return cut > 0 ? locale.substring(0, cut) : null;
  }

  bool _covers(String locale) {
    final locales = testLocales!;
    return locales.contains(locale) || locales.contains(_language(locale)) || (enFallback && locales.contains('en'));
  }

  String? _pick(Map<String, String>? texts, String locale) {
    if (texts == null) return null;
    return texts[locale] ?? texts[_language(locale)] ?? (enFallback ? texts['en'] : null);
  }
}

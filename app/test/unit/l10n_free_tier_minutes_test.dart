import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

/// Plan-choice and free-tier copy no longer hardcodes a fixed monthly minute count (#28347).
void main() {
  const retiredKeys = ['basicPlanDescription', 'premiumMinutesInfo', 'premiumMinutesMonth', 'freeCapTitle'];
  const planChoiceKeys = ['planChoiceRowTitle', 'planChoiceRowSubtitle', 'freeCapBody', 'homeLockedSubtitleNoPlans'];
  const staleMinuteCounts = ['1200', '1.200', '1 200', '1,200', '১,২০০', '१,२০০', '600', '300', '৩০০', '३००'];

  final l10nDir = Directory('lib/l10n');

  test('English template keeps plan-choice copy free of hardcoded minute counts', () {
    final en = jsonDecode(File('lib/l10n/app_en.arb').readAsStringSync()) as Map<String, dynamic>;
    for (final key in retiredKeys) {
      expect(en.containsKey(key), isFalse, reason: 'en.$key was retired in #28347');
    }
    for (final key in planChoiceKeys) {
      final value = en[key];
      expect(value, isA<String>(), reason: 'en.$key must be present');
      for (final count in staleMinuteCounts) {
        expect(value as String, isNot(contains(count)), reason: 'en.$key must not hardcode $count');
      }
    }
  });

  test('no locale reintroduces retired keys or fixed minute counts', () {
    final arbFiles = l10nDir
        .listSync()
        .whereType<File>()
        .where((f) => f.path.endsWith('.arb'))
        .where((f) => RegExp(r'app_[a-z]+\.arb$').hasMatch(f.path))
        .toList();

    expect(arbFiles, isNotEmpty, reason: 'expected locale arb files under lib/l10n');

    final violations = <String>[];
    for (final f in arbFiles) {
      final locale = f.uri.pathSegments.last.replaceAll('app_', '').replaceAll('.arb', '');
      final json = jsonDecode(f.readAsStringSync()) as Map<String, dynamic>;
      for (final key in planChoiceKeys) {
        expect(json[key], isA<String>(), reason: '$locale.$key');
        expect(json[key], isNot(matches(RegExp(r'\p{Nd}', unicode: true))), reason: '$locale.$key');
      }
      for (final key in retiredKeys) {
        if (json.containsKey(key)) violations.add('$locale.$key');
      }
    }

    expect(
      violations,
      isEmpty,
      reason: 'retired fixed-minute allowance keys must stay absent:\n${violations.join('\n')}',
    );
  });
}

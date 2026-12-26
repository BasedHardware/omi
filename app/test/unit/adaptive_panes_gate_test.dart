import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/experiments/adaptive_panes_gate.dart';

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  test('panes are on until the switch says otherwise, and an unread switch keeps the last answer', () async {
    expect(AdaptivePanesGate.enabled.value, isTrue);

    final asked = <String>[];
    await AdaptivePanesGate.refresh(readFlag: (key) async {
      asked.add(key);
      return true;
    });
    expect(asked, ['mobile-adaptive-panes-disabled']);
    expect(AdaptivePanesGate.enabled.value, isFalse);

    await AdaptivePanesGate.refresh(readFlag: (_) async => throw StateError('offline'));
    expect(AdaptivePanesGate.enabled.value, isFalse);

    // The next launch starts from the saved answer.
    AdaptivePanesGate.start(readFlag: (_) async => throw StateError('offline'));
    expect(AdaptivePanesGate.enabled.value, isFalse);

    await AdaptivePanesGate.refresh(readFlag: (_) async => false);
    expect(AdaptivePanesGate.enabled.value, isTrue);
  });
}

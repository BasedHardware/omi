import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/notifications/audio_cleanup_notice.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late DateTime now;
  late AppLifecycleState state;
  late int attempts;
  late AudioCleanupNotice notice;

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'first'});
    await SharedPreferencesUtil.init();
    now = DateTime.utc(2027, 3);
    attempts = 0;
    state = AppLifecycleState.paused;
    notice = AudioCleanupNotice(
        now: () => now,
        lifecycle: () => state,
        post: (_) async {
          attempts++;
          return false;
        });
  });

  for (final enabled in [true, false]) {
    test('without a system post, wait for a visible Home warning. Alerts enabled=$enabled', () async {
      await SharedPreferencesUtil().setSyncAlertsEnabled(enabled);
      expect(notice.warnedThrough(), isNull);
      await pumpEventQueue();
      expect(attempts, enabled ? 1 : 0);
      await notice.painted('first');
      now = now.add(const Duration(days: 3));
      state = AppLifecycleState.resumed;
      expect(notice.warnedThrough(), isNull);
      await notice.painted('other');
      final at = now;
      await notice.painted('first');
      now = now.add(const Duration(hours: 23, minutes: 59));
      expect(notice.warnedThrough(), isNull);
      await notice.painted('first');
      now = now.add(const Duration(minutes: 1));
      expect(notice.warnedThrough(), at.millisecondsSinceEpoch ~/ 1000);
      SharedPreferencesUtil().uid = 'second';
      expect(notice.warnedThrough(), isNull);
      SharedPreferencesUtil().uid = 'first';
      now = now.add(const Duration(days: 1));
      expect(notice.warnedThrough(), isNull);
    });
  }
}

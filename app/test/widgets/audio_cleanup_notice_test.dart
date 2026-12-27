import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/notifications/audio_cleanup_notice.dart';
import '../helpers/render_shells.dart';

void main() {
  testWidgets('in-app warning starts only after compositing', (tester) async {
    final original = AudioCleanupNotice.instance;
    addTearDown(() => AudioCleanupNotice.instance = original);
    SharedPreferences.setMockInitialValues({'uid': 'owner', 'syncAlertsEnabled': false});
    await SharedPreferencesUtil.init();
    var now = DateTime.utc(2027, 3);
    final notice =
        AudioCleanupNotice.instance = AudioCleanupNotice(now: () => now, lifecycle: () => AppLifecycleState.resumed);
    expect(notice.warnedThrough(), isNull);
    await pumpHomeShell(tester);
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.byKey(const ValueKey('home-audio-cleanup')), findsOneWidget);
    expect(find.textContaining('24 hours'), findsOneWidget);
    now = now.add(const Duration(days: 1));
    expect(notice.warnedThrough(), isNotNull);
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 5));
  });
}

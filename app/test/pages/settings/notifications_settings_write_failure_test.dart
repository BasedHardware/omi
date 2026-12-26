import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/notifications_settings_page.dart';

class _UnreachableApiEnv implements EnvFields {
  @override
  String? get apiBaseUrl => 'http://127.0.0.1:1/';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// Reads answer; every write is refused. A read that fails is an error state now (P4), covered in
/// outcomes_widgets_test.dart, so this file keeps the reads working and fails the writes.
class _WritesRefused extends NotificationSettingsApi {
  const _WritesRefused();

  @override
  Future<DailySummarySettings?> dailySummary() async => DailySummarySettings(enabled: true, hour: 22);

  @override
  Future<MentorNotificationSettings?> mentor() async => MentorNotificationSettings(frequency: 2);

  @override
  Future<bool> setDailySummary({bool? enabled, int? hour}) async => false;

  @override
  Future<bool> setMentorFrequency(int frequency) async => false;
}

class _Offline extends _WritesRefused {
  const _Offline();
  @override
  Future<DailySummarySettings?> dailySummary() async => null;
}

Future<void> _pumpPage(WidgetTester tester, {NotificationSettingsApi api = const _WritesRefused()}) async {
  await tester.pumpWidget(
    MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: NotificationsSettingsPage(api: api),
    ),
  );
  await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 200)));
  await tester.pump();
}

void main() {
  setUpAll(() => Env.init(_UnreachableApiEnv()));

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().notificationFrequency = 2;
  });

  testWidgets('the local recording switch works even when notification settings cannot load', (tester) async {
    await _pumpPage(tester, api: const _Offline());
    expect(find.byKey(const Key('notification_settings_load_failed')), findsOneWidget);
    final row = find.byKey(const Key('sync_health_alerts_toggle'));
    await tester.tap(find.descendant(of: row, matching: find.byType(Switch)));
    await tester.pump();
    expect(SharedPreferencesUtil().syncAlertsEnabled, isFalse);
  });

  testWidgets('phone-only users can turn off recording alerts', (tester) async {
    await _pumpPage(tester);
    final toggle = find.byKey(const Key('sync_health_alerts_toggle'));
    await tester.ensureVisible(toggle);
    await tester.pumpAndSettle();
    await tester.tap(find.descendant(of: toggle, matching: find.byType(Switch)));
    await tester.pump();
    expect(SharedPreferencesUtil().syncAlertsEnabled, isFalse);
  });

  testWidgets('a failed daily summary toggle puts the switch back', (tester) async {
    await _pumpPage(tester);
    final toggle = find.descendant(of: find.byKey(const Key('daily_summary_toggle')), matching: find.byType(Switch));
    expect(tester.widget<Switch>(toggle).value, isTrue);
    await tester.tap(toggle);
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 200)));
    await tester.pump();
    expect(tester.widget<Switch>(toggle).value, isTrue);
  });

  testWidgets('a failed frequency change keeps the saved frequency', (tester) async {
    await _pumpPage(tester);
    expect(tester.widget<Slider>(find.byType(Slider)).value, 2);

    tester.widget<Slider>(find.byType(Slider)).onChanged!(4);
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 200)));
    await tester.pump();

    expect(tester.widget<Slider>(find.byType(Slider)).value, 2);
    expect(SharedPreferencesUtil().notificationFrequency, 2);
  });
}

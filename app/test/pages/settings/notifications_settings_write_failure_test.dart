import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';

import 'package:omi/services/notifications/full_phone_notice.dart';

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

  Future<void> refuseLocalWrites() async {
    SharedPreferences.setMockInitialValues({});
    SharedPreferencesStorePlatform.instance = _RejectStorageSettings({'flutter.uid': 'owner'});
    await SharedPreferencesUtil.init();
  }

  test('a late failure cannot overwrite a newer opt-out on disk', () async {
    SharedPreferences.setMockInitialValues({});
    final store = _DelayedFailure();
    SharedPreferencesStorePlatform.instance = store;
    await SharedPreferencesUtil.init();
    final prefs = SharedPreferencesUtil();
    final first = prefs.setSyncAlertsEnabled(false);
    expect(await prefs.setSyncAlertsEnabled(true), isTrue);
    expect(await prefs.setSyncAlertsEnabled(false), isTrue);
    store.first.complete(false);
    expect(await first, isFalse);
    await SharedPreferencesUtil.reload();
    expect(prefs.syncAlertsEnabled, isFalse);
  });

  testWidgets('a failed local write restores the switch and reports the error while offline', (tester) async {
    await refuseLocalWrites();
    await _pumpPage(tester, api: const _Offline());
    final row = find.byKey(const Key('sync_health_alerts_toggle'));
    final toggle = find.descendant(of: row, matching: find.byType(Switch));
    await tester.tap(toggle);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(tester.widget<Switch>(toggle).value, isTrue);
    expect(find.text("Couldn't save that change."), findsOneWidget);
    expect(SharedPreferencesUtil().syncAlertsEnabled, isTrue);
    await SharedPreferencesUtil.reload();
    expect(SharedPreferencesUtil().syncAlertsEnabled, isTrue);
  });

  test('a failed daily reservation prevents a post even after restarting', () async {
    await refuseLocalWrites();
    // A failed settings write is visible only in the optimistic cache. Failed
    // alert writes must not replace it by reloading every unrelated key.
    SharedPreferencesUtil().unlimitedLocalStorageEnabled = true;
    var now = DateTime(2026, 12, 26);
    var checks = 0, posts = 0;
    for (var i = 0; i < 2; i++) {
      FullPhoneNotice(
          now: () => now,
          lifecycle: () => AppLifecycleState.paused,
          show: (title, body, valid) async {
            checks++;
            if (!await valid()) return false;
            posts++;
            return true;
          }).onSoundRefused(capture: 'mic', microphone: true, stillBlocked: () async => true);
      await pumpEventQueue();
      expect(SharedPreferencesUtil().unlimitedLocalStorageEnabled, isTrue);
      expect(SharedPreferencesUtil().getInt('fullPhoneNoticePausedAt'), 0);
      await SharedPreferencesUtil.reload();
      SharedPreferencesUtil().unlimitedLocalStorageEnabled = true;
      now = now.add(const Duration(minutes: 11));
    }
    expect(checks, 2);
    expect(posts, 0);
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

class _RejectStorageSettings extends InMemorySharedPreferencesStore {
  _RejectStorageSettings(super.data) : super.withData();

  @override
  Future<bool> setValue(String type, String key, Object value) async {
    if (key == 'flutter.syncAlertsEnabled' ||
        key == 'flutter.fullPhoneNoticePausedAt' ||
        key == 'flutter.unlimitedLocalStorageEnabled') return false;
    return super.setValue(type, key, value);
  }
}

class _DelayedFailure extends InMemorySharedPreferencesStore {
  _DelayedFailure() : super.withData({});
  final first = Completer<bool>();
  int writes = 0;

  @override
  Future<bool> setValue(String type, String key, Object value) {
    if (key == 'flutter.syncAlertsEnabled' && ++writes == 1) return first.future;
    return super.setValue(type, key, value);
  }
}

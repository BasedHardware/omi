import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/calendar_meetings.dart';
import 'package:omi/backend/http/api/integrations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/apps/providers/add_app_provider.dart';
import 'package:omi/pages/settings/device_calendar_detail_page.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/messaging_channels_provider.dart';
import 'package:omi/services/integrations/device_calendar_service.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../../integration_test/visual_audit/fakes.dart' show InertAddAppProvider;
import '../../helpers/render_shells.dart';

/// Synthetic calendars only: two accounts plus a local calendar.
const _calendars = [
  {
    'id': 'work',
    'title': 'Work',
    'accountName': 'alex@example.com',
    'colorHex': '#4285F4',
    'kind': 'standard',
    'isPrimary': true,
  },
  {'id': 'team', 'title': 'Team', 'accountName': 'alex@example.com', 'colorHex': '#0B8043', 'kind': 'standard'},
  {'id': 'holidays', 'title': 'Holidays', 'accountName': 'alex@example.com', 'colorHex': '#7986CB', 'kind': 'holiday'},
  {'id': 'personal', 'title': 'Personal', 'accountName': 'iCloud', 'colorHex': '#FF9500', 'kind': 'standard'},
  {'id': 'family', 'title': 'Family', 'accountName': 'iCloud', 'colorHex': '#34C759', 'kind': 'standard'},
  {'id': 'birthdays', 'title': 'Birthdays', 'accountName': 'iCloud', 'colorHex': '#8E8E93', 'kind': 'birthday'},
];

class _Native {
  bool permission;
  bool grant;
  final List<String> calls = [];

  _Native({this.permission = true, this.grant = true});

  Future<Object?> invoke(String method, [Object? arguments]) async {
    calls.add(method);
    switch (method) {
      case 'hasPermission':
        return permission;
      case 'requestPermission':
        permission = grant;
        return grant;
      case 'listCalendars':
        return _calendars;
      case 'getEvents':
        final start = DateTime.now().toUtc().add(const Duration(hours: 2));
        return [
          {
            'calendarEventId': 'standup@1',
            'calendarId': 'work',
            'title': 'Standup',
            'startTime': start.millisecondsSinceEpoch,
            'endTime': start.add(const Duration(minutes: 15)).millisecondsSinceEpoch,
            'participants': const [],
          },
        ];
    }
    return null;
  }
}

class _Backend {
  final Map<String, bool> connected = {};
  final List<String> saved = [];
  final List<String> deleted = [];
  final List<Map<String, dynamic>> posts = [];

  IntegrationProvider provider() => IntegrationProvider(
        fetchStatus: (key) async => IntegrationResponse(connected: connected[key] ?? false, appKey: key),
        saveStatus: (key, _) async {
          saved.add(key);
          return true;
        },
        deleteStatus: (key) async {
          deleted.add(key);
          connected.remove(key);
          if (key == 'google_calendar') connected.remove('gmail');
          return true;
        },
        persistPref: (key, value) => SharedPreferencesUtil().saveBool(key, value),
      );

  Future<CalendarMeetingPostOutcome> post(Map<String, dynamic> payload, {bool Function()? canSend}) async {
    posts.add(payload);
    return CalendarMeetingPostOutcome.stored;
  }
}

class _NoChatApps extends MessagingChannelsProvider {
  _NoChatApps() : super(readLocalFlag: (_) => false);
  @override
  Future<void> load() async {}
}

AppProvider _emptyCatalog() => AppProvider()
  ..retrieveAppsGroupedOverride = (() async => const <Map<String, dynamic>>[])
  ..getEnabledAppsOverride = (() async => const [])
  ..retrievePopularAppsOverride = (() async => const []);

void main() {
  setUpAll(() async {
    PlatformManager.initializeForLocalHarness();
    await loadFonts();
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'render-uid';
  });

  Future<void> pumpDetail(
    WidgetTester tester, {
    required _Native native,
    required _Backend backend,
    required IntegrationProvider provider,
    TargetPlatform platform = TargetPlatform.iOS,
  }) async {
    final service = DeviceCalendarService.forTesting(invoke: native.invoke, postMeeting: backend.post);
    await pumpRenderApp(
      tester,
      DeviceCalendarDetailPage(service: service, openSettings: () async {}),
      platform: platform,
      includeDefaultProviders: false,
      providers: [ChangeNotifierProvider<IntegrationProvider>.value(value: provider)],
    );
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 50)));
    await settleRenderFrames(tester);
  }

  Future<void> drainToasts(WidgetTester tester) async {
    for (var i = 0; i < 12; i++) {
      await tester.pump(const Duration(seconds: 1));
    }
  }

  testWidgets('Integrations puts Apple Calendar first and lets a linked Google user disconnect', (tester) async {
    final backend = _Backend()
      ..connected['google_calendar'] = true
      ..connected['gmail'] = true;
    await pumpRenderApp(
      tester,
      const IntegrationsPage(),
      providers: [
        ChangeNotifierProvider<IntegrationProvider>.value(value: backend.provider()),
        ChangeNotifierProvider<AppProvider>.value(value: _emptyCatalog()),
        ChangeNotifierProvider<AddAppProvider>(create: (_) => InertAddAppProvider()),
        ChangeNotifierProvider<MessagingChannelsProvider>(create: (_) => _NoChatApps()),
      ],
    );
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 100)));
    await settleRenderFrames(tester);

    final nativeCalendar = find.text('Apple Calendar');
    final googleCalendar = find.text('Google Calendar');
    final googleSettings = find.byKey(const ValueKey('google_calendar_selection_entry'));
    expect(tester.getTopLeft(nativeCalendar).dy, lessThan(tester.getTopLeft(googleSettings).dy));
    expect(tester.getTopLeft(nativeCalendar).dy, lessThan(tester.getTopLeft(googleCalendar).dy));
    expect(find.text('Gmail'), findsNothing);
    await captureRenderFrame(tester, '001-mobile-ios-integrations-device-calendar');

    await tester.tap(googleCalendar);
    await settleRenderFrames(tester);
    expect(find.text('Disconnect Gmail and Google Calendar?'), findsOneWidget);
    await tester.tap(find.text('Disconnect').last);
    await settleRenderFrames(tester);

    expect(backend.deleted, ['google_calendar']);
    expect(googleCalendar, findsNothing);
    expect(googleSettings, findsNothing);
    expect(nativeCalendar, findsOneWidget);
    await drainToasts(tester);
  }, variant: const TargetPlatformVariant({TargetPlatform.iOS}));

  testWidgets('disconnected: one line and Connect; connecting selects calendars and syncs', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    final native = _Native(permission: false);
    final backend = _Backend();
    final provider = backend.provider();
    await pumpDetail(tester, native: native, backend: backend, provider: provider);

    expect(find.text('Apple Calendar'), findsOneWidget);
    expect(find.text('Sync calendars from this device for meeting notes and chat.'), findsOneWidget);
    expect(find.byKey(const ValueKey('device_calendar_connect')), findsOneWidget);
    await captureRenderFrame(tester, '002-mobile-ios-device-calendar-connect');

    await tester.tap(find.byKey(const ValueKey('device_calendar_connect')));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 100)));
    await settleRenderFrames(tester);

    expect(native.calls, contains('requestPermission'));
    expect(backend.saved, ['device_calendar']);
    expect(provider.isAppConnected(IntegrationApp.deviceCalendar), isTrue);
    expect(SharedPreferencesUtil().getStringList(DeviceCalendarService.selectedIdsKey), [
      'family',
      'personal',
      'team',
      'work',
    ]);
    expect(find.byKey(const ValueKey('device_calendar_sync_now')), findsOneWidget);
    expect(backend.posts.single['calendar_source'], 'ios_calendar');
    await drainToasts(tester);
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('denied permission stays disconnected', (tester) async {
    final native = _Native(permission: false, grant: false);
    final backend = _Backend();
    final provider = backend.provider();
    await pumpDetail(tester, native: native, backend: backend, provider: provider, platform: TargetPlatform.android);

    expect(find.text('Device Calendar'), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('device_calendar_connect')));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 50)));
    await settleRenderFrames(tester);

    expect(backend.saved, isEmpty);
    expect(find.text('Calendar access is off. Turn it on in Settings.'), findsOneWidget);
    expect(find.byKey(const ValueKey('device_calendar_connect')), findsOneWidget);
    await drainToasts(tester);
  });

  testWidgets('connected: calendars grouped by account, auto-saved, Sync Now and Disconnect', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    final native = _Native();
    final backend = _Backend();
    final provider = backend.provider();
    await provider.saveConnection('device_calendar', {});
    await pumpDetail(tester, native: native, backend: backend, provider: provider);

    expect(find.text('Connected'), findsOneWidget);
    expect(find.text('alex@example.com'), findsOneWidget);
    expect(find.text('iCloud'), findsOneWidget);
    for (final title in ['Work', 'Team', 'Holidays', 'Personal', 'Family', 'Birthdays']) {
      expect(find.text(title), findsOneWidget);
    }
    expect(find.byKey(const ValueKey('device_calendar_sync_now')), findsOneWidget);
    expect(find.byKey(const ValueKey('device_calendar_disconnect')), findsOneWidget);
    await captureRenderFrame(tester, '003-mobile-ios-device-calendar-connected');

    await tester.tap(find.text('Team'));
    await tester.pump();
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 20)));
    expect(SharedPreferencesUtil().getStringList(DeviceCalendarService.selectedIdsKey), ['family', 'personal', 'work']);

    await tester.tap(find.byKey(const ValueKey('device_calendar_sync_now')));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 50)));
    await settleRenderFrames(tester);
    expect(backend.posts.single['calendar_event_id'], 'standup@1');
    await drainToasts(tester);

    await tester.tap(find.byKey(const ValueKey('device_calendar_disconnect')));
    await settleRenderFrames(tester);
    await tester.tap(find.text('Disconnect').last);
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 50)));
    await settleRenderFrames(tester);
    expect(backend.deleted, ['device_calendar']);
    expect(provider.isAppConnected(IntegrationApp.deviceCalendar), isFalse);
    expect(SharedPreferencesUtil().getBool(DeviceCalendarService.selectionInitializedKey), isFalse);
    await drainToasts(tester);
    debugDefaultTargetPlatformOverride = null;
  });
}

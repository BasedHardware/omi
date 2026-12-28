import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/integrations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/apps/providers/add_app_provider.dart';
import 'package:omi/pages/settings/device_calendar_detail_page.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/messaging_channels_provider.dart';
import 'package:omi/ui/ui.dart';

import '../../pages/settings/connect_agent/connect_agent_fixture.dart' show FakeAgentBackend;
import '../../support/surface_render.dart';
import '../../support/test_browser.dart';

class _InertAddApp extends AddAppProvider {
  @override
  Future init({bool presetForConversationAnalysis = false, bool presetExternalIntegration = false}) async {}
}

class _NoChatApps extends MessagingChannelsProvider {
  _NoChatApps() : super(readLocalFlag: (_) => false);
  @override
  Future<void> load() async {}
}

void main() {
  setUpAll(loadSurfaceRenderFonts);
  Future<TestBrowser> pumpIntegrations(WidgetTester tester, IntegrationProvider integrations) async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    final browser = TestBrowser()..install();
    addTearDown(browser.dispose);
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final apps = AppProvider()
      ..retrieveAppsGroupedOverride = (() async => [])
      ..getEnabledAppsOverride = (() async => const [])
      ..retrievePopularAppsOverride = (() async => []);
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<IntegrationProvider>.value(value: integrations),
        ChangeNotifierProvider<AppProvider>.value(value: apps),
        ChangeNotifierProvider<AddAppProvider>(create: (_) => _InertAddApp()),
        ChangeNotifierProvider(create: (_) => HomeProvider()),
        ChangeNotifierProvider<MessagingChannelsProvider>(create: (_) => _NoChatApps()),
      ],
      child: MaterialApp(
        theme: buildOmiTheme(brightness: Brightness.light),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: IntegrationsPage(service: FakeAgentBackend().service()),
      ),
    ));
    for (var i = 0; i < 20; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    return browser;
  }

  testWidgets('a new user reaches native calendar setup without OAuth', (tester) async {
    final integrations = IntegrationProvider(
      fetchStatus: (key) async => IntegrationResponse(appKey: key, connected: false),
      persistPref: (_, __) async {},
    );
    final browser = await pumpIntegrations(tester, integrations);
    final nativeCalendar =
        find.text(defaultTargetPlatform == TargetPlatform.iOS ? 'Apple Calendar' : 'Device Calendar');
    expect(find.text('Google Calendar'), findsNothing);
    expect(find.text('Gmail'), findsNothing);

    await tester.tap(nativeCalendar);
    await tester.pumpAndSettle();

    expect(find.byType(DeviceCalendarDetailPage), findsOneWidget);
    expect(find.byKey(const ValueKey('device_calendar_connect')), findsOneWidget);
    expect(browser.launches, isEmpty);
  }, variant: const TargetPlatformVariant({TargetPlatform.iOS, TargetPlatform.android}));

  testWidgets('a phone keeps Google Calendar in view when its sign-in died, and Reconnect signs in', (tester) async {
    final integrations = IntegrationProvider(
      fetchStatus: (key) async => IntegrationResponse(
        appKey: key,
        connected: false,
        needsReconnect: key == IntegrationApp.googleCalendar.key,
      ),
      persistPref: (_, __) async {},
    );
    await pumpIntegrations(tester, integrations);
    expect(find.text('Google Calendar'), findsOneWidget);
    expect(find.text('Needs attention'), findsOneWidget);
    expect(find.text('Disconnect'), findsNothing);

    await tester.tap(find.text('Reconnect'));
    await tester.pumpAndSettle();
    expect(find.text('Continue'), findsOneWidget);
  }, variant: const TargetPlatformVariant({TargetPlatform.iOS, TargetPlatform.android}));

  testWidgets('Apple Health is offered on iPhone only', (tester) async {
    await pumpIntegrations(
      tester,
      IntegrationProvider(
        fetchStatus: (key) async => IntegrationResponse(appKey: key, connected: false),
        persistPref: (_, __) async {},
      ),
    );
    await writeSurfaceRender(tester, 'integrations-${defaultTargetPlatform.name}');
    expect(find.byKey(const ValueKey('more_apps')), findsOneWidget);
    expect(find.text('Apple Health'), defaultTargetPlatform == TargetPlatform.iOS ? findsOneWidget : findsNothing);
  }, variant: const TargetPlatformVariant({TargetPlatform.iOS, TargetPlatform.android}));

  const desktop = TargetPlatformVariant({TargetPlatform.macOS});
  testWidgets('an integration the server cannot connect yet reads Coming soon and does not start OAuth',
      (tester) async {
    final integrations = IntegrationProvider(
        fetchStatus: (key) async =>
            IntegrationResponse(appKey: key, connected: false, available: key != IntegrationApp.gmail.key),
        persistPref: (_, __) async {});
    final browser = await pumpIntegrations(tester, integrations);
    expect(find.text('Google Calendar'), findsOneWidget);
    expect(find.text('Device Calendar'), findsNothing);
    expect(find.text('Coming Soon'), findsOneWidget);
    await tester.tap(find.text('Gmail'));
    await tester.pump(const Duration(seconds: 1));
    expect(find.text('Continue'), findsNothing);
    expect(browser.launches, isEmpty);
  }, variant: desktop);

  for (final availableAfterRetry in [false, true]) {
    testWidgets('an unavailable Gmail row retries a failed refresh and recovers to available=$availableAfterRetry',
        (tester) async {
      var gmailReads = 0;
      final integrations = IntegrationProvider(
        fetchStatus: (key) async {
          if (key != IntegrationApp.gmail.key) return IntegrationResponse(appKey: key, connected: false);
          gmailReads++;
          if (gmailReads == 2) return null;
          return IntegrationResponse(appKey: key, connected: false, available: gmailReads >= 3 && availableAfterRetry);
        },
        persistPref: (_, __) async {},
      );
      final browser = await pumpIntegrations(tester, integrations);
      expect(find.text('Coming Soon'), findsOneWidget);

      await integrations.loadFromBackend(forceRefresh: true);
      await tester.pump();
      expect(find.text('Try Again'), findsOneWidget);
      expect(integrations.isAppAvailable(IntegrationApp.gmail), isFalse);

      await tester.tap(find.text('Gmail'));
      for (var i = 0; i < 10; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
      expect(gmailReads, 3);
      expect(find.text('Try Again'), findsNothing);
      expect(integrations.isAppAvailable(IntegrationApp.gmail), availableAfterRetry);
      expect(find.text('Coming Soon'), availableAfterRetry ? findsNothing : findsOneWidget);
      expect(find.text('Continue'), findsNothing);
      expect(browser.launches, isEmpty);
    }, variant: desktop);
  }
}

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/integrations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/apps/providers/add_app_provider.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/messaging_channels_provider.dart';
import 'package:omi/ui/ui.dart';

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
  testWidgets('an integration the server cannot connect yet reads Coming soon and does not start OAuth',
      (tester) async {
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
    final integrations = IntegrationProvider(
        fetchStatus: (key) async =>
            IntegrationResponse(appKey: key, connected: false, available: key != IntegrationApp.gmail.key),
        persistPref: (_, __) async {});
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<IntegrationProvider>.value(value: integrations),
        ChangeNotifierProvider<AppProvider>.value(value: apps),
        ChangeNotifierProvider<AddAppProvider>(create: (_) => _InertAddApp()),
        ChangeNotifierProvider(create: (_) => HomeProvider()),
        ChangeNotifierProvider<MessagingChannelsProvider>(create: (_) => _NoChatApps()),
      ],
      child: MaterialApp(
        theme: buildOmiTheme(),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: const IntegrationsPage(),
      ),
    ));
    for (var i = 0; i < 20; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.text('Coming Soon'), findsOneWidget);
    await tester.tap(find.text('Gmail'));
    await tester.pump(const Duration(seconds: 1));
    expect(find.text('Continue'), findsNothing);
  });
}

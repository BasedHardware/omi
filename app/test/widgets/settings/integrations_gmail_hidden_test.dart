import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/integrations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/apps/providers/add_app_provider.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/messaging_channels_provider.dart';

import '../../helpers/render_shells.dart';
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

/// Settings → Integrations hides Gmail while Google's CASA verification of `gmail.readonly` is
/// pending, unless the account already holds a connected grant. With
/// `--dart-define=OMI_RENDER_OUTPUT=<dir>` it writes the PR evidence PNG.
Future<void> _pumpIntegrationsPage(WidgetTester tester, {required bool gmailConnected}) async {
  SharedPreferences.setMockInitialValues({});
  await SharedPreferencesUtil.init();
  final browser = TestBrowser()..install();
  addTearDown(browser.dispose);

  final apps = AppProvider()
    ..retrieveAppsGroupedOverride = (() async => [])
    ..getEnabledAppsOverride = (() async => const [])
    ..retrievePopularAppsOverride = (() async => []);
  final integrations = IntegrationProvider(
    fetchStatus: (key) async => IntegrationResponse(
      appKey: key,
      connected: key == IntegrationApp.gmail.key ? gmailConnected : false,
    ),
    persistPref: (_, __) async {},
  );

  await pumpRenderApp(
    tester,
    const IntegrationsPage(),
    includeDefaultProviders: false,
    providers: [
      ChangeNotifierProvider<IntegrationProvider>.value(value: integrations),
      ChangeNotifierProvider<AppProvider>.value(value: apps),
      ChangeNotifierProvider<AddAppProvider>(create: (_) => _InertAddApp()),
      ChangeNotifierProvider(create: (_) => HomeProvider()),
      ChangeNotifierProvider<MessagingChannelsProvider>(create: (_) => _NoChatApps()),
    ],
    settleFrames: 20,
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);

  testWidgets('hides Gmail tile while disconnected pending Google CASA verification', (tester) async {
    await _pumpIntegrationsPage(tester, gmailConnected: false);

    expect(find.text('Google Calendar'), findsOneWidget);
    expect(find.text('Gmail'), findsNothing);
    await captureRenderFrame(tester, '001-mobile-ios-integrations-gmail-hidden');
  });

  testWidgets('keeps Gmail tile visible when account already holds a connected grant', (tester) async {
    await _pumpIntegrationsPage(tester, gmailConnected: true);

    expect(find.text('Google Calendar'), findsOneWidget);
    expect(find.text('Gmail'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
}

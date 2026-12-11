import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/referral/referral_page.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../support/test_browser.dart';

Widget host(Widget child) => MaterialApp(
      theme: buildOmiTheme(),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: child,
    );

void main() {
  late TestBrowser browser;
  late _RecordingAnalytics analytics;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    AnalyticsManager.resetForTesting();
    analytics = _RecordingAnalytics();
    AnalyticsManager.configure(analytics);
    await AnalyticsManager.init();
    browser = TestBrowser()..install();
  });

  tearDown(() {
    browser.dispose();
    AnalyticsManager.resetForTesting();
  });

  testWidgets('records the page open and hands off to the affiliate program in the system browser', (tester) async {
    await tester.pumpWidget(host(const ReferralPage()));
    await tester.pumpAndSettle();

    expect(analytics.screens, ['Referral Program']);
    expect(browser.launches.single, ('https://affiliate.omi.me/', false, false));
    expect(find.text('Referral Program'), findsWidgets);
    expect(find.byKey(const Key('referral-open-browser')), findsOneWidget);

    await tester.tap(find.byKey(const Key('referral-open-browser')));
    await tester.pumpAndSettle();
    expect(browser.launches, hasLength(2));
    expect(browser.launches.last.$1, 'https://affiliate.omi.me/');
    expect(analytics.screens, ['Referral Program']);
  });

  testWidgets('a failed launch offers a retry that opens the affiliate program again', (tester) async {
    browser.opened = false;
    await tester.pumpWidget(host(const ReferralPage()));
    await tester.pumpAndSettle();
    expect(browser.launches, hasLength(1));
    expect(find.text('Try Again'), findsOneWidget);

    browser.opened = true;
    await tester.tap(find.text('Try Again'));
    await tester.pumpAndSettle();
    expect(browser.launches.map((launch) => launch.$1), ['https://affiliate.omi.me/', 'https://affiliate.omi.me/']);
    expect(find.byKey(const Key('referral-open-browser')), findsOneWidget);
  });
}

class _RecordingAnalytics implements AnalyticsAdapter {
  final screens = <String?>[];
  bool _initialized = false;

  @override
  bool get isInitialized => _initialized;

  @override
  Future<void> init() async => _initialized = true;

  @override
  void setInteractionContext({String? screenName, required String target}) {
    if (target == 'screen') screens.add(screenName);
  }

  @override
  void identify({required String userId, Map<String, Object>? userProperties}) {}

  @override
  void alias({required String newUserId}) {}

  @override
  void track({required String eventName, Map<String, Object>? properties}) {}

  @override
  void registerSuperProperties(Map<String, Object> properties) {}

  @override
  void enable() {}

  @override
  void disable() {}

  @override
  void reset() {}
}

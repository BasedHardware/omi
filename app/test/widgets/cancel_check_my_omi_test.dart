import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/widgets/cancel_subscription_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../spine/c7_registry_test.dart' show RecordingAdapter;

// Check My Omi on the cancel feedback step: only for the two reasons a device check can fix,
// opens the device page, comes back with the typed text, and never adds a step to cancelling.

class _Usage extends UsageProvider {
  _Usage() : super(deviceTimeZone: () async => 'UTC');

  @override
  Future<void> fetchSubscription({bool fresh = false}) async {}
}

const _devicePageText = 'device page';
final _link = find.byKey(const ValueKey('cancel_check_my_omi'));

Finder _button(String label) => find.widgetWithText(OmiButton, label);

Future<AppLocalizations> _pumpFlow(WidgetTester tester, {double textScale = 1.0}) async {
  tester.view.physicalSize = const Size(402, 874);
  tester.view.devicePixelRatio = 1;
  tester.view.padding = const FakeViewPadding(top: 62, bottom: 34);
  tester.platformDispatcher.textScaleFactorTestValue = textScale;
  addTearDown(tester.view.reset);
  addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
  await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
    value: _Usage(),
    child: MaterialApp(
      locale: const Locale('en'),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      theme: buildOmiTheme(brightness: Brightness.light),
      home: CancelSubscriptionFlow(
        loadOffer: () async => null,
        devicePage: () => const Scaffold(appBar: _DeviceBar(), body: Text(_devicePageText)),
      ),
    ),
  ));
  await tester.pumpAndSettle();
  return AppLocalizations.of(tester.element(find.byType(CancelSubscriptionFlow)));
}

class _DeviceBar extends StatelessWidget implements PreferredSizeWidget {
  const _DeviceBar();
  @override
  Size get preferredSize => const Size.fromHeight(kToolbarHeight);
  @override
  Widget build(BuildContext context) => AppBar(leading: const OmiBackButton());
}

Future<void> _pickReason(WidgetTester tester, String label, AppLocalizations l10n) async {
  final reason = find.text(label);
  await tester.ensureVisible(reason);
  await tester.pumpAndSettle();
  await tester.tap(reason);
  await tester.pumpAndSettle();
  await tester.tap(_button(l10n.continueButton));
  await tester.pumpAndSettle();
}

void main() {
  late RecordingAdapter analytics;
  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({});
    PackageInfo.setMockInitialValues(
      appName: 'Omi Test',
      packageName: 'com.omi.test',
      version: '1.0.0',
      buildNumber: '1',
      buildSignature: '',
    );
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    analytics = RecordingAdapter();
    AnalyticsManager.configure(analytics);
    await AnalyticsManager.init();
  });
  tearDown(AnalyticsManager.resetForTesting);

  Future<List<(String, Map<String, Object>)>> events(WidgetTester tester) async {
    await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
    return analytics.events;
  }

  final reasons = <String, String Function(AppLocalizations)>{
    'too_expensive': (l) => l.cancelReasonTooExpensive,
    'not_using_enough': (l) => l.cancelReasonNotUsing,
    'missing_features': (l) => l.cancelReasonMissingFeatures,
    'audio_quality': (l) => l.cancelReasonAudioQuality,
    'battery_drain': (l) => l.cancelReasonBatteryDrain,
    'found_alternative': (l) => l.cancelReasonFoundAlternative,
    'other': (l) => l.cancelReasonOther,
  };
  const withLink = {'not_using_enough', 'audio_quality'};

  for (final entry in reasons.entries) {
    final shows = withLink.contains(entry.key);
    testWidgets('${entry.key}: Check My Omi ${shows ? 'shows' : 'is absent'}; Continue and Skip unchanged',
        (tester) async {
      final l10n = await _pumpFlow(tester);
      await _pickReason(tester, entry.value(l10n), l10n);

      expect(_link, shows ? findsOneWidget : findsNothing);
      if (shows) expect(find.text('Check My Omi'), findsOneWidget);
      expect(_button(l10n.continueButton).hitTestable(), findsOneWidget);
      expect(_button(l10n.skipForNow).hitTestable(), findsOneWidget);
    });
  }

  for (final key in withLink) {
    testWidgets('$key: Check My Omi opens the device page, Back keeps the text, Continue confirms in one tap',
        (tester) async {
      final l10n = await _pumpFlow(tester);
      await _pickReason(tester, reasons[key]!(l10n), l10n);
      await tester.enterText(find.byType(TextField), 'It stopped recording');
      await tester.pumpAndSettle();

      await tester.ensureVisible(_link);
      await tester.tap(_link);
      await tester.pumpAndSettle();
      expect(find.text(_devicePageText), findsOneWidget);
      final tapped = (await events(tester)).where((e) => e.$1 == 'Subscription Cancel Help Tapped').toList();
      expect(tapped, hasLength(1));
      expect(tapped.single.$2['reason'], key);

      await tester.tap(find.byType(OmiBackButton));
      await tester.pumpAndSettle();
      expect(find.text(_devicePageText), findsNothing);
      expect(find.text('It stopped recording'), findsOneWidget);

      await tester.tap(_button(l10n.continueButton));
      await tester.pumpAndSettle();
      expect(find.text(l10n.keepSubscription), findsOneWidget);
      expect(_button(l10n.cancelSubscription).hitTestable(), findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('largest text: Continue, Skip For Now and Check My Omi stay readable and reachable', (tester) async {
    final l10n = await _pumpFlow(tester, textScale: 53 / 17);
    await _pickReason(tester, l10n.cancelReasonNotUsing, l10n);

    expect(_button(l10n.continueButton).hitTestable(), findsOneWidget);
    expect(_button(l10n.skipForNow).hitTestable(), findsOneWidget);
    // The test font draws every glyph as a square, so only the wrapping labels are checked here; the
    // simulator shot at the largest size covers Continue with the real font.
    for (final label in [l10n.skipForNow, l10n.cancelCheckMyOmi]) {
      final text = find.descendant(of: find.byType(OmiButton), matching: find.text(label));
      expect(tester.renderObject<RenderParagraph>(text).didExceedMaxLines, isFalse, reason: '$label is cut off');
    }
    await tester.ensureVisible(_link);
    await tester.pumpAndSettle();
    expect(_link.hitTestable(), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
}

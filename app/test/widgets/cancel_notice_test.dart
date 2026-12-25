import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/payment.dart' show RetentionOffer;
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/settings/widgets/cancel_subscription_sheet.dart';
import 'package:omi/pages/settings/widgets/superwall_cancel_page.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/render_shells.dart';

// Cancelling while the running period is unpaid. The server knows whether the plan would end today or a payment
// has already started, and writes the sentence; both cancel screens show it before and after the cancel.
// With --dart-define=OMI_RENDER_OUTPUT=<dir> it writes the PR evidence PNGs.

const _before = "This period isn't paid, so your plan ends today and you won't be charged for it. "
    "You'll be moved to the Free plan.";
const _after = 'A payment for this period has already started and may still go through. If it does, your plan stays '
    "active until January 24, 2027. If it doesn't, your plan ends.";

class _Usage extends UsageProvider {
  _Usage(this.cancelNotice) : super(deviceTimeZone: () async => 'UTC');

  @override
  final String? cancelNotice;

  @override
  Future<void> fetchSubscription({bool fresh = false}) async {}

  @override
  Future<bool> cancelUserSubscription({String? reason, String? reasonDetails}) async => true;
}

RetentionOffer _answer(String? notice) => RetentionOffer.fromJson(
      jsonDecode(jsonEncode({'eligible': false, 'percent_off': 50, 'duration_months': 3, 'cancel_notice': notice}))
          as Map<String, dynamic>,
    );

void main() {
  late AppLocalizations l10n;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    PackageInfo.setMockInitialValues(
        appName: 'Omi Test', packageName: 'com.omi.test', version: '1.0.0', buildNumber: '1', buildSignature: '');
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    if (omiRenderOutput.isNotEmpty) await loadFonts();
  });

  Future<void> show(WidgetTester tester, Widget flow, {String? after, DateTime? end}) async {
    tester.view.physicalSize = const Size(402, 874);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final usage = _Usage(after)
      ..debugSetSubscription(UserSubscriptionResponse(
        subscription: Subscription(
          plan: PlanType.unlimitedV2,
          status: SubscriptionStatus.active,
          currentPeriodEnd: (end ?? DateTime.now().add(const Duration(days: 25))).millisecondsSinceEpoch ~/ 1000,
          stripeSubscriptionId: 'sub_paid',
        ),
        transcriptionSecondsUsed: 0,
        transcriptionSecondsLimit: 0,
        wordsTranscribedUsed: 0,
        insightsGainedUsed: 0,
      ));
    late BuildContext home;
    await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
      value: usage,
      child: RepaintBoundary(
        key: const ValueKey('omi_render_boundary'),
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          theme: renderEvidenceTheme(brightness: Brightness.light),
          home: Builder(builder: (context) {
            home = context;
            return const Scaffold(body: SizedBox.expand());
          }),
        ),
      ),
    ));
    l10n = AppLocalizations.of(home);
    Navigator.of(home).push<Object>(MaterialPageRoute(builder: (_) => flow));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
  }

  Finder button(String label) => find.widgetWithText(OmiButton, label);

  Future<void> toLastStep(WidgetTester tester) async {
    await tester.pumpAndSettle();
    await tester.tap(find.text(l10n.cancelReasonTooExpensive));
    await tester.pumpAndSettle();
    await tester.tap(button(l10n.continueButton));
    await tester.pumpAndSettle();
    await tester.tap(button(l10n.skipForNow));
    await tester.pumpAndSettle();
  }

  testWidgets('the app\'s own flow shows the server\'s sentence before and after the cancel', (tester) async {
    await show(tester, CancelSubscriptionFlow(loadOffer: () async => _answer(_before)), after: _after);
    await toLastStep(tester);
    expect(find.text(_before), findsOneWidget);
    expect(find.textContaining('remain active until'), findsNothing);
    await captureRenderFrame(tester, '001-mobile-ios-cancel-unpaid-period');
    await tester.tap(button(l10n.cancelSubscription));
    await settleRenderFrames(tester, frames: 12);
    await tester.pump(const Duration(seconds: 5)); // two sentences stay up long enough to read
    expect(find.text(_after), findsOneWidget);
    expect(find.text(l10n.subscriptionSetToCancel), findsNothing);
    await captureRenderFrame(tester, '002-mobile-ios-cancel-started-payment');
    await tester.pumpAndSettle(const Duration(seconds: 1));
  });

  testWidgets('no sentence keeps the date of the plan read, which is today for a period that would end today',
      (tester) async {
    final today = DateTime.now();
    await show(tester, CancelSubscriptionFlow(loadOffer: () async => _answer(null)), end: today);
    await toLastStep(tester);
    final date = OmiDateFormat.of(tester.element(find.byType(Navigator))).date(today);
    expect(find.text(l10n.cancelBillingPeriodInfo(date)), findsOneWidget);
    await tester.tap(button(l10n.cancelSubscription));
    await settleRenderFrames(tester, frames: 12);
    expect(find.text(l10n.subscriptionSetToCancel), findsOneWidget);
    await tester.pumpAndSettle(const Duration(seconds: 1));
  });

  testWidgets('the Superwall screen gets the sentence with its offer answer, and it follows the cancel',
      (tester) async {
    late SuperwallCancelCallbacks callbacks;
    await show(
      tester,
      SuperwallCancelPage(
        loadOffer: () async => _answer(_before),
        loadTestOffer: (_) async => null,
        paywall: (given) {
          callbacks = given;
          return const Text('superwall cancel screen');
        },
      ),
      after: _after,
    );
    callbacks.onPresent();
    await tester.pump();
    expect(await callbacks.onCallback(SuperwallCancelPage.offerCallback, {'reason': 'other'}),
        {'offer': 'none', 'notice': _before});
    await callbacks.onCallback(SuperwallCancelPage.confirmCallback, null);
    await settleRenderFrames(tester, frames: 12);
    expect(find.text(_after), findsOneWidget);
    await tester.pumpAndSettle(const Duration(seconds: 1));
  });
}

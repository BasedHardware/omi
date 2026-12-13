import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/usage_provider.dart';

import '../helpers/real_fonts.dart';

// The trial timeline says when the first charge happens. At the default text size both of its rows,
// including the "In 7 days" sentence, sit whole on the first screen above the pinned footer, on the
// iPhone 17 Pro and on the smallest common phone (iPhone SE, 375x667 with a home button).

const _offer = PaywallOffer(
  tierId: 'unlimited',
  monthly: PaywallPrice(priceId: 'm', interval: 'month', amountMinor: 2999, currency: 'usd'),
  yearly: PaywallPrice(priceId: 'y', interval: 'year', amountMinor: 26991, currency: 'usd'),
);

class _Usage extends UsageProvider {
  @override
  UserSubscriptionResponse get subscription => UserSubscriptionResponse(
        trialEligible: true,
        subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
        transcriptionSecondsUsed: 0,
        transcriptionSecondsLimit: 18000,
        wordsTranscribedUsed: 0,
        insightsGainedUsed: 0,
        showSubscriptionUi: true,
      );
}

class _Auth extends AuthenticationProvider {
  _Auth() : super(initializeListeners: false);
}

Future<void> _pump(WidgetTester tester, {required Size size, required bool homeButton, required Locale locale}) async {
  debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
  tester.view.physicalSize = size * 3;
  tester.view.devicePixelRatio = 3;
  tester.view.padding =
      homeButton ? const FakeViewPadding(top: 20 * 3) : const FakeViewPadding(top: 62 * 3, bottom: 34 * 3);
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    MultiProvider(
      providers: [
        ChangeNotifierProvider<UsageProvider>(create: (_) => _Usage()),
        ChangeNotifierProvider<AuthenticationProvider>(create: (_) => _Auth()),
      ],
      child: MaterialApp(
        locale: locale,
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: TrialPaywallPage(
          source: 'onboarding',
          offer: _offer,
          now: DateTime(2026, 12, 13),
          checkout: (_, __, ___) async => PaywallCheckoutOutcome.failed,
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

void main() {
  setUpAll(loadFonts);

  for (final (name, size, homeButton) in const [
    ('iPhone 17 Pro', Size(402, 874), false),
    ('iPhone SE', Size(375, 667), true),
  ]) {
    for (final locale in const [Locale('en'), Locale('de'), Locale('ja')]) {
      testWidgets('${locale.languageCode} $name: both timeline rows sit above the footer at the default text size',
          (tester) async {
        await _pump(tester, size: size, homeButton: homeButton, locale: locale);
        expect(tester.takeException(), isNull);
        final page = tester.getRect(find.byType(ListView));
        final footer = tester.getRect(find.byKey(const Key('trial_paywall_footer')));
        final timeline = tester.getRect(find.byKey(const Key('trial_paywall_timeline')));
        expect(page.bottom, lessThanOrEqualTo(footer.top), reason: 'page $page ends where the footer $footer starts');
        expect(timeline.top, greaterThanOrEqualTo(page.top), reason: 'timeline $timeline below the header');
        expect(timeline.bottom, lessThanOrEqualTo(page.bottom),
            reason:
                'timeline $timeline (both rows, first charge sentence included) above the footer at ${page.bottom}');
        // The "In 7 days" row's sentence is the last line of the card.
        final rows = find.descendant(of: find.byKey(const Key('trial_paywall_timeline')), matching: find.byType(Text));
        for (final text in rows.evaluate()) {
          final rect = tester.getRect(find.byWidget(text.widget));
          expect(rect.bottom, lessThanOrEqualTo(page.bottom), reason: '"${(text.widget as Text).data}" $rect visible');
        }
        debugDefaultTargetPlatformOverride = null;
      });
    }
  }
}

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/pages/paywall/superwall_paywall_page.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/experiments/paywall_experiment.dart';

// The router exposes every eligible reader, control included (the experiment's denominator), and
// never a reader who is not in the experiment.

Future<BuildContext> _context(WidgetTester tester, UsageProvider usage) async {
  late BuildContext captured;
  await tester.pumpWidget(
    ChangeNotifierProvider.value(
      value: usage,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Builder(
          builder: (context) {
            captured = context;
            return const SizedBox.shrink();
          },
        ),
      ),
    ),
  );
  return captured;
}

UserSubscriptionResponse _response(
        {required PlanType plan, bool showSubscriptionUi = true, bool trialEligible = false}) =>
    UserSubscriptionResponse(
      trialEligible: trialEligible,
      subscription: Subscription(plan: plan, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      showSubscriptionUi: showSubscriptionUi,
    );

void main() {
  testWidgets('a free reader in control is exposed as control and the opener keeps the sheet', (tester) async {
    final context = await _context(tester, UsageProvider());
    final exposures = <String>[];
    final shown = await PaywallRouter.openVariant(
      context,
      source: 'usage_page',
      config: PaywallExperimentConfig.control,
      record: (key, variant) {
        exposures.add('$key=$variant');
        return true;
      },
    );
    expect(shown, isFalse, reason: 'control means the opener shows the PlansSheet');
    expect(find.byKey(const Key('trial_paywall_proof')), findsNothing, reason: 'the quotes are the trial page only');
    expect(exposures, ['paywall-variant=control']);
  });

  testWidgets('a reader whose subscription UI is hidden is never exposed', (tester) async {
    final usage = UsageProvider();
    usage.debugSetSubscription(_response(plan: PlanType.basic, showSubscriptionUi: false));
    final context = await _context(tester, usage);
    final exposures = <String>[];
    final shown = await PaywallRouter.openVariant(
      context,
      source: 'usage_page',
      config: const PaywallExperimentConfig(variant: PaywallVariant.outline),
      record: (key, variant) {
        exposures.add('$key=$variant');
        return true;
      },
    );
    expect(shown, isFalse);
    expect(exposures, isEmpty);
  });

  testWidgets('a paid reader is never exposed and keeps the sheet', (tester) async {
    final usage = UsageProvider();
    usage.debugSetSubscription(_response(plan: PlanType.unlimitedV2));
    final context = await _context(tester, usage);
    final exposures = <String>[];
    final shown = await PaywallRouter.openVariant(
      context,
      source: 'usage_page',
      config: const PaywallExperimentConfig(variant: PaywallVariant.outline),
      record: (key, variant) {
        exposures.add('$key=$variant');
        return true;
      },
    );
    expect(shown, isFalse);
    expect(exposures, isEmpty);
  });

  testWidgets('trial arm: a former subscriber on the free plan is exposed as trial but keeps the sheet',
      (tester) async {
    final usage = UsageProvider();
    usage.debugSetSubscription(_response(plan: PlanType.basic, trialEligible: false));
    final context = await _context(tester, usage);
    final exposures = <String>[];
    final shown = await PaywallRouter.openVariant(
      context,
      source: 'usage_page',
      config: const PaywallExperimentConfig(variant: PaywallVariant.trial, onboardingPaywall: true),
      record: (key, variant) {
        exposures.add('$key=$variant');
        return true;
      },
    );
    expect(shown, isFalse, reason: 'no trial page for a reader the backend will not give a trial');
    expect(find.byType(TrialPaywallPage), findsNothing);
    expect(find.byKey(const Key('trial_paywall_proof')), findsNothing);
    expect(exposures, ['paywall-variant=trial']);
  });

  testWidgets('trial arm: a first-time subscriber sees the trial page', (tester) async {
    final usage = UsageProvider();
    usage.debugSetSubscription(_response(plan: PlanType.basic, trialEligible: true));
    final context = await _context(tester, usage);
    final pending = PaywallRouter.openVariant(
      context,
      source: 'usage_page',
      config: const PaywallExperimentConfig(variant: PaywallVariant.trial, onboardingPaywall: true),
      record: (key, variant) => true,
    );
    await tester.pumpAndSettle();
    expect(find.byType(TrialPaywallPage), findsOneWidget);
    Navigator.of(tester.element(find.byType(TrialPaywallPage))).pop(false);
    await tester.pumpAndSettle();
    expect(await pending, isTrue);
  });

  group('Superwall (flag superwall-paywalls)', () {
    tearDown(() {
      PaywallRouter.superwallForTesting = null;
      PaywallRouter.superwallPageForTesting = null;
    });

    /// A stand-in for the Superwall page: reports itself shown when [presents], and stays open.
    void superwallPage({required bool presents}) {
      PaywallRouter.superwallPageForTesting = ({required source, onPresented, onOfferPresented}) => Builder(
            builder: (context) {
              if (presents) WidgetsBinding.instance.addPostFrameCallback((_) => onPresented?.call());
              return Text('superwall paywall for $source');
            },
          );
    }

    UsageProvider freeReader() =>
        UsageProvider()..debugSetSubscription(_response(plan: PlanType.basic, trialEligible: true));

    testWidgets('an enrolled reader gets the Superwall paywall for any opener and is exposed under the flag',
        (tester) async {
      final asked = <String>[];
      PaywallRouter.superwallForTesting = (context, source) async {
        asked.add(source);
        return true;
      };
      superwallPage(presents: true);
      final context = await _context(tester, freeReader());
      final exposures = <String>[];
      Object? result = 'none';
      final pending = PaywallRouter.openVariant(
        context,
        source: 'chat_quota',
        config: const PaywallExperimentConfig(variant: PaywallVariant.trial, onboardingPaywall: true),
        record: (key, variant) {
          exposures.add('$key=$variant');
          return true;
        },
        onResult: (value) => result = value,
      );
      await tester.pumpAndSettle();
      expect(asked, ['chat_quota']);
      expect(find.text('superwall paywall for chat_quota'), findsOneWidget);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(exposures, ['paywall-variant=trial', 'superwall-paywalls=superwall']);
      Navigator.of(tester.element(find.text('superwall paywall for chat_quota'))).pop(true);
      await tester.pumpAndSettle();
      expect(await pending, isTrue);
      expect(result, isTrue);
    });

    testWidgets('a control-arm reader the flag enrolls also gets Superwall instead of the sheet', (tester) async {
      PaywallRouter.superwallForTesting = (context, source) async => true;
      superwallPage(presents: true);
      final context = await _context(tester, freeReader());
      final pending = PaywallRouter.openVariant(context,
          source: 'usage_page', config: PaywallExperimentConfig.control, record: (key, variant) => true);
      await tester.pumpAndSettle();
      expect(find.text('superwall paywall for usage_page'), findsOneWidget);
      Navigator.of(tester.element(find.text('superwall paywall for usage_page'))).pop(false);
      await tester.pumpAndSettle();
      expect(await pending, isTrue, reason: 'a paywall was shown; the opener must not add its sheet');
    });

    testWidgets('when Superwall shows nothing the reader gets exactly today\'s paywall for that opener',
        (tester) async {
      PaywallRouter.superwallForTesting = (context, source) async => true;
      superwallPage(presents: false);
      final context = await _context(tester, freeReader());
      Object? result = 'none';
      final pending = PaywallRouter.openVariant(
        context,
        source: 'usage_page',
        config: const PaywallExperimentConfig(variant: PaywallVariant.trial, onboardingPaywall: true),
        record: (key, variant) => true,
        onResult: (value) => result = value,
      );
      await tester.pumpAndSettle();
      Navigator.of(tester.element(find.text('superwall paywall for usage_page'))).pop(SuperwallPaywallPage.notShown);
      await tester.pumpAndSettle();
      expect(result, 'none', reason: 'a paywall that was never shown has no result');
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      Navigator.of(tester.element(find.byType(TrialPaywallPage))).pop(false);
      await tester.pumpAndSettle();
      expect(await pending, isTrue);
      expect(result, isFalse);
    });

    testWidgets('when Superwall shows nothing a control-arm reader gets the opener\'s sheet', (tester) async {
      PaywallRouter.superwallForTesting = (context, source) async => true;
      superwallPage(presents: false);
      final context = await _context(tester, freeReader());
      final pending = PaywallRouter.openVariant(context,
          source: 'usage_page', config: PaywallExperimentConfig.control, record: (key, variant) => true);
      await tester.pumpAndSettle();
      Navigator.of(tester.element(find.text('superwall paywall for usage_page'))).pop(SuperwallPaywallPage.notShown);
      await tester.pumpAndSettle();
      expect(await pending, isFalse);
    });

    testWidgets('a reader the flag leaves out keeps today\'s paywall and is not exposed under the flag',
        (tester) async {
      PaywallRouter.superwallForTesting = (context, source) async => false;
      PaywallRouter.superwallPageForTesting =
          ({required source, onPresented, onOfferPresented}) => throw StateError('never built');
      final context = await _context(tester, freeReader());
      final exposures = <String>[];
      final pending = PaywallRouter.openVariant(
        context,
        source: 'usage_page',
        config: const PaywallExperimentConfig(variant: PaywallVariant.trial, onboardingPaywall: true),
        record: (key, variant) {
          exposures.add('$key=$variant');
          return true;
        },
      );
      await tester.pumpAndSettle();
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(exposures, ['paywall-variant=trial']);
      Navigator.of(tester.element(find.byType(TrialPaywallPage))).pop(false);
      await tester.pumpAndSettle();
      await pending;
    });

    testWidgets('paid readers and App Review builds are never asked about Superwall', (tester) async {
      var asked = 0;
      PaywallRouter.superwallForTesting = (context, source) async {
        asked++;
        return true;
      };
      for (final usage in [
        UsageProvider()..debugSetSubscription(_response(plan: PlanType.unlimitedV2)),
        UsageProvider()..debugSetSubscription(_response(plan: PlanType.basic, showSubscriptionUi: false)),
      ]) {
        final context = await _context(tester, usage);
        expect(await PaywallRouter.openVariant(context, source: 'usage_page', record: (key, variant) => true), isFalse);
      }
      expect(asked, 0);
    });

    testWidgets('the shipped decision never asks the flag on a platform without a Superwall key', (tester) async {
      // The test host is neither iOS nor Android: the reader is not eligible, so no flag is read.
      final context = await _context(tester, freeReader());
      final pending = PaywallRouter.openVariant(
        context,
        source: 'usage_page',
        config: const PaywallExperimentConfig(variant: PaywallVariant.trial, onboardingPaywall: true),
        record: (key, variant) => true,
      );
      await tester.pumpAndSettle();
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      Navigator.of(tester.element(find.byType(TrialPaywallPage))).pop(false);
      await tester.pumpAndSettle();
      await pending;
    });

    testWidgets('trial-page openers (Settings upgrade, home sheet) give an enrolled reader Superwall', (tester) async {
      PaywallRouter.superwallForTesting = (context, source) async => true;
      superwallPage(presents: true);
      final context = await _context(tester, freeReader());
      final exposures = <String>[];
      final pending = PaywallRouter.openSuperwallInstead(context, source: 'settings', record: (key, variant) {
        exposures.add('$key=$variant');
        return true;
      });
      await tester.pumpAndSettle();
      expect(find.text('superwall paywall for settings'), findsOneWidget);
      expect(exposures, ['superwall-paywalls=superwall']);
      Navigator.of(tester.element(find.text('superwall paywall for settings'))).pop(true);
      await tester.pumpAndSettle();
      expect(await pending, isTrue, reason: 'Superwall was shown; the opener must not add its trial page');
    });

    testWidgets('trial-page openers keep their own page for a reader the flag leaves out', (tester) async {
      PaywallRouter.superwallForTesting = (context, source) async => false;
      PaywallRouter.superwallPageForTesting =
          ({required source, onPresented, onOfferPresented}) => throw StateError('never built');
      final context = await _context(tester, freeReader());
      final exposures = <String>[];
      expect(
          await PaywallRouter.openSuperwallInstead(context, source: 'home_next_launch', record: (key, variant) {
            exposures.add('$key=$variant');
            return true;
          }),
          isFalse);
      expect(exposures, isEmpty);
    });
  });
}

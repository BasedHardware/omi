import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:superwallkit_flutter/superwallkit_flutter.dart' as sw;

import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/paywall/superwall_paywall_page.dart';
import 'package:omi/pages/settings/widgets/plans/prepaid_code_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/billing/superwall_service.dart';
import 'package:omi/services/billing/superwall_session.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../support/recording_analytics.dart';

// Superwall only changes what the reader sees. A purchase the SDK asks for (its purchase
// controller) opens the shipped Stripe checkout with today's catalog price and today's 7-day
// trial and answers the SDK with its outcome; nothing else can be bought, and a paywall Superwall
// does not show hands the reader back to today's paywall.

const _offer = PaywallOffer(
  tierId: 'unlimited_v2',
  monthly: PaywallPrice(priceId: 'price_month', interval: 'month', amountMinor: 2999, currency: 'usd'),
  yearly: PaywallPrice(priceId: 'price_year', interval: 'year', amountMinor: 26991, currency: 'usd'),
);

UserSubscriptionResponse _response({bool trialEligible = true}) => UserSubscriptionResponse(
      trialEligible: trialEligible,
      subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      showSubscriptionUi: true,
    );

class _Checkout {
  final calls = <String>[];
  PaywallCheckoutOutcome outcome = PaywallCheckoutOutcome.purchased;

  Future<PaywallCheckoutOutcome> call(BuildContext context, PaywallPrice price, String tierId) async {
    calls.add('$tierId:${price.priceId}:${price.interval}');
    return outcome;
  }
}

/// The catalog as the server lists it: the page builds its own offer from this when none is injected.
const _catalog = {
  'plans': [
    {'id': 'price_year', 'plan_id': 'unlimited_v2', 'interval': 'year', 'unit_amount': 26991, 'currency': 'usd'},
    {'id': 'price_month', 'plan_id': 'unlimited_v2', 'interval': 'month', 'unit_amount': 2999, 'currency': 'usd'},
  ]
};

/// A reader the server lets redeem a code, or not.
class _Codes extends UsageProvider {
  _Codes(this.offered);
  final bool offered;

  @override
  bool get canRedeemPrepaidCode => offered;

  @override
  Future<void> fetchSubscription({bool fresh = false}) async {}
}

/// A provider whose catalog read never answers with plans.
class _NoCatalog extends UsageProvider {
  int loads = 0;

  @override
  Future<void> loadAvailablePlans() async => loads++;
}

class _Harness {
  late SuperwallPaywallCallbacks callbacks;
  Object? popped = 'not popped';
  int presented = 0;
  int prepared = 0;
  int declineAsked = 0;
  bool declineBuys = false;
  RestoreOutcome restoreOutcome = RestoreOutcome.free;
  int restores = 0;
}

Future<_Harness> _pump(
  WidgetTester tester,
  _Checkout checkout, {
  bool trialEligible = true,
  Duration loadTimeout = const Duration(seconds: 8),
  bool present = true,
  bool ready = true,
  String? placement,
  UsageProvider? usage,
  bool injectOffer = true,
  Future<bool> Function(BuildContext context, String source)? decline,
  ValueListenable<bool>? hold,
  Future<void> Function()? onSignOut,
}) async {
  final harness = _Harness();
  usage ??= UsageProvider();
  usage.debugSetSubscription(_response(trialEligible: trialEligible));
  await tester.pumpWidget(
    ChangeNotifierProvider.value(
      value: usage,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Builder(
          builder: (context) => TextButton(
            onPressed: () async {
              harness.popped = await Navigator.of(context).push<Object?>(MaterialPageRoute(
                builder: (_) => SuperwallPaywallPage(
                  source: 'onboarding',
                  placement: placement,
                  offer: injectOffer ? _offer : null,
                  hold: hold,
                  onSignOut: onSignOut,
                  checkout: checkout.call,
                  loadTimeout: loadTimeout,
                  onPresented: () => harness.presented++,
                  prepare: (_) async {
                    harness.prepared++;
                    return ready;
                  },
                  restore: () async {
                    harness.restores++;
                    return harness.restoreOutcome;
                  },
                  decline: (context, source) async {
                    harness.declineAsked++;
                    return decline == null ? harness.declineBuys : await decline(context, source);
                  },
                  paywall: (callbacks) {
                    harness.callbacks = callbacks;
                    return const Text('superwall paywall');
                  },
                ),
              ));
            },
            child: const Text('open'),
          ),
        ),
      ),
    ),
  );
  await tester.tap(find.text('open'));
  // Not pumpAndSettle: the loading spinner animates, and settling would run past the load timeout.
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 400));
  if (present && ready && injectOffer) {
    harness.callbacks.onPresent(101, 202);
    await tester.pump();
  }
  return harness;
}

/// What the SDK's purchase controller does with a purchase or restore the paywall asked for.
Future<T> _sdk<T>(WidgetTester tester, Future<T> Function() ask) async {
  final answer = ask();
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 50));
  return answer;
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  testWidgets('a shown paywall is the account\'s latest paywall and tells the opener once', (tester) async {
    expect(PaywallPacing.shownRecently(), isFalse);
    final harness = await _pump(tester, _Checkout());
    expect(PaywallPacing.shownRecently(), isTrue, reason: 'automatic offers keep the same 72 h distance');
    expect(harness.presented, 1);
    harness.callbacks.onPresent(101, 202);
    await tester.pump();
    expect(harness.presented, 1);
  });

  testWidgets('buying the yearly product opens our checkout at the catalog yearly price and answers purchased',
      (tester) async {
    final checkout = _Checkout();
    final harness = await _pump(tester, checkout);
    final result = await _sdk(tester, () => SuperwallPurchases.purchase(SuperwallPurchases.yearlyProduct));
    expect(checkout.calls, ['unlimited_v2:price_year:year']);
    expect(result, isA<sw.PurchaseResultPurchased>());
    expect(harness.popped, 'not popped', reason: 'Superwall closes the paywall once it has counted the purchase');
    harness.callbacks.onFinished(SuperwallPaywallFinish.purchased);
    await tester.pumpAndSettle();
    expect(harness.popped, isTrue);
  });

  testWidgets('a purchase Superwall never finishes still closes the paywall as bought', (tester) async {
    final harness = await _pump(tester, _Checkout());
    await _sdk(tester, () => SuperwallPurchases.purchase(SuperwallPurchases.yearlyProduct));
    await tester.pump(const Duration(seconds: 5));
    await tester.pumpAndSettle();
    expect(harness.popped, isTrue);
  });

  testWidgets('buying the monthly product opens our checkout at the catalog monthly price', (tester) async {
    final checkout = _Checkout();
    await _pump(tester, checkout);
    final result = await _sdk(tester, () => SuperwallPurchases.purchase(SuperwallPurchases.monthlyProduct));
    expect(checkout.calls, ['unlimited_v2:price_month:month']);
    expect(result, isA<sw.PurchaseResultPurchased>());
    await tester.pump(const Duration(seconds: 5));
  });

  testWidgets('any other product id is refused and never reaches checkout', (tester) async {
    final checkout = _Checkout();
    final harness = await _pump(tester, checkout);
    for (final id in ['omi_pro_lifetime', 'com.omi.pro.yearly', '']) {
      expect(await _sdk(tester, () => SuperwallPurchases.purchase(id)), isA<sw.PurchaseResultFailed>());
    }
    expect(checkout.calls, isEmpty);
    expect(harness.popped, 'not popped');
  });

  testWidgets('a reader the server will not give a trial never reaches checkout', (tester) async {
    final checkout = _Checkout();
    final harness = await _pump(tester, checkout, trialEligible: false);
    final result = await _sdk(tester, () => SuperwallPurchases.purchase(SuperwallPurchases.yearlyProduct));
    expect(result, isA<sw.PurchaseResultFailed>());
    expect(checkout.calls, isEmpty, reason: 'a free-trial button must never charge at once');
    expect(harness.popped, 'not popped');
    await tester.pump(const Duration(seconds: 5));
  });

  for (final (outcome, matcher) in <(PaywallCheckoutOutcome, Matcher)>[
    (PaywallCheckoutOutcome.cancelled, isA<sw.PurchaseResultCancelled>()),
    (PaywallCheckoutOutcome.failed, isA<sw.PurchaseResultFailed>()),
    (PaywallCheckoutOutcome.pending, isA<sw.PurchaseResultPending>()),
  ]) {
    testWidgets('a checkout that ends ${outcome.name} is answered ${outcome.name} and the paywall stays',
        (tester) async {
      final checkout = _Checkout()..outcome = outcome;
      final harness = await _pump(tester, checkout);
      final result = await _sdk(tester, () => SuperwallPurchases.purchase(SuperwallPurchases.monthlyProduct));
      expect(result, matcher);
      expect(harness.popped, 'not popped');
      expect(find.text('superwall paywall'), findsOneWidget);
      expect(harness.declineAsked, 0, reason: 'only the yearly checkout has a decline moment');
    });
  }

  testWidgets('leaving the yearly checkout asks Superwall for its decline paywall; closing it keeps this paywall',
      (tester) async {
    final checkout = _Checkout()..outcome = PaywallCheckoutOutcome.cancelled;
    final harness = await _pump(tester, checkout);
    expect(await _sdk(tester, () => SuperwallPurchases.purchase(SuperwallPurchases.yearlyProduct)),
        isA<sw.PurchaseResultCancelled>());
    expect(harness.declineAsked, 1);
    expect(harness.popped, 'not popped');
    expect(find.text('superwall paywall'), findsOneWidget);
  });

  testWidgets('leaving the yearly checkout a second time in the same visit does not ask for the decline paywall again',
      (tester) async {
    final checkout = _Checkout()..outcome = PaywallCheckoutOutcome.cancelled;
    final harness = await _pump(tester, checkout);
    await _sdk(tester, () => SuperwallPurchases.purchase(SuperwallPurchases.yearlyProduct));
    expect(harness.declineAsked, 1);
    expect(await _sdk(tester, () => SuperwallPurchases.purchase(SuperwallPurchases.yearlyProduct)),
        isA<sw.PurchaseResultCancelled>());
    expect(checkout.calls, hasLength(2), reason: 'the reader can still start the yearly checkout again');
    expect(harness.declineAsked, 1, reason: 'one decline offer per visit, like today\'s monthly offer');
    expect(harness.popped, 'not popped');
    expect(find.text('superwall paywall'), findsOneWidget);
  });

  testWidgets('a plan bought on the decline paywall closes this paywall as bought', (tester) async {
    final checkout = _Checkout()..outcome = PaywallCheckoutOutcome.cancelled;
    final harness = await _pump(tester, checkout);
    harness.declineBuys = true;
    await _sdk(tester, () => SuperwallPurchases.purchase(SuperwallPurchases.yearlyProduct));
    await tester.pumpAndSettle();
    expect(harness.popped, isTrue);
  });

  testWidgets('the decline paywall itself never asks for another decline paywall', (tester) async {
    final checkout = _Checkout()..outcome = PaywallCheckoutOutcome.cancelled;
    final harness = await _pump(tester, checkout, placement: SuperwallService.checkoutAbandonedPlacement);
    await _sdk(tester, () => SuperwallPurchases.purchase(SuperwallPurchases.yearlyProduct));
    expect(harness.declineAsked, 0);
  });

  testWidgets('a reader who already pays closes the paywall without buying', (tester) async {
    final checkout = _Checkout()..outcome = PaywallCheckoutOutcome.alreadyPaid;
    final harness = await _pump(tester, checkout);
    final result = await _sdk(tester, () => SuperwallPurchases.purchase(SuperwallPurchases.yearlyProduct));
    expect(result, isA<sw.PurchaseResultCancelled>());
    await tester.pumpAndSettle();
    expect(harness.popped, isFalse);
  });

  testWidgets('restore runs the shipped restore: nothing found, failed and found are told apart', (tester) async {
    final harness = await _pump(tester, _Checkout());
    expect(
      await _sdk(tester, SuperwallPurchases.restore),
      isA<sw.RestorationResultFailed>().having((result) => result.error, 'error', 'Nothing to restore'),
    );
    expect(harness.popped, 'not popped');
    harness.restoreOutcome = RestoreOutcome.failed;
    expect(
      await _sdk(tester, SuperwallPurchases.restore),
      isA<sw.RestorationResultFailed>().having((result) => result.error, 'error', 'Restore failed'),
    );
    expect(harness.popped, 'not popped');
    harness.restoreOutcome = RestoreOutcome.paid;
    expect(await _sdk(tester, SuperwallPurchases.restore), isA<sw.RestorationResultRestored>());
    expect(harness.restores, 3);
    harness.callbacks.onFinished(SuperwallPaywallFinish.restored);
    await tester.pumpAndSettle();
    expect(harness.popped, isTrue);
  });

  testWidgets('Superwall\'s close closes as not bought', (tester) async {
    final harness = await _pump(tester, _Checkout());
    harness.callbacks.onFinished(SuperwallPaywallFinish.declined);
    await tester.pumpAndSettle();
    expect(harness.popped, isFalse);
  });

  group('a hard paywall (onboarding)', () {
    final releasedClose = find.byKey(const Key('superwall_paywall_released_close'));

    test('is registered with omi_hard; any other paywall is registered without it', () {
      Map<String, Object> params({required bool hard}) => SuperwallPaywallPage.placementParams(
          source: 'onboarding', placement: SuperwallService.onboardingPlacement, hard: hard, offer: _offer);
      expect(params(hard: true)['omi_hard'], isTrue);
      expect(params(hard: false).containsKey('omi_hard'), isFalse);
      expect(params(hard: true)['source'], 'onboarding');
      expect(params(hard: true)['omi_yearly_price'], params(hard: false)['omi_yearly_price']);
    });

    testWidgets('system back does nothing while it holds, and the page adds no close of its own', (tester) async {
      final hold = ValueNotifier<bool>(true);
      final harness = await _pump(tester, _Checkout(), hold: hold);
      expect(releasedClose, findsNothing);
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(harness.popped, 'not popped');
      expect(find.text('superwall paywall'), findsOneWidget);
    });

    testWidgets('a purchase and a restore still close it as bought', (tester) async {
      final harness = await _pump(tester, _Checkout(), hold: ValueNotifier<bool>(true));
      harness.callbacks.onFinished(SuperwallPaywallFinish.purchased);
      await tester.pumpAndSettle();
      expect(harness.popped, isTrue);
    });

    testWidgets('released while open: the page draws a close control, which closes as not bought', (tester) async {
      final hold = ValueNotifier<bool>(true);
      final harness = await _pump(tester, _Checkout(), hold: hold);
      hold.value = false;
      await tester.pump();
      expect(releasedClose, findsOneWidget);
      // Held again before the reader used it: gone.
      hold.value = true;
      await tester.pump();
      expect(releasedClose, findsNothing);
      hold.value = false;
      await tester.pump();
      await tester.tap(releasedClose);
      await tester.pumpAndSettle();
      expect(harness.popped, isFalse);
    });

    group('Account', () {
      final account = find.byKey(const Key('held_account'));

      testWidgets('is there only while the paywall holds the reader', (tester) async {
        final hold = ValueNotifier<bool>(true);
        await _pump(tester, _Checkout(), hold: hold, onSignOut: () async {});
        expect(account, findsOneWidget);
        hold.value = false;
        await tester.pump();
        expect(account, findsNothing);
        expect(releasedClose, findsOneWidget);
      });

      testWidgets('never covers the close control of a paywall that opened soft and is held again', (tester) async {
        final hold = ValueNotifier<bool>(false);
        await _pump(tester, _Checkout(), hold: hold, onSignOut: () async {});
        hold.value = true;
        await tester.pump();
        expect(account, findsNothing);
      });

      testWidgets('stays off the paywall\'s mirrored Restore in right-to-left languages, as its close does',
          (tester) async {
        tester.platformDispatcher.localesTestValue = const [Locale('ar')];
        addTearDown(tester.platformDispatcher.clearLocalesTestValue);
        final hold = ValueNotifier<bool>(true);
        await _pump(tester, _Checkout(), hold: hold, onSignOut: () async {});
        await tester.pumpAndSettle();
        expect(tester.getTopLeft(account).dx, 12);
        hold.value = false;
        await tester.pump();
        expect(tester.getTopLeft(releasedClose).dx, 12);
      });

      testWidgets('stays off the paywall\'s centered title with the longest word and large text', (tester) async {
        tester.view.physicalSize = const Size(360, 760);
        tester.view.devicePixelRatio = 1;
        tester.platformDispatcher.localesTestValue = const [Locale('uk')];
        tester.platformDispatcher.textScaleFactorTestValue = 2;
        addTearDown(tester.view.reset);
        addTearDown(tester.platformDispatcher.clearAllTestValues);
        await _pump(tester, _Checkout(), hold: ValueNotifier<bool>(true), onSignOut: () async {});
        await tester.pumpAndSettle();
        expect(tester.getTopLeft(account).dx, greaterThanOrEqualTo(360 / 2 + 40));
        expect(tester.takeException(), isNull);
      });

      testWidgets('names the signed-in account', (tester) async {
        SharedPreferencesUtil().email = 'reader@example.com';
        addTearDown(() => SharedPreferencesUtil().email = '');
        await _pump(tester, _Checkout(), hold: ValueNotifier<bool>(true), onSignOut: () async {});
        await tester.tap(account);
        await tester.pumpAndSettle();
        expect(find.text('reader@example.com'), findsOneWidget);
      });

      testWidgets('its open sheet still signs out after the hold ends', (tester) async {
        final hold = ValueNotifier<bool>(true);
        var signOuts = 0;
        await _pump(tester, _Checkout(), hold: hold, onSignOut: () async => signOuts++);
        await tester.tap(account);
        await tester.pumpAndSettle();
        hold.value = false;
        await tester.pumpAndSettle();
        expect(account, findsNothing);
        await tester.tap(find.byKey(const Key('held_account_sign_out')));
        await tester.pumpAndSettle();
        await tester.tap(find.text('Sign Out'));
        await tester.pumpAndSettle();
        expect(signOuts, 1);
      });

      // Superwall loads its view again, and counts another presentation, when an opaque page covers it on iOS.
      testWidgets('deletion keeps the Superwall view on stage', (tester) async {
        final l10n = lookupAppLocalizations(const Locale('en'));
        await _pump(tester, _Checkout(), hold: ValueNotifier<bool>(true), onSignOut: () async {});
        await tester.tap(account);
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const Key('held_account_delete')));
        await tester.pumpAndSettle();
        void onTop(String title) {
          expect(ModalRoute.of(tester.element(find.text(title)))!.opaque, isFalse);
          // Found without skipOffstage: false, so the page below is still on stage.
          expect(find.byType(SuperwallPaywallPage), findsOneWidget);
        }

        onTop(l10n.deleteFlowReasonTitle);
        await tester.ensureVisible(find.text(l10n.deleteReasonOther));
        await tester.tap(find.text(l10n.deleteReasonOther));
        await tester.pumpAndSettle();
        await tester.tap(find.text(l10n.continueButton));
        await tester.pumpAndSettle();
        onTop(l10n.deleteFlowFeedbackTitle);
        await tester.binding.handlePopRoute();
        await tester.pumpAndSettle();
        await tester.binding.handlePopRoute();
        await tester.pumpAndSettle();
        expect(account.hitTestable(), findsOneWidget);
      }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

      testWidgets('opens signing out and deletion; only a confirmed sign-out signs out', (tester) async {
        var signOuts = 0;
        final done = Completer<void>();
        final checkout = _Checkout();
        final harness = await _pump(tester, checkout, hold: ValueNotifier<bool>(true), onSignOut: () {
          signOuts++;
          return done.future;
        });
        await tester.tap(account);
        await tester.pumpAndSettle();
        expect(find.byKey(const Key('held_account_delete')), findsOneWidget);
        await tester.tap(find.byKey(const Key('held_account_sign_out')));
        await tester.pumpAndSettle();
        await tester.tap(find.text('Cancel'));
        await tester.pumpAndSettle();
        expect(signOuts, 0);
        expect(harness.popped, 'not popped');

        await tester.tap(account);
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const Key('held_account_sign_out')));
        await tester.pumpAndSettle();
        await tester.tap(find.text('Sign Out'));
        await tester.pump();
        await tester.pump(const Duration(seconds: 1));
        expect(signOuts, 1);
        // Leaving: nothing can be bought, and Superwall closing its paywall does not answer it.
        expect(account, findsNothing);
        await _sdk(tester, () => SuperwallPurchases.purchase(SuperwallPurchases.yearlyProduct));
        expect(checkout.calls, isEmpty);
        harness.callbacks.onFinished(SuperwallPaywallFinish.declined);
        await tester.pump(const Duration(seconds: 1));
        expect(harness.popped, 'not popped');
        done.complete();
        await tester.pumpAndSettle();
      });
    });

    testWidgets('opened soft, it is today\'s paywall: back closes it and the page adds no close', (tester) async {
      final harness = await _pump(tester, _Checkout(), hold: ValueNotifier<bool>(false));
      expect(releasedClose, findsNothing);
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(harness.popped, isNot('not popped'));
    });

    testWidgets('while it is still loading there is nothing to hold the reader on', (tester) async {
      final harness = await _pump(tester, _Checkout(), hold: ValueNotifier<bool>(true), present: false);
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(harness.popped, isNot('not popped'));
    });
  });

  for (final failure in ['skip', 'error']) {
    testWidgets('a paywall that reports $failure hands the reader back to today\'s paywall', (tester) async {
      final harness = await _pump(tester, _Checkout(), present: false);
      failure == 'skip' ? harness.callbacks.onSkip() : harness.callbacks.onError();
      await tester.pumpAndSettle();
      expect(harness.popped, SuperwallPaywallPage.notShown);
      expect(harness.presented, 0);
    });
  }

  testWidgets('a paywall that does not load in time hands the reader back, and a purchase after that is refused',
      (tester) async {
    final checkout = _Checkout();
    final harness = await _pump(tester, checkout, loadTimeout: const Duration(seconds: 2), present: false);
    await tester.pump(const Duration(seconds: 3));
    await tester.pumpAndSettle();
    expect(harness.popped, SuperwallPaywallPage.notShown);
    expect(await SuperwallPurchases.purchase(SuperwallPurchases.yearlyProduct), isA<sw.PurchaseResultFailed>());
    expect(checkout.calls, isEmpty, reason: 'today\'s paywall owns the purchase now');
  });

  testWidgets('an account the flag no longer enrolls is handed back before any paywall is embedded', (tester) async {
    final harness = await _pump(tester, _Checkout(), ready: false);
    await tester.pumpAndSettle();
    expect(harness.popped, SuperwallPaywallPage.notShown);
    expect(find.text('superwall paywall'), findsNothing);
  });

  group('"Have a code?" on the paywall', () {
    final field = find.byKey(const ValueKey('prepaid_code_field'));

    Future<void> tapCode(WidgetTester tester, {bool android = false}) async {
      SuperwallPaywallActions.dispatch(SuperwallPaywallActions.redeemCode, platformUsesActions: android);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
    }

    Future<void> submit(WidgetTester tester, ApiResult<PrepaidCodeRedemption> answer) async {
      final shipped = prepaidCodeRedeemer;
      addTearDown(() => prepaidCodeRedeemer = shipped);
      prepaidCodeRedeemer = (_) async => answer;
      await tester.enterText(field, 'OMI-TEST-CODE');
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
      await tester.pump(const Duration(milliseconds: 100));
    }

    test('the paywall is told only for a reader who can redeem', () {
      Map<String, Object> params(bool codeEntry) => SuperwallPaywallPage.placementParams(
          source: 'onboarding',
          placement: SuperwallService.onboardingPlacement,
          hard: false,
          codeEntry: codeEntry,
          offer: _offer);
      expect(params(true)['omi_code_entry'], isTrue);
      expect(params(false).containsKey('omi_code_entry'), isFalse);
    });

    for (final android in [false, true]) {
      testWidgets('a redeemed code closes the paywall as Pro (${android ? 'Android' : 'iOS'})', (tester) async {
        final checkout = _Checkout();
        final harness = await _pump(tester, checkout, usage: _Codes(true));
        await tapCode(tester, android: android);
        expect(field, findsOneWidget);
        await submit(
            tester, ApiSuccess(PrepaidCodeRedemption(plan: 'Omi Pro', endsAt: DateTime(2027, 12, 27), months: 12)));
        await tester.tap(find.byKey(const ValueKey('prepaid_code_done')));
        await tester.pump(const Duration(seconds: 1));
        await tester.pump(const Duration(seconds: 5));
        expect(harness.popped, isTrue);
        expect(checkout.calls, isEmpty, reason: 'no checkout and no card');
      });
    }

    testWidgets('a refused code says why, and closing the sheet leaves the paywall usable', (tester) async {
      final checkout = _Checkout();
      final harness = await _pump(tester, checkout, usage: _Codes(true));
      await tapCode(tester);
      await submit(
          tester, const ApiFailure(ApiProblem(ApiProblemKind.rejected, statusCode: 400, detail: 'invalid_code')));
      expect(find.textContaining("This code isn't valid"), findsOneWidget);
      Navigator.of(tester.element(field)).pop();
      await tester.pumpAndSettle();
      expect(harness.popped, 'not popped');
      SuperwallPaywallActions.dispatch(SuperwallPaywallActions.buyYearly, platformUsesActions: true);
      await tester.pumpAndSettle();
      expect(checkout.calls, ['unlimited_v2:price_year:year']);
    });

    testWidgets('does nothing for a reader with nothing to redeem', (tester) async {
      await _pump(tester, _Checkout(), usage: _Codes(false));
      await tapCode(tester);
      expect(field, findsNothing);
    });
  });

  group('Android custom buy actions', () {
    testWidgets('open the same checkout and close the page themselves', (tester) async {
      final checkout = _Checkout();
      final harness = await _pump(tester, checkout);
      SuperwallPaywallActions.dispatch(SuperwallPaywallActions.buyYearly, platformUsesActions: true);
      await tester.pumpAndSettle();
      expect(checkout.calls, ['unlimited_v2:price_year:year']);
      expect(harness.popped, isTrue);
    });

    testWidgets('reach the paywall again after a decline paywall opened over it has closed', (tester) async {
      // The decline paywall is a second page of the same kind and takes the actions while it is
      // open. Closing it used to leave nobody listening: the first paywall's buy buttons were dead.
      final checkout = _Checkout()..outcome = PaywallCheckoutOutcome.cancelled;
      final declineCheckout = _Checkout()..outcome = PaywallCheckoutOutcome.cancelled;
      late SuperwallPaywallCallbacks declinePaywall;
      await _pump(
        tester,
        checkout,
        decline: (context, source) async {
          final bought = await Navigator.of(context).push<Object?>(MaterialPageRoute(
            builder: (_) => SuperwallPaywallPage(
              source: source,
              placement: SuperwallService.checkoutAbandonedPlacement,
              offer: _offer,
              checkout: declineCheckout.call,
              prepare: (_) async => true,
              paywall: (callbacks) {
                declinePaywall = callbacks;
                return const Text('decline paywall');
              },
            ),
          ));
          return bought == true;
        },
      );
      SuperwallPaywallActions.dispatch(SuperwallPaywallActions.buyYearly, platformUsesActions: true);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.text('decline paywall'), findsOneWidget);
      declinePaywall.onPresent(0, 0);
      await tester.pump();

      SuperwallPaywallActions.dispatch(SuperwallPaywallActions.buyMonthly, platformUsesActions: true);
      await tester.pump();
      expect(declineCheckout.calls, ['unlimited_v2:price_month:month'], reason: 'the open decline paywall sells');
      expect(checkout.calls, ['unlimited_v2:price_year:year']);

      declineCheckout.calls.clear();
      declinePaywall.onFinished(SuperwallPaywallFinish.declined);
      await tester.pumpAndSettle();
      expect(find.text('decline paywall'), findsNothing);

      SuperwallPaywallActions.dispatch(SuperwallPaywallActions.buyMonthly, platformUsesActions: true);
      await tester.pump();
      expect(checkout.calls, ['unlimited_v2:price_year:year', 'unlimited_v2:price_month:month']);
      expect(declineCheckout.calls, isEmpty);
    });

    testWidgets('are ignored on iOS, where the purchase controller is the only way to buy', (tester) async {
      final checkout = _Checkout();
      final harness = await _pump(tester, checkout);
      SuperwallPaywallActions.dispatch(SuperwallPaywallActions.buyYearly, platformUsesActions: false);
      SuperwallPaywallActions.dispatch(SuperwallPaywallActions.buyMonthly, platformUsesActions: false);
      await tester.pumpAndSettle();
      expect(checkout.calls, isEmpty);
      expect(harness.popped, 'not popped');
    });

    testWidgets('an action this build does not know does nothing', (tester) async {
      final checkout = _Checkout();
      final harness = await _pump(tester, checkout);
      SuperwallPaywallActions.dispatch('omi_buy_lifetime', platformUsesActions: true);
      SuperwallPaywallActions.dispatch('omi_close', platformUsesActions: true);
      await tester.pumpAndSettle();
      expect(checkout.calls, isEmpty);
      expect(harness.popped, 'not popped');
    });
  });

  test('with no paywall page open a purchase or restore is refused', () async {
    expect(await SuperwallPurchases.purchase(SuperwallPurchases.yearlyProduct), isA<sw.PurchaseResultFailed>());
    expect(await SuperwallPurchases.restore(), isA<sw.RestorationResultFailed>());
  });

  test('only a finished custom store purchase (a UUID transaction id) is reported to the backend', () async {
    final reported = <String>[];
    final shipped = SuperwallPurchases.report;
    addTearDown(() => SuperwallPurchases.report = shipped);
    SuperwallPurchases.report = (id, {sessionId}) async => reported.add(id);
    SuperwallPurchases.completed(null);
    SuperwallPurchases.completed('');
    SuperwallPurchases.completed('2000001234567890');
    SuperwallPurchases.completed('F0B37B0B-D322-4E1B-A586-31B820EFB144');
    await Future<void>.delayed(Duration.zero);
    expect(reported, ['F0B37B0B-D322-4E1B-A586-31B820EFB144']);

    SuperwallPurchases.report = (id, {sessionId}) async => throw StateError('route not live yet');
    SuperwallPurchases.completed('F0B37B0B-D322-4E1B-A586-31B820EFB144');
    await Future<void>.delayed(Duration.zero);
  });

  group('the Checkout session of a finished purchase goes with its transaction id', () {
    const uuid = 'F0B37B0B-D322-4E1B-A586-31B820EFB144';
    late List<(String, String?)> reported;
    late Future<void> Function(String, {String? sessionId}) shipped;

    setUp(() {
      reported = [];
      shipped = SuperwallPurchases.report;
      SuperwallPurchases.report = (id, {sessionId}) async => reported.add((id, sessionId));
    });
    tearDown(() {
      SuperwallPurchases.completed(null); // forget any session a test left behind
      SuperwallPurchases.report = shipped;
    });

    /// A checkout that opened Stripe Checkout session [session] and ended as [checkout] says.
    Future<void> buy(WidgetTester tester, _Checkout checkout, String? session) async {
      final harness = _Harness();
      await tester.pumpWidget(ChangeNotifierProvider.value(
        value: UsageProvider()..debugSetSubscription(_response()),
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: SuperwallPaywallPage(
            source: 'onboarding',
            offer: _offer,
            prepare: (_) async => true,
            checkout: (context, price, tierId) {
              if (session != null) SuperwallPurchases.checkoutSession(session);
              return checkout.call(context, price, tierId);
            },
            paywall: (callbacks) {
              harness.callbacks = callbacks;
              return const Text('superwall paywall');
            },
          ),
        ),
      ));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      harness.callbacks.onPresent(101, 202);
      await tester.pump();
      await _sdk(tester, () => SuperwallPurchases.purchase(SuperwallPurchases.yearlyProduct));
    }

    testWidgets('sent once, with the purchase that opened it', (tester) async {
      await buy(tester, _Checkout(), 'cs_test_1');
      SuperwallPurchases.completed(uuid);
      await tester.pump();
      expect(reported, [(uuid, 'cs_test_1')]);
      SuperwallPurchases.completed(uuid);
      await tester.pump();
      expect(reported.last, (uuid, null), reason: 'a session is reported with one transaction only');
      await tester.pump(const Duration(seconds: 5));
    });

    testWidgets('a checkout the reader left keeps no session for a later purchase', (tester) async {
      await buy(tester, _Checkout()..outcome = PaywallCheckoutOutcome.cancelled, 'cs_test_abandoned');
      SuperwallPurchases.completed(uuid);
      await tester.pump();
      expect(reported, [(uuid, null)]);
    });

    testWidgets('a purchase with no Checkout session (a reactivation) reports the id alone', (tester) async {
      await buy(tester, _Checkout(), null);
      SuperwallPurchases.completed(uuid);
      await tester.pump();
      expect(reported, [(uuid, null)]);
      await tester.pump(const Duration(seconds: 5));
    });
  });

  // The router builds the page with no offer: the page reads the catalog itself, then readies
  // Superwall. These pin that path, which every test above skips by injecting the offer.
  group('with no injected offer', () {
    late RecordingAnalytics analytics;

    setUp(() async {
      PlatformManager.initializeForLocalHarness();
      AnalyticsManager.resetForTesting();
      analytics = RecordingAnalytics();
      AnalyticsManager.configure(analytics.adapter);
      await AnalyticsManager.init();
    });
    tearDown(AnalyticsManager.resetForTesting);

    testWidgets('a provider that holds the catalog readies Superwall and the paywall renders', (tester) async {
      final checkout = _Checkout();
      final harness =
          await _pump(tester, checkout, injectOffer: false, usage: UsageProvider()..debugSetAvailablePlans(_catalog));
      expect(harness.prepared, 1);
      expect(find.text('superwall paywall'), findsOneWidget);
      expect(harness.popped, 'not popped');
      harness.callbacks.onPresent(101, 202);
      await tester.pump();
      final result = await _sdk(tester, () => SuperwallPurchases.purchase(SuperwallPurchases.yearlyProduct));
      expect(result, isA<sw.PurchaseResultPurchased>());
      expect(checkout.calls, ['unlimited_v2:price_year:year'], reason: 'the catalog\'s own yearly price is sold');
      await tester.pump(const Duration(seconds: 5));
      await tester.pumpAndSettle();
    });

    testWidgets('a catalog that never loads hands the reader back as not ready, with Superwall never asked',
        (tester) async {
      final usage = _NoCatalog();
      final harness = await _pump(tester, _Checkout(), injectOffer: false, usage: usage);
      await tester.pumpAndSettle();
      expect(usage.loads, 1, reason: 'the page asks for the catalog once before giving up');
      expect(usage.availablePlans, isNull);
      expect(harness.prepared, 0);
      expect(find.text('superwall paywall'), findsNothing);
      expect(harness.popped, SuperwallPaywallPage.notShown, reason: 'the opener then shows today\'s paywall');
      await AnalyticsManager.flushPending(force: true);
      analytics.expectSingle('Superwall Paywall Fallback', {'reason': 'not_ready'});
    });
  });

  test('each opener source maps to its placement', () {
    expect(SuperwallService.placementFor('onboarding'), 'omi_onboarding_paywall');
    for (final source in ['chat_quota', 'usage_page', 'settings', 'limit_reached']) {
      expect(SuperwallService.placementFor(source), 'omi_paywall');
    }
  });

  test('the prices the paywall shows come from the catalog offer', () {
    final attributes = SuperwallSession.priceAttributes(_offer);
    expect(attributes['omi_trial_days'], 7);
    expect(attributes['omi_currency'], 'usd');
    expect(attributes['omi_yearly_price'], 'US\$269.91');
    expect(attributes['omi_yearly_per_month'], 'US\$22.49');
    expect(attributes['omi_monthly_price'], 'US\$29.99');
    expect(attributes['omi_yearly_saving_percent'], 25);
  });
}

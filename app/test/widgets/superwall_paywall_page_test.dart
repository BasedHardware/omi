import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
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

UserSubscriptionResponse _response({bool trialEligible = true, PlanType plan = PlanType.basic}) =>
    UserSubscriptionResponse(
      trialEligible: trialEligible,
      subscription: Subscription(plan: plan, status: SubscriptionStatus.active),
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
  bool offered;

  int fetches = 0;

  /// The next read of the plan says Pro.
  bool pro = false;

  /// Setting it signs another account in, on the same plan.
  int get session => accountSessionGeneration;
  set session(int _) {
    final plan = subscription;
    clearUserData();
    if (plan != null) debugSetSubscription(plan);
  }

  @override
  bool get canRedeemPrepaidCode => offered;

  @override
  Future<void> fetchSubscription({bool fresh = false}) async {
    fetches++;
    if (pro) debugSetSubscription(_response(plan: PlanType.unlimited));
  }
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
  final paid = <bool>[];
  VoidCallback? onPaid;

  /// Holds the status write back.
  Completer<void>? paidWrite;
}

Future<_Harness> _pump(
  WidgetTester tester,
  _Checkout checkout, {
  bool trialEligible = true,
  Duration loadTimeout = const Duration(seconds: 8),
  bool present = true,
  bool ready = true,
  String source = 'onboarding',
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
                  source: source,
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
                  markPaid: (paid) async {
                    harness.paid.add(paid);
                    harness.onPaid?.call();
                    await harness.paidWrite?.future;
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
        expect(harness.paid, [true]);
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
      final harness = await _pump(tester, _Checkout(), usage: _Codes(false));
      expect(harness.callbacks.params.containsKey(SuperwallPaywallPage.codeEntryParam), isFalse);
      await tapCode(tester);
      expect(field, findsNothing);
    });

    testWidgets('does nothing once the reader has nothing left to redeem', (tester) async {
      final usage = _Codes(true);
      await _pump(tester, _Checkout(), usage: usage);
      usage.offered = false;
      await tapCode(tester);
      expect(field, findsNothing);
    });

    testWidgets('setup registers its paywall with the entry', (tester) async {
      final harness = await _pump(tester, _Checkout(), usage: _Codes(true));
      expect(harness.callbacks.params[SuperwallPaywallPage.codeEntryParam], isTrue);
    });

    for (final (source, placement) in [
      ('settings', null),
      ('home_next_launch', null),
      ('chat', SuperwallService.proMomentPlacement),
      ('onboarding', SuperwallService.checkoutAbandonedPlacement),
    ]) {
      testWidgets('is absent and inert outside setup ($source, ${placement ?? 'its own placement'})', (tester) async {
        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
        final harness = await _pump(tester, _Checkout(), source: source, placement: placement, usage: _Codes(true));
        expect(harness.callbacks.params['source'], source);
        expect(harness.callbacks.params.containsKey(SuperwallPaywallPage.codeEntryParam), isFalse);
        await tapCode(tester);
        expect(field, findsNothing);
      });
    }

    testWidgets('a double tap opens one sheet', (tester) async {
      await _pump(tester, _Checkout(), usage: _Codes(true));
      SuperwallPaywallActions.dispatch(SuperwallPaywallActions.redeemCode);
      await tapCode(tester);
      expect(field, findsOneWidget);
    });

    /// Sends a code whose answer the test holds back, and swipes the sheet away.
    Future<Completer<ApiResult<PrepaidCodeRedemption>>> sendAndLeave(WidgetTester tester) async {
      final answer = Completer<ApiResult<PrepaidCodeRedemption>>();
      final shipped = prepaidCodeRedeemer;
      addTearDown(() => prepaidCodeRedeemer = shipped);
      prepaidCodeRedeemer = (_) => answer.future;
      await tapCode(tester);
      await tester.enterText(field, 'OMI-TEST-CODE');
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('prepaid_code_redeem')));
      await tester.pump(const Duration(milliseconds: 100));
      await tester.tapAt(const Offset(400, 10));
      await tester.pump();
      await tester.pump(const Duration(seconds: 1));
      await tester.pump();
      expect(field, findsNothing);
      return answer;
    }

    void buyYearly() => SuperwallPaywallActions.dispatch(SuperwallPaywallActions.buyYearly, platformUsesActions: true);

    final check = find.byKey(const ValueKey('code_check'));

    /// "Checking…" closes, then the paywall under it.
    Future<void> settle(WidgetTester tester) async {
      for (var i = 0; i < 8; i++) {
        await tester.pump(const Duration(seconds: 1));
      }
    }

    final success = ApiSuccess(PrepaidCodeRedemption(plan: 'Omi Pro', endsAt: DateTime(2027, 12, 27), months: 12));

    testWidgets('a code accepted after its sheet was swiped away still closes a held paywall as Pro', (tester) async {
      final checkout = _Checkout();
      final harness = await _pump(tester, checkout, usage: _Codes(true), hold: ValueNotifier(true));
      final answer = await sendAndLeave(tester);
      expect(harness.popped, 'not popped');
      SuperwallPaywallActions.dispatch(SuperwallPaywallActions.buyYearly, platformUsesActions: true);
      await tester.pump();
      expect(checkout.calls, isEmpty, reason: 'nothing is sold while the code is being answered');
      answer.complete(success);
      await settle(tester);
      expect(harness.popped, isTrue);
    });

    testWidgets('a code refused after its sheet was swiped away leaves the paywall usable', (tester) async {
      final checkout = _Checkout();
      final harness = await _pump(tester, checkout, usage: _Codes(true));
      final answer = await sendAndLeave(tester);
      answer.complete(const ApiFailure(ApiProblem(ApiProblemKind.rejected, statusCode: 400, detail: 'invalid_code')));
      await tester.pump(const Duration(seconds: 1));
      expect(harness.popped, 'not popped');
      SuperwallPaywallActions.dispatch(SuperwallPaywallActions.buyYearly, platformUsesActions: true);
      await tester.pumpAndSettle();
      expect(checkout.calls, ['unlimited_v2:price_year:year']);
    });

    for (final held in [false, true]) {
      testWidgets(
          'a swiped-away code with no answer is checked in place of the ${held ? 'held ' : ''}offer, and leaving the '
          'check leaves the offer', (tester) async {
        final checkout = _Checkout();
        final usage = _Codes(true);
        final harness = await _pump(tester, checkout, usage: usage, hold: ValueNotifier(held));
        await sendAndLeave(tester);
        await tester.pump(const Duration(seconds: 1));
        expect(check, findsOneWidget);
        buyYearly();
        await tapCode(tester);
        expect(checkout.calls, isEmpty);
        expect(field, findsNothing);
        await tester.tap(find.byKey(const ValueKey('code_check_leave')));
        await settle(tester);
        expect(check, findsNothing);
        expect(harness.popped, isFalse);
        expect(harness.paid, isEmpty);
        expect(usage.codePending, isTrue);
        await tester.pump(const Duration(seconds: 30));
      });
    }

    testWidgets('on iOS the check keeps the Superwall page on stage, so the SDK counts no second presentation',
        (tester) async {
      await _pump(tester, _Checkout(), usage: _Codes(true));
      await sendAndLeave(tester);
      await tester.pump(const Duration(seconds: 1));
      expect(check, findsOneWidget);
      expect(find.text('superwall paywall'), findsOneWidget);
      await tester.tap(find.byKey(const ValueKey('code_check_leave')));
      await settle(tester);
      await tester.pump(const Duration(seconds: 30));
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('an offer that comes up while an earlier code has no answer is covered by the check', (tester) async {
      final usage = _Codes(true)..addPendingCode('OMI-EARLIER');
      final shipped = prepaidCodeRedeemer;
      addTearDown(() => prepaidCodeRedeemer = shipped);
      prepaidCodeRedeemer = (_) async => success;
      final harness = await _pump(tester, _Checkout(), usage: usage);
      await settle(tester);
      expect(harness.paid, [true]);
      expect(harness.popped, isTrue);
    });

    testWidgets('a code accepted after 30 seconds still closes a held paywall as Pro', (tester) async {
      final checkout = _Checkout();
      final harness = await _pump(tester, checkout, usage: _Codes(true), hold: ValueNotifier(true));
      final answer = await sendAndLeave(tester);
      await tester.pump(const Duration(minutes: 2));
      harness.paidWrite = Completer();
      answer.complete(success);
      await tester.pump();
      buyYearly();
      await tester.pump(const Duration(seconds: 1));
      expect(checkout.calls, isEmpty, reason: 'nothing is sold to a reader who is Pro');
      harness.paidWrite!.complete();
      await settle(tester);
      expect(harness.popped, isTrue);
      expect(harness.paid, [true]);
    });

    testWidgets('a hold lifted after a late success cannot turn it into a dismissal', (tester) async {
      final hold = ValueNotifier(true);
      final harness = await _pump(tester, _Checkout(), usage: _Codes(true), hold: hold);
      final answer = await sendAndLeave(tester);
      await tester.pump(const Duration(seconds: 31));
      harness.paidWrite = Completer();
      answer.complete(success);
      await tester.pump();
      hold.value = false;
      await tester.pump();
      expect(find.byKey(const Key('superwall_paywall_released_close')), findsNothing);
      harness.callbacks.onFinished(SuperwallPaywallFinish.declined);
      harness.paidWrite!.complete();
      await settle(tester);
      expect(harness.popped, isTrue);
    });

    testWidgets('a lost answer is settled by the plan when the app comes back', (tester) async {
      final usage = _Codes(true);
      final harness = await _pump(tester, _Checkout(), usage: usage, hold: ValueNotifier(true));
      final answer = await sendAndLeave(tester);
      answer.complete(const ApiFailure(ApiProblem(ApiProblemKind.transport)));
      await tester.pump(const Duration(seconds: 1));
      expect(harness.popped, 'not popped');
      usage.pro = true;
      for (final state in [
        AppLifecycleState.inactive,
        AppLifecycleState.hidden,
        AppLifecycleState.paused,
        AppLifecycleState.hidden,
        AppLifecycleState.inactive,
        AppLifecycleState.resumed
      ]) {
        tester.binding.handleAppLifecycleStateChanged(state);
      }
      await tester.pump();
      await tester.pump(const Duration(seconds: 5));
      expect(harness.popped, isTrue);
    });

    testWidgets('a lost answer to a code that did not work leaves the paywall usable once the server says so',
        (tester) async {
      final checkout = _Checkout();
      final harness = await _pump(tester, checkout, usage: _Codes(true));
      final answer = await sendAndLeave(tester);
      answer.complete(const ApiFailure(ApiProblem(ApiProblemKind.transport)));
      await tester.pump(const Duration(seconds: 1));
      await tester.pump(const Duration(seconds: 1));
      prepaidCodeRedeemer =
          (_) async => const ApiFailure(ApiProblem(ApiProblemKind.rejected, statusCode: 400, detail: 'invalid_code'));
      await tester.tap(find.byKey(const ValueKey('code_check_retry')));
      await settle(tester);
      expect(check, findsNothing);
      expect(harness.popped, 'not popped');
      buyYearly();
      await tester.pumpAndSettle();
      expect(checkout.calls, ['unlimited_v2:price_year:year']);
    });

    testWidgets('an answer after the reader left refreshes the plan and brings no paywall back', (tester) async {
      final usage = _Codes(true);
      final harness = await _pump(tester, _Checkout(), usage: usage);
      final answer = await sendAndLeave(tester);
      await tester.pump(const Duration(seconds: 31));
      await tester.tap(find.byKey(const ValueKey('code_check_leave')));
      await tester.pumpAndSettle();
      expect(harness.popped, isFalse);
      final before = usage.fetches;
      answer.complete(success);
      await tester.pump();
      expect(usage.fetches, before + 1, reason: 'Pro shows with this refresh');
      await tester.pump(const Duration(seconds: 5));
      expect(usage.fetches, before + 2, reason: 'the webhook can finish later');
      expect(harness.paid, isEmpty);
      expect(harness.popped, isFalse);
      expect(find.text('superwall paywall'), findsNothing);
      expect(find.text('open'), findsOneWidget);
    });

    testWidgets('a code sent before the app went to the background still closes the paywall', (tester) async {
      final harness = await _pump(tester, _Checkout(), usage: _Codes(true), hold: ValueNotifier(true));
      final answer = await sendAndLeave(tester);
      for (final state in [AppLifecycleState.inactive, AppLifecycleState.hidden, AppLifecycleState.paused]) {
        tester.binding.handleAppLifecycleStateChanged(state);
      }
      answer.complete(success);
      await tester.pump(const Duration(seconds: 1));
      for (final state in [AppLifecycleState.hidden, AppLifecycleState.inactive, AppLifecycleState.resumed]) {
        tester.binding.handleAppLifecycleStateChanged(state);
      }
      await tester.pump(const Duration(seconds: 5));
      expect(harness.popped, isTrue);
    });

    /// Another page opens over the paywall.
    NavigatorState call(WidgetTester tester) {
      final navigator = tester.state<NavigatorState>(find.byType(Navigator).first);
      unawaited(navigator.push(MaterialPageRoute<void>(builder: (_) => const Text('incoming call'))));
      return navigator;
    }

    testWidgets('a late success waits under a page that opened over the paywall', (tester) async {
      final harness = await _pump(tester, _Checkout(), usage: _Codes(true));
      final answer = await sendAndLeave(tester);
      final navigator = call(tester);
      await tester.pump(const Duration(seconds: 1));
      answer.complete(success);
      await tester.pump(const Duration(seconds: 40));
      expect(find.text('incoming call'), findsOneWidget);
      expect(harness.paid, isEmpty); // Superwall is told once the reader is back
      expect(harness.popped, 'not popped');
      navigator.pop();
      await tester.pumpAndSettle();
      expect(harness.popped, isTrue);
      expect(find.text('open'), findsOneWidget);
    });

    testWidgets('while the status is written nothing is sold, Back does nothing and a call stays', (tester) async {
      final checkout = _Checkout();
      final harness = await _pump(tester, checkout, usage: _Codes(true));
      harness.paidWrite = Completer();
      await tapCode(tester);
      await submit(tester, success);
      await tester.tap(find.byKey(const ValueKey('prepaid_code_done')));
      await tester.pump(const Duration(seconds: 1));
      await tester.pump(const Duration(seconds: 1));
      expect(harness.paid, [true]);
      buyYearly();
      expect(await _sdk(tester, SuperwallPurchases.restore), isA<sw.RestorationResultFailed>());
      expect(harness.restores, 0);
      await tapCode(tester);
      await tester.binding.handlePopRoute();
      await tester.pump(const Duration(seconds: 1));
      expect(checkout.calls, isEmpty);
      expect(field, findsNothing);
      expect(harness.popped, 'not popped');
      final navigator = call(tester);
      await tester.pump(const Duration(seconds: 1));
      harness.paidWrite!.complete();
      harness.callbacks.onFinished(SuperwallPaywallFinish.purchased);
      await tester.pump(const Duration(seconds: 2));
      expect(find.text('incoming call'), findsOneWidget);
      expect(harness.popped, 'not popped');
      navigator.pop();
      await tester.pumpAndSettle();
      expect(harness.popped, isTrue);
      expect(harness.paid, [true]);
      expect(find.text('open'), findsOneWidget);
    });

    testWidgets('a paywall that left during the status write takes no other page with it', (tester) async {
      final harness = await _pump(tester, _Checkout(), usage: _Codes(true));
      harness.paidWrite = Completer();
      await tapCode(tester);
      await submit(tester, success);
      await tester.tap(find.byKey(const ValueKey('prepaid_code_done')));
      await tester.pump(const Duration(seconds: 1));
      await tester.pump(const Duration(seconds: 1));
      tester.state<NavigatorState>(find.byType(Navigator).first).pop('left');
      await tester.pump(const Duration(milliseconds: 50)); // its exit animation is running
      harness.paidWrite!.complete();
      await tester.pumpAndSettle();
      expect(harness.popped, 'left');
      expect(find.text('open'), findsOneWidget);
      await tester.pump(const Duration(seconds: 5)); // the delayed second refresh
    });

    testWidgets('a status write that never returns does not hold the reader', (tester) async {
      final harness = await _pump(tester, _Checkout(), usage: _Codes(true), hold: ValueNotifier(true));
      harness.paidWrite = Completer();
      final answer = await sendAndLeave(tester);
      answer.complete(success);
      await tester.pump();
      await tester.pump(const Duration(seconds: 9));
      expect(harness.popped, 'not popped');
      await tester.pump(const Duration(seconds: 2));
      await tester.pump(const Duration(seconds: 1));
      expect(harness.popped, isTrue);
    });

    testWidgets('one account\'s success does not count for the next one', (tester) async {
      final usage = _Codes(true);
      final harness = await _pump(tester, _Checkout(), usage: usage);
      harness.onPaid = () => usage.session++;
      (await sendAndLeave(tester)).complete(success);
      await tester.pump();
      await tester.pump(const Duration(seconds: 5));
      expect(harness.popped, 'not popped');
      (await sendAndLeave(tester)).complete(const ApiFailure(ApiProblem(ApiProblemKind.transport)));
      await tester.pump(const Duration(seconds: 5));
      expect(harness.popped, 'not popped');
      expect(harness.paid, [true]);
      await tester.tap(find.byKey(const ValueKey('code_check_leave')));
      await settle(tester);
      expect(harness.popped, isFalse);
      expect(harness.paid, [true]);
    });

    testWidgets('a success for an account that has signed out changes nothing', (tester) async {
      final usage = _Codes(true);
      final harness = await _pump(tester, _Checkout(), usage: usage);
      final answer = await sendAndLeave(tester);
      await tester.pump();
      final before = usage.fetches;
      usage.session++;
      answer.complete(success);
      await settle(tester);
      expect(usage.fetches, before);
      expect(check, findsNothing);
      expect(harness.paid, isEmpty);
      expect(harness.popped, 'not popped');
    });

    testWidgets('a session that changed before Done is not treated as paid', (tester) async {
      final usage = _Codes(true);
      final harness = await _pump(tester, _Checkout(), usage: usage);
      await tapCode(tester);
      await submit(tester, success);
      usage.session++;
      await tester.tap(find.byKey(const ValueKey('prepaid_code_done')));
      await tester.pump(const Duration(seconds: 1));
      await tester.pump(const Duration(seconds: 5));
      expect(harness.paid, isEmpty);
      expect(harness.popped, 'not popped');
    });

    testWidgets('an account that changed in the frame that closes the paywall is not marked Pro', (tester) async {
      final usage = _Codes(true);
      final harness = await _pump(tester, _Checkout(), usage: usage);
      final answer = await sendAndLeave(tester);
      answer.complete(success);
      await tester.idle();
      // Runs after the page has seen the success and before it acts on it.
      tester.binding.addPostFrameCallback((_) => usage.session++);
      await tester.pump();
      await tester.pump(const Duration(seconds: 5));
      expect(usage.session, 1);
      expect(harness.paid, isEmpty);
      expect(harness.popped, 'not popped');
    });

    testWidgets('the next account\'s own code is written even after the first one\'s', (tester) async {
      final usage = _Codes(true);
      final harness = await _pump(tester, _Checkout(), usage: usage);
      harness.onPaid = () => usage.session++; // Signed out while Superwall was told of the first plan.
      (await sendAndLeave(tester)).complete(success);
      await tester.pump(const Duration(seconds: 5));
      expect(harness.paid, [true]);
      expect(harness.popped, 'not popped');
      harness.onPaid = null;
      final lost = await sendAndLeave(tester);
      usage.pro = true;
      lost.complete(const ApiFailure(ApiProblem(ApiProblemKind.transport)));
      await tester.pump(const Duration(seconds: 1));
      await tester.pump(const Duration(seconds: 1));
      await tester.tap(find.byKey(const ValueKey('code_check_retry')));
      await settle(tester);
      expect(harness.paid, [true, true]);
      expect(harness.popped, isTrue);
    });

    testWidgets('the next account\'s code accepted in the open sheet is written too', (tester) async {
      final usage = _Codes(true);
      final harness = await _pump(tester, _Checkout(), usage: usage);
      harness.onPaid = () => usage.session++; // Signed out while Superwall was told of the first plan.
      (await sendAndLeave(tester)).complete(success);
      await tester.pump(const Duration(seconds: 5));
      expect(harness.paid, [true]);
      harness.onPaid = null;
      await tapCode(tester);
      await submit(tester, success);
      await tester.tap(find.byKey(const ValueKey('prepaid_code_done')));
      await settle(tester);
      expect(harness.paid, [true, true]);
      expect(harness.popped, isTrue);
    });

    testWidgets('the next account\'s code that the check finds accepted is written too', (tester) async {
      final usage = _Codes(true);
      final harness = await _pump(tester, _Checkout(), usage: usage);
      harness.onPaid = () => usage.session++; // Signed out while Superwall was told of the first plan.
      (await sendAndLeave(tester)).complete(success);
      await tester.pump(const Duration(seconds: 5));
      expect(harness.paid, [true]);
      harness.onPaid = null;
      prepaidCodeRedeemer = (_) async => success;
      usage.addPendingCode('OMI-NEXT-CODE');
      await settle(tester);
      expect(harness.paid, [true, true]);
      expect(harness.popped, isTrue);
    });

    for (final timedOut in [false, true]) {
      testWidgets(
          'an earlier account\'s status write that ${timedOut ? 'ran out of time' : 'finished'} does not close the paywall of the next one',
          (tester) async {
        final usage = _Codes(true);
        final harness = await _pump(tester, _Checkout(), usage: usage);
        final first = harness.paidWrite = Completer();
        (await sendAndLeave(tester)).complete(success);
        await tester.pump(const Duration(seconds: 1));
        expect(harness.paid, [true]);
        usage.session++;
        usage.debugSetSubscription(_response()); // The next account's plan: free.
        await tester.pump(const Duration(seconds: 5));

        final second = harness.paidWrite = Completer();
        (await sendAndLeave(tester)).complete(success);
        await tester.pump(const Duration(seconds: 1));
        expect(harness.paid, [true, true]);
        if (!timedOut) first.complete();
        await tester.pump(const Duration(seconds: 4)); // Past the first write's ten seconds, not the second's.
        expect(harness.popped, 'not popped');
        second.complete();
        await tester.pump(const Duration(seconds: 1));
        await tester.pump(const Duration(seconds: 1));
        expect(harness.popped, isTrue);
        await tester.pump(const Duration(seconds: 5));
      });
    }

    testWidgets('a lost answer is looked up at once, under the open sheet, which stays until it is closed',
        (tester) async {
      final usage = _Codes(true);
      final harness = await _pump(tester, _Checkout(), usage: usage);
      await tapCode(tester);
      await submit(tester, const ApiFailure(ApiProblem(ApiProblemKind.server, statusCode: 503)));
      expect(usage.fetches, 1);
      usage.pro = true;
      for (final state in [AppLifecycleState.inactive, AppLifecycleState.resumed]) {
        tester.binding.handleAppLifecycleStateChanged(state);
      }
      await tester.pump(const Duration(seconds: 5));
      expect(usage.fetches, 2);
      expect(field, findsOneWidget);
      expect(harness.paid, isEmpty);
      expect(harness.popped, 'not popped');
      await tester.tapAt(const Offset(400, 10));
      await tester.pump();
      await tester.pump(const Duration(seconds: 1));
      await tester.pump(const Duration(seconds: 1));
      await tester.pump(const Duration(seconds: 1));
      expect(harness.paid, [true]);
      expect(harness.popped, isTrue);
    });

    testWidgets('a clear refusal looks nothing up', (tester) async {
      final usage = _Codes(true);
      await _pump(tester, _Checkout(), usage: usage);
      await tapCode(tester);
      await submit(tester, const ApiFailure(ApiProblem(ApiProblemKind.rejected, statusCode: 409, detail: 'code_used')));
      await tester.pump(const Duration(seconds: 5));
      expect(usage.fetches, 0);
    });

    testWidgets('a session that changed while Superwall was told of the plan does not close the paywall',
        (tester) async {
      final usage = _Codes(true);
      final harness = await _pump(tester, _Checkout(), usage: usage);
      await tapCode(tester);
      await submit(tester, success);
      harness.onPaid = () => usage.session++;
      await tester.tap(find.byKey(const ValueKey('prepaid_code_done')));
      await tester.pump(const Duration(seconds: 1));
      await tester.pump(const Duration(seconds: 5));
      expect(harness.paid, [true]);
      expect(harness.popped, 'not popped');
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

  testWidgets('a status write that fails after the account changed leaves the next account\'s status known',
      (tester) async {
    const channel = 'dev.flutter.pigeon.superwallkit_flutter.PSuperwallHostApi.setSubscriptionStatus';
    final replies = <Completer<ByteData?>>[];
    tester.binding.defaultBinaryMessenger.setMockMessageHandler(channel, (_) {
      replies.add(Completer());
      return replies.last.future;
    });
    addTearDown(() {
      tester.binding.defaultBinaryMessenger.setMockMessageHandler(channel, null);
      SuperwallService.debugIdentify(null);
    });
    SuperwallService.debugIdentify('first');
    final first = SuperwallService.setPaid(true);
    SuperwallService.debugIdentify('second');
    final second = SuperwallService.setPaid(false);
    await tester.pump();
    expect(replies, hasLength(2));
    replies[1].complete(const StandardMessageCodec().encodeMessage(<Object?>[null]));
    await second;
    replies[0].complete(null); // The channel answers nothing: the write failed.
    await first;
    unawaited(SuperwallService.setPaid(false));
    await tester.pump();
    expect(replies, hasLength(2), reason: 'the second account is already written as free');

    unawaited(SuperwallService.setPaid(true));
    await tester.pump();
    replies[2].complete(null);
    await tester.pump();
    unawaited(SuperwallService.setPaid(true));
    await tester.pump();
    expect(replies, hasLength(4), reason: 'an account\'s own failed write is tried again');
    replies[3].complete(const StandardMessageCodec().encodeMessage(<Object?>[null]));
    await tester.pump();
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

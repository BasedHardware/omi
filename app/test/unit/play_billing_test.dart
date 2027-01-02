import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:in_app_purchase_platform_interface/in_app_purchase_platform_interface.dart';

import 'package:omi/backend/http/api/play_billing_api.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/services/billing/play_billing.dart';

import '../support/fake_play_billing.dart';

void main() {
  late FakePlayPlatform platform;
  late FakePlayServer server;
  late MemoryTokenStore store;
  late PlayBilling billing;

  setUp(() {
    platform = FakePlayPlatform();
    server = FakePlayServer();
    store = MemoryTokenStore();
    billing = PlayBilling(platform: () => platform, verify: server.call, store: store);
  });

  tearDown(() => billing.dispose());

  test('prices are Play strings for each base plan, with the trial offer when Play lists it', () async {
    final offers = (await billing.loadOffers(playConfig))!;
    expect(offers.monthly!.formattedPrice, '₹2,500.00');
    expect(offers.yearly!.formattedPrice, '₹22,500.00');
    expect(offers.yearly!.currencyCode, 'INR');
    expect(offers.monthly!.trialDays, 7);
    expect(offers.yearly!.trialDays, 7); // P1W
    expect(offers.hasTrial, isTrue);

    final paywall = PaywallOffer.fromPlay(offers)!;
    expect(paywall.yearly!.formatted, '₹22,500.00');
    expect(paywall.monthly!.formatted, '₹2,500.00');
    expect(paywall.monthly!.amountMinor, 250000);
    expect(paywall.yearly!.currency, 'inr');
  });

  test('an account Play does not offer the trial to gets no trial offer', () async {
    platform = FakePlayPlatform(details: omiProDetails(withTrial: false));
    final offers = (await billing.loadOffers(playConfig))!;
    expect(offers.hasTrial, isFalse);
    expect(offers.yearly!.trial, isNull);
  });

  test('Play unavailable yields no offers', () async {
    platform = FakePlayPlatform(available: false);
    expect(await billing.loadOffers(playConfig), isNull);
  });

  test('buy starts Play for the selected base plan and its trial offer, then waits for the server', () async {
    final offers = (await billing.loadOffers(playConfig))!;
    platform.onLaunch = [playPurchase(PurchaseStatus.purchased)];
    final result = await billing.purchase(offer: offers.yearly!, withTrial: true, obfuscatedAccountId: 'acct-hash');
    expect(result.outcome, PlayPurchaseOutcome.purchased);
    expect(platform.launched.single.offerToken, 'token-yearly-trial');
    expect(platform.launched.single.applicationUserName, 'acct-hash');
    expect(platform.launched.single.productDetails.id, 'omi_pro');
    expect(server.received, ['omi_pro:purchase-token']);
    expect(store.tokens, isEmpty);
  });

  test('without trial the base plan offer is bought', () async {
    final offers = (await billing.loadOffers(playConfig))!;
    platform.onLaunch = [playPurchase(PurchaseStatus.purchased)];
    await billing.purchase(offer: offers.monthly!, withTrial: false, obfuscatedAccountId: 'acct-hash');
    expect(platform.launched.single.offerToken, 'token-monthly');
  });

  test('a user cancel never reaches the server', () async {
    final offers = (await billing.loadOffers(playConfig))!;
    platform.onLaunch = [playPurchase(PurchaseStatus.canceled)];
    expect((await billing.purchase(offer: offers.monthly!, withTrial: false, obfuscatedAccountId: 'a')).outcome,
        PlayPurchaseOutcome.cancelled);
    expect(server.received, isEmpty);
  });

  test('a pending purchase hands its token to the server right away', () async {
    final offers = (await billing.loadOffers(playConfig))!;
    server.answer = (_, __) => const PlayVerifyResult('pending');
    platform.onLaunch = [playPurchase(PurchaseStatus.pending, token: 'slow-pay')];
    final result = await billing.purchase(offer: offers.monthly!, withTrial: false, obfuscatedAccountId: 'a');
    expect(result.outcome, PlayPurchaseOutcome.pending);
    await Future<void>.delayed(Duration.zero);
    expect(server.received, ['omi_pro:slow-pay']);
  });

  test('a purchase that finishes with no screen waiting still reaches the server once listening', () async {
    billing.startListening(obfuscatedAccountId: 'acct-hash');
    platform.controller.add([playPurchase(PurchaseStatus.purchased, token: 'cleared-later')]);
    await Future<void>.delayed(Duration.zero);
    await Future<void>.delayed(Duration.zero);
    expect(server.received, ['omi_pro:cleared-later']);
  });

  test('network loss after payment keeps the token and sends it again on the next launch', () async {
    final offers = (await billing.loadOffers(playConfig))!;
    server.answer = (_, __) => const PlayVerifyResult('error', retryable: true);
    platform.onLaunch = [playPurchase(PurchaseStatus.purchased)];
    final result = await billing.purchase(offer: offers.monthly!, withTrial: false, obfuscatedAccountId: 'a');
    expect(result.outcome, PlayPurchaseOutcome.failed);
    expect(store.tokens.single['token'], 'purchase-token');

    final relaunch = PlayBilling(platform: () => platform, verify: server.call, store: store);
    server.answer = (_, __) => const PlayVerifyResult('active');
    expect(await relaunch.deliverPendingTokens(), isTrue);
    expect(store.tokens, isEmpty);
    expect(server.received, ['omi_pro:purchase-token', 'omi_pro:purchase-token']);
  });

  test('a server refusal is final and reported with its code', () async {
    final offers = (await billing.loadOffers(playConfig))!;
    server.answer = (_, __) => const PlayVerifyResult('error', code: 'stripe_subscription_active');
    platform.onLaunch = [playPurchase(PurchaseStatus.purchased)];
    final result = await billing.purchase(offer: offers.monthly!, withTrial: false, obfuscatedAccountId: 'a');
    expect(result.code, 'stripe_subscription_active');
    expect(store.tokens, isEmpty);
  });

  test('already owned restores the existing purchase instead of failing', () async {
    final offers = (await billing.loadOffers(playConfig))!;
    platform.launchResult = false;
    platform.owned = [playPurchase(PurchaseStatus.restored, token: 'owned-token')];
    final result = await billing.purchase(offer: offers.monthly!, withTrial: false, obfuscatedAccountId: 'a');
    expect(result.outcome, PlayPurchaseOutcome.purchased);
    expect(server.received, ['omi_pro:owned-token']);
  });

  test('restore sends every owned subscription; retired products are refused by the server, never granted', () async {
    platform.owned = [playPurchase(PurchaseStatus.restored, token: 'legacy', product: 'com.omi.app.plus')];
    server.answer = (token, product) => product == 'omi_pro'
        ? const PlayVerifyResult('active')
        : const PlayVerifyResult('error', code: 'legacy_product');
    final legacy = await billing.restore(obfuscatedAccountId: 'a');
    expect(legacy.outcome, PlayPurchaseOutcome.cancelled);
    expect(legacy.code, 'legacy_product');

    platform.owned = [playPurchase(PurchaseStatus.restored, token: 'current')];
    expect((await billing.restore(obfuscatedAccountId: 'a')).outcome, PlayPurchaseOutcome.purchased);
    expect(server.received, ['com.omi.app.plus:legacy', 'omi_pro:current']);
  });

  test('a second restored purchase supersedes the first account refusal', () async {
    platform.owned = [
      playPurchase(PurchaseStatus.restored, token: 'other'),
      playPurchase(PurchaseStatus.restored, token: 'current'),
    ];
    server.answer = (token, _) => token == 'other'
        ? const PlayVerifyResult('error', code: 'purchase_owned_elsewhere', entitledElsewhere: true)
        : const PlayVerifyResult('active');
    final result = await billing.restore(obfuscatedAccountId: 'a');
    expect(result.outcome, PlayPurchaseOutcome.purchased);
    expect(result.entitledElsewhere, isFalse);
  });

  test('server answers map to keep-or-drop decisions for the stored token', () async {
    Env.overrideApiBaseUrl('http://127.0.0.1:1/');
    addTearDown(Env.clearApiBaseUrlOverrideForTesting);
    Future<PlayVerifyResult> answer(int status, String body, {bool entitled = false}) => verifyPlayPurchase(
          purchaseToken: 't',
          productId: 'omi_pro',
          send: (request) async {
            expect(request.url, endsWith('v1/payments/play/purchases'));
            expect(request.body, contains('"purchase_token":"t"'));
            return http.Response(body, status, headers: entitled ? {'X-Omi-Play-Restore': 'entitled'} : {});
          },
        );
    expect((await answer(200, '{"status":"active"}')).status, 'active');
    final owned = await answer(409, '{"detail":"purchase_owned_elsewhere","message":"x"}');
    expect(owned.entitledElsewhere, isFalse);
    expect((await answer(409, '{"detail":"purchase_owned_elsewhere"}', entitled: true)).entitledElsewhere, isTrue);
    expect((await answer(409, '{"detail":"legacy_product"}', entitled: true)).entitledElsewhere, isFalse);
    expect((await answer(503, '{"detail":"purchase_owned_elsewhere"}', entitled: true)).entitledElsewhere, isFalse);
    expect((owned.code, owned.retryable), ('purchase_owned_elsewhere', false));
    expect((await answer(503, '{"detail":"play_unavailable"}')).retryable, isTrue);
    expect((await answer(200, 'not json')).retryable, isTrue);
  });

  test('a token store error ends the purchase as failed instead of leaving it open', () async {
    billing = PlayBilling(platform: () => platform, verify: server.call, store: _BrokenTokenStore());
    final offers = (await billing.loadOffers(playConfig))!;
    platform.onLaunch = [playPurchase(PurchaseStatus.purchased)];
    final result = await billing.purchase(offer: offers.monthly!, withTrial: false, obfuscatedAccountId: 'a');
    expect(result.outcome, PlayPurchaseOutcome.failed);
    expect(billing.busy, isFalse);
  });

  test('a cleanup error after the server granted the plan still reports the purchase', () async {
    final failing = _FailingCleanupStore();
    billing = PlayBilling(platform: () => platform, verify: server.call, store: failing);
    final offers = (await billing.loadOffers(playConfig))!;
    platform.onLaunch = [playPurchase(PurchaseStatus.purchased)];
    final result = await billing.purchase(offer: offers.monthly!, withTrial: false, obfuscatedAccountId: 'a');
    expect(result.outcome, PlayPurchaseOutcome.purchased);
    expect(billing.busy, isFalse);
    expect(failing.tokens.single['token'], 'purchase-token'); // sent once more on the next launch
  });

  test('an update for another product leaves the open purchase alone', () async {
    final offers = (await billing.loadOffers(playConfig))!;
    final result = billing.purchase(offer: offers.monthly!, withTrial: false, obfuscatedAccountId: 'a');
    platform.controller.add([
      playPurchase(PurchaseStatus.canceled, product: 'other'),
      playPurchase(PurchaseStatus.error, product: 'other'),
      playPurchase(PurchaseStatus.purchased, token: 'old', product: 'other'),
    ]);
    await Future<void>.delayed(Duration.zero);
    await Future<void>.delayed(Duration.zero);
    expect(billing.busy, isTrue);
    expect(server.received, ['other:old']);
    platform.controller.add([playPurchase(PurchaseStatus.purchased)]);
    expect((await result).outcome, PlayPurchaseOutcome.purchased);
  });

  test('a cancel that names no product ends the open purchase', () async {
    final offers = (await billing.loadOffers(playConfig))!;
    platform.onLaunch = [playPurchase(PurchaseStatus.canceled, product: '')];
    final result = await billing.purchase(offer: offers.monthly!, withTrial: false, obfuscatedAccountId: 'a');
    expect(result.outcome, PlayPurchaseOutcome.cancelled);
  });

  test('a silent Play sheet times out, blocks same-product retry until answered, then allows a new purchase', () async {
    billing = PlayBilling(
        platform: () => platform, verify: server.call, store: store, purchaseTimeout: const Duration(milliseconds: 5));
    final offers = (await billing.loadOffers(playConfig))!;
    final silent = await billing.purchase(offer: offers.monthly!, withTrial: false, obfuscatedAccountId: 'a');
    expect(silent.outcome, PlayPurchaseOutcome.failed);
    expect(billing.busy, isFalse);

    // While the timed-out attempt has still never answered, a same-product retry reconciles via
    // restore and refuses to open a second sheet so a delayed purchase cannot settle a new offer.
    final blocked = await billing.purchase(offer: offers.yearly!, withTrial: false, obfuscatedAccountId: 'a');
    expect(blocked.outcome, PlayPurchaseOutcome.failed);
    expect(platform.launched.length, 1);

    // An unowned pending update is non-terminal (it can still emit purchased later) and must keep the guard active.
    server.answer = (_, __) => const PlayVerifyResult('pending');
    platform.controller.add([playPurchase(PurchaseStatus.pending, token: 'still-pending')]);
    await Future<void>.delayed(Duration.zero);
    await Future<void>.delayed(Duration.zero);
    final blockedWhilePending =
        await billing.purchase(offer: offers.yearly!, withTrial: false, obfuscatedAccountId: 'a');
    expect(blockedWhilePending.outcome, PlayPurchaseOutcome.failed);
    expect(platform.launched.length, 1);
    server.answer = (_, __) => const PlayVerifyResult('active');

    // Once the delayed sheet answer arrives, the product guard clears and a fresh purchase launches.
    platform.controller.add([playPurchase(PurchaseStatus.canceled)]);
    await Future<void>.delayed(Duration.zero);
    platform.onLaunch = [playPurchase(PurchaseStatus.purchased)];
    final next = await billing.purchase(offer: offers.monthly!, withTrial: false, obfuscatedAccountId: 'a');
    expect(next.outcome, PlayPurchaseOutcome.purchased);
    expect(platform.launched.length, 2);
  });

  test('a late purchase after timeout notifies the entitlement refresh callback', () async {
    var granted = 0;
    billing = PlayBilling(
        platform: () => platform, verify: server.call, store: store, purchaseTimeout: const Duration(milliseconds: 5));
    billing.startListening(obfuscatedAccountId: 'a', onSubscriptionGranted: () => granted++);
    final offers = (await billing.loadOffers(playConfig))!;
    final silent = await billing.purchase(offer: offers.monthly!, withTrial: false, obfuscatedAccountId: 'a');
    expect(silent.outcome, PlayPurchaseOutcome.failed);

    platform.controller.add([playPurchase(PurchaseStatus.purchased, token: 'late-token')]);
    await Future<void>.delayed(Duration.zero);
    await Future<void>.delayed(Duration.zero);
    expect(server.received, ['omi_pro:late-token']);
    expect(granted, 1);
  });

  test(
      'retrying after a timeout reconciles an already-completed purchase via entitlement refresh without reporting the new offer purchased',
      () async {
    var granted = 0;
    billing = PlayBilling(
        platform: () => platform, verify: server.call, store: store, purchaseTimeout: const Duration(milliseconds: 5));
    billing.startListening(obfuscatedAccountId: 'a', onSubscriptionGranted: () => granted++);
    final offers = (await billing.loadOffers(playConfig))!;
    final silent = await billing.purchase(offer: offers.monthly!, withTrial: false, obfuscatedAccountId: 'a');
    expect(silent.outcome, PlayPurchaseOutcome.failed);
    expect(platform.launched.length, 1);

    platform.owned = [playPurchase(PurchaseStatus.restored, token: 'owned-from-first')];
    final retry = await billing.purchase(offer: offers.yearly!, withTrial: false, obfuscatedAccountId: 'a');
    expect(retry.outcome, PlayPurchaseOutcome.failed);
    expect(platform.launched.length, 1);
    expect(server.received, ['omi_pro:owned-from-first']);
    expect(granted, 1);
  });

  test('a delayed purchase predating a later checkout does not settle the later sheet', () async {
    var clockMs = 1000;
    var granted = 0;
    billing = PlayBilling(
      platform: () => platform,
      verify: server.call,
      store: store,
      purchaseTimeout: const Duration(milliseconds: 50),
      now: () => DateTime.fromMillisecondsSinceEpoch(clockMs),
    );
    billing.startListening(obfuscatedAccountId: 'a', onSubscriptionGranted: () => granted++);
    final offers = (await billing.loadOffers(playConfig))!;
    final silent = await billing.purchase(offer: offers.monthly!, withTrial: false, obfuscatedAccountId: 'a');
    expect(silent.outcome, PlayPurchaseOutcome.failed);

    // Clear the timeout guard via cancel, then launch a new checkout and deliver an older-timestamped purchase.
    platform.controller.add([playPurchase(PurchaseStatus.canceled)]);
    await Future<void>.delayed(Duration.zero);

    clockMs = 5000;
    final launched = Completer<void>();
    final second = billing.purchase(
      offer: offers.yearly!,
      withTrial: false,
      obfuscatedAccountId: 'a',
      onLaunched: launched.complete,
    );
    await launched.future;
    platform.controller.add([playPurchase(PurchaseStatus.purchased, token: 'stale-first', transactionDate: '1500')]);
    await Future<void>.delayed(Duration.zero);
    await Future<void>.delayed(Duration.zero);
    expect(server.received, ['omi_pro:stale-first']);
    expect(granted, 1);
    expect(billing.busy, isTrue);

    platform.controller.add([playPurchase(PurchaseStatus.purchased, token: 'fresh-second', transactionDate: '5100')]);
    expect((await second).outcome, PlayPurchaseOutcome.purchased);
    expect(server.received, ['omi_pro:stale-first', 'omi_pro:fresh-second']);
  });

  test('the timeout does not cut off a server confirmation already under way', () async {
    billing = PlayBilling(
        platform: () => platform,
        verify: (token, product) async {
          await Future<void>.delayed(const Duration(milliseconds: 40));
          return server.call(token, product);
        },
        store: store,
        purchaseTimeout: const Duration(milliseconds: 10));
    final offers = (await billing.loadOffers(playConfig))!;
    platform.onLaunch = [playPurchase(PurchaseStatus.purchased)];
    final result = await billing.purchase(offer: offers.monthly!, withTrial: false, obfuscatedAccountId: 'a');
    expect(result.outcome, PlayPurchaseOutcome.purchased);
  });

  test('a purchase stream error fails the open purchase and clears it', () async {
    final offers = (await billing.loadOffers(playConfig))!;
    final result = billing.purchase(offer: offers.monthly!, withTrial: false, obfuscatedAccountId: 'a');
    platform.controller.addError(StateError('stream'));
    expect((await result).outcome, PlayPurchaseOutcome.failed);
    expect(billing.busy, isFalse);
  });

  test('manage subscription opens Play subscription center for omi_pro', () {
    expect(
      playManageSubscriptionUri('omi_pro').toString(),
      'https://play.google.com/store/account/subscriptions?sku=omi_pro&package=com.friend.ios',
    );
  });
}

class _BrokenTokenStore implements PlayPendingTokenStore {
  @override
  Future<List<Map<String, String>>> read() async => throw StateError('store unavailable');

  @override
  Future<void> write(List<Map<String, String>> value) async => throw StateError('store unavailable');
}

/// Stores the token, then fails every later write.
class _FailingCleanupStore extends MemoryTokenStore {
  var _writes = 0;

  @override
  Future<void> write(List<Map<String, String>> value) async {
    if (++_writes > 1) throw StateError('store unavailable');
    await super.write(value);
  }
}

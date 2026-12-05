import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/new_owner_offer.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/home/widgets/new_owner_offer_row.dart';
import 'package:omi/pages/paywall/new_owner_offer_sheet.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/billing_price.dart';

import '../support/surface_render.dart';

// A free reader who closes the trial paywall without buying is offered the first year of Pro at a
// one-time new-owner price, once, after the page has fully closed, with the server's date. The page
// itself closes exactly as before.

const _offer = PaywallOffer(
  tierId: 'unlimited_v2',
  monthly: PaywallPrice(priceId: 'price_month', interval: 'month', amountMinor: 2999, currency: 'usd'),
  yearly: PaywallPrice(priceId: 'price_year', interval: 'year', amountMinor: 26991, currency: 'usd'),
);

final _now = DateTime(2026, 12, 2, 10);
final _expires = DateTime(2026, 12, 9, 10);

NewOwnerOffer _newOwner(NewOwnerOfferState state, {DateTime? expiresAt}) => NewOwnerOffer(
      state: state,
      expiresAt: expiresAt,
      regularAmountMinor: 26991,
      offerAmountMinor: 19900,
      currency: 'usd',
      promotionCode: 'new_owner_offer',
      priceId: 'price_year',
    );

UserSubscriptionResponse _free({int used = 0}) => UserSubscriptionResponse(
      trialEligible: true,
      subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: used,
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      showSubscriptionUi: true,
    );

class _Usage extends UsageProvider {
  _Usage({int used = 0}) {
    debugSetSubscription(_free(used: used));
  }
}

class _Run {
  Object? closed = 'still open';
  Object? after = 'not asked';
  final checkouts = <NewOwnerOffer>[];
  int starts = 0;
}

/// An opener like Settings: pushes the trial page, then asks for the offer once it has closed.
Future<_Run> _open(
  WidgetTester tester, {
  NewOwnerOffer? newOwner,
  NewOwnerOffer? started,
  PaywallCheckoutOutcome outcome = PaywallCheckoutOutcome.purchased,
}) async {
  final run = _Run();
  await tester.pumpWidget(
    ChangeNotifierProvider<UsageProvider>.value(
      value: _Usage(),
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Builder(
          builder: (context) => Scaffold(
            body: TextButton(
              onPressed: () async {
                run.closed = await Navigator.of(context).push(
                  MaterialPageRoute<bool>(
                    builder: (_) => TrialPaywallPage(source: 'settings', offer: _offer, now: _now),
                  ),
                );
                if (run.closed == true || !context.mounted) return;
                run.after = await NewOwnerCloseOffer.showAfterClose(
                  context,
                  source: 'settings',
                  offer: newOwner,
                  now: () => _now,
                  start: () async {
                    run.starts++;
                    return started;
                  },
                  checkout: (_, offer) async {
                    run.checkouts.add(offer);
                    return outcome;
                  },
                );
              },
              child: const Text('open'),
            ),
          ),
        ),
      ),
    ),
  );
  await tester.tap(find.text('open'));
  await tester.pumpAndSettle();
  return run;
}

Future<void> _close(WidgetTester tester) async {
  await tester.tap(find.byKey(const Key('trial_paywall_close')));
  await tester.pumpAndSettle();
}

void main() {
  setUpAll(loadSurfaceRenderFonts);

  group('Home row', () {
    Future<({List<NewOwnerOffer> opened, List<int> answered})> pumpRow(
      WidgetTester tester, {
      Brightness brightness = Brightness.dark,
    }) async {
      final opened = <NewOwnerOffer>[];
      final answered = <int>[];
      OmiColors.active = OmiColors.forBrightness(brightness);
      addTearDown(() => OmiColors.active = OmiColors.forBrightness(Brightness.dark));
      await tester.pumpWidget(
        ChangeNotifierProvider<UsageProvider>.value(
          value: _Usage(used: 18000),
          child: MaterialApp(
            theme: buildOmiTheme(brightness: brightness),
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: Scaffold(
              body: ListView(
                children: [
                  NewOwnerOfferRow(
                    reminder: NewOwnerReminder.lastDay,
                    offer: _newOwner(NewOwnerOfferState.open, expiresAt: _expires),
                    freeMinutes: 300,
                    onAnswered: () => answered.add(1),
                    openOffer: (_, offer) async => opened.add(offer),
                  ),
                ],
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      return (opened: opened, answered: answered);
    }

    final row = find.byKey(const ValueKey('new_owner_offer_row_lastDay'));

    testWidgets('an inverted row with the server price; tapping it opens the offer', (tester) async {
      tester.view.physicalSize = const Size(402, 300);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final run = await pumpRow(tester);
      expect(find.text('Last day for your new-owner price'), findsOneWidget);
      // The price is the server's offer amount, never a number in the app.
      expect(
          find.textContaining(formatBillingPrice(19900, 'usd').replaceFirst(RegExp(r'[.,]00$'), '')), findsOneWidget);
      expect(find.byType(OmiButton), findsNothing);
      await writeSurfaceRender(tester, 'home-row-new-owner-offer');
      await tester.tap(row);
      await tester.pumpAndSettle();
      expect(run.opened, hasLength(1));
      expect(run.answered, [1]);
    });

    testWidgets('swiping it away answers it without opening the offer', (tester) async {
      tester.view.physicalSize = const Size(402, 300);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final run = await pumpRow(tester, brightness: Brightness.light);
      await writeSurfaceRender(tester, 'home-row-new-owner-offer-light');
      await tester.drag(row, const Offset(-600, 0));
      await tester.pumpAndSettle();
      // Gone from the screen at once; Home drops the slot when the answer is saved.
      expect(find.text('Last day for your new-owner price'), findsNothing);
      expect(run.opened, isEmpty);
      expect(run.answered, [1]);
    });
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    NewOwnerReminders.resetSession();
  });

  testWidgets('the page closes first; then the offer rises over the screen underneath, with the server date',
      (tester) async {
    final run = await _open(
      tester,
      newOwner: _newOwner(NewOwnerOfferState.available),
      started: _newOwner(NewOwnerOfferState.open, expiresAt: _expires),
    );
    await _close(tester);

    expect(run.closed, isFalse, reason: 'the trial page closed exactly as before');
    expect(find.byType(TrialPaywallPage), findsNothing, reason: 'fully closed before the offer');
    expect(run.starts, 1);
    expect(find.byKey(const Key('new_owner_offer_title')), findsOneWidget);
    expect(find.textContaining(formatBillingPrice(19900, 'usd')), findsWidgets);
    expect(find.textContaining(formatBillingPrice(26991, 'usd')), findsWidgets);
    expect(find.textContaining('Dec\u00A09'), findsOneWidget, reason: 'the date never breaks across lines');
    expect(find.byKey(const Key('new_owner_offer_terms')), findsOneWidget);

    await tester.tap(find.byKey(const Key('new_owner_offer_decline')));
    await tester.pumpAndSettle();
    expect(run.after, isFalse);
    expect(run.checkouts, isEmpty);
  });

  testWidgets('accepting opens the yearly checkout with the offer', (tester) async {
    final open = _newOwner(NewOwnerOfferState.open, expiresAt: _expires);
    final run = await _open(tester, newOwner: _newOwner(NewOwnerOfferState.available), started: open);
    await _close(tester);
    await tester.tap(find.byKey(const Key('new_owner_offer_accept')));
    await tester.pumpAndSettle();

    expect(run.checkouts, [open]);
    expect(run.after, isTrue);
  });

  testWidgets('leaving checkout counts as not bought', (tester) async {
    final run = await _open(
      tester,
      newOwner: _newOwner(NewOwnerOfferState.available),
      started: _newOwner(NewOwnerOfferState.open, expiresAt: _expires),
      outcome: PaywallCheckoutOutcome.cancelled,
    );
    await _close(tester);
    await tester.tap(find.byKey(const Key('new_owner_offer_accept')));
    await tester.pumpAndSettle();
    expect(run.after, isFalse);
  });

  testWidgets('no offer from the server: nothing after the close', (tester) async {
    for (final newOwner in [_newOwner(NewOwnerOfferState.unavailable), _newOwner(NewOwnerOfferState.expired)]) {
      final run = await _open(tester, newOwner: newOwner, started: null);
      await _close(tester);
      expect(find.byKey(const Key('new_owner_offer_title')), findsNothing);
      expect(run.closed, isFalse);
      expect(run.after, isNull);
      expect(run.starts, 0);
    }
  });

  testWidgets('a window that could not be opened is never shown', (tester) async {
    final run = await _open(tester, newOwner: _newOwner(NewOwnerOfferState.available), started: null);
    await _close(tester);
    expect(run.starts, 1);
    expect(find.byKey(const Key('new_owner_offer_title')), findsNothing);
    expect(run.after, isNull);
  });

  group('Home reminders', () {
    test('used-up minutes bring it back while the window is open', () {
      final usage = _Usage(used: 18000)..debugSetNewOwnerOffer(_newOwner(NewOwnerOfferState.open, expiresAt: _expires));
      expect(NewOwnerReminders.due(usage, _now), NewOwnerReminder.minutesUsed);
      final light = _Usage(used: 600)..debugSetNewOwnerOffer(_newOwner(NewOwnerOfferState.open, expiresAt: _expires));
      expect(NewOwnerReminders.due(light, _now), isNull);
    });

    test('the last day wins, and nothing shows after the window', () {
      final usage = _Usage(used: 600)..debugSetNewOwnerOffer(_newOwner(NewOwnerOfferState.open, expiresAt: _expires));
      expect(NewOwnerReminders.due(usage, _expires.subtract(const Duration(hours: 3))), NewOwnerReminder.lastDay);
      expect(NewOwnerReminders.due(usage, _expires.add(const Duration(minutes: 1))), isNull);
    });

    test('each moment shows once per window', () async {
      final offer = _newOwner(NewOwnerOfferState.open, expiresAt: _expires);
      final usage = _Usage(used: 18000)..debugSetNewOwnerOffer(offer);
      await NewOwnerReminders.answer(offer, NewOwnerReminder.minutesUsed);
      expect(NewOwnerReminders.due(usage, _now), isNull);
      expect(NewOwnerReminders.due(usage, _expires.subtract(const Duration(hours: 2))), NewOwnerReminder.lastDay);
    });
  });
}

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

// The trial paywall's proof block: two testimonials Omi publishes under a real name on
// https://www.omi.me/products/omi, word for word, between the feature list and the plan cards. No rating,
// no count, no urgency. The pinned price line, button and legal links do not move.

const _offer = PaywallOffer(
  tierId: 'unlimited',
  monthly: PaywallPrice(priceId: 'm', interval: 'month', amountMinor: 2999, currency: 'usd'),
  yearly: PaywallPrice(priceId: 'y', interval: 'year', amountMinor: 26991, currency: 'usd'),
);

/// The published words, as read from the live page on 2026-12-02.
const _published = [
  (quote: 'Improves memory, ideas, and more.', by: 'Nathan Sudds, Founder'),
  (quote: 'My AI clone helps with everything.', by: 'Ansh Chopra, Founder'),
];

/// iPhone 17 Pro in points, with its safe areas.
const _phone = Size(402, 874);

class _Usage extends UsageProvider {
  @override
  UserSubscriptionResponse get subscription => UserSubscriptionResponse(
        trialEligible: true,
        subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
        transcriptionSecondsUsed: 0,
        transcriptionSecondsLimit: 18000,
        wordsTranscribedUsed: 0,
        wordsTranscribedLimit: 0,
        insightsGainedUsed: 0,
        insightsGainedLimit: 0,
        showSubscriptionUi: true,
      );
}

class _Auth extends AuthenticationProvider {
  _Auth() : super(initializeListeners: false);
}

class _Events implements AnalyticsAdapter {
  final events = <(String, Map<String, Object>)>[];

  /// Each proof event as (name, its `quotes` property).
  List<(String, Object?)> get proof => [
        for (final (name, properties) in events)
          if (name == 'Paywall Proof Shown') (name, properties['quotes']),
      ];

  @override
  bool get isInitialized => true;
  @override
  Future<void> init() async {}
  @override
  void identify({required String userId, Map<String, Object>? userProperties}) {}
  @override
  void alias({required String newUserId}) {}
  @override
  void track({required String eventName, Map<String, Object>? properties}) =>
      events.add((eventName, properties ?? const {}));
  @override
  void setInteractionContext({String? screenName, required String target}) {}
  @override
  void registerSuperProperties(Map<String, Object> properties) {}
  @override
  void enable() {}
  @override
  void disable() {}
  @override
  void reset() {}
}

Future<void> _pump(WidgetTester tester, {Size size = _phone, double textScale = 1, Locale? locale}) async {
  tester.view.physicalSize = size * 3;
  tester.view.devicePixelRatio = 3;
  tester.view.padding = const FakeViewPadding(top: 62 * 3, bottom: 34 * 3);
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
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)),
          child: child!,
        ),
        home: TrialPaywallPage(
          source: 'onboarding',
          offer: _offer,
          now: DateTime(2026, 12, 2),
          checkout: (_, __, ___) async => PaywallCheckoutOutcome.failed,
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

final _proof = find.byKey(const Key('trial_paywall_proof'));
final _page = find.byWidgetPredicate((w) => w is Scrollable && w.axisDirection == AxisDirection.down);

Future<void> _scrollTo(WidgetTester tester, Finder target) async {
  await tester.scrollUntilVisible(target, 120, scrollable: _page.first);
  await tester.pumpAndSettle();
}

/// Every string drawn inside the proof block.
List<String> _proofTexts(WidgetTester tester) => [
      for (final text in tester.widgetList<Text>(find.descendant(of: _proof, matching: find.byType(Text))))
        text.data ?? text.textSpan!.toPlainText(),
    ];

void main() {
  late _Events analytics;

  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    analytics = _Events();
    AnalyticsManager.configure(analytics);
    await AnalyticsManager.init();
  });

  tearDown(AnalyticsManager.resetForTesting);

  Future<List<(String, Object?)>> proofEvents(WidgetTester tester) async {
    await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
    return analytics.proof;
  }

  testWidgets('two published testimonials, word for word, sit between the feature list and the plan cards',
      (tester) async {
    await _pump(tester);
    await _scrollTo(tester, _proof);
    expect(tester.takeException(), isNull);

    final texts = _proofTexts(tester);
    expect(texts, [
      'What people say',
      '“${_published[0].quote}”',
      _published[0].by,
      '“${_published[1].quote}”',
      _published[1].by,
    ]);

    await _scrollTo(tester, find.byKey(const Key('trial_paywall_yearly')));
    final proof = tester.getRect(_proof);
    final features = tester.getRect(find.text('Unlimited Ask Omi'));
    final plans = tester.getRect(find.byKey(const Key('trial_paywall_yearly')));
    expect(proof.top, greaterThanOrEqualTo(features.bottom), reason: 'under the feature list');
    expect(proof.bottom, lessThanOrEqualTo(plans.top), reason: 'above the plan cards');
  });

  testWidgets('the block carries no rating, count, star or urgency: only the label, the quotes and who said them',
      (tester) async {
    await _pump(tester);
    await _scrollTo(tester, _proof);
    final texts = _proofTexts(tester).join('\n');
    expect(RegExp(r'\d').allMatches(texts), isEmpty, reason: 'no number of any kind');
    expect(texts, isNot(contains('★')));
    expect(texts, isNot(contains('300,000')));
    expect(find.descendant(of: _proof, matching: find.byType(Icon)), findsNothing);
    expect(find.descendant(of: _proof, matching: find.byType(PageView)), findsNothing, reason: 'no carousel');
  });

  for (final locale in const [Locale('de'), Locale('ja'), Locale('ar')]) {
    testWidgets('${locale.languageCode}: the label is translated, the quotes stay as published and read left to right',
        (tester) async {
      await _pump(tester, locale: locale);
      await _scrollTo(tester, _proof);
      expect(tester.takeException(), isNull);
      final texts = _proofTexts(tester);
      expect(texts.first, isNot('What people say'));
      expect(texts.first, isNotEmpty);
      expect(texts.sublist(1), [
        '“${_published[0].quote}”',
        _published[0].by,
        '“${_published[1].quote}”',
        _published[1].by,
      ]);
      for (final published in _published) {
        for (final line in ['“${published.quote}”', published.by]) {
          expect(tester.widget<Text>(find.text(line)).textDirection, TextDirection.ltr, reason: line);
        }
      }
    });
  }

  testWidgets('Paywall Proof Shown is sent once, when the quotes are on screen, not when the paywall opens',
      (tester) async {
    await _pump(tester);
    await tester.pump(const Duration(milliseconds: 50));
    expect(await proofEvents(tester), isEmpty, reason: 'the block is below the first screen');

    await _scrollTo(tester, find.byKey(const Key('trial_paywall_yearly')));
    await tester.pump(const Duration(milliseconds: 50));
    expect(await proofEvents(tester), [('Paywall Proof Shown', 2)]);

    await tester.drag(_page.first, const Offset(0, 900));
    await tester.pumpAndSettle();
    await _scrollTo(tester, find.byKey(const Key('trial_paywall_yearly')));
    await tester.pump(const Duration(milliseconds: 50));
    expect(await proofEvents(tester), hasLength(1), reason: 'once per paywall');
  });

  testWidgets('a jump straight past the quotes sends nothing: the block was never on screen', (tester) async {
    const small = Size(320, 568);
    ScrollPosition position() => tester.state<ScrollableState>(_page.first).position;

    // First paywall: find where the block sits in the page.
    await _pump(tester, size: small, textScale: 2);
    await _scrollTo(tester, _proof);
    final viewport = tester.getRect(_page.first);
    final block = tester.getRect(_proof);
    final blockOffset = position().pixels + block.top - viewport.top;
    await tester.pumpWidget(const SizedBox());
    await proofEvents(tester);
    analytics.events.clear();

    // A new paywall: a 17 pt sliver of the block at the bottom edge, then straight to what is under it.
    await _pump(tester, size: small, textScale: 2);
    position().jumpTo(blockOffset - viewport.height + 17);
    await tester.pumpAndSettle();
    expect(tester.getRect(_proof).top, moreOrLessEquals(viewport.bottom - 17, epsilon: 1));
    expect(await proofEvents(tester), isEmpty, reason: 'a sliver is not the block on screen');

    final below = blockOffset + block.height + 300;
    expect(below, lessThan(position().maxScrollExtent), reason: 'the page goes on under the block');
    position().jumpTo(below);
    await tester.pumpAndSettle();
    position().jumpTo(below + 40);
    await tester.pumpAndSettle();
    expect(_proof.hitTestable(), findsNothing);
    expect(await proofEvents(tester), isEmpty, reason: 'the reader never saw the quotes');

    // Scrolling back up to it counts, once.
    position().jumpTo(blockOffset);
    await tester.pumpAndSettle();
    expect(await proofEvents(tester), [('Paywall Proof Shown', 1)]);
  });

  testWidgets('at accessibility text sizes one quote is shown, and the signal says so', (tester) async {
    await _pump(tester, textScale: 2);
    await _scrollTo(tester, _proof);
    expect(tester.takeException(), isNull);
    expect(_proofTexts(tester), ['What people say', '\u201c${_published[0].quote}\u201d', _published[0].by]);
    await _scrollTo(tester, find.byKey(const Key('trial_paywall_monthly')));
    await tester.pump(const Duration(milliseconds: 50));
    expect(await proofEvents(tester), [('Paywall Proof Shown', 1)]);
  });

  for (final (name, size, scale) in const [
    ('iPhone 17 Pro, default text', _phone, 1.0),
    ('iPhone 17 Pro, largest text', _phone, 2.0),
    ('320x568, largest text', Size(320, 568), 2.0),
  ]) {
    testWidgets('$name: the price line, the button and the legal links keep the first screen, both plans',
        (tester) async {
      await _pump(tester, size: size, textScale: scale);
      expect(tester.takeException(), isNull);
      void firstScreen(String plan) {
        for (final key in const [
          'trial_paywall_price_terms',
          'trial_paywall_cta',
          'trial_paywall_terms',
          'trial_paywall_privacy',
        ]) {
          final rect = tester.getRect(find.byKey(Key(key)));
          expect(rect.top, greaterThanOrEqualTo(0), reason: '$plan $key top');
          expect(rect.bottom, lessThanOrEqualTo(size.height), reason: '$plan $key bottom');
        }
      }

      firstScreen('yearly');
      final before = tester.getRect(find.byKey(const Key('trial_paywall_cta')));
      await _scrollTo(tester, _proof);
      expect(tester.takeException(), isNull, reason: 'the block lays out at this size');
      expect(tester.getRect(find.byKey(const Key('trial_paywall_cta'))), before, reason: 'the button is pinned');
      await _scrollTo(tester, find.byKey(const Key('trial_paywall_monthly')));
      await tester.tap(find.byKey(const Key('trial_paywall_monthly')));
      await tester.pumpAndSettle();
      firstScreen('monthly');
    });
  }
}

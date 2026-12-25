import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/gen/payments_wire.g.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/widgets/app_subscriptions_section.dart';
import 'package:omi/ui/ui.dart';

GeneratedPaidAppSubscription row(String id, {bool ends = false}) => GeneratedPaidAppSubscription(
      appId: id,
      name: id == 'a' ? 'Sleep Coach' : 'Meeting Notes',
      amount: id == 'a' ? 100 : 500,
      currency: 'usd',
      interval: 'month',
      currentPeriodEnd: DateTime(2027, 1, 12).millisecondsSinceEpoch ~/ 1000,
      ends: ends,
    );

/// The confirmation toast keeps its own clock, so pumpAndSettle never returns while it shows.
Future<void> settle(WidgetTester tester) async {
  for (var i = 0; i < 12; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

void main() {
  Future<void> pump(WidgetTester tester, AppSubscriptionsSection section) async {
    await tester.pumpWidget(MaterialApp(
      theme: ThemeData.dark(),
      localizationsDelegates: const [
        AppLocalizations.delegate,
        GlobalMaterialLocalizations.delegate,
        GlobalWidgetsLocalizations.delegate,
        GlobalCupertinoLocalizations.delegate,
      ],
      supportedLocales: const [Locale('en')],
      home: Scaffold(
        backgroundColor: OmiColors.surface0,
        body: Padding(padding: const EdgeInsets.all(OmiSpacing.md), child: section),
      ),
    ));
    await settle(tester);
  }

  testWidgets('nothing shows without a subscription or when the read failed', (tester) async {
    await pump(tester, AppSubscriptionsSection(key: UniqueKey(), load: () async => []));
    expect(find.byType(OmiButton), findsNothing);
    await pump(tester, AppSubscriptionsSection(key: UniqueKey(), load: () async => null));
    expect(find.byType(OmiButton), findsNothing);
  });

  testWidgets('a subscription is shown with its price, cancelled after a question, and then shows its end',
      (tester) async {
    var ends = false;
    final cancelled = <String>[];
    await pump(
      tester,
      AppSubscriptionsSection(
        load: () async => [row('a', ends: ends), row('b', ends: true)],
        cancel: (id) async {
          cancelled.add(id);
          ends = true;
          return {'status': 'success', 'cancel_at_period_end': true};
        },
      ),
    );
    expect(find.text('Sleep Coach'), findsOneWidget);
    expect(find.textContaining('1.00'), findsOneWidget);
    expect(find.byType(OmiButton), findsOneWidget);

    await tester.tap(find.byType(OmiButton));
    await settle(tester);
    expect(cancelled, isEmpty);
    await tester.tap(find.text('Cancel Subscription').last);
    await settle(tester);
    expect(cancelled, ['a']);
    expect(find.byType(OmiButton), findsNothing);
    expect(find.textContaining('Ends'), findsNWidgets(2));
    await tester.pump(const Duration(seconds: 10));
  });

  testWidgets('a cancellation that is not confirmed keeps the button', (tester) async {
    await pump(tester, AppSubscriptionsSection(load: () async => [row('a')], cancel: (_) async => null));
    await tester.tap(find.byType(OmiButton));
    await settle(tester);
    await tester.tap(find.text('Cancel Subscription').last);
    await settle(tester);
    expect(find.text('Failed to cancel subscription. Please try again.'), findsOneWidget);
    expect(find.byKey(const Key('app_subscription_a')), findsOneWidget);
    expect(tester.widget<OmiButton>(find.byType(OmiButton)).isLoading, isFalse);
    await tester.pump(const Duration(seconds: 10));
  });
}

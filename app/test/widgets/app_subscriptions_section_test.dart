import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/payments_wire.g.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/user_usage.dart';
import 'package:omi/pages/settings/usage_page.dart';
import 'package:omi/pages/settings/widgets/app_subscriptions_section.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:provider/provider.dart';

typedef Rows = List<GeneratedPaidAppSubscription>;

const failure = ApiFailure<Rows>(ApiProblem(ApiProblemKind.server, statusCode: 503));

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
  setUp(() => Env.overrideApiBaseUrl('http://127.0.0.1/'));
  tearDown(Env.clearApiBaseUrlOverrideForTesting);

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

  testWidgets('nothing shows without a subscription or on a server without this list', (tester) async {
    const old = ApiFailure<Rows>(ApiProblem(ApiProblemKind.notFound, statusCode: 404));
    for (final ApiResult<Rows> result in [const ApiSuccess<Rows>([]), old]) {
      await pump(tester, AppSubscriptionsSection(key: UniqueKey(), load: () async => result));
      expect(find.byType(OmiButton), findsNothing);
      expect(find.byType(Text), findsNothing);
    }
  });

  testWidgets('a failed read says so and can be tried again', (tester) async {
    ApiResult<Rows> answer = failure;
    await pump(tester, AppSubscriptionsSection(load: () async => answer));
    expect(find.text("Couldn't load your app subscriptions."), findsOneWidget);
    answer = ApiSuccess([row('a')]);
    await tester.tap(find.text('Try Again'));
    await settle(tester);
    expect(find.text("Couldn't load your app subscriptions."), findsNothing);
    expect(find.text('Sleep Coach'), findsOneWidget);
  });

  test('the request keeps a failure apart from an empty list', () async {
    Future<ApiResult<Rows>> answer(int status, Object body) => getPaidAppSubscriptions(send: (request) async {
          expect(request.method, 'GET');
          expect(request.url, 'http://127.0.0.1/v1/app-subscriptions');
          return http.Response(jsonEncode(body), status);
        });
    expect((await answer(200, {'subscriptions': []}) as ApiSuccess<Rows>).data, isEmpty);
    final one = await answer(200, {
      'subscriptions': [row('a').toJson()],
    });
    expect((one as ApiSuccess<Rows>).data.single.name, 'Sleep Coach');
    expect((await answer(503, {'detail': 'x'}) as ApiFailure<Rows>).problem.kind, ApiProblemKind.server);
    expect((await answer(404, {'detail': 'x'}) as ApiFailure<Rows>).problem.kind, ApiProblemKind.notFound);
  });

  testWidgets('a subscription is shown with its price, cancelled after a question, and then shows its end',
      (tester) async {
    final cancelled = <String>[];
    var reads = 0;
    await pump(
      tester,
      AppSubscriptionsSection(
        // The list lags: it would still show the subscription as going on.
        load: () async {
          reads++;
          return ApiSuccess([row('a'), row('b', ends: true)]);
        },
        cancel: (id) async {
          cancelled.add(id);
          return {
            'status': 'success',
            'cancel_at_period_end': true,
            'current_period_end': DateTime(2027, 2, 3).millisecondsSinceEpoch ~/ 1000,
          };
        },
      ),
    );
    expect(find.text('App Subscriptions'), findsOneWidget);
    expect(find.text('Sleep Coach'), findsOneWidget);
    expect(find.textContaining('1.00'), findsOneWidget);
    expect(find.byType(OmiButton), findsOneWidget);

    await tester.tap(find.byType(OmiButton));
    await settle(tester);
    expect(cancelled, isEmpty);
    // The question speaks about billing only: the app may be gone already.
    expect(find.textContaining('access'), findsNothing);
    expect(find.text('Ends Jan 12, 2027'), findsNWidgets(2));
    await tester.tap(find.text('Cancel Subscription').last);
    await settle(tester);
    expect(cancelled, ['a']);
    expect(find.byType(OmiButton), findsNothing);
    expect(find.text('Cancelled'), findsOneWidget);
    expect(find.textContaining('access'), findsNothing);
    expect(find.textContaining('remain active'), findsNothing);
    expect(find.text('Ends Jan 12, 2027'), findsOneWidget);
    expect(find.text('Ends Feb 3, 2027'), findsOneWidget);
    expect(reads, 1);
    await tester.pump(const Duration(seconds: 10));
  });

  testWidgets('a subscription that had ended already leaves the list', (tester) async {
    await pump(
      tester,
      AppSubscriptionsSection(
        load: () async => ApiSuccess([row('a')]),
        cancel: (_) async => {'status': 'success', 'cancel_at_period_end': false},
      ),
    );
    await tester.tap(find.byType(OmiButton));
    await settle(tester);
    await tester.tap(find.text('Cancel Subscription').last);
    await settle(tester);
    expect(find.text('Sleep Coach'), findsNothing);
    await tester.pump(const Duration(seconds: 10));
  });

  testWidgets('a cancellation that is not confirmed keeps the button, also when the list fails next', (tester) async {
    var reads = 0;
    await pump(
      tester,
      AppSubscriptionsSection(
        load: () async => reads++ == 0 ? ApiSuccess([row('a')]) : failure,
        cancel: (_) async => null,
      ),
    );
    await tester.tap(find.byType(OmiButton));
    await settle(tester);
    await tester.tap(find.text('Cancel Subscription').last);
    await settle(tester);
    expect(find.text("We couldn't confirm this. Please try again."), findsOneWidget);
    final kept = find.descendant(of: find.byKey(const Key('app_subscription_a')), matching: find.byType(OmiButton));
    expect(tester.widget<OmiButton>(kept).isLoading, isFalse);
    expect(find.text("Couldn't load your app subscriptions."), findsOneWidget);
    await tester.pump(const Duration(seconds: 10));
  });

  testWidgets('one app has one confirmation for all currencies and keeps both dates', (tester) async {
    final usd = row('a');
    final eur = GeneratedPaidAppSubscription.fromJson({
      ...usd.toJson(),
      'currency': 'eur',
      'amount': 90,
      'current_period_end': usd.currentPeriodEnd! + 86400,
    });
    final cancelled = <String>[];
    await pump(
        tester,
        AppSubscriptionsSection(
          load: () async => ApiSuccess([
            for (final item in [usd, eur])
              GeneratedPaidAppSubscription.fromJson({...item.toJson(), 'ends': cancelled.isNotEmpty})
          ]),
          cancel: (id) async {
            cancelled.add(id);
            return {'status': 'success', 'cancel_at_period_end': true, 'current_period_end': eur.currentPeriodEnd};
          },
        ));
    expect(tester.takeException(), isNull);
    expect(find.text('Sleep Coach'), findsOneWidget);
    expect(find.textContaining('1.00'), findsOneWidget);
    expect(find.textContaining('0.90'), findsOneWidget);
    await tester.tap(find.byType(OmiButton));
    await settle(tester);
    expect(find.text('Cancel all subscriptions for Sleep Coach?'), findsOneWidget);
    expect(find.textContaining('Ends Jan 12, 2027'), findsOneWidget);
    expect(find.textContaining('Ends Jan 13, 2027'), findsOneWidget);
    expect(cancelled, isEmpty);
    await tester.tap(find.text('Cancel Subscription').last);
    await settle(tester);
    expect(cancelled, ['a']);
    expect(find.byType(OmiButton), findsNothing);
    expect(find.textContaining('1.00 · Ends Jan 12, 2027'), findsOneWidget);
    expect(find.textContaining('0.90 · Ends Jan 13, 2027'), findsOneWidget);
    await tester.pump(const Duration(seconds: 10));
  });

  testWidgets('an empty 200 refreshes the list and releases every button', (tester) async {
    var reads = 0;
    final response = Completer<Map<String, dynamic>>();
    await pump(
        tester,
        AppSubscriptionsSection(
          load: () async {
            reads++;
            return ApiSuccess([row('a'), row('b')]);
          },
          cancel: (_) async => GeneratedAppSubscriptionCancelResponse.fromJson(await response.future).toJson(),
        ));
    await tester.tap(find.byType(OmiButton).first);
    await settle(tester);
    await tester.tap(find.text('Cancel Subscription').last);
    await settle(tester);
    Iterable<OmiButton> buttons() => tester.widgetList<OmiButton>(find.byType(OmiButton));
    expect(buttons().first.isLoading, isTrue);
    expect(buttons().every((b) => b.onPressed == null), isTrue);
    response.complete({});
    await settle(tester);
    expect(tester.takeException(), isNull);
    expect(reads, 2);
    expect(find.text("We couldn't confirm this. Please try again."), findsOneWidget);
    expect(buttons(), hasLength(2));
    expect(buttons().every((b) => !b.isLoading && b.onPressed != null), isTrue);
    await tester.pump(const Duration(seconds: 10));
  });

  Future<void> confirm(WidgetTester tester) async {
    await tester.tap(find.text('Cancel Subscription').first);
    await settle(tester);
    await tester.tap(find.text('Cancel Subscription').last);
    await settle(tester);
  }

  testWidgets('equal names and prices identify the same target in card and question', (tester) async {
    final cancelled = <String>[];
    await pump(
        tester,
        AppSubscriptionsSection(
            load: () async => ApiSuccess([
                  for (final id in ['one', 'two'])
                    GeneratedPaidAppSubscription.fromJson(
                        {...row('a').toJson(), 'app_id': id, 'name': 'App subscription'}),
                ]),
            cancel: (id) async {
              cancelled.add(id);
              return {'status': 'success', 'cancel_at_period_end': true};
            }));
    for (final id in ['one', 'two']) {
      expect(find.text('App subscription · $id'), findsOneWidget);
      await tester.tap(find.descendant(of: find.byKey(Key('app_subscription_$id')), matching: find.byType(OmiButton)));
      await settle(tester);
      expect(find.text('Cancel all subscriptions for App subscription · $id?'), findsOneWidget);
      await tester.tap(find.text(id == 'one' ? 'Keep Subscription' : 'Cancel Subscription').last);
      await settle(tester);
    }
    expect(cancelled, ['two']);
    await tester.pump(const Duration(seconds: 10));
  });

  testWidgets('only the renewing purchase contributes a monthly price', (tester) async {
    final paid = row('a');
    await pump(
        tester,
        AppSubscriptionsSection(
            load: () async => ApiSuccess([
                  paid,
                  GeneratedPaidAppSubscription.fromJson(
                      {...paid.toJson(), 'ends': true, 'current_period_end': paid.currentPeriodEnd! + 86400}),
                ])));
    expect(find.textContaining('1.00 / month'), findsOneWidget);
    expect(find.textContaining('1.00 · Ends Jan 13, 2027'), findsOneWidget);
    expect(find.byType(OmiButton), findsOneWidget);
  });

  testWidgets('draft renewal never promises a month from the legacy cancellation reply', (tester) async {
    final draft = GeneratedPaidAppSubscription.fromJson({...row('a').toJson(), 'current_period_end': null});
    await pump(
        tester,
        AppSubscriptionsSection(
            load: () async => ApiSuccess([draft]),
            cancel: (_) async => {
                  'status': 'success',
                  'cancel_at_period_end': true,
                  'current_period_end': 1900000000,
                }));
    await tester.tap(find.byType(OmiButton));
    await settle(tester);
    expect(find.textContaining('Ends '), findsNothing);
    await tester.tap(find.text('Cancel Subscription').last);
    await settle(tester);
    expect(find.textContaining('Ends '), findsNothing);
    expect(find.textContaining('1.00 · Cancelled'), findsOneWidget);
    expect(find.byType(OmiButton), findsNothing);
    await tester.pump(const Duration(seconds: 10));
  });

  testWidgets('a stale retry cannot restore a confirmed cancellation button', (tester) async {
    var reads = 0, calls = 0;
    final stale = Completer<ApiResult<Rows>>();
    await pump(
        tester,
        AppSubscriptionsSection(
            load: () async {
              if (++reads == 1) return ApiSuccess([row('a')]);
              if (reads == 2) return failure;
              return stale.future;
            },
            cancel: (_) async => ++calls == 1 ? null : {'status': 'success', 'cancel_at_period_end': true}));
    await confirm(tester);
    await tester.pump(const Duration(seconds: 10));
    await settle(tester);
    await tester.tap(find.text('Try Again'));
    await settle(tester);
    await confirm(tester);
    stale.complete(ApiSuccess([row('a')]));
    await settle(tester);
    expect(reads, 3);
    expect(calls, 2);
    expect(find.textContaining('Ends '), findsNothing);
    expect(find.text('Cancel Subscription'), findsNothing);
    await tester.pump(const Duration(seconds: 10));
  });

  for (final response in [
    null,
    <String, dynamic>{'status': 'failed', 'cancel_at_period_end': true}
  ]) {
    testWidgets('unconfirmed reply $response and empty list keep the card', (tester) async {
      var reads = 0;
      await pump(
          tester,
          AppSubscriptionsSection(
              load: () async => ApiSuccess<Rows>(reads++ == 0 ? [row('a')] : []), cancel: (_) async => response));
      await confirm(tester);
      expect(find.text('Cancelled'), findsNothing);
      expect(find.text('Sleep Coach'), findsOneWidget);
      expect(find.text("We couldn't confirm this. Please try again."), findsOneWidget);
      expect(tester.widget<OmiButton>(find.byType(OmiButton)).onPressed, isNotNull);
      await tester.pump(const Duration(seconds: 10));
    });
  }

  testWidgets('lost cancellation reply followed by confirmed end shows success', (tester) async {
    var reads = 0;
    await pump(
        tester,
        AppSubscriptionsSection(
            load: () async => ApiSuccess([row('a', ends: reads++ > 0)]), cancel: (_) async => null));
    await confirm(tester);
    expect(find.text('Ends Jan 12, 2027'), findsOneWidget);
    expect(find.text('Cancelled'), findsOneWidget);
    expect(find.text("We couldn't confirm this. Please try again."), findsNothing);
    expect(find.byType(OmiButton), findsNothing);
    await tester.pump(const Duration(seconds: 10));
  });

  group('the plan page', () {
    final many = AppSubscriptionsSection(
      load: () async => ApiSuccess([
        for (var i = 0; i < 7; i++) GeneratedPaidAppSubscription.fromJson({...row('a').toJson(), 'app_id': 'app$i'})
      ]),
    );

    Future<void> pumpPage(WidgetTester tester, UsageProvider provider) async {
      await tester.pumpWidget(ChangeNotifierProvider.value(
        value: provider,
        child: MaterialApp(
          theme: ThemeData.dark(),
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: const [Locale('en')],
          home: UsagePage(debugSkipFetch: true, debugAppSubscriptions: many),
        ),
      ));
      await settle(tester);
    }

    Future<void> seesAll(WidgetTester tester) async {
      expect(tester.takeException(), isNull);
      final last = find.byKey(const Key('app_subscription_app6'), skipOffstage: false);
      await tester.scrollUntilVisible(last, 200, scrollable: find.byType(Scrollable).last);
      expect(find.byKey(const Key('app_subscription_app6')), findsOneWidget);
      expect(tester.takeException(), isNull);
    }

    testWidgets('shows many subscriptions without any usage', (tester) async {
      await pumpPage(tester, UsageProvider());
      await seesAll(tester);
    });

    testWidgets('shows them when the usage could not be read', (tester) async {
      final provider = UsageProvider(
        deviceTimeZone: () async => 'Asia/Tokyo',
        usageRequest: ({required String period, required String? timeZone}) async => throw Exception('down'),
      );
      await provider.fetchUsageStats(period: 'today');
      expect(provider.error, isNotNull);
      await pumpPage(tester, provider);
      expect(find.byType(OmiErrorState, skipOffstage: false), findsOneWidget);
      await seesAll(tester);
    });

    testWidgets('shows them above the usage', (tester) async {
      final provider = UsageProvider();
      provider.debugSetUsage(
        'today',
        UsageStats(
          transcriptionSeconds: 60,
          speechSeconds: 0,
          wordsTranscribed: 10,
          insightsGained: 1,
          memoriesCreated: 1,
        ),
        [],
      );
      await pumpPage(tester, provider);
      expect(find.byKey(const Key('app_subscription_app0'), skipOffstage: false), findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  });
}

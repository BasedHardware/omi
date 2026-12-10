// A paid Marketplace app on Android waits for the billing provider before it offers or refuses
// Subscribe: loading while the first subscription read is in flight, then Subscribe for a Stripe
// reader or "Not available on Android" for a Google Play-billed reader. Never the disabled label
// for a reader whose provider is not known yet.
import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
// The app preview's image cache uses this transitive plugin.
// ignore: depend_on_referenced_packages
import 'package:sqflite/sqflite.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/app.dart';
import 'package:omi/backend/schema/gen/payments_wire.g.dart' as wire;
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/user_usage.dart';
import 'package:omi/pages/apps/app_detail/app_detail.dart';
import 'package:omi/pages/apps/app_detail/widgets/app_preview_gallery.dart';
import 'package:omi/pages/apps/providers/add_app_provider.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/billing/play_billing.dart';
import 'package:omi/services/capture/transcription_allowance_cache.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import '../support/fake_play_billing.dart';
import '../support/surface_render.dart';
import '../support/test_browser.dart';

class _FakeAppProvider extends AppProvider {
  _FakeAppProvider(this.detail);

  final App detail;
  Future<App?> Function()? load;

  @override
  Future<App?> getAppDetails(String id) async => load == null ? detail : await load!();
}

App _app({
  bool enabled = false,
  bool external = false,
  bool paid = false,
  String? paymentLink,
  List<AuthStep> authSteps = const [],
  String? setupCompletedUrl,
}) {
  return App(
    id: 'app-1',
    name: 'Notes Sync',
    author: 'Omi',
    description: 'Syncs notes',
    image: '',
    capabilities: {'chat', if (external) 'external_integration'},
    status: 'approved',
    category: 'productivity',
    approved: true,
    ratingCount: 0,
    enabled: enabled,
    deleted: false,
    isPaid: paid,
    isUserPaid: false,
    paymentLink: paymentLink,
    externalIntegration:
        external ? ExternalIntegration(authSteps: authSteps, setupCompletedUrl: setupCompletedUrl) : null,
  );
}

final class _EnvFields implements EnvFields {
  const _EnvFields();

  @override
  String? get apiBaseUrl => 'http://127.0.0.1:9/';

  @override
  String? get googleClientId => null;

  @override
  String? get googleClientSecret => null;

  @override
  String? get intercomAppId => null;

  @override
  String? get intercomIOSApiKey => null;

  @override
  String? get intercomAndroidApiKey => null;

  @override
  String? get posthogApiKey => null;

  @override
  bool? get useAuthCustomToken => false;

  @override
  bool? get useWebAuth => false;
}

UserSubscriptionResponse _response({PlayBillingConfig? play, PlanType plan = PlanType.basic}) =>
    UserSubscriptionResponse(
      subscription: Subscription(
        plan: plan,
        status: SubscriptionStatus.active,
        stripeSubscriptionId: plan.isPaid ? 'sub_1' : null,
      ),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      playBilling: play,
    );

void main() {
  late TestBrowser browser;
  setUpAll(() async {
    await loadSurfaceRenderFonts();
    Env.init(const _EnvFields());
    PlatformManager.initializeForLocalHarness();
  });

  setUp(() async {
    browser = TestBrowser();
    browser.install();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    TranscriptionAllowanceCache.clear();
  });

  tearDown(() => browser.dispose());

  Future<Completer<UserSubscriptionResponse?>> pumpPaidApp(WidgetTester tester,
      {String? paymentLink = 'https://pay.example.com/app',
      bool userPaid = false,
      Future<Map<String, dynamic>?> Function(String)? loadSubscription,
      Future<Map<String, dynamic>?> Function(String)? cancelBilling}) async {
    final gate = Completer<UserSubscriptionResponse?>();
    final platform = FakePlayPlatform();
    final billing = PlayBilling(platform: () => platform, verify: FakePlayServer().call, store: MemoryTokenStore());
    addTearDown(billing.dispose);
    final usage = UsageProvider(subscriptionRequest: () => gate.future, playBilling: billing);
    addTearDown(usage.dispose);
    final app = _app(paid: true, paymentLink: paymentLink)..isUserPaid = userPaid;
    await tester.pumpWidget(
      MultiProvider(
        providers: [
          ChangeNotifierProvider<AppProvider>.value(value: _FakeAppProvider(app)),
          ChangeNotifierProvider<AddAppProvider>.value(value: AddAppProvider()),
          ChangeNotifierProvider<MessageProvider>.value(value: MessageProvider()),
          ChangeNotifierProvider<UsageProvider>.value(value: usage),
        ],
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: const [Locale('en')],
          home: AppDetailPage(
            app: app,
            preventAutoOpenHomePage: true,
            enableApp: (_) async => (false, ''),
            appDetailsLoader: (_) async => null,
            subscriptionLoader: loadSubscription ?? (_) async => null,
            cancelAppBilling: cancelBilling ?? (_) async => null,
          ),
        ),
      ),
    );
    await tester.pump();
    unawaited(usage.fetchSubscription());
    for (var i = 0; i < 5; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    return gate;
  }

  Future<void> settle(WidgetTester tester) async {
    for (var i = 0; i < 5; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
  }

  void mockAppDetailChannels(WidgetTester tester) {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    const pathProvider = MethodChannel('plugins.flutter.io/path_provider');
    messenger.setMockMethodCallHandler(pathProvider, (_) async => Directory.systemTemp.path);
    addTearDown(() => messenger.setMockMethodCallHandler(pathProvider, null));
    const sqlite = MethodChannel('com.tekartik.sqflite');
    databaseFactory = databaseFactorySqflitePlugin;
    messenger.setMockMethodCallHandler(sqlite, (call) async {
      return switch (call.method) {
        'getDatabasesPath' => Directory.systemTemp.path,
        'openDatabase' => {'id': 1},
        'query' => <Map<String, Object?>>[],
        _ => null,
      };
    });
    addTearDown(() {
      messenger.setMockMethodCallHandler(sqlite, null);
      databaseFactory = null;
    });
  }

  group('GeneratedAppSubscriptionResponse wire decoding (F1)', () {
    test('preserves omitted has_cancellable_subscription as null for older backends', () {
      final decoded = wire.GeneratedAppSubscriptionResponse.fromJson({
        'subscription': {'status': 'active', 'cancel_at_period_end': false},
      });
      expect(decoded.hasCancellableSubscription, isNull);
      expect(decoded.toJson()['has_cancellable_subscription'], isNull);
    });

    test('preserves explicit false and true has_cancellable_subscription values', () {
      final explicitFalse = wire.GeneratedAppSubscriptionResponse.fromJson({
        'has_cancellable_subscription': false,
        'subscription': {'status': 'active', 'cancel_at_period_end': false},
      });
      expect(explicitFalse.hasCancellableSubscription, isFalse);
      expect(explicitFalse.toJson()['has_cancellable_subscription'], isFalse);

      final explicitTrue = wire.GeneratedAppSubscriptionResponse.fromJson({
        'has_cancellable_subscription': true,
        'subscription': {'status': 'canceled', 'cancel_at_period_end': false},
      });
      expect(explicitTrue.hasCancellableSubscription, isTrue);
      expect(explicitTrue.toJson()['has_cancellable_subscription'], isTrue);
    });
  });

  testWidgets('omitted has_cancellable_subscription from older backend keeps Cancel visible for active subscription',
      (tester) async {
    mockAppDetailChannels(tester);
    final payload = wire.GeneratedAppSubscriptionResponse.fromJson({
      'subscription': {'status': 'active', 'cancel_at_period_end': false},
    }).toJson();
    final gate = await pumpPaidApp(
      tester,
      userPaid: true,
      loadSubscription: (_) async => payload,
    );
    gate.complete(_response());
    await settle(tester);
    final page = tester.element(find.byType(AppDetailPage));
    expect(find.text(AppLocalizations.of(page).cancelSubscriptionButton), findsOneWidget);
  }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

  testWidgets('explicit has_cancellable_subscription false hides Cancel even when subscription row looks active',
      (tester) async {
    mockAppDetailChannels(tester);
    final payload = wire.GeneratedAppSubscriptionResponse.fromJson({
      'has_cancellable_subscription': false,
      'subscription': {'status': 'active', 'cancel_at_period_end': false},
    }).toJson();
    final gate = await pumpPaidApp(
      tester,
      userPaid: true,
      loadSubscription: (_) async => payload,
    );
    gate.complete(_response());
    await settle(tester);
    final page = tester.element(find.byType(AppDetailPage));
    expect(find.text(AppLocalizations.of(page).cancelSubscriptionButton), findsNothing);
  }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

  testWidgets('post-cancel server read with has_cancellable_subscription true keeps Cancel visible for duplicate',
      (tester) async {
    mockAppDetailChannels(tester);
    final end = DateTime(2030, 11, 3);
    final endEpoch = end.millisecondsSinceEpoch ~/ 1000;
    var readCount = 0;
    final gate = await pumpPaidApp(
      tester,
      userPaid: true,
      loadSubscription: (_) async {
        readCount++;
        if (readCount == 1) {
          return wire.GeneratedAppSubscriptionResponse.fromJson({
            'has_cancellable_subscription': true,
            'subscription': {'status': 'active', 'cancel_at_period_end': false},
          }).toJson();
        }
        if (readCount == 2) {
          return wire.GeneratedAppSubscriptionResponse.fromJson({
            'has_cancellable_subscription': true,
            'subscription': {
              'status': 'active',
              'cancel_at_period_end': true,
              'current_period_end': endEpoch,
            },
          }).toJson();
        }
        return wire.GeneratedAppSubscriptionResponse.fromJson({
          'has_cancellable_subscription': false,
          'subscription': {
            'status': 'active',
            'cancel_at_period_end': true,
            'current_period_end': endEpoch,
          },
        }).toJson();
      },
      cancelBilling: (_) async => {
        'status': 'success',
        'cancel_at_period_end': true,
        'current_period_end': endEpoch,
      },
    );
    gate.complete(_response());
    await settle(tester);

    final page = tester.element(find.byType(AppDetailPage));
    final l10n = AppLocalizations.of(page);
    final cancel = find.text(l10n.cancelSubscriptionButton);
    expect(cancel, findsOneWidget);

    // First cancellation confirms one purchase, but post-cancel server read still reports another cancellable purchase.
    await tester.ensureVisible(cancel);
    await tester.tap(cancel);
    await settle(tester);
    await tester.tap(cancel.last);
    await settle(tester);
    await tester.pump(const Duration(seconds: 4));

    expect(cancel, findsOneWidget);
    expect(find.byType(AppDetailNotice), findsNothing);

    // Second cancellation confirms the remaining duplicate and post-cancel read reports none left.
    await tester.ensureVisible(cancel);
    await tester.tap(cancel);
    await settle(tester);
    await tester.tap(cancel.last);
    await settle(tester);
    await tester.pump(const Duration(seconds: 4));

    final date = MaterialLocalizations.of(page).formatMediumDate(end);
    expect(cancel, findsNothing);
    expect(
      find.descendant(
        of: find.byType(AppDetailNotice),
        matching: find.text(l10n.endsOnDate(date)),
      ),
      findsOneWidget,
    );
  }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

  testWidgets('latest terminal subscription keeps cancellation action for a duplicate purchase', (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    const pathProvider = MethodChannel('plugins.flutter.io/path_provider');
    messenger.setMockMethodCallHandler(pathProvider, (_) async => Directory.systemTemp.path);
    addTearDown(() => messenger.setMockMethodCallHandler(pathProvider, null));
    const sqlite = MethodChannel('com.tekartik.sqflite');
    databaseFactory = databaseFactorySqflitePlugin;
    messenger.setMockMethodCallHandler(sqlite, (call) async {
      return switch (call.method) {
        'getDatabasesPath' => Directory.systemTemp.path,
        'openDatabase' => {'id': 1},
        'query' => <Map<String, Object?>>[],
        _ => null,
      };
    });
    addTearDown(() {
      messenger.setMockMethodCallHandler(sqlite, null);
      databaseFactory = null;
    });

    final gate = await pumpPaidApp(
      tester,
      userPaid: true,
      loadSubscription: (_) async => {
        'has_cancellable_subscription': true,
        'subscription': {'status': 'canceled', 'cancel_at_period_end': false},
      },
    );
    gate.complete(_response());
    await settle(tester);
    final page = tester.element(find.byType(AppDetailPage));
    expect(find.text(AppLocalizations.of(page).cancelSubscriptionButton), findsOneWidget);
    await writeSurfaceRender(tester, '003-mobile-ios-app-detail-duplicate-cancellation');
  }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

  for (final scheduled in [true, false]) {
    testWidgets('confirmed app cancellation shows its outcome despite a stale read (scheduled: $scheduled)',
        (tester) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);

      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      const pathProvider = MethodChannel('plugins.flutter.io/path_provider');
      messenger.setMockMethodCallHandler(pathProvider, (_) async => Directory.systemTemp.path);
      addTearDown(() => messenger.setMockMethodCallHandler(pathProvider, null));
      const sqlite = MethodChannel('com.tekartik.sqflite');
      databaseFactory = databaseFactorySqflitePlugin;
      messenger.setMockMethodCallHandler(sqlite, (call) async {
        return switch (call.method) {
          'getDatabasesPath' => Directory.systemTemp.path,
          'openDatabase' => {'id': 1},
          'query' => <Map<String, Object?>>[],
          _ => null,
        };
      });
      addTearDown(() {
        messenger.setMockMethodCallHandler(sqlite, null);
        databaseFactory = null;
      });

      final end = DateTime(2030, 11, 3);
      final gate = await pumpPaidApp(
        tester,
        userPaid: true,
        loadSubscription: (_) async => {
          'subscription': {'status': 'active', 'cancel_at_period_end': false},
        },
        cancelBilling: (_) async => {
          'status': 'success',
          'cancel_at_period_end': scheduled,
          'current_period_end': end.millisecondsSinceEpoch ~/ 1000,
        },
      );
      gate.complete(_response());
      await settle(tester);
      final page = tester.element(find.byType(AppDetailPage));
      final l10n = AppLocalizations.of(page);
      final cancel = find.text(l10n.cancelSubscriptionButton);
      await tester.ensureVisible(cancel);
      await tester.tap(cancel);
      await settle(tester);
      await tester.tap(cancel.last);
      await settle(tester);
      await tester.pump(const Duration(seconds: 4));

      final date = MaterialLocalizations.of(page).formatMediumDate(end);
      expect(
        find.descendant(
          of: find.byType(AppDetailNotice),
          matching: find.text(scheduled ? l10n.endsOnDate(date) : l10n.cancelled),
        ),
        findsOneWidget,
      );
      expect(cancel, findsNothing);
      await writeSurfaceRender(
        tester,
        scheduled ? '001-mobile-ios-marketplace-renewal-off' : '002-mobile-ios-marketplace-cancelled',
      );
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));
  }

  testWidgets('a Stripe reader waits on loading, then gets Subscribe, never "Not available"', (tester) async {
    final gate = await pumpPaidApp(tester);
    expect(find.byKey(const Key('app_detail_paid_pending')), findsOneWidget);
    expect(find.byKey(const Key('app_detail_paid_unavailable')), findsNothing);
    expect(find.text('Not available on Android'), findsNothing);
    gate.complete(_response());
    await settle(tester);
    expect(find.byKey(const Key('app_detail_paid_pending')), findsNothing);
    expect(find.byKey(const Key('app_detail_paid_unavailable')), findsNothing);
    expect(find.text('Subscribe'), findsWidgets);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('a Google Play-billed reader waits on loading, then sees "Not available on Android"', (tester) async {
    final gate = await pumpPaidApp(tester);
    expect(find.byKey(const Key('app_detail_paid_pending')), findsOneWidget);
    gate.complete(_response(play: playConfig));
    await settle(tester);
    expect(find.byKey(const Key('app_detail_paid_pending')), findsNothing);
    expect(find.byKey(const Key('app_detail_paid_unavailable')), findsOneWidget);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  for (final scale in [1.0, 3.2]) {
    testWidgets('a Stripe subscriber on a Play build cannot start a Stripe purchase for an app (text x$scale)',
        (tester) async {
      tester.platformDispatcher.textScaleFactorTestValue = scale;
      addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
      final gate = await pumpPaidApp(tester);
      gate.complete(_response(play: playConfig, plan: PlanType.unlimitedV2));
      await settle(tester);
      expect(find.byKey(const Key('app_detail_paid_unavailable')), findsOneWidget);
      expect(find.text('Not available on Android'), findsOneWidget);
      expect(find.text('Subscribe'), findsNothing);
      await writeSurfaceRender(tester, 'app-detail-paid-play-${scale == 1 ? 'default' : 'xxxl'}');
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  }

  for (final play in [playConfig, null]) {
    testWidgets('a paid app with no payment link shows "Not available on Android" (Play setup: ${play != null})',
        (tester) async {
      final gate = await pumpPaidApp(tester, paymentLink: null);
      gate.complete(_response(play: play));
      await settle(tester);
      expect(tester.takeException(), isNull);
      expect(find.byKey(const Key('app_detail_paid_unavailable')), findsOneWidget);
      expect(find.text('Subscribe'), findsNothing);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  }

  testWidgets('a Stripe subscriber on Android without Play setup keeps Subscribe', (tester) async {
    final gate = await pumpPaidApp(tester);
    gate.complete(_response(plan: PlanType.unlimitedV2));
    await settle(tester);
    expect(find.byKey(const Key('app_detail_paid_unavailable')), findsNothing);
    expect(find.text('Subscribe'), findsWidgets);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('a Stripe subscriber on iOS keeps Subscribe even when the response carries Play setup', (tester) async {
    final gate = await pumpPaidApp(tester);
    gate.complete(_response(play: playConfig, plan: PlanType.unlimitedV2));
    await settle(tester);
    expect(find.byKey(const Key('app_detail_paid_unavailable')), findsNothing);
    expect(find.text('Subscribe'), findsWidgets);
  }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

  testWidgets('a failed subscription read ends on "Not available", never a spinner or the payment link',
      (tester) async {
    final gate = await pumpPaidApp(tester);
    expect(find.byKey(const Key('app_detail_paid_pending')), findsOneWidget);
    gate.complete(null);
    await settle(tester);
    expect(find.byKey(const Key('app_detail_paid_pending')), findsNothing);
    expect(find.byKey(const Key('app_detail_paid_unavailable')), findsOneWidget);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('iOS never waits on the billing provider', (tester) async {
    await pumpPaidApp(tester);
    expect(find.byKey(const Key('app_detail_paid_pending')), findsNothing);
    expect(find.byKey(const Key('app_detail_paid_unavailable')), findsNothing);
    expect(find.text('Subscribe'), findsWidgets);
  }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

  /// Opens the paid app page after the first subscription read already failed and a usage read then
  /// cleared the provider's shared error. [answers] are the subscription reads after the first.
  Future<List<int>> openAfterFailedRead(WidgetTester tester, List<UserSubscriptionResponse?> answers) async {
    final reads = <int>[0];
    final platform = FakePlayPlatform();
    final billing = PlayBilling(platform: () => platform, verify: FakePlayServer().call, store: MemoryTokenStore());
    addTearDown(billing.dispose);
    final usage = UsageProvider(
      subscriptionRequest: () async => reads[0]++ == 0 ? null : answers.removeAt(0),
      usageRequest: ({required period, required timeZone}) async => UserUsageResponse(history: []),
      deviceTimeZone: () async => 'UTC',
      playBilling: billing,
    );
    addTearDown(usage.dispose);
    await usage.fetchSubscription();
    await usage.fetchUsageStats(period: 'monthly');
    expect(usage.error, isNull);
    expect(usage.billingProviderFailed, isTrue);
    final app = _app(paid: true, paymentLink: 'https://pay.example.com/app');
    await tester.pumpWidget(
      MultiProvider(
        providers: [
          ChangeNotifierProvider<AppProvider>.value(value: _FakeAppProvider(app)),
          ChangeNotifierProvider<AddAppProvider>.value(value: AddAppProvider()),
          ChangeNotifierProvider<MessageProvider>.value(value: MessageProvider()),
          ChangeNotifierProvider<UsageProvider>.value(value: usage),
        ],
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: const [Locale('en')],
          home: AppDetailPage(
            app: app,
            preventAutoOpenHomePage: true,
            enableApp: (_) async => (false, ''),
            appDetailsLoader: (_) async => null,
          ),
        ),
      ),
    );
    await settle(tester);
    // Rebuilds never start another read.
    for (var i = 0; i < 5; i++) {
      usage.notifyListeners();
      await tester.pump(const Duration(milliseconds: 100));
    }
    return reads;
  }

  testWidgets('opening the page after a failed read retries once and a Stripe reader gets Subscribe', (tester) async {
    final reads = await openAfterFailedRead(tester, [_response()]);
    expect(reads.single, 2);
    expect(find.byKey(const Key('app_detail_paid_pending')), findsNothing);
    expect(find.byKey(const Key('app_detail_paid_unavailable')), findsNothing);
    expect(find.text('Subscribe'), findsWidgets);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('a retry that fails again ends on "Not available", not a spinner', (tester) async {
    final reads = await openAfterFailedRead(tester, [null]);
    expect(reads.single, 2);
    expect(find.byKey(const Key('app_detail_paid_pending')), findsNothing);
    expect(find.byKey(const Key('app_detail_paid_unavailable')), findsOneWidget);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));
}

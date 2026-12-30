import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:nested/nested.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/pending_work.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/models/user_usage.dart';
import 'package:omi/pages/activity/activity_log_page.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/conversations/on_the_way_page.dart';
import 'package:omi/pages/held_audio/held_audio_cards.dart';
import 'package:omi/pages/settings/usage_page.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/home_fixture_env.dart';
import '../helpers/sfpro_font_fixtures.dart';
import '../helpers/transcription_hold_wire.dart';
import '../support/on_device_fakes.dart';
import '../support/recording_analytics.dart';

/// SCA-6157 C (contract v5), whole pages in a 393 x 852 iPhone frame, light and dark: Plan & Usage
/// with audio waiting in the cloud (minutes left, none left, processing, nothing held), On the Way
/// with audio kept on the phone, a waiting conversation's detail page, and Activity.
/// Behaviour is asserted in every run; `--dart-define=OMI_HELD_AUDIO_PAGES_DIR=<dir>` also writes
/// each page as a @3x PNG named `<page>-<state>-<light|dark>.png`.
const _renderDir = String.fromEnvironment('OMI_HELD_AUDIO_PAGES_DIR');
const _allowanceEvent = 'Allowance Block Shown';
const _heldAudioEventProperties = {'current_plan': 'basic', 'reason': 'plan_allowance_exhausted'};
final _boundary = GlobalKey();

/// Dec 2, 2026, 9:00 UTC: over-limit audio waits until minutes or a plan process it.
final _now = DateTime.utc(2026, 12, 2, 9);

class _FakeSync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _FakeSync(this.wals);

  final List<Wal> wals;

  @override
  SyncState get syncState => const SyncState();
  @override
  bool get isSyncing => false;
  @override
  bool get isRateLimited => false;
  @override
  List<Wal> get allWals => wals;
  @override
  List<Wal> get displaySortedWals => [...wals]..sort((a, b) => b.timerStart.compareTo(a.timerStart));
  @override
  Future<int> uploadPhoneKeptAudio() async => 0;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Connectivity extends ChangeNotifier implements ConnectivityProvider {
  @override
  bool get isConnected => true;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

int _s(DateTime at) => at.millisecondsSinceEpoch ~/ 1000;

Wal _kept(DateTime start, int seconds) => Wal(
      timerStart: _s(start),
      codec: BleAudioCodec.opus,
      seconds: seconds,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'phone',
      onDeviceOnly: true,
      keptForAllowance: true,
    );

Wal _heldUpload(DateTime start, int seconds) => Wal(
      timerStart: _s(start),
      codec: BleAudioCodec.opus,
      seconds: seconds,
      status: WalStatus.uploaded,
      uploadedAt: _s(_now),
      storage: WalStorage.disk,
      device: 'omi',
      allowanceHeldUntil: _s(DateTime.utc(2027, 1, 1)),
    );

const _held = CloudHeldAudio(count: 14, seconds: 3 * 3600 + 5 * 60);

UserSubscriptionResponse _subscription({required int remaining, CloudHeldAudio? held}) => allowanceSubscription(
      remaining: remaining,
      reason: remaining == 0 ? 'plan_allowance_exhausted' : 'plan_within_allowance',
      cloudHeldAudio: held,
    );

UsageProvider _usage(UserSubscriptionResponse sub) {
  final usage = UsageProvider(subscriptionRequest: () async => sub, now: () => _now)..debugSetSubscription(sub);
  usage.debugSetUsage(
      'today',
      UsageStats(
          transcriptionSeconds: 2 * 3600 + 14 * 60,
          speechSeconds: 0,
          wordsTranscribed: 18420,
          insightsGained: 23,
          memoriesCreated: 9),
      const []);
  return usage;
}

OnDeviceTranscriptionController _controller() => OnDeviceTranscriptionController(
      model: FakeOnDeviceModel(const OnDeviceModelStatus(phase: OnDeviceModelPhase.installed, progress: 1)),
      power: FakePhonePowerSource(),
    )..debugActivate(settings: const OnDeviceSettings(), storefront: false, phoneFirst: true);

ServerConversation _conversation(String id, DateTime at, String title, String emoji, {bool held = false}) =>
    ServerConversation.fromJson({
      'id': id,
      'created_at': at.toIso8601String(),
      'started_at': at.toIso8601String(),
      'finished_at': at.add(const Duration(minutes: 24)).toIso8601String(),
      'source': 'omi',
      'language': 'en',
      'discarded': false,
      'status': 'completed',
      'structured': {'title': title, 'overview': '', 'emoji': emoji, 'category': 'work'},
      if (held) ...{
        'transcription_admission': 'allowance_held',
        'summary_retryable': false,
        'home_step': 'failed',
        'transcript_segments': <Object>[],
      },
    });

Future<void> _loadFonts() async {
  final fonts = jsonDecode(await rootBundle.loadString('FontManifest.json')) as List<dynamic>;
  for (final entry in fonts) {
    final loader = FontLoader(entry['family'] as String);
    for (final font in entry['fonts'] as List<dynamic>) {
      loader.addFont(rootBundle.load(font['asset'] as String));
    }
    await loader.load();
  }
  for (final family in const [
    'Roboto',
    'CupertinoSystemText',
    'CupertinoSystemDisplay',
    '.SF UI Text',
    '.SF UI Display',
    '.SF Pro Text',
    '.SF Pro Display',
    'FlutterTest',
  ]) {
    final loader = FontLoader(family);
    for (final font in ['REGULAR', 'MEDIUM', 'BOLD']) {
      loader.addFont(sfProFont('SFPRODISPLAY$font.OTF'));
    }
    await loader.load();
  }
}

Future<void> _pumpPage(WidgetTester tester, Widget page,
    {required bool dark,
    required List<SingleChildWidget> providers,
    Size size = const Size(393, 852),
    double topInset = 47}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  tester.view.padding = FakeViewPadding(top: topInset, bottom: 34);
  addTearDown(tester.view.reset);
  final brightness = dark ? Brightness.dark : Brightness.light;
  OmiColors.active = OmiColors.forBrightness(brightness);
  addTearDown(() => OmiColors.active = OmiColors.forBrightness(Brightness.dark));
  await tester.pumpWidget(RepaintBoundary(
    key: _boundary,
    child: MultiProvider(
      providers: providers,
      child: MaterialApp(
        debugShowCheckedModeBanner: false,
        locale: const Locale('en'),
        theme: _theme(brightness),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: page,
      ),
    ),
  ));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 400));
}

/// The app theme on iOS. The App Bar title names no font family, which the test engine draws as
/// boxes; the renders give it the loaded system face so page titles read.
ThemeData _theme(Brightness brightness) {
  final theme = buildOmiTheme(brightness: brightness);
  final title = theme.appBarTheme.titleTextStyle ?? theme.textTheme.titleLarge ?? const TextStyle();
  return theme.copyWith(
    platform: TargetPlatform.iOS,
    appBarTheme: theme.appBarTheme.copyWith(titleTextStyle: title.copyWith(fontFamily: 'Roboto')),
  );
}

Future<void> _shot(WidgetTester tester, String name, bool dark) async {
  expect(tester.takeException(), isNull);
  if (_renderDir.isEmpty) return;
  await tester.runAsync(() async {
    final render = _boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
    final image = await render.toImage(pixelRatio: 3);
    final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
    await Directory(_renderDir).create(recursive: true);
    await File('$_renderDir/$name-${dark ? 'dark' : 'light'}.png').writeAsBytes(Uint8List.sublistView(bytes!));
  });
}

/// Scrolls [target] into the middle of the page, the way a reader would reach it.
Future<void> _reveal(WidgetTester tester, Finder target) async {
  await tester.ensureVisible(target);
  await tester.pump();
  await Scrollable.ensureVisible(tester.element(target), alignment: .45);
  await tester.pump(const Duration(milliseconds: 300));
}

void main() {
  late RecordingAnalytics analytics;
  setUpAll(() async {
    await _loadFonts();
    Env.init(HomeFixtureEnv());
  });
  setUp(() async {
    SharedPreferences.setMockInitialValues({'has_first_conversation': true});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    AnalyticsManager.resetForTesting();
    analytics = RecordingAnalytics();
    AnalyticsManager.configure(analytics.adapter);
    await AnalyticsManager.init();
  });
  tearDown(AnalyticsManager.resetForTesting);

  for (final dark in [false, true]) {
    final mode = dark ? 'dark' : 'light';

    group('Plan & Usage ($mode)', () {
      for (final (state, remaining, held) in [
        ('waiting', 25 * 60, _held),
        ('waiting-no-minutes', 0, _held),
        ('processing', 25 * 60, _held.copyWith(processing: true)),
        ('processing-no-minutes', 0, _held.copyWith(processing: true)),
        ('nothing-held', 25 * 60, null),
      ]) {
        testWidgets(state, (tester) async {
          await withClock(Clock.fixed(_now), () async {
            final usage = _usage(_subscription(remaining: remaining, held: held));
            addTearDown(usage.dispose);
            await _pumpPage(tester, const UsagePage(debugSkipFetch: true), dark: dark, providers: [
              ChangeNotifierProvider<UsageProvider>.value(value: usage),
              ChangeNotifierProvider<SyncProvider>.value(value: _FakeSync(const [])),
            ]);
            final card = find.byKey(const Key('cloud_held_audio_card'));
            if (held == null) {
              expect(card, findsNothing);
              await tester.drag(find.byKey(const Key('usage_scroll_today')), const Offset(0, -2000));
              await tester.pump(const Duration(milliseconds: 600));
            } else {
              expect(card, findsOneWidget);
              await _reveal(tester, card);
              expect(find.text('3h 5m waiting'), findsOneWidget);
              if (held.processing) {
                expect(find.text('Processing'), findsOneWidget);
                expect(find.text('Process Now'), findsNothing);
              } else {
                expect(find.text('Saved on your phone. Our servers keep it 60\u00a0days.'), findsOneWidget);
                expect(find.textContaining('Processes free'), findsNothing);
                expect(find.text('Process Now'), remaining > 0 ? findsOneWidget : findsNothing);
              }
            }
            if (state == 'waiting-no-minutes') {
              expect(find.byKey(const Key('cloud_held_upgrade')), findsOneWidget);
              expect(find.text('Upgrade to process now'), findsOneWidget);
              analytics.expectSingle(_allowanceEvent, {'source': 'held_audio', ..._heldAudioEventProperties});
            } else {
              expect(analytics.propertiesOf(_allowanceEvent), isEmpty);
            }
            await _shot(tester, 'plan-usage-$state', dark);
          });
        });
      }

      // Evidence frame: on a 6.7" iPhone the whole page fits at its top, so the waiting card and
      // the plan card above it both show in full (a 6.1" frame has to cut one of them).
      testWidgets('waiting-no-minutes, whole page (6.7" iPhone)', (tester) async {
        await withClock(Clock.fixed(_now), () async {
          final usage = _usage(_subscription(remaining: 0, held: _held));
          addTearDown(usage.dispose);
          await _pumpPage(tester, const UsagePage(debugSkipFetch: true),
              dark: dark,
              size: const Size(430, 932),
              topInset: 59,
              providers: [
                ChangeNotifierProvider<UsageProvider>.value(value: usage),
                ChangeNotifierProvider<SyncProvider>.value(value: _FakeSync(const [])),
              ]);
          final card = find.byKey(const Key('cloud_held_audio_card'));
          final tabs = tester.getRect(find.text('Today'));
          final plan = tester.getRect(find.text('Free'));
          expect(plan.top, greaterThan(tabs.bottom), reason: 'the plan card heading is not cut by the tabs');
          expect(tester.getRect(card).bottom, lessThanOrEqualTo(932 - 16), reason: 'the waiting card shows in full');
          expect(find.text('Upgrade to process now'), findsOneWidget);
          await _shot(tester, 'plan-usage-waiting-no-minutes-whole', dark);
        });
      });
    });

    testWidgets('On the Way: the on-phone queue ($mode)', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final usage = _usage(_subscription(remaining: 0, held: _held));
        addTearDown(usage.dispose);
        final controller = _controller();
        addTearDown(controller.dispose);
        final original = OnDeviceTranscriptionController.instance;
        OnDeviceTranscriptionController.instance = controller;
        addTearDown(() => OnDeviceTranscriptionController.instance = original);
        final sync = _FakeSync([
          _kept(DateTime.utc(2026, 12, 2, 7, 40), 50 * 60),
          _kept(DateTime.utc(2026, 12, 1, 18, 5), 80 * 60),
          _heldUpload(DateTime.utc(2026, 12, 1, 14, 10), 2 * 3600),
          _heldUpload(DateTime.utc(2026, 11, 28, 9, 30), 65 * 60),
        ]);
        await _pumpPage(tester, OnTheWayPage(multiFileSync: true, clock: () => _now), dark: dark, providers: [
          ChangeNotifierProvider<UsageProvider>.value(value: usage),
          ChangeNotifierProvider<SyncProvider>.value(value: sync),
          ChangeNotifierProvider<ConnectivityProvider>.value(value: _Connectivity()),
        ]);
        expect(find.text('2h 10m on your phone'), findsOneWidget);
        expect(find.text('Transcribe on This Phone'), findsOneWidget);
        expect(find.text('3h 5m waiting'), findsOneWidget);
        await _reveal(tester, find.byKey(const Key('cloud_held_audio_card')));
        analytics.expectSingle(_allowanceEvent, {'source': 'held_audio', ..._heldAudioEventProperties});
        await _shot(tester, 'on-the-way-phone-queue', dark);
      });
    });
  }

  for (final (dark, remaining) in [(false, 0), (false, 25 * 60), (true, 0), (true, 25 * 60)]) {
    final mode = dark ? 'dark' : 'light';
    final exhausted = remaining == 0;
    testWidgets('Conversation detail: ${exhausted ? 'Upgrade' : 'Process Now'} ($mode)', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final held = _conversation('held-dec-1', DateTime.utc(2026, 12, 1, 15, 30), '', '🎙️', held: true);
        final usage = _usage(_subscription(remaining: remaining, held: _held));
        final conversations = ConversationProvider(isSignedIn: () => false)
          ..conversations = [held]
          ..groupedConversations = {
            conversationLocalDayKey(held.createdAt): [held]
          }
          ..conversationDetailsFetcherOverride = (_) async => held;
        final detail = ConversationDetailProvider(
          fetchConversationResult: (_) async =>
              (item: held, ok: true, inaccessible: false, transcriptUnavailable: false),
        );
        final apps = AppProvider();
        detail.setProviders(apps, conversations);
        addTearDown(() {
          detail.dispose();
          conversations.dispose();
          apps.dispose();
          usage.dispose();
        });
        await _pumpPage(tester, ConversationDetailPage(conversation: held), dark: dark, providers: [
          ChangeNotifierProvider<UsageProvider>.value(value: usage),
          ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
          ChangeNotifierProvider<ConversationDetailProvider>.value(value: detail),
          ChangeNotifierProvider<AppProvider>.value(value: apps),
          ChangeNotifierProvider(create: (_) => FolderProvider(foldersFetcher: () async => [])),
          ChangeNotifierProvider<ConnectivityProvider>.value(value: _Connectivity()),
          ChangeNotifierProvider(create: (_) => PeopleProvider()),
          ChangeNotifierProvider(
            create: (_) => IntegrationProvider(
              fetchStatus: (_) async => null,
              saveStatus: (_, __) async => false,
              deleteStatus: (_) async => false,
              persistPref: (_, __) async {},
            ),
          ),
        ]);
        expect(find.byKey(const Key('conversation_detail_held_recording')), findsOneWidget);
        expect(find.text('Waiting to process'), findsOneWidget);
        expect(find.text('Saved on your phone. Our servers keep it 60\u00a0days.'), findsOneWidget);
        expect(find.textContaining('Processes free'), findsNothing);
        expect(find.textContaining('Jan 1'), findsNothing);
        if (exhausted) {
          // Upgrade is the only way offered, so the button says what it does.
          expect(find.text('Upgrade to process now'), findsOneWidget);
          expect(find.text('Upgrade'), findsNothing);
          expect(find.text('Process Now'), findsNothing);
          analytics.expectSingle(_allowanceEvent, {'source': 'held_recording_detail', ..._heldAudioEventProperties});
        } else {
          expect(find.text('Process Now'), findsOneWidget);
          expect(find.text('Upgrade'), findsOneWidget);
          expect(analytics.propertiesOf(_allowanceEvent), isEmpty);
        }
        await _shot(tester, exhausted ? 'conversation-detail-exhausted' : 'conversation-detail-process-now', dark);
      });
    });

    testWidgets('Activity: a waiting conversation, exhausted=$exhausted ($mode)', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final usage = _usage(_subscription(remaining: remaining, held: _held));
        final store = PendingWorkStore(
          loadPending: () async => const ApiSuccess(PendingWorkSnapshot.disabled),
          loadAttention: () async => const ApiSuccess(AttentionItemsPage.disabled),
        );
        final conversations = ConversationProvider(isSignedIn: () => false)
          ..conversations = [
            _conversation('held-dec-1', DateTime.utc(2026, 12, 1, 15, 30), 'Design review with Maya', '🎨', held: true),
            _conversation('held-dec-2', DateTime.utc(2026, 12, 2, 8, 5), '', '🎙️', held: true),
            _conversation('done', DateTime.utc(2026, 12, 1, 11), 'Weekly planning', '🗓️'),
          ];
        addTearDown(() {
          store.dispose();
          conversations.dispose();
          usage.dispose();
        });
        await _pumpPage(
            tester,
            ActivityLogPage(
              pendingWork: store,
              probeDreamReport: () async => false,
              loadChanges: ({cursor}) async => const ApiSuccess(ReviewChangesPage(changes: [])),
            ),
            dark: dark,
            providers: [
              ChangeNotifierProvider<UsageProvider>.value(value: usage),
              ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
            ]);
        await tester.pump(const Duration(milliseconds: 600));
        expect(find.byKey(const Key('activity_held_held-dec-1')), findsOneWidget);
        expect(find.textContaining('Waiting to process'), findsNWidgets(2));
        expect(find.textContaining('Processes free'), findsNothing);
        if (exhausted) {
          expect(find.text('Upgrade'), findsNWidgets(2));
          analytics.expectSingle(_allowanceEvent, {'source': 'held_recording', ..._heldAudioEventProperties});
        } else {
          expect(find.text('Process Now'), findsNWidgets(2));
          expect(analytics.propertiesOf(_allowanceEvent), isEmpty);
          await _shot(tester, 'activity-waiting', dark);
        }
        await tester.pumpWidget(const SizedBox());
      });
    });
  }

  testWidgets('duplicate cloud cards share one allowance event until the route is reopened', (tester) async {
    final usage = _usage(_subscription(remaining: 0, held: _held));
    addTearDown(usage.dispose);
    const open = Key('open_held_audio');
    final events = analytics.propertiesOf(_allowanceEvent);

    await _pumpPage(
      tester,
      Scaffold(body: Builder(builder: (context) {
        return TextButton(
          key: open,
          onPressed: () => Navigator.of(context).push(MaterialPageRoute<void>(
            builder: (_) => const Scaffold(
              body: SingleChildScrollView(
                child: Column(children: [CloudHeldAudioCard(), CloudHeldAudioCard()]),
              ),
            ),
          )),
          child: const Text('Open held audio'),
        );
      })),
      dark: false,
      providers: [ChangeNotifierProvider<UsageProvider>.value(value: usage)],
    );

    expect(events, isEmpty);
    for (var opening = 1; opening <= 2; opening++) {
      await tester.tap(find.byKey(open));
      await tester.pumpAndSettle();
      final cards = find.byKey(const Key('cloud_held_audio_card'));
      expect(cards, findsNWidgets(2));
      await _reveal(tester, cards.last);
      expect(events, hasLength(opening));
      expect(events.last, containsPair('source', 'held_audio'));
      Navigator.of(tester.element(cards.first)).pop();
      await tester.pumpAndSettle();
      expect(events, hasLength(opening));
    }
  });

  group('On the Way: held audio with nothing else on its way', () {
    Future<void> pumpOnTheWay(WidgetTester tester, {required List<Wal> wals, CloudHeldAudio? held}) async {
      final usage = _usage(_subscription(remaining: 0, held: held));
      addTearDown(usage.dispose);
      final controller = _controller();
      addTearDown(controller.dispose);
      final original = OnDeviceTranscriptionController.instance;
      OnDeviceTranscriptionController.instance = controller;
      addTearDown(() => OnDeviceTranscriptionController.instance = original);
      await _pumpPage(tester, OnTheWayPage(multiFileSync: true, clock: () => _now), dark: false, providers: [
        ChangeNotifierProvider<UsageProvider>.value(value: usage),
        ChangeNotifierProvider<SyncProvider>.value(value: _FakeSync(wals)),
        ChangeNotifierProvider<ConnectivityProvider>.value(value: _Connectivity()),
      ]);
    }

    testWidgets('only a recording kept on the phone: its card shows, not All synced', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        await pumpOnTheWay(tester, wals: [_kept(DateTime.utc(2026, 12, 2, 7, 40), 50 * 60)]);
        expect(find.text('50m on your phone'), findsOneWidget);
        expect(find.text('Transcribe on This Phone'), findsOneWidget);
        expect(find.text('All recordings are synced'), findsNothing);
        expect(tester.takeException(), isNull);
      });
    });

    testWidgets('only audio held in the cloud: its card shows, not All synced', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        await pumpOnTheWay(tester, wals: const [], held: _held);
        expect(find.text('3h 5m waiting'), findsOneWidget);
        expect(find.text('All recordings are synced'), findsNothing);
        expect(tester.takeException(), isNull);
      });
    });

    testWidgets('no held audio and nothing pending: All synced', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        await pumpOnTheWay(tester, wals: const []);
        expect(find.text('All recordings are synced'), findsOneWidget);
      });
    });
  });
}

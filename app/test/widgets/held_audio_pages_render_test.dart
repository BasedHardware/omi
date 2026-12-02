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
import 'package:omi/backend/schema/daily_summary.dart';
import 'package:omi/backend/schema/pending_work.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/models/user_usage.dart';
import 'package:omi/pages/activity/activity_page.dart';
import 'package:omi/pages/activity/activity_seen.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/conversations/on_the_way_page.dart';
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
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/home_fixture_env.dart';
import '../helpers/sfpro_font_fixtures.dart';
import '../support/on_device_fakes.dart';

/// SCA-6157 C (contract v5), whole pages in a 393 x 852 iPhone frame, light and dark: Plan & Usage
/// with audio waiting in the cloud (minutes left, none left, processing, nothing held), On the Way
/// with audio kept on the phone, a waiting conversation's detail page, and Activity.
/// Behaviour is asserted in every run; `--dart-define=OMI_HELD_AUDIO_PAGES_DIR=<dir>` also writes
/// each page as a @3x PNG named `<page>-<state>-<light|dark>.png`.
const _renderDir = String.fromEnvironment('OMI_HELD_AUDIO_PAGES_DIR');
final _boundary = GlobalKey();

/// Dec 2, 2026, 9:00 UTC: this month's over-limit audio processes free after Jan 1.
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

UserSubscriptionResponse _subscription({required int remaining, CloudHeldAudio? held}) => UserSubscriptionResponse(
      subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 18000 - remaining,
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      transcriptionAllowance: TranscriptionAllowanceSnapshot(
        mode: remaining == 0 ? 'on_device' : 'managed',
        reason: remaining == 0 ? 'plan_allowance_exhausted' : 'plan_allowance',
        remainingSeconds: remaining,
      ),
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
    {required bool dark, required List<SingleChildWidget> providers}) async {
  tester.view.physicalSize = const Size(393, 852);
  tester.view.devicePixelRatio = 1;
  tester.view.padding = const FakeViewPadding(top: 47, bottom: 34);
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
  setUpAll(() async {
    await _loadFonts();
    Env.init(HomeFixtureEnv());
  });
  setUp(() async {
    SharedPreferences.setMockInitialValues({'has_first_conversation': true});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  for (final dark in [false, true]) {
    final mode = dark ? 'dark' : 'light';

    group('Plan & Usage ($mode)', () {
      for (final (state, remaining, held) in [
        ('waiting', 25 * 60, _held),
        ('waiting-no-minutes', 0, _held),
        ('processing', 25 * 60, _held.copyWith(processing: true)),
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
                expect(find.text('Processes free after your minutes renew on Jan 1'), findsOneWidget);
                expect(find.text('Process Now'), remaining > 0 ? findsOneWidget : findsNothing);
              }
            }
            await _shot(tester, 'plan-usage-$state', dark);
          });
        });
      }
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
        expect(find.text('Process on Phone Now'), findsOneWidget);
        expect(find.text('3h 5m waiting'), findsOneWidget);
        await _shot(tester, 'on-the-way-phone-queue', dark);
      });
    });

    testWidgets('Conversation detail: Process Now ($mode)', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final held = _conversation('held-dec-1', DateTime.utc(2026, 12, 1, 15, 30), '', '🎙️', held: true);
        final usage = _usage(_subscription(remaining: 25 * 60, held: _held));
        final conversations = ConversationProvider(isSignedIn: () => false)
          ..conversations = [held]
          ..groupedConversations = {
            conversationLocalDayKey(held.createdAt): [held]
          }
          ..conversationDetailsFetcherOverride = (_) async => held;
        final detail = ConversationDetailProvider();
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
        expect(
            find.text("Processes free after your minutes renew on Jan 1. Process it now with this month's minutes, "
                'or upgrade.'),
            findsOneWidget);
        expect(find.text('Process Now'), findsOneWidget);
        // The body offers "…or upgrade", so the free plan gets the button.
        expect(find.text('Upgrade'), findsOneWidget);
        await _shot(tester, 'conversation-detail-process-now', dark);
      });
    });

    testWidgets('Activity: a waiting conversation ($mode)', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final usage = _usage(_subscription(remaining: 25 * 60, held: _held));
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
        var seenAt = _s(_now) * 1000;
        addTearDown(() {
          store.dispose();
          conversations.dispose();
          usage.dispose();
        });
        DailySummary recap(String id, DateTime at, String headline, String emoji) => DailySummary(
              id: id,
              date: at.toIso8601String().substring(0, 10),
              createdAt: at,
              headline: headline,
              overview: '',
              dayEmoji: emoji,
              stats: DayStats(totalConversations: 6, actionItemsCount: 3),
            );
        await _pumpPage(
            tester,
            ActivityPage(
              pendingWork: store,
              seen: ActivitySeen(read: () => seenAt, write: (v) => seenAt = v),
              probeDreamReport: () async => false,
              loadRecaps: () async => (
                items: [
                  recap('r1', DateTime.utc(2026, 12, 1, 21), 'Shipped the onboarding draft', '🚀'),
                  recap('r2', DateTime.utc(2026, 11, 30, 21), 'Quiet Sunday, two long calls', '☕'),
                ],
                ok: true
              ),
              loadChanges: ({cursor}) async => const ApiSuccess(ReviewChangesPage(changes: [])),
            ),
            dark: dark,
            providers: [
              ChangeNotifierProvider<UsageProvider>.value(value: usage),
              ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
            ]);
        await tester.pump(const Duration(milliseconds: 600));
        expect(find.byKey(const Key('activity_held_held-dec-1')), findsOneWidget);
        expect(find.textContaining('Processes free after Jan 1'), findsNWidgets(2));
        expect(find.text('Process Now'), findsNWidgets(2));
        await _shot(tester, 'activity-waiting', dark);
        await tester.pumpWidget(const SizedBox());
      });
    });
  }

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
        expect(find.text('Process on Phone Now'), findsOneWidget);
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

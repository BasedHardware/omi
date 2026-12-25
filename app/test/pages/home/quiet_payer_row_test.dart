import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3_wire.dart';
import 'package:omi/backend/schema/gen/payments_wire.g.dart' as wire;
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/home/widgets/quiet_payer_row.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/experiments/pendant_absence.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/enums.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import '../../../integration_test/visual_audit/fakes.dart' show AuditDeviceProvider;
import '../../../integration_test/visual_audit/home_shell.dart' show sampleHomeConversations, sampleRenderPendant;
import '../../helpers/render_shells.dart' show captureRenderFrame, pumpHomeShell;
import '../../support/surface_render.dart';

import '../../spine/c7_registry_test.dart' show RecordingAdapter;

DateTime get _now => DateTime.now();
final _omi = BtDevice(name: 'Omi', id: 'AA:BB', type: DeviceType.omi, rssi: 0);
final _none = BtDevice(name: '', id: '', type: DeviceType.omi, rssi: 0);

UserSubscriptionResponse _response({
  PlanType plan = PlanType.unlimitedV2,
  SubscriptionStatus status = SubscriptionStatus.active,
  String? stripeId = 'sub_monthly',
  PaymentIssue? issue,
  bool cancelAtPeriodEnd = false,
  HeldAudioSummary? heldAudio,
  ProcessingBacklog? backlog,
  CloudHeldAudio? cloudHeld,
}) =>
    UserSubscriptionResponse(
      subscription: Subscription(
        plan: plan,
        status: status,
        stripeSubscriptionId: stripeId,
        cancelAtPeriodEnd: cancelAtPeriodEnd,
      ),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      showSubscriptionUi: true,
      paymentIssue: issue,
      heldAudio: heldAudio,
      processingBacklog: backlog,
      cloudHeldAudio: cloudHeld,
    );

ServerConversation _conversation(String id, Duration age) => ServerConversation(
      id: id,
      createdAt: _now.subtract(age),
      startedAt: _now.subtract(age),
      status: ConversationStatus.completed,
      structured: Structured('Standup', 'Notes.'),
    );

/// Only what the row reads; the real provider needs the BLE service stack.
class _FakeDevice extends ChangeNotifier implements DeviceProvider {
  @override
  bool get havingNewFirmware => false;

  @override
  BtDevice? connectedDevice;
  @override
  bool isConnecting = false;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// Only what the in-flight gate reads; the real providers need the capture and WAL service stacks.
class _FakeCapture extends ChangeNotifier implements CaptureProvider {
  @override
  RecordingState recordingState = RecordingState.stop;
  @override
  String? liveCaptureSource;
  @override
  bool isPendantBatchRecording = false;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FakeRecordings extends ChangeNotifier implements LocalRecordingsProvider {
  @override
  List<LocalRecording> recordings = [];

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FakeSync extends ChangeNotifier implements SyncProvider {
  @override
  List<Wal> missingWalsOnDevice = [];

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FakeV3 extends ChangeNotifier implements ConversationsV3Provider {
  @override
  ServerConversation? live;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FakeRecording extends Fake implements LocalRecording {}

class _FakeWal extends Fake implements Wal {}

final _free = _response(plan: PlanType.basic, stripeId: null);

/// Each way a subscription read says the server holds or deferred this account's audio.
final _serverHolds = <String, ({HeldAudioSummary? held, ProcessingBacklog? backlog, CloudHeldAudio? cloud})>{
  'the server holds audio': (
    held: const HeldAudioSummary(seconds: 1800, resetAt: 0, retainLive: false, count: 3),
    backlog: null,
    cloud: null,
  ),
  'an older held summary counts only seconds': (
    held: const HeldAudioSummary(seconds: 1800, resetAt: 0, retainLive: false),
    backlog: null,
    cloud: null,
  ),
  'the processing backlog holds audio': (
    held: null,
    backlog: const ProcessingBacklog(state: 'capped', heldAudioCount: 2, heldAudioSeconds: 900),
    cloud: null,
  ),
  'the processing backlog deferred conversations': (
    held: null,
    backlog: const ProcessingBacklog(state: 'waiting_choice', deferredConversations: 4),
    cloud: null,
  ),
  'audio is held in the cloud': (held: null, backlog: null, cloud: const CloudHeldAudio(count: 1, seconds: 600)),
};

UserSubscriptionResponse _holding(
  ({HeldAudioSummary? held, ProcessingBacklog? backlog, CloudHeldAudio? cloud}) hold, {
  bool free = false,
}) =>
    _response(
      plan: free ? PlanType.basic : PlanType.unlimitedV2,
      stripeId: free ? null : 'sub_monthly',
      heldAudio: hold.held,
      backlog: hold.backlog,
      cloudHeld: hold.cloud,
    );

/// A read that carries the fields with nothing in them: live retention on, no backlog.
UserSubscriptionResponse _nothingHeld({bool free = false}) => _holding(
      (
        held: const HeldAudioSummary(seconds: 0, resetAt: 0, retainLive: true),
        backlog: const ProcessingBacklog(state: 'none', budgetExhausted: false),
        cloud: null,
      ),
      free: free,
    );

class _World {
  _World(UserSubscriptionResponse response) : usage = UsageProvider(subscriptionRequest: () async => response);

  final UsageProvider usage;
  final conversations = ConversationProvider(isSignedIn: () => false);
  final device = _FakeDevice();
  final capture = _FakeCapture();
  final held = _FakeRecordings();
  final sync = _FakeSync();
  final v3 = _FakeV3();
  int monthlyReads = 0;
  int ownerFlagReads = 0;
  final exposures = <String>[];
}

Future<_World> _pump(
  WidgetTester tester, {
  UserSubscriptionResponse? response,
  bool? monthly = true,
  List<ServerConversation>? conversations,
  BtDevice? paired,
  BtDevice? connected,
  DateTime? Function()? lastConnection,
  double textScale = 1,
  void Function(_World)? before,
  bool planRead = true,
  bool? ownerFlag = false,
  String ownerArm = 'test',
  HomeProvider? home,
}) async {
  final world = _World(response ?? _response());
  addTearDown(world.usage.dispose);
  if (planRead) await world.usage.fetchSubscription();
  world.conversations.conversations = conversations ?? [_conversation('old', const Duration(days: 6))];
  await SharedPreferencesUtil().btDeviceSet(paired ?? _omi);
  world.device.connectedDevice = connected;
  before?.call(world);
  final row = QuietPayerRow(
    loadMonthlyPayer: () async {
      world.monthlyReads++;
      return monthly;
    },
    lastPendantConnection: lastConnection,
    devicePage: () => const Scaffold(body: Text('device page')),
    readOwnerFlag: () async {
      world.ownerFlagReads++;
      return ownerFlag;
    },
    assignOwnerArm: (_) => ownerArm,
    recordOwnerExposure: world.exposures.add,
  );
  await tester.pumpWidget(
    MultiProvider(
      providers: [
        ChangeNotifierProvider<UsageProvider>.value(value: world.usage),
        ChangeNotifierProvider<ConversationProvider>.value(value: world.conversations),
        ChangeNotifierProvider<DeviceProvider>.value(value: world.device),
        ChangeNotifierProvider<CaptureProvider>.value(value: world.capture),
        ChangeNotifierProvider<LocalRecordingsProvider>.value(value: world.held),
        ChangeNotifierProvider<SyncProvider>.value(value: world.sync),
        ChangeNotifierProvider<ConversationsV3Provider>.value(value: world.v3),
        if (home != null) ChangeNotifierProvider<HomeProvider>.value(value: home),
      ],
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)),
          child: child!,
        ),
        home: Scaffold(body: CustomScrollView(slivers: [SliverToBoxAdapter(child: row)])),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
  return world;
}

Future<void> _rebuild(WidgetTester tester, void Function() change) async {
  change();
  await tester.pump();
}

final _row = find.byKey(const ValueKey('quiet_payer_row'));

void main() {
  setUpAll(loadSurfaceRenderFonts);
  late RecordingAdapter analytics;
  setUp(() async {
    QuietPayerRow.resetSession();
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({'uid': 'reader'});
    PackageInfo.setMockInitialValues(
      appName: 'Omi Test',
      packageName: 'com.omi.test',
      version: '1.0.0',
      buildNumber: '1',
      buildSignature: '',
    );
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    analytics = RecordingAdapter();
    AnalyticsManager.configure(analytics);
    await AnalyticsManager.init();
  });
  tearDown(AnalyticsManager.resetForTesting);

  Future<List<String>> events(WidgetTester tester) async {
    await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
    return analytics.events.map((event) => event.$1).toList();
  }

  Future<List<Map<String, Object>>> sent(WidgetTester tester, String name) async {
    await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
    return [
      for (final event in analytics.events)
        if (event.$1 == name) event.$2
    ];
  }

  testWidgets('a silent monthly payer in the yearly-switch holdout still sees the quiet row', (tester) async {
    tester.view.physicalSize = const Size(402, 300);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    const holdout = wire.GeneratedYearlySwitchResponse(eligible: false, reason: 'holdout', experimentArm: 'holdout');
    await _pump(tester, monthly: paidMonthlyFromYearlySwitch(holdout));

    expect(_row, findsOneWidget);
    expect(find.text('No recordings in 5 days'), findsOneWidget);
    expect(find.text('Check your Omi.'), findsOneWidget);
    // A row like every Home row: the whole card opens the device page, no button.
    expect(find.byType(OmiButton), findsNothing);
    expect(find.byIcon(Icons.chevron_right_rounded), findsOneWidget);
    await writeSurfaceRender(tester, 'home-row-quiet-payer');
  });

  testWidgets('Shown is sent once per app session, not per rebuild or remount', (tester) async {
    final world = await _pump(tester);
    await _rebuild(tester, world.conversations.notifyListeners);
    await _rebuild(tester, world.usage.notifyListeners);
    await tester.pumpWidget(const SizedBox());
    await _pump(tester);

    expect(_row, findsOneWidget);
    expect((await events(tester)).where((e) => e == 'Subscription Quiet Row Shown'), hasLength(1));
    expect(world.monthlyReads, 1);
  });

  testWidgets('tapping the row opens the device page and sends Tapped', (tester) async {
    await _pump(tester);
    await tester.tap(_row);
    await tester.pumpAndSettle();

    expect(find.text('device page'), findsOneWidget);
    expect(await events(tester), contains('Subscription Quiet Row Tapped'));
  });

  testWidgets('the row leaves by itself when a new conversation arrives', (tester) async {
    final world = await _pump(tester);
    expect(_row, findsOneWidget);

    await _rebuild(tester, () {
      world.conversations.conversations = [
        _conversation('new', const Duration(minutes: 2)),
        ...world.conversations.conversations,
      ];
      world.conversations.notifyListeners();
    });
    expect(_row, findsNothing);
  });

  testWidgets('the row leaves by itself when the Omi connects', (tester) async {
    final world = await _pump(tester);
    expect(_row, findsOneWidget);

    await _rebuild(tester, () {
      world.device.connectedDevice = _omi;
      world.device.notifyListeners();
    });
    expect(_row, findsNothing);
  });

  for (final (uid, shows) in [('next', false), ('reader', true)]) {
    testWidgets('after Sign Out the Omi $uid sees is ${shows ? 'their own' : 'not theirs, so no row'}', (tester) async {
      await SharedPreferencesUtil().saveStringList('pairedDeviceIds:reader', [_omi.id]);
      await SharedPreferencesUtil().btDeviceSet(_omi);
      await clearPreferencesForSignOut();
      SharedPreferencesUtil().uid = uid;
      await _pump(tester);
      expect(SharedPreferencesUtil().btDevice.id, _omi.id);
      expect(_row, shows ? findsOneWidget : findsNothing);
    });
  }

  testWidgets('largest text keeps the row on screen', (tester) async {
    tester.view.physicalSize = const Size(402, 874);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await _pump(tester, textScale: 3.2);

    expect(tester.takeException(), isNull);
    expect(tester.getRect(_row).right, lessThanOrEqualTo(402));
  });

  group('shows nothing while something is being recorded or is on its way', () {
    final signals = <String, void Function(_World)>{
      'a pendant capture is live': (w) => w.capture.liveCaptureSource = 'omi',
      'a wearable batch recording is running': (w) => w.capture.isPendantBatchRecording = true,
      'a conversation is processing': (w) =>
          w.conversations.processingConversations = [_conversation('processing', const Duration(minutes: 1))],
      'a held recording exists': (w) => w.held.recordings = [_FakeRecording()],
      'pendant audio is waiting to sync': (w) => w.sync.missingWalsOnDevice = [_FakeWal()],
      'a v3 live conversation is open': (w) => w.v3.live = _conversation('live', const Duration(minutes: 1)),
    };
    for (final entry in signals.entries) {
      testWidgets('when ${entry.key}, and the plan is not read', (tester) async {
        final world = await _pump(tester, before: entry.value);
        expect(_row, findsNothing);
        expect(world.monthlyReads, 0);
      });
      testWidgets('the row leaves when ${entry.key}', (tester) async {
        final world = await _pump(tester);
        expect(_row, findsOneWidget);
        await _rebuild(tester, () {
          entry.value(world);
          world.capture.notifyListeners();
          world.conversations.notifyListeners();
          world.held.notifyListeners();
          world.sync.notifyListeners();
          world.v3.notifyListeners();
        });
        expect(_row, findsNothing);
      });
    }
  });

  testWidgets('a refresh in flight keeps the row; a first load with no answer shows nothing', (tester) async {
    final world = await _pump(tester);
    expect(_row, findsOneWidget);
    await _rebuild(tester, () => world.conversations.setLoadingConversations(true));
    expect(_row, findsOneWidget);
    await _rebuild(tester, () => world.conversations.setLoadingConversations(false));
    expect(_row, findsOneWidget);

    QuietPayerRow.resetSession();
    await tester.pumpWidget(const SizedBox());
    await _pump(tester, before: (w) => w.conversations.setLoadingConversations(true));
    expect(_row, findsNothing);
  });

  group('shows nothing', () {
    final cases = <String, Future<void> Function(WidgetTester)>{
      'for a yearly payer': (t) => _pump(t, monthly: false),
      'while the plan interval is unknown': (t) => _pump(t, monthly: null),
      'for a free user': (t) => _pump(t, response: _response(plan: PlanType.basic, stripeId: null)),
      'for a cancelled-at-period-end plan': (t) => _pump(t, response: _response(cancelAtPeriodEnd: true)),
      'for an inactive plan': (t) => _pump(t, response: _response(status: SubscriptionStatus.inactive)),
      'when a payment issue row is showing': (t) => _pump(
            t,
            response: _response(issue: const PaymentIssue(status: 'past_due', plan: PlanType.unlimitedV2)),
          ),
      'with a conversation in the last 5 days': (t) =>
          _pump(t, conversations: [_conversation('recent', const Duration(days: 4, hours: 23))]),
      'before the conversation list has anything': (t) => _pump(t, conversations: []),
      'for a phone-mic-only user with no Omi paired': (t) => _pump(t, paired: _none),
      'for another brand of device': (t) =>
          _pump(t, paired: BtDevice(name: 'Plaud', id: 'CC:DD', type: DeviceType.plaud, rssi: 0)),
      'while the Omi is connected': (t) => _pump(t, connected: _omi),
    };
    for (final entry in cases.entries) {
      testWidgets(entry.key, (tester) async {
        await entry.value(tester);
        expect(_row, findsNothing);
        expect(await events(tester), isNot(contains('Subscription Quiet Row Shown')));
      });
    }

    testWidgets('when the conversation list failed to load', (tester) async {
      final world = await _pump(tester);
      await _rebuild(tester, () {
        world.conversations.conversationsLoadFailed = true;
        world.conversations.notifyListeners();
      });
      expect(_row, findsNothing);
    });
  });

  group('shows nothing when the Omi recorded but nothing reached the list', () {
    for (final hold in _serverHolds.entries) {
      testWidgets('when ${hold.key}, and the plan is not read', (tester) async {
        final world = await _pump(tester, response: _holding(hold.value));
        expect(_row, findsNothing);
        expect(world.monthlyReads, 0);
        expect(await events(tester), isNot(contains('Subscription Quiet Row Shown')));
      });
    }

    testWidgets('when the pendant connected in the last 5 days', (tester) async {
      final world = await _pump(tester, lastConnection: () => _now.subtract(const Duration(days: 4, hours: 23)));
      expect(_row, findsNothing);
      expect(world.monthlyReads, 0);
    });

    testWidgets('when the app stored a pendant connection in the last 5 days', (tester) async {
      SharedPreferencesUtil().uid = 'reader-uid';
      PendantAbsence(now: () => _now.subtract(const Duration(days: 2))).recordConnection('reader-uid');
      await _pump(tester);
      expect(_row, findsNothing);
    });

    testWidgets('still shows with empty held fields and a pendant last connected 6 days ago', (tester) async {
      SharedPreferencesUtil().uid = 'reader-uid';
      PendantAbsence(now: () => _now.subtract(const Duration(days: 6))).recordConnection('reader-uid');
      await _pump(tester, response: _nothingHeld());
      expect(_row, findsOneWidget);
    });
  });

  group('every other owner, in the mobile-home-quiet-owner-row-v2 test', () {
    setUp(() => SharedPreferencesUtil().uid = 'owner-uid');

    testWidgets('a paying monthly reader keeps today\'s row, outside the test', (tester) async {
      final world = await _pump(tester, ownerFlag: true);

      expect(_row, findsOneWidget);
      expect(world.ownerFlagReads, 0);
      expect(world.exposures, isEmpty);
      final shown = await sent(tester, 'Subscription Quiet Row Shown');
      expect(shown, hasLength(1));
      expect(shown.single, isNot(contains('owner_audience')));
      await tester.tap(_row);
      await tester.pumpAndSettle();
      expect((await sent(tester, 'Subscription Quiet Row Tapped')).single, isNot(contains('owner_audience')));
    });

    testWidgets('a free owner in the test arm sees the same row and is exposed once', (tester) async {
      tester.view.physicalSize = const Size(402, 300);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final world = await _pump(tester, response: _free, ownerFlag: true);

      expect(_row, findsOneWidget);
      expect(find.text('No recordings in 5 days'), findsOneWidget);
      expect(find.text('Check your Omi.'), findsOneWidget);
      expect(find.byIcon(Icons.chevron_right_rounded), findsOneWidget);
      expect(world.exposures, ['test']);
      expect(world.monthlyReads, 0);
      await writeSurfaceRender(tester, 'home-row-quiet-owner');

      await _rebuild(tester, world.conversations.notifyListeners);
      await tester.pumpWidget(const SizedBox());
      final again = await _pump(tester, response: _free, ownerFlag: true);
      expect(_row, findsOneWidget);
      expect(again.exposures, isEmpty, reason: 'once per app session');
      expect(again.ownerFlagReads, 0, reason: 'an on answer holds for the session');

      final shown = await sent(tester, 'Subscription Quiet Row Shown');
      expect(shown, hasLength(1));
      expect(shown.single, containsPair('owner_audience', 1));
      await tester.tap(_row);
      await tester.pumpAndSettle();
      expect(find.text('device page'), findsOneWidget);
      expect((await sent(tester, 'Subscription Quiet Row Tapped')).single, containsPair('owner_audience', 1));
    });

    testWidgets('a Stripe owner on a yearly, trial or discounted price is in the test', (tester) async {
      final world = await _pump(tester, monthly: false, ownerFlag: true);
      expect(_row, findsOneWidget);
      expect(world.exposures, ['test']);
    });

    testWidgets('still shows with empty held fields and a pendant last connected 6 days ago', (tester) async {
      PendantAbsence(now: () => _now.subtract(const Duration(days: 6))).recordConnection('owner-uid');
      final world = await _pump(tester, response: _nothingHeld(free: true), ownerFlag: true);
      expect(_row, findsOneWidget);
      expect(world.exposures, ['test']);
    });

    testWidgets('control records the exposure and shows nothing', (tester) async {
      final world = await _pump(tester, response: _free, ownerFlag: true, ownerArm: 'control');
      expect(_row, findsNothing);
      expect(world.exposures, ['control']);
      expect(await events(tester), isNot(contains('Subscription Quiet Row Shown')));
    });

    for (final flag in [false, null]) {
      testWidgets('a rule that is ${flag == null ? 'unreadable' : 'off'} shows nothing and exposes nobody',
          (tester) async {
        final world = await _pump(tester, response: _free, ownerFlag: flag);
        expect(world.ownerFlagReads, 1);
        expect(_row, findsNothing);
        expect(world.exposures, isEmpty);
        expect(await events(tester), isNot(contains('Subscription Quiet Row Shown')));
      });
    }

    testWidgets('the exposure waits for the Home tab', (tester) async {
      final home = HomeProvider()..setIndex(HomeProvider.tasksTab);
      addTearDown(home.dispose);
      final world = await _pump(tester, response: _free, ownerFlag: true, home: home);
      expect(world.ownerFlagReads, 0);
      expect(world.exposures, isEmpty);

      home.setIndex(HomeProvider.homeTab);
      await tester.pump();
      await tester.pump();
      expect(world.exposures, ['test']);
      expect(_row, findsOneWidget);
    });

    testWidgets('the row leaves by itself when the Omi connects', (tester) async {
      final world = await _pump(tester, response: _free, ownerFlag: true);
      expect(_row, findsOneWidget);
      await _rebuild(tester, () {
        world.device.connectedDevice = _omi;
        world.device.notifyListeners();
      });
      expect(_row, findsNothing);
    });

    final ineligible = <String, Future<_World> Function(WidgetTester)>{
      'while the Omi is connected': (t) => _pump(t, response: _free, ownerFlag: true, connected: _omi),
      'while the Omi is connecting': (t) =>
          _pump(t, response: _free, ownerFlag: true, before: (w) => w.device.isConnecting = true),
      'with a conversation in the last 5 days': (t) => _pump(t,
          response: _free,
          ownerFlag: true,
          conversations: [_conversation('recent', const Duration(days: 4, hours: 23))]),
      'with no Omi paired': (t) => _pump(t, response: _free, ownerFlag: true, paired: _none),
      'while a conversation is processing': (t) => _pump(t,
          response: _free,
          ownerFlag: true,
          before: (w) =>
              w.conversations.processingConversations = [_conversation('processing', const Duration(minutes: 1))]),
      'while a pendant capture is live': (t) =>
          _pump(t, response: _free, ownerFlag: true, before: (w) => w.capture.liveCaptureSource = 'omi'),
      'while a recording is held': (t) =>
          _pump(t, response: _free, ownerFlag: true, before: (w) => w.held.recordings = [_FakeRecording()]),
      'while pendant audio waits to sync': (t) =>
          _pump(t, response: _free, ownerFlag: true, before: (w) => w.sync.missingWalsOnDevice = [_FakeWal()]),
      'while a v3 live conversation is open': (t) => _pump(t,
          response: _free,
          ownerFlag: true,
          before: (w) => w.v3.live = _conversation('live', const Duration(minutes: 1))),
      'when the yearly-switch read failed': (t) => _pump(t, monthly: null, ownerFlag: true),
      'before the plan is read': (t) => _pump(t, response: _free, ownerFlag: true, planRead: false),
      'with a payment issue': (t) => _pump(t,
          ownerFlag: true,
          response: _response(
              plan: PlanType.basic,
              stripeId: null,
              issue: const PaymentIssue(status: 'past_due', plan: PlanType.basic))),
      'for a paid plan whose interval the app cannot read': (t) =>
          _pump(t, ownerFlag: true, response: _response(stripeId: null)),
      'for a paid plan set to cancel': (t) => _pump(t, ownerFlag: true, response: _response(cancelAtPeriodEnd: true)),
      'when signed out': (t) async {
        SharedPreferencesUtil().uid = '';
        return _pump(t, response: _free, ownerFlag: true);
      },
      for (final hold in _serverHolds.entries)
        'when ${hold.key}': (t) => _pump(t, response: _holding(hold.value, free: true), ownerFlag: true),
      'when the pendant connected in the last 5 days': (t) => _pump(t,
          response: _free, ownerFlag: true, lastConnection: () => _now.subtract(const Duration(days: 4, hours: 23))),
      'when the app stored a pendant connection in the last 5 days': (t) {
        PendantAbsence(now: () => _now.subtract(const Duration(days: 2))).recordConnection('owner-uid');
        return _pump(t, response: _free, ownerFlag: true);
      },
    };
    for (final entry in ineligible.entries) {
      testWidgets('shows nothing and exposes nobody ${entry.key}', (tester) async {
        final world = await entry.value(tester);
        expect(_row, findsNothing);
        expect(world.exposures, isEmpty);
        expect(world.ownerFlagReads, 0);
        expect(await events(tester), isNot(contains('Subscription Quiet Row Shown')));
      });
    }
  });

  // Full Home with the real slot and gate: flutter test --dart-define=OMI_HOME_QUIET_OWNER_ROW=1
  // --dart-define=OMI_RENDER_OUTPUT=<dir> --plain-name 'render quiet owner' <this file>
  if (const String.fromEnvironment('OMI_HOME_QUIET_OWNER_ROW') == '1' && surfaceRenderOutput.isNotEmpty) {
    for (final (name, response, shown) in [
      ('001-mobile-ios-home-quiet-owner-row', _free, true),
      ('002-mobile-ios-home-held-audio-no-quiet-row', _holding(_serverHolds.values.first, free: true), false),
    ]) {
      testWidgets('render quiet owner $name', (tester) async {
        SharedPreferencesUtil().uid = 'owner-uid';
        final usage = UsageProvider(subscriptionRequest: () async => response);
        addTearDown(usage.dispose);
        await usage.fetchSubscription();
        final v3 = ConversationsV3Provider(fetchLive: () async => const ApiSuccess(ConversationsLiveRead(v3: false)));
        addTearDown(v3.dispose);
        await pumpHomeShell(
          tester,
          brightness: Brightness.light,
          conversations: sampleHomeConversations(_now.subtract(const Duration(days: 7))),
          device: AuditDeviceProvider(device: sampleRenderPendant),
          providers: [
            ChangeNotifierProvider<UsageProvider>.value(value: usage),
            ChangeNotifierProvider<ConversationsV3Provider>.value(value: v3),
            ChangeNotifierProvider<SyncProvider>(create: (_) => _FakeSync()),
          ],
        );
        await tester.pump(const Duration(seconds: 1));
        await tester.pump();
        expect(_row, shown ? findsOneWidget : findsNothing);
        await captureRenderFrame(tester, name, outputDir: surfaceRenderOutput);
        await tester.pumpWidget(const SizedBox.shrink());
      });
    }
  }

  test('only yearly-switch answers past the interval check count as a paid monthly price', () {
    wire.GeneratedYearlySwitchResponse answer(String reason, {bool eligible = false}) =>
        wire.GeneratedYearlySwitchResponse(eligible: eligible, reason: reason);

    expect(paidMonthlyFromYearlySwitch(null), isNull);
    expect(paidMonthlyFromYearlySwitch(answer('eligible', eligible: true)), isTrue);
    for (final monthly in ['holdout', 'currency', 'not_offered', 'no_yearly_price', 'no_savings']) {
      expect(paidMonthlyFromYearlySwitch(answer(monthly)), isTrue, reason: monthly);
    }
    for (final other in ['not_monthly', 'trial', 'discounted', 'free_price', 'status', 'unavailable']) {
      expect(paidMonthlyFromYearlySwitch(answer(other)), isFalse, reason: other);
    }
  });
}

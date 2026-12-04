import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/conversations/home/home_prompt_slot.dart';
import 'package:omi/pages/home/widgets/capture_stall_row.dart';
import 'package:omi/pages/home/widgets/payment_issue_row.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/capture_stall_detector.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/enums.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../services/capture/capture_stall_fakes.dart';
import '../../spine/c7_registry_test.dart' show RecordingAdapter;

// Home's capture-stall row (SCA-6567): what is wrong, for how long, and the one
// action that fixes it. The condition is the monitor's to declare; these tests
// cover what the row does with a declaration.

UserSubscriptionResponse _response({PaymentIssue? issue}) => UserSubscriptionResponse(
      subscription: Subscription(
        plan: PlanType.unlimitedV2,
        status: SubscriptionStatus.active,
        stripeSubscriptionId: 'sub_monthly',
      ),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      showSubscriptionUi: true,
      paymentIssue: issue,
    );

ServerConversation _conversation(String id) => ServerConversation(
      id: id,
      createdAt: DateTime.now().subtract(const Duration(minutes: 1)),
      startedAt: DateTime.now().subtract(const Duration(minutes: 1)),
      status: ConversationStatus.completed,
      structured: Structured('Standup', 'Notes.'),
    );

class _FakeDevice extends ChangeNotifier implements DeviceProvider {
  @override
  BtDevice? connectedDevice;
  @override
  BtDevice? pairedDevice;
  @override
  bool havingNewFirmware = false;
  @override
  bool isConnected = false;
  @override
  bool isConnecting = false;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// Only what the in-flight gate reads; the real provider needs the capture and WAL service stacks.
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

class _World {
  _World(UserSubscriptionResponse response) : usage = UsageProvider(subscriptionRequest: () async => response);

  final UsageProvider usage;
  final conversations = ConversationProvider(isSignedIn: () => false);
  final device = _FakeDevice();
  final capture = _FakeCapture();
  final held = _FakeRecordings();
  final sync = _FakeSync();
  final v3 = _FakeV3();
}

/// A real monitor over a real detector with a movable clock, so a declaration
/// is reached the way the app reaches it.
class _Rig {
  _Rig({Future<void> Function()? transferRetry}) {
    monitor = CaptureWedgeMonitor(
      now: () => now,
      featureGate: () async => true,
      track: (event, properties) {},
      bleRetry: (deviceId) async {},
      transferRetry: transferRetry,
      appBuild: () => '987',
      platform: () => 'ios',
      stallDetector: CaptureStallDetector(
        now: () => now,
        store: MemoryCaptureStallStore(),
        recordEnabled: () => false,
        identityEpoch: () => 1,
      ),
      stallTreatment: () async => liveCaptureStall,
    );
    addTearDown(monitor.dispose);
  }

  DateTime now = DateTime(2026, 9, 25, 12);
  late final CaptureWedgeMonitor monitor;

  /// Declares a stall for [observation]: one look, then the floor passing.
  Future<void> declare(CaptureStallObservation observation) async {
    await monitor.observeCaptureStall(observation);
    now = now.add(CaptureStallDetector.stallFloor);
    await monitor.observeCaptureStall(observation);
  }
}

Future<_World> _pump(
  WidgetTester tester, {
  required Widget Function(_World world) child,
  UserSubscriptionResponse? response,
  double textScale = 1,
  void Function(_World)? before,
}) async {
  final world = _World(response ?? _response());
  addTearDown(world.usage.dispose);
  await world.usage.fetchSubscription();
  before?.call(world);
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
      ],
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)),
          child: child!,
        ),
        home: Scaffold(body: CustomScrollView(slivers: [SliverToBoxAdapter(child: child(world))])),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
  return world;
}

final _row = find.byKey(const ValueKey('capture_stall_row'));
final _action = find.byKey(const ValueKey('capture_stall_action'));

CaptureStall _stall(CaptureStallKind kind, {int minutes = 12}) =>
    CaptureStall(kind: kind, since: DateTime(2026, 9, 25, 18), pendingSeconds: minutes * 60);

void main() {
  late RecordingAdapter analytics;

  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({});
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

  group('visibility', () {
    bool visible({
      CaptureStallKind? kind,
      bool capturing = false,
      bool processing = false,
      bool held = false,
      bool waitingOnPendant = false,
      bool liveWindow = false,
    }) =>
        captureStallHomeVisible(
          stall: kind == null ? null : _stall(kind),
          capturing: capturing,
          processing: processing,
          held: held,
          waitingOnPendant: waitingOnPendant,
          liveWindow: liveWindow,
        );

    test('without a stall there is no row', () {
      expect(visible(kind: null), isFalse);
    });

    test('a stall shows unless capture is live, a conversation is being finished, audio is held or a live one is open',
        () {
      for (final kind in CaptureStallKind.values) {
        expect(visible(kind: kind), isTrue);
        expect(visible(kind: kind, capturing: true), isFalse);
        expect(visible(kind: kind, processing: true), isFalse);
        expect(visible(kind: kind, held: true), isFalse);
        expect(visible(kind: kind, liveWindow: true), isFalse);
      }
    });

    test('pendant audio waiting to sync hides the phone row only', () {
      expect(visible(kind: CaptureStallKind.phone, waitingOnPendant: true), isFalse);
      expect(visible(kind: CaptureStallKind.device, waitingOnPendant: true), isTrue);
    });

    test('minutes round down', () {
      expect(
          captureStallMinutes(
              CaptureStall(kind: CaptureStallKind.phone, since: DateTime(2026, 9, 25, 18), pendingSeconds: 719)),
          11);
      expect(captureStallMinutes(_stall(CaptureStallKind.phone, minutes: 12)), 12);
    });
  });

  testWidgets('a phone-queue stall says what is wrong and Fix opens the phone-local details', (tester) async {
    final rig = _Rig();
    await rig.declare(phoneQueued([stallRow('a')]));
    var opened = 0;
    var shown = 0;

    await _pump(
      tester,
      child: (world) => CaptureStallRow(
        stall: rig.monitor.captureStall!,
        monitor: rig.monitor,
        onShown: () async => shown++,
        openDetails: (context) => opened++,
      ),
    );
    expect(find.text("Recordings aren't uploading"), findsOneWidget);
    expect(find.text("12 min are waiting on your phone and haven't moved for 6 h."), findsOneWidget);
    expect(find.descendant(of: _action, matching: find.text('Fix')), findsOneWidget);
    await tester.tap(find.text('Fix'));
    expect(opened, 1);
    await tester.pump();
    expect(shown, 1, reason: 'the first frame is what counts as shown');
    await tester.pump();
    expect(shown, 1, reason: 'once per mount');
  });

  testWidgets('audio stuck on the Omi says how many minutes and Retry runs the transfer retry', (tester) async {
    var retries = 0;
    final rig = _Rig(transferRetry: () async => retries++);
    await rig.declare(deviceHolding(35));

    await _pump(tester, child: (world) => CaptureStallRow(stall: rig.monitor.captureStall!, monitor: rig.monitor));
    expect(find.text('Audio is stuck on your Omi'), findsOneWidget);
    expect(find.text("35 min haven't come off your Omi for 6 h."), findsOneWidget);
    expect(find.descendant(of: _action, matching: find.text('Retry')), findsOneWidget);
    await tester.tap(find.text('Retry'));
    expect(retries, 1);
  });

  testWidgets('the row waits while capture is live or a conversation is being finished', (tester) async {
    final signals = <String, void Function(_World)>{
      'a pendant capture is live': (w) => w.capture.liveCaptureSource = 'omi',
      'a wearable batch recording is running': (w) => w.capture.isPendantBatchRecording = true,
      'a conversation is processing': (w) => w.conversations.processingConversations = [_conversation('p')],
      'a held recording exists': (w) => w.held.recordings = [_FakeRecording()],
      'a v3 live conversation is open': (w) => w.v3.live = _conversation('live'),
    };
    final rig = _Rig();
    await rig.declare(phoneQueued([stallRow('a')]));
    for (final entry in signals.entries) {
      await _pump(
        tester,
        before: entry.value,
        child: (world) => CaptureStallRow(stall: rig.monitor.captureStall!, monitor: rig.monitor),
      );
      expect(_row, findsNothing, reason: entry.key);
      expect(tester.takeException(), isNull);
    }
  });

  testWidgets('pendant audio waiting to sync keeps the phone row away but not the one for audio on the Omi',
      (tester) async {
    final rig = _Rig();
    await rig.declare(phoneQueued([stallRow('a')]));
    await _pump(
      tester,
      before: (w) => w.sync.missingWalsOnDevice = [_FakeWal()],
      child: (world) => CaptureStallRow(stall: rig.monitor.captureStall!, monitor: rig.monitor),
    );
    expect(_row, findsNothing);
    expect(rig.monitor.captureStall, isNotNull, reason: 'the declaration stands; only Home waits');

    final onOmi = _Rig();
    await onOmi.declare(deviceHolding(35));
    await _pump(
      tester,
      before: (w) => w.sync.missingWalsOnDevice = [_FakeWal()],
      child: (world) => CaptureStallRow(stall: onOmi.monitor.captureStall!, monitor: onOmi.monitor),
    );
    expect(_row, findsOneWidget);
  });

  testWidgets('with large text the action drops below the message without overflow', (tester) async {
    final rig = _Rig();
    await rig.declare(deviceHolding(215));
    await _pump(
      tester,
      textScale: 2.4,
      child: (world) => CaptureStallRow(stall: rig.monitor.captureStall!, monitor: rig.monitor),
    );
    expect(tester.takeException(), isNull);
    expect(_row, findsOneWidget);
    final message = tester.getRect(find.text("215 min haven't come off your Omi for 6 h."));
    expect(tester.getRect(_action).top, greaterThanOrEqualTo(message.bottom));
  });

  group("Home's prompt slot", () {
    testWidgets('shows the stall row once the monitor declares it, and drops it when the queue clears', (tester) async {
      final rig = _Rig();
      await _pump(tester, child: (world) => HomePromptSlot(captureMonitor: rig.monitor));
      expect(_row, findsNothing);

      final queued = phoneQueued([stallRow('a')]);
      await rig.declare(queued);
      await tester.pump();
      expect(_row, findsOneWidget);
      expect(find.text("Recordings aren't uploading"), findsOneWidget);

      await rig.monitor.observeCaptureStall(phoneQueued([]));
      await tester.pump();
      expect(_row, findsNothing);
    });

    testWidgets('a payment issue keeps the slot', (tester) async {
      final rig = _Rig();
      await rig.declare(phoneQueued([stallRow('a')]));
      await _pump(
        tester,
        response: _response(issue: const PaymentIssue(status: 'past_due', plan: PlanType.unlimitedV2)),
        child: (world) => HomePromptSlot(captureMonitor: rig.monitor),
      );
      expect(find.byType(PaymentIssueRow), findsOneWidget);
      expect(_row, findsNothing);
    });
  });
}

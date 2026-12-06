// Home's capture surfaces where the app really draws them: the live card at the top of Home, the
// floating Ask Omi bar, the device chip in the header, the sheets they open, and the live page.
// The frame mirrors HomePage's layout; its Ask Omi bar is HomePage._buildChatBar's widget.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';

import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/daily_summary.dart';
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/pages/activity/activity_page.dart';
import 'package:omi/pages/activity/activity_seen.dart';
import 'package:omi/pages/episodes/live_episode_page.dart';
import 'package:omi/pages/home/home_content.dart';
import 'package:omi/pages/home/widgets/battery_info_widget.dart';
import 'package:omi/pages/home/widgets/home_tab_switcher.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/app_update/app_update_notice.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/capture/home_row_telemetry.dart';
import 'package:omi/services/sockets/local_stt_failure.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/phone_call_provider.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/enums.dart';
import 'package:omi/widgets/home_bottom_bar.dart';
import 'package:omi/widgets/header_circle_button.dart';
import 'package:omi/widgets/upgrade_alert.dart';

import '../fakes.dart';
import '../harness.dart';

enum AuditLive { idle, pendant, pendantPaused, phone, phonePaused, phoneAfterPendant, pendantOutage, pendantNoAudio }

/// A capture provider reporting one fixed live state, with a short transcript.
class AuditCaptureProvider extends ChangeNotifier implements CaptureProvider {
  @override
  bool get canStartPhoneMic => live == AuditLive.idle;
  @override
  bool get showPhoneMicStart => canStartPhoneMic;

  @override
  HomeRowTelemetry? get homeRowTelemetry => null;

  @override
  bool get livePreviewNeedsSetup => false;
  @override
  String? get verifiedLiveServerRecordingId => null;
  @override
  LivePreviewController? get livePreview => null;
  @override
  bool get localPreviewAdmitted => false;
  @override
  bool get liveWordsShown => false;

  AuditCaptureProvider(this.live);
  final AuditLive live;
  @override
  LocalSttFailure? get localSttFailure => null;

  @override
  String? get activeRecordingId => null;
  @override
  bool get pendantCaptureVerified => true;

  /// The no-audio variant: the pendant is connected but its audio stopped arriving and recovery
  /// is exhausted.
  @override
  bool get pendantCaptureActionRequired => live == AuditLive.pendantNoAudio;
  @override
  bool get pendantReconnectInFlight => false;
  @override
  bool get transcribingOnPhone => false;

  /// The outage variant: the pendant streams but the server said transcription cannot run.
  bool get _outage => live == AuditLive.pendantOutage;

  bool get _pendant =>
      live == AuditLive.pendant ||
      live == AuditLive.pendantPaused ||
      live == AuditLive.pendantOutage ||
      live == AuditLive.pendantNoAudio;
  bool get _phone => !_pendant && live != AuditLive.idle;

  @override
  String? get liveCaptureSource => _pendant ? 'omi' : (_phone ? 'phone' : null);
  @override
  RecordingState get recordingState => switch (live) {
        AuditLive.idle => RecordingState.stop,
        AuditLive.pendant || AuditLive.pendantOutage || AuditLive.pendantNoAudio => RecordingState.deviceRecord,
        AuditLive.pendantPaused || AuditLive.phonePaused => RecordingState.pause,
        _ => RecordingState.record,
      };
  @override
  bool get havingRecordingDevice => _pendant || live == AuditLive.phoneAfterPendant;
  @override
  BtDevice? get recordingDevice => havingRecordingDevice ? auditPendant : null;
  @override
  bool get isPaused => live == AuditLive.pendantPaused || live == AuditLive.phonePaused;
  @override
  bool get isCallActive => false;
  @override
  bool get isPendantBatchRecording => false;
  @override
  DateTime? get liveCaptureStartedAt =>
      live == AuditLive.idle ? null : DateTime.now().subtract(Duration(seconds: _phone ? 134 : 724));
  @override
  String? get activeCaptureSessionId => live == AuditLive.idle ? null : 'live-audit';
  @override
  List<TranscriptSegment> get segments => (live == AuditLive.idle || live == AuditLive.pendantOutage)
      ? []
      : [
          TranscriptSegment(
              id: 's1',
              text: 'So the plan is to ship the recording changes on Friday.',
              speaker: 'SPEAKER_0',
              isUser: true,
              personId: null,
              start: 0,
              end: 4,
              translations: []),
          TranscriptSegment(
              id: 's2',
              text: 'And let us keep the pendant flow exactly as it is.',
              speaker: 'SPEAKER_1',
              isUser: false,
              personId: null,
              start: 4,
              end: 9,
              translations: []),
        ];
  @override
  List<ConversationPhoto> get photos => const [];
  @override
  int? get offlineRecordingStartedAt => null;
  @override
  Duration? get customSttBufferingDuration => null;
  @override
  MessageServiceStatusEvent? get terminalTranscriptionFailure => _outage
      ? MessageServiceStatusEvent(
          status: 'stt_failed',
          outcome: 'upstream_error',
          provider: 'deepgram',
          retryable: true,
          reason: 'send_failed',
        )
      : null;
  @override
  bool get recordingDeviceServiceReady => true;
  @override
  bool get transcriptServiceReady => true;
  @override
  List<MessageEvent> get transcriptionServiceStatuses => const [];
  @override
  bool get isConversationMarkedForStarring => false;
  @override
  List<String> get taggingSegmentIds => const [];
  @override
  int get segmentsPhotosVersion => 1;
  @override
  String? get topConversationId => null;
  @override
  List<Wal> get unsyncedSessionWals => const [];
  @override
  int get inFlightAudioSeconds => 0;
  // Capture actions a tap may reach; the audit shows the screen the tap leads to, it does not
  // capture audio.
  @override
  Future<void> finishCapture() async {}
  @override
  Future<void> pauseCapture() async {}
  @override
  Future<void> resumeCapture() async {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _CallInProgress extends ChangeNotifier implements PhoneCallProvider {
  @override
  PhoneCallState get callState => PhoneCallState.active;
  @override
  Duration get callDuration => const Duration(minutes: 3, seconds: 10);
  @override
  List<TranscriptSegment> get transcriptSegments => [
        TranscriptSegment(
            id: 'c1',
            text: 'Thanks for calling back, I have the quote ready.',
            speaker: 'SPEAKER_1',
            isUser: false,
            personId: null,
            start: 0,
            end: 4,
            translations: []),
      ];
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

Future<({List<DailySummary> items, bool ok})> _noRecaps() async => (items: const <DailySummary>[], ok: true);

final auditPendant = BtDevice(id: 'd1', name: 'Omi Device', type: DeviceType.omi, rssi: -40);

/// Home as HomePage lays it out: header (device chip, settings), content, the tab bar, and the
/// [Ask Omi | record] row floating above it.
/// Mirrors HomePage's layout: the header, the Home | Tasks switcher, Home, and the floating
/// Ask Omi row.
class HomeFrame extends StatelessWidget {
  const HomeFrame({super.key, this.tasks});

  /// The Tasks page to show instead of Home (Tasks selected in the switcher; no chat bar there).
  final Widget? tasks;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: OmiColors.surface0,
      appBar: AppBar(
        automaticallyImplyLeading: false,
        backgroundColor: Theme.of(context).colorScheme.surface,
        titleSpacing: NavigationToolbar.kMiddleSpacing - (kMinTapTarget - kHeaderCircleDiameter) / 2,
        title: Row(mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
          const Flexible(
            child: Padding(
              padding: EdgeInsets.only(left: (kMinTapTarget - kHeaderCircleDiameter) / 2),
              child: BatteryInfoWidget(),
            ),
          ),
          Row(children: [
            HeaderCircleButton(
              semanticLabel: 'Filter by date',
              onTap: () {},
              icon: FaIcon(FontAwesomeIcons.calendar, size: 16, color: OmiColors.textSecondary),
            ),
            HeaderCircleButton(
              semanticLabel: 'Search',
              onTap: () {},
              icon: Icon(Icons.search, size: 20, color: OmiColors.textSecondary),
            ),
            // As HomePage: a dot on the gear while a store update waits in Settings.
            ListenableBuilder(
              listenable: AppUpdateNotice.instance,
              builder: (context, _) => HeaderCircleButton(
                semanticLabel: 'Settings',
                showDot: AppUpdateNotice.instance.available,
                onTap: () {},
                icon: FaIcon(FontAwesomeIcons.gear, size: 16, color: OmiColors.textSecondary),
              ),
            ),
          ]),
        ]),
      ),
      body: Stack(children: [
        Column(children: [
          HomeTabSwitcher(onTabTap: (_, __) {}),
          Expanded(child: tasks ?? const HomeContentPage()),
        ]),
        if (tasks == null) const HomeChatBarBackdrop(),
        if (tasks == null)
          Positioned(
            left: 16,
            right: 16,
            bottom: homeChatBarOffset(context),
            child: const _AskOmiBar(),
          ),
      ]),
    );
  }
}

/// Copy of HomePage._buildChatBar's look.
class _AskOmiBar extends StatelessWidget {
  const _AskOmiBar();

  @override
  Widget build(BuildContext context) => const HomeAskOmiButton();
}

Future<void> _runHome(
  AuditRun a,
  AuditLive live, {
  bool pendantConnected = false,
  bool call = false,
  Finder? tap,
  Finder? longPress,
  String action = 'Home',
}) async {
  await a.pump(const HomeFrame(), scaffold: false, providers: [
    ChangeNotifierProvider<DeviceProvider>.value(
        value: pendantConnected
            ? AuditDeviceProvider(connected: true, battery: 72, device: auditPendant)
            : AuditDeviceProvider()),
    ChangeNotifierProvider<CaptureProvider>.value(value: AuditCaptureProvider(live)),
    if (call) ChangeNotifierProvider<PhoneCallProvider>.value(value: _CallInProgress()),
  ]);
  if (tap != null) await a.tap(tap);
  if (longPress != null) await a.longPress(longPress);
  await a.shot(action);
}

/// Home's list: five conversations, with the live row in [live]'s state.
Future<void> _runFeed(
  AuditRun a, {
  AuditLive live = AuditLive.idle,
  String? action,
  Future<void> Function(BuildContext home)? then,
}) async {
  final now = DateTime.now();
  ServerConversation convo(String id, String title, String emoji, DateTime at, int minutes) => ServerConversation(
        id: id,
        createdAt: at,
        startedAt: at,
        finishedAt: at.add(Duration(minutes: minutes)),
        structured: Structured(title, 'Overview', emoji: emoji, category: 'work'),
        status: ConversationStatus.completed,
      );
  final today = DateTime(now.year, now.month, now.day);
  final items = [
    convo('h1', 'Device Connection Troubleshooting', '🔧', today.add(const Duration(hours: 9, minutes: 12)), 2),
    convo('h2', 'Trying to Identify a Place', '📍', today.subtract(const Duration(hours: 1, minutes: 42)), 3),
    convo('h3', 'Dinner, a Mall Walk, and Plans for Tomorrow', '🍽️',
        today.subtract(const Duration(hours: 2, minutes: 50)), 49),
    convo('h4', 'Omi Reliability Talk on Stage', '🎤', today.subtract(const Duration(hours: 9)), 31),
    convo('h5', 'Weekly Sync', '📅', today.subtract(const Duration(days: 6, hours: 7)), 32),
  ];
  final conversations = ConversationProvider(
    conversationListFetcher: () async => (items: items, ok: true),
    isSignedIn: () => true,
  )
    ..conversations = items
    ..groupConversationsByDate();
  await a.pump(const HomeFrame(), scaffold: false, providers: [
    ChangeNotifierProvider<DeviceProvider>.value(
        value: live == AuditLive.idle
            ? AuditDeviceProvider()
            : AuditDeviceProvider(connected: true, battery: 89, device: auditPendant)),
    ChangeNotifierProvider<CaptureProvider>.value(value: AuditCaptureProvider(live)),
    ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
  ]);
  if (then != null) {
    await then(a.tester.element(find.byType(HomeContentPage)));
    await a.settle();
  }
  await a.shot(action ?? (live == AuditLive.idle ? 'Open the app: Home' : 'Open the app while recording'));
}

/// Offers [version] on [AppUpdateNotice] for one scenario, as Home's update check does.
void _offerUpdate(String version) {
  AppUpdateNotice.instance.offer(version, openStore: () {});
  addTearDown(AppUpdateNotice.instance.clear);
}

const _updateNotes = '• Faster sync for long recordings\n• Fixes for Bluetooth reconnects';

Future<void> _runLivePage(AuditRun a, AuditLive live) async {
  await a.pump(const LiveEpisodePage(), scaffold: false, providers: [
    ChangeNotifierProvider<CaptureProvider>.value(value: AuditCaptureProvider(live)),
    if (live == AuditLive.pendant ||
        live == AuditLive.pendantPaused ||
        live == AuditLive.pendantOutage ||
        live == AuditLive.pendantNoAudio)
      ChangeNotifierProvider<DeviceProvider>.value(
          value: AuditDeviceProvider(connected: true, battery: 72, device: auditPendant)),
  ]);
  await a.shot('The live page');
}

/// Swaps in a quiet monitor owning one visible BLE episode, so the recovery banner renders on
/// whatever page the scenario pumps. The episode is the zero-byte streak a real stalled link
/// declares (three empty capture sessions — the same seeding the banner widget test uses), so
/// the banner offers the retry-in-place affordances this PR is about. The declaration awaits
/// the feature gate; the audit harness's settle() flushes it long before the first shot.
void _seedVisibleWedgeEpisode() {
  final previous = CaptureWedgeMonitor.instance;
  final monitor = CaptureWedgeMonitor(
    featureGate: () async => true,
    track: (_, __) {},
    bleRetry: (_) async {},
    appBuild: () => 'audit',
    platform: () => 'audit',
  );
  CaptureWedgeMonitor.instance = monitor;
  for (var i = 0; i < CaptureWedgeMonitor.zeroByteThreshold; i++) {
    final handle = monitor.onCaptureSessionConnected(deviceId: auditPendant.id, source: 'omi');
    monitor.onCaptureSessionEnded(handle, binaryBytesSent: 0);
  }
  addTearDown(() {
    CaptureWedgeMonitor.instance = previous;
    monitor.dispose();
  });
}

/// A monitor owning every capture problem Activity lists, so all Needs attention rows render: a
/// pendant that stopped sending audio, a phone disk refusing new recordings, and an upload stalled
/// for hours. Passed into the page directly; the app's instance is untouched.
CaptureWedgeMonitor _seededCaptureAttention() {
  final monitor = CaptureWedgeMonitor(
    featureGate: () async => true,
    track: (_, __) {},
    bleRetry: (_) async {},
    transferRetry: () async {},
    appBuild: () => 'audit',
    platform: () => 'audit',
  );
  final now = DateTime.now();
  monitor.observeStorageAtRisk(
    engagedAt: now.subtract(const Duration(minutes: 95)),
    blockedCount: 3,
    retainedCount: 720,
    reason: 'disk_reserve',
  );
  monitor.observeWalBacklog(
    pendingCount: 5,
    oldestPendingAt: now.subtract(const Duration(hours: 3, minutes: 10)),
    pendingSeconds: 47 * 60,
  );
  for (var i = 0; i < CaptureWedgeMonitor.zeroByteThreshold; i++) {
    final handle = monitor.onCaptureSessionConnected(deviceId: auditPendant.id, source: 'omi');
    monitor.onCaptureSessionEnded(handle, binaryBytesSent: 0);
  }
  return monitor;
}

const _home = 'lib/pages/home/page.dart (Home: live card, Ask Omi bar, device chip)';
const _live = 'lib/pages/episodes/live_episode_page.dart (LiveEpisodePage)';

final captureScenarios = <AuditScenario>[
  AuditScenario(
    id: 'home-feed',
    title: 'Home: every conversation, newest first',
    page: _home,
    state: 'Five conversations across today, yesterday and last week; nothing recording; '
        'one recording waiting to transcribe',
    run: (a) => _runFeed(a),
  ),
  AuditScenario(
    id: 'home-feed-live',
    title: 'Home while the pendant records: live row, then conversations',
    page: _home,
    state: 'Pendant connected and recording; five conversations; one recording waiting',
    run: (a) => _runFeed(a, live: AuditLive.pendant),
  ),
  AuditScenario(
    id: 'home-update-quiet',
    title: 'Home with an update waiting: a dot on the Settings gear',
    page: _home,
    state: 'Installed 1.0.604, store 1.0.605, behind for less than two days; five conversations',
    run: (a) async {
      _offerUpdate('1.0.605');
      await _runFeed(a, action: 'Open the app with a store update waiting');
      expect(find.byKey(const ValueKey('header_dot')), findsOneWidget);
    },
  ),
  AuditScenario(
    id: 'home-update-toast',
    title: 'Home, two days behind: one toast with Update',
    page: _home,
    state: 'Installed 1.0.604, store 1.0.606 (two versions behind); the offer toast is up',
    run: (a) async {
      _offerUpdate('1.0.606');
      // As HomePage.initState: toasts float above the Ask Omi bar while Home is showing.
      addTearDown(OmiFeedback.claimBottomClearance((ctx) => homeChatBarClearance(ctx) - homeBottomInset(ctx)));
      await _runFeed(
        a,
        action: 'Open the app two versions behind',
        then: (home) async {
          unawaited(OmiFeedback.offer(home, home.l10n.updateReadyToast('1.0.606'),
              icon: Icons.system_update_rounded, actionLabel: home.l10n.update, onAction: () {}));
        },
      );
      expect(find.text('Omi 1.0.606 is ready'), findsOneWidget);
      // Let the offer time out so no timer outlives the scenario.
      await a.tester.pump(OmiFeedbackTiming.offer + const Duration(seconds: 1));
      await a.settle();
    },
  ),
  AuditScenario(
    id: 'home-update-required',
    title: 'Home, below the minimum version: the blocking sheet',
    page: _home,
    state: 'The store requires a newer version than the installed 1.0.604',
    run: (a) async {
      _offerUpdate('1.0.606');
      await _runFeed(
        a,
        action: 'Open the app on a version that is no longer supported',
        then: (home) async {
          unawaited(showUpdatePrompt(home, required: true, onUpdate: () {}, onLater: () {}));
        },
      );
      expect(find.text('Update required'), findsOneWidget);
    },
  ),
  AuditScenario(
    id: 'home-update-optional-sheet',
    title: 'Before this change: the optional update sheet at launch',
    page: _home,
    state: 'Installed 1.0.604, store 1.0.605; the sheet every launch used to show (no longer shown for an '
        'optional update)',
    run: (a) async {
      await _runFeed(
        a,
        action: 'Open the app with a store update waiting (old behavior)',
        then: (home) async {
          unawaited(
              showUpdatePrompt(home, required: false, releaseNotes: _updateNotes, onUpdate: () {}, onLater: () {}));
        },
      );
      expect(find.text('Update available'), findsOneWidget);
    },
  ),
  AuditScenario(
    id: 'home-feed-live-not-transcribing',
    title: 'Home while the pendant records but transcription is down',
    page: _home,
    state: 'Pendant connected and recording; the server said it cannot transcribe, so audio is kept '
        'and transcribed later. Neutral: the accent live dot, no amber',
    run: (a) => _runFeed(a, live: AuditLive.pendantOutage),
  ),
  AuditScenario(
    id: 'home-feed-live-no-audio',
    title: 'Home while the pendant is connected but its audio stopped',
    page: _home,
    state: 'Pendant connected; its audio never arrives and recovery is exhausted. The one amber '
        'state: the dot and outline turn amber, with Reconnect',
    run: (a) => _runFeed(a, live: AuditLive.pendantNoAudio),
  ),
  AuditScenario(
    id: 'home-feed-live-paused',
    title: 'Home while the pendant is paused',
    page: _home,
    state: 'Pendant connected and paused by the user; a grey dot',
    run: (a) => _runFeed(a, live: AuditLive.pendantPaused),
  ),
  AuditScenario(
    id: 'home-header',
    title: 'Home, nothing recording, pendant connected',
    page: _home,
    state: 'An Omi pendant connected at 72% battery; nothing recording',
    run: (a) => _runHome(a, AuditLive.idle, pendantConnected: true),
  ),
  AuditScenario(
    id: 'home-capture-idle',
    title: 'Home, nothing recording, no pendant',
    page: _home,
    state: 'No device; nothing recording',
    run: (a) => _runHome(a, AuditLive.idle),
  ),
  AuditScenario(
    id: 'home-capture-pendant-live',
    title: 'Pendant recording',
    page: _home,
    state: 'The pendant streams; the pill shows the latest line, not the session clock',
    run: (a) => _runHome(a, AuditLive.pendant, pendantConnected: true),
  ),
  AuditScenario(
    id: 'home-capture-link-stall',
    title: 'Pendant recording, link stalled',
    page: _home,
    state: 'The pendant streams, but the BLE link stalled: Home shows no banner; Activity in Settings lists the stall',
    run: (a) {
      _seedVisibleWedgeEpisode();
      return _runHome(a, AuditLive.pendant, pendantConnected: true);
    },
  ),
  AuditScenario(
    id: 'home-capture-pendant-paused',
    title: 'Pendant paused',
    page: _home,
    state: 'The user paused the pendant',
    run: (a) => _runHome(a, AuditLive.pendantPaused, pendantConnected: true),
  ),
  AuditScenario(
    id: 'home-capture-call-live',
    title: 'Omi phone call',
    page: _home,
    state: 'An Omi call is active, 3:10 in',
    run: (a) => _runHome(a, AuditLive.idle, call: true),
  ),
  AuditScenario(
    id: 'conversation-live-pendant',
    title: 'Live page, pendant',
    page: _live,
    state: 'The pendant records; two transcript lines',
    run: (a) => _runLivePage(a, AuditLive.pendant),
  ),
  AuditScenario(
    id: 'conversation-live-recovery-banner',
    title: 'Live page, pendant, link stalled',
    page: _live,
    state: 'The pendant streams, but the BLE link stalled: the header reads Reconnecting and one '
        'line under it names the cause with Reconnect, which retries in place. No card, no dismiss',
    run: (a) {
      _seedVisibleWedgeEpisode();
      return _runLivePage(a, AuditLive.pendant).then((_) async {
        // The seeded episode is the retryable kind (zero-byte streak), so the line must offer
        // the in-place retry this scenario exists to audit, not the manual-reconnect variant.
        expect(find.text('Omi isn\'t sending audio'), findsOneWidget);
        expect(find.text('Reconnect'), findsOneWidget);
      });
    },
  ),
  AuditScenario(
    id: 'activity-capture-attention',
    title: 'Activity: capture problems under Needs attention',
    page: 'lib/pages/activity/activity_page.dart (ActivityPage)',
    state: 'The pendant stopped sending audio, phone storage is full with three recordings blocked, '
        'and an upload stalled three hours with five recordings (47 minutes of audio) waiting; no '
        'recaps, changes, or server attention',
    run: (a) async {
      final monitor = _seededCaptureAttention();
      addTearDown(monitor.dispose);
      var stored = DateTime.now().subtract(const Duration(days: 1)).millisecondsSinceEpoch;
      final seen = ActivitySeen(read: () => stored, write: (v) => stored = v);
      await a.pump(
        ActivityPage(
          seen: seen,
          captureWedgeMonitor: monitor,
          probeDreamReport: () async => false,
          loadRecaps: _noRecaps,
          loadChanges: ({cursor}) async => const ApiSuccess(ReviewChangesPage(changes: [])),
        ),
        scaffold: false,
      );
      // The seeded link stall declares behind the feature gate and one automatic retry; let both
      // settle so its row is on screen with the others.
      await a.tester.pump();
      await a.tester.pump(const Duration(milliseconds: 100));
      expect(find.byKey(const Key('activity_attention_capture_link')), findsOneWidget);
      expect(find.byKey(const Key('activity_attention_storage')), findsOneWidget);
      expect(find.byKey(const Key('activity_attention_upload_stalled')), findsOneWidget);
      await a.shot('Open Activity: capture problems sit under Needs attention');
    },
  ),
  AuditScenario(
    id: 'activity-sync-stall',
    title: 'Activity: a full day of sync silence',
    page: 'lib/pages/activity/activity_page.dart (ActivityPage)',
    state: 'The sync watchdog declared a stall: no BLE audio, no WAL accepted, no batch finalized '
        'for 26 hours; no other capture problem, recaps, changes, or server attention',
    run: (a) async {
      final monitor = CaptureWedgeMonitor(
        featureGate: () async => true,
        track: (_, __) {},
        bleRetry: (_) async {},
        transferRetry: () async {},
        appBuild: () => 'audit',
        platform: () => 'audit',
      );
      addTearDown(monitor.dispose);
      monitor.observeSyncSilence(
        stalled: true,
        since: DateTime.now().subtract(const Duration(hours: 26)),
      );
      var stored = DateTime.now().subtract(const Duration(days: 1)).millisecondsSinceEpoch;
      final seen = ActivitySeen(read: () => stored, write: (v) => stored = v);
      await a.pump(
        ActivityPage(
          seen: seen,
          captureWedgeMonitor: monitor,
          probeDreamReport: () async => false,
          loadRecaps: _noRecaps,
          loadChanges: ({cursor}) async => const ApiSuccess(ReviewChangesPage(changes: [])),
        ),
        scaffold: false,
      );
      expect(find.byKey(const Key('activity_attention_sync_stalled')), findsOneWidget);
      expect(find.text("Omi isn't syncing"), findsOneWidget);
      // The only capture problem: no other attention row shares the section.
      expect(find.byKey(const Key('activity_attention_upload_stalled')), findsNothing);
      await a.shot('Open Activity: the sustained sync stall sits under Needs attention');
    },
  ),
  AuditScenario(
    id: 'conversation-live-no-audio',
    title: 'Live page, pendant connected but no audio',
    page: _live,
    state: 'The pendant is connected but its audio stopped and recovery is exhausted: the header '
        'reads No audio from pendant with an amber dot',
    run: (a) => _runLivePage(a, AuditLive.pendantNoAudio),
  ),
  AuditScenario(
    id: 'conversation-live-outage',
    title: 'Live page, transcription unavailable',
    page: _live,
    state: 'The pendant streams but transcription is down: a short Not-transcribing app bar, '
        'no wedge banner (the STT outage owns none), and the truthful unavailable placeholder',
    run: (a) => _runLivePage(a, AuditLive.pendantOutage).then((_) async {
      // A terminal transcription failure is not a BLE wedge: it must not grow a
      // recovery banner for an unrelated failure the page never declared.
      expect(find.text('Omi isn\'t sending audio'), findsNothing);
    }),
  ),
];

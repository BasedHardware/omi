import 'package:omi/pages/conversations/widgets/live_running_length.dart';
import 'package:clock/clock.dart';
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:omi/services/experiments/home_empty_listening_hint.dart';
import 'package:omi/services/experiments/home_sample_conversation_gate.dart';
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/widgets/shimmer_with_timeout.dart';
import 'package:omi/widgets/top_bar_glass.dart';
import 'package:omi/widgets/footer_glass.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:visibility_detector/visibility_detector.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/api_presentation.dart';
import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_speakers.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/conversations_v3.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/backend/schema/episode.dart';
import 'package:omi/backend/schema/folder.dart';
import 'package:omi/backend/schema/gen/flags_wire.g.dart' show GeneratedClientFlag;
import 'package:omi/backend/schema/gen/speaker_tag_prompts_wire.g.dart';
import 'package:omi/backend/schema/pending_work.dart';
import 'package:omi/backend/schema/review.dart' show ReviewChangesPage;
import 'package:omi/pages/activity/activity_log_page.dart';
import 'package:omi/pages/conversations/home/home_prompt_slot.dart';
import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/services/auth/auth_token_result.dart' show AuthSessionSnapshot;
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/env/env.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/conversation_detail/widgets/live_summary_section.dart';
import 'package:omi/pages/conversation_detail/widgets/summary_tab.dart';
import 'package:omi/pages/conversations/widgets/live_conversation_end_button.dart';
import 'package:omi/pages/conversations/conversations_page.dart';
import 'package:omi/pages/conversations/widgets/conversation_list_item.dart';
import 'package:omi/pages/conversations/widgets/recording_list_item.dart';
import 'package:omi/pages/conversation_detail/widgets.dart' show ConversationTitleField;
import 'package:omi/pages/conversations/widgets/date_list_item.dart';
import 'package:omi/pages/conversations/widgets/empty_conversations.dart';
import 'package:omi/pages/conversations/home/home_live_rows.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/conversations/home/home_model.dart';
import 'package:omi/pages/conversations/home/home_locked_row.dart';
import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/utils/reliability_experiments.dart';
import 'package:omi/pages/conversations/widgets/conversation_state_tile.dart';
import 'package:omi/pages/conversations/widgets/day_summary_link.dart';
import 'package:omi/pages/episodes/live_episode_page.dart';
import 'package:omi/pages/home/home_navigation.dart';
import 'package:omi/pages/episodes/finish_capture.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/episode_provider.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/phone_call_provider.dart';
import 'package:omi/providers/speaker_tag_prompts_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/finish_outcome.dart';
import 'package:omi/services/capture/capture_mute_source.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/empty_recording_notice.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/capture/optimistic_processing.dart';
import 'package:omi/services/conversation_summary_stream.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/services/wals/wal.dart' show Wal;
import 'package:omi/services/wals/wal_derived_views.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/enums.dart';
import 'package:omi/widgets/conversation_bottom_bar.dart' show ConversationTab;

import '../../helpers/sfpro_font_fixtures.dart';
import '../../helpers/transcription_hold_wire.dart';
import '../../support/recording_analytics.dart';

// v3 Home (recordings and conversations), on the hermetic fixture of perf/scroll_home_notify_test.dart.

class _StubDeviceProvider extends ChangeNotifier implements DeviceProvider {
  @override
  BtDevice? get connectedDevice => connected ? paired : null;
  bool connected = false;
  @override
  bool get supportsInteractiveTutorial => false;
  void disconnect() {
    connected = false;
    notifyListeners();
  }

  /// A paired wearable by default, so other layouts render with a device.
  BtDevice? paired = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);

  @override
  BtDevice? get pairedDevice => paired;

  /// The persisted pairing a cold start has before [pairedDevice] hydrates (DeviceProvider's rule).
  bool rememberedInPrefs = false;

  @override
  bool get hasRememberedDevice => paired?.id.isNotEmpty ?? rememberedInPrefs;

  @override
  bool get isConnected => connected;

  @override
  bool get isConnecting => false;

  @override
  bool get havingNewFirmware => false;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _StubConnectivityProvider extends ChangeNotifier implements ConnectivityProvider {
  @override
  bool get isConnected => true;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _StubPhoneCallProvider extends ChangeNotifier implements PhoneCallProvider {
  PhoneCallState state = PhoneCallState.idle;

  @override
  PhoneCallState get callState => state;

  @override
  Duration get callDuration => Duration.zero;

  @override
  List<TranscriptSegment> get transcriptSegments => const [];

  void set(PhoneCallState next) {
    state = next;
    notifyListeners();
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _StubSyncProvider extends ChangeNotifier implements SyncProvider {
  @override
  final WalDerivedViews derivedWals = WalDerivedViews(const []);

  double _progress = 0.25;
  void ping() {
    _progress += 0.01;
    notifyListeners();
  }

  @override
  SyncState get syncState =>
      SyncState(status: SyncStatus.syncing, phase: SyncPhase.uploadingToCloud, progress: _progress);

  @override
  bool get isSyncing => true;

  @override
  List<Wal> get attentionWals => const [];

  @override
  List<Wal> get allWals => const [];

  @override
  List<Wal> get uploadedWals => const [];

  @override
  List<Wal> get displaySortedWals => const [];

  @override
  bool get isRateLimited => false;

  @override
  bool get uploadsFailing => false;

  @override
  ({int doneSeconds, int totalSeconds, bool tracked}) get offlineServerProcessingSeconds =>
      (doneSeconds: 0, totalSeconds: 0, tracked: false);

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _StubLocalRecordings extends ChangeNotifier implements LocalRecordingsProvider {
  _StubLocalRecordings([this.recordings = const []]);

  @override
  final List<LocalRecording> recordings;

  @override
  bool get hasOwnerUnknownAudio => false;

  @override
  bool isPlaying(LocalRecording recording) => false;

  @override
  bool canPlay(LocalRecording recording) => false;

  @override
  Future<void> refresh() async {}

  @override
  Future<void> refreshExportAvailability() async {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _NoopBle implements CaptureBleListeners {
  @override
  void addBatchRecordingFinalizedListener(void Function(String) callback) {}

  @override
  void removeBatchRecordingFinalizedListener(void Function(String) callback) {}
}

class _PhoneSync {
  int getInFlightSeconds() => 0;

  List<dynamic> getSessionUnsyncedWals(int start) => const [];

  List<dynamic> getSessionWals(int start) => const [];
}

class _Syncs {
  final phone = _PhoneSync();
}

class _WalService implements IWalService {
  @override
  dynamic getSyncs() => _Syncs();

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// The phone's own recogniser with scripted lines.
class _HeardOnPhone extends ChangeNotifier implements LivePreviewController {
  @override
  bool get vendorFallbackActive => false;

  @override
  final List<LivePreviewLine> lines = [];

  void say(String id, String text, DateTime startedAt) {
    lines.add(LivePreviewLine(id: id, text: text, isFinal: false, startedAt: startedAt));
    notifyListeners();
  }

  @override
  bool get admitted => true;

  @override
  String? get latestLine => lines.isEmpty ? null : lines.last.text;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// A pendant capture in progress; nothing reaches the device or the network.
class _LiveCapture extends CaptureProvider {
  void ping() => notifyListeners();
  _LiveCapture()
      : super(
          walService: _WalService(),
          connectivity: CaptureConnectivityBoundary(
              initiallyConnected: true, changes: const Stream.empty(), isConnected: () => true),
          bleListeners: _NoopBle(),
          inProgressConversationLoader: () async {},
          localSegmentStore: LocalSegmentStore.disabled(),
        );

  String source = 'omi';
  @override
  String? get liveCaptureSource => streaming ? source : null;

  /// Device mute and pendant audio verification, when a test sets them.
  bool? paused;
  bool? verified;

  @override
  bool get isPaused => paused ?? super.isPaused;

  @override
  RecordingState get recordingState => paused == true ? RecordingState.pause : super.recordingState;

  @override
  bool get pendantCaptureVerified => verified ?? super.pendantCaptureVerified;

  @override
  bool get showPhoneMicStart => canStartPhoneMic;

  @override
  bool get canStartPhoneMic => !streaming;

  bool streaming = true;

  /// The phone's own recogniser, when a test gives the capture one.
  LivePreviewController? heardOnPhone;

  @override
  LivePreviewController? get livePreview => heardOnPhone ?? super.livePreview;

  @override
  String? activeRecordingId = 'capture-1';
  ServerConversation Function(String?)? onManualEnd;
  void Function(ServerConversation)? onDrainFailed;

  @override
  String? topConversationId = 'conv-0-live';

  bool segmentsFromSocket = true;

  @override
  Iterable<String> get locallyReceivedSegmentIds =>
      segmentsFromSocket ? segments.map((segment) => segment.id) : super.locallyReceivedSegmentIds;

  /// Taps on End: the pendant double-tap's action, without draining a real capture.
  int endCalls = 0;
  int pauseCalls = 0;
  CaptureMuteSource? pauseSource;

  @override
  Future<void> pauseCapture({CaptureMuteSource source = CaptureMuteSource.other}) async {
    pauseCalls++;
    pauseSource = source;
  }

  String? endedLiveId;

  int finishCalls = 0;
  String? finishedRecordingId;
  String? finishedLiveId;
  String recordingToProcess = 'rec-1';
  final closedRecordingIds = <String>{};

  @override
  bool hasClosedServerRecording(String recordingId) => closedRecordingIds.contains(recordingId);

  @override
  Future<InProgressProcessOutcome> finishCaptureWithOutcome({String? liveConversationId}) async {
    finishCalls++;
    finishedRecordingId = recordingToProcess;
    finishedLiveId = liveConversationId;
    onManualEnd?.call(liveConversationId);
    return InProgressProcessOutcome(
      response: CreateConversationResponse(
        messages: const [],
        conversation: _conversation(
          recordingToProcess,
          _now,
          '',
          v3: const ConversationV3Fields(recording: true, tileState: ConversationTileState.transcribing),
        ),
      ),
    );
  }

  /// Keeps the segments and ownership visible until End's local drain settles.
  Completer<void>? drain;
  // The real controller keeps the verified pendant recording after a successful close.
  bool keepVerifiedAfterClose = false;

  @override
  String? verifiedLiveServerRecordingId;

  @override
  Future<void> forceProcessingCurrentConversation(
      {bool manualFinish = false, String? liveConversationId, int? pendantEndPacket, DateTime? tappedAt}) async {
    endCalls++;
    endedLiveId = liveConversationId;
    final row = manualFinish ? onManualEnd?.call(liveConversationId) : null;
    try {
      await drain?.future;
    } catch (_) {
      if (row != null) onDrainFailed?.call(row);
      rethrow;
    }
    segments = [];
    if (!keepVerifiedAfterClose) verifiedLiveServerRecordingId = null;
    notifyListeners();
  }
}

final _now = DateTime(2026, 11, 16, 12, 30);

ServerConversation _conversation(String id, DateTime start, String title,
        {ConversationV3Fields? v3,
        ConversationStatus status = ConversationStatus.completed,
        Duration length = const Duration(minutes: 25),
        DateTime? lastSpeech,
        List<TranscriptSegment> segments = const [],
        bool summaryRetryable = false}) =>
    ServerConversation(
      id: id,
      status: status,
      summaryRetryable: summaryRetryable,
      speakerResolution: const ConversationSpeakers(status: 'resolved', participantSpeakerIds: [0]),
      createdAt: start,
      startedAt: start,
      finishedAt: v3?.tileState == ConversationTileState.live ? lastSpeech : start.add(length),
      structured: Structured(title, v3?.tileState == ConversationTileState.live ? '' : 'Overview of $title.',
          emoji: '💬', category: 'work'),
      transcriptSegments: segments,
      v3: v3,
    );

TranscriptSegment _said(String id, String text, double start, double end, {bool user = true}) => TranscriptSegment(
    id: id,
    text: text,
    speaker: user ? 'SPEAKER_00' : 'SPEAKER_01',
    isUser: user,
    personId: null,
    start: start,
    end: end,
    translations: []);

/// What was said so far in the conversation in progress: an 11-minute speech span, the length its
/// Home row and its page both show.
final _liveSoFar = [
  _said('l1', 'Okay, launch checklist. The venue confirmed Thursday the 26th.', 0, 6),
  _said('l2', 'Deposit is due Friday, so I will send it tomorrow morning.', 7, 12, user: false),
  _said('l3', 'Capacity is 180 seated. We need to cut the list by about twenty.', 300, 306),
  _said('l4', 'Priya sends the speaker bios by Tuesday; I own the slide order.', 640, 660, user: false),
];

const _done = ConversationV3Fields(kind: 'conversation', tileState: ConversationTileState.done, titleLocked: true);

/// Home for a v3 account: two finished conversations today (one still being written), one hidden
/// from Home, one yesterday, and the conversation in progress from the live read.
class _Home {
  final device = _StubDeviceProvider();
  final phone = _StubPhoneCallProvider();
  _Home({required this.v3, this.remembered = true, this.page, this.cache});

  final _PageGate? page;
  final ConversationCacheLoader? cache;

  final bool v3;

  /// False: the first launch after this build, before the switch has ever answered.
  final bool remembered;
  int episodeCalls = 0;
  int liveReads = 0;

  /// Reads of the open conversation by its detail page, and the state those reads return.
  int detailReads = 0;
  ConversationTileState detailState = ConversationTileState.live;

  List<TranscriptSegment> detailSegments = _liveSoFar;
  Completer<void>? detailBarrier;
  bool detailFails = false;
  bool detailDenied = false;
  bool detailHidden = false;

  Future<({ServerConversation? item, bool ok, bool inaccessible, bool transcriptUnavailable})> detailResult(
      String id) async {
    final item = await detailRead(id);
    return (
      item: detailDenied ? null : item,
      ok: item != null,
      inaccessible: detailDenied,
      transcriptUnavailable: false
    );
  }

  Future<ServerConversation?> detailRead(String id) async {
    detailReads++;
    await detailBarrier?.future;
    if (id != liveId || detailFails) return null;
    return _conversation(id, liveStart, liveTitle,
        lastSpeech: _now.subtract(const Duration(minutes: 9)),
        segments: detailSegments,
        v3: ConversationV3Fields(
            kind: 'conversation', tileState: detailState, homeHidden: detailHidden, recordingIds: liveRecordingIds));
  }

  /// False once the conversation in progress has closed.
  bool liveOpen = true;
  bool liveOffline = false;
  String liveOverview = '';
  String liveId = 'live-1';

  /// The server's title for the conversation in progress; empty until the server names it.
  String liveTitle = 'Launch checklist';

  /// The live window's start, and whether Home hides it.
  late DateTime liveStart = _now.subtract(const Duration(minutes: 20));
  bool liveHidden = false;
  bool liveFailed = false;
  List<String> liveRecordingIds = const ['rec-1'];
  final sync = _StubSyncProvider();
  late final _LiveCapture capture = _LiveCapture()
    ..segments = [
      // The same segment the open window's transcript ends with: this phone's capture is in it.
      TranscriptSegment(
          id: 'l4',
          text: 'Doors at six.',
          speaker: 'SPEAKER_00',
          isUser: true,
          personId: null,
          start: 0,
          end: 2,
          translations: []),
    ];
  late final EpisodeProvider episodes = EpisodeProvider(
    fetchPage: (from, to, {cursor}) async {
      episodeCalls++;
      return const ApiSuccess(EpisodePageRead(enabled: true));
    },
    fetchLive: () async {
      episodeCalls++;
      return ApiSuccess(EpisodeRead(
        enabled: true,
        episode: Episode(
          id: 'ep1',
          live: true,
          startedAt: _now.subtract(const Duration(minutes: 24)),
          lastActivityAt: _now,
          title: 'Live capture',
          bullets: const [],
          people: const [],
          items: const [],
          moments: const [],
          conversationIds: const [],
          stateUpdatedAt: _now,
        ),
      ));
    },
    lookup: (_) async {
      episodeCalls++;
      return const ApiSuccess(EpisodeRead.disabled);
    },
    wrapUp: (id, {conversationId}) async => const ApiFailure(ApiProblem(ApiProblemKind.transport)),
    dismiss: (id, itemId) async => const ApiFailure(ApiProblem(ApiProblemKind.transport)),
    clock: () => _now,
  )..suppressed = () => conversationsV3.v3;
  late final ConversationsV3Provider conversationsV3 = ConversationsV3Provider(
    uid: () => SharedPreferencesUtil().uid,
    // Steady state: the last answer is remembered for this account. (The very first launch after the
    // switch turns on makes one episode read before the first live answer lands.)
    cached: remembered ? 'owner-1:${v3 ? 1 : 0}' : '',
    fetchLive: () async {
      liveReads++;
      if (liveOffline) return const ApiFailure(ApiProblem(ApiProblemKind.transport));
      return ApiSuccess(
        ConversationsLiveRead(
          v3: v3,
          conversation: v3 && liveOpen
              ? (_conversation(
                  liveId, liveStart, liveTitle,
                  // The server's finished_at for an open window is its last speech: 11 minutes in.
                  lastSpeech: _now.subtract(const Duration(minutes: 9)),
                  segments: _liveSoFar,
                  v3: ConversationV3Fields(
                    kind: 'conversation',
                    tileState: liveFailed ? ConversationTileState.failed : ConversationTileState.live,
                    homeHidden: liveHidden,
                    recordingIds: liveRecordingIds,
                  ),
                )..structured.overview = liveOverview)
              : null,
        ),
      );
    },
  );
  void publishManualEnds() {
    capture.onManualEnd = (id) {
      final pending = OptimisticProcessingPlaceholder.conversation();
      final sourceId = capture.verifiedLiveServerRecordingId ?? capture.recordingToProcess;
      conversationsV3.startManualFinish(pending, capture.hasClosedServerRecording(sourceId) ? null : sourceId,
          liveConversationId: id, captureId: capture.activeRecordingId);
      return pending;
    };
    capture.onDrainFailed = (row) => conversationsV3.settleManualFinish(row, null);
  }

  late final _Conversations conversations = _Conversations(gate: page, cache: cache)
    ..conversations = page != null
        ? []
        : [
            // A phone call that started after the conversation in progress: still sorts below it.
            _conversation('c-call', DateTime(2026, 11, 16, 12, 20), 'Call from the printer', v3: null),
            // The capture socket delivered a recording: never a row.
            _conversation('rec-1', DateTime(2026, 11, 16, 12, 15), 'Recording',
                v3: const ConversationV3Fields(recording: true)),
            _conversation('c-transcribing', DateTime(2026, 11, 16, 11, 20), 'Call with the venue',
                v3: const ConversationV3Fields(kind: 'conversation', tileState: ConversationTileState.transcribing)),
            _conversation('c-writing', DateTime(2026, 11, 16, 10, 30), 'Hiring plan',
                v3: const ConversationV3Fields(kind: 'conversation', tileState: ConversationTileState.writing)),
            _conversation('c-hidden', DateTime(2026, 11, 16, 9, 45), 'Television in the kitchen',
                v3: const ConversationV3Fields(kind: 'media', homeHidden: true, tileState: ConversationTileState.done)),
            _conversation('c-today', DateTime(2026, 11, 16, 9, 0), 'Standup', v3: _done),
            _conversation('c-yesterday', DateTime(2026, 11, 15, 15, 0), 'Design review', v3: _done),
            _conversation('c-yesterday-2', DateTime(2026, 11, 15, 11, 10), 'Lunch with Sam',
                v3: const ConversationV3Fields(kind: 'conversation', tileState: ConversationTileState.done)),
            // Its summary failed for good: it is in Activity with its Try Again, not on Home (SCA-5226).
            _conversation('c-failed', DateTime(2026, 11, 15, 9, 30), 'Vendor call',
                v3: const ConversationV3Fields(kind: 'conversation', tileState: ConversationTileState.failed)),
          ]
    ..groupConversationsByDate();
}

/// The first page of a cold-start Home: held until released, then answered with [answer].
class _PageGate {
  _PageGate({this.api});

  final ConversationApi? api;
  Completer<void>? held;
  ({List<ServerConversation> items, bool ok}) answer = (items: <ServerConversation>[], ok: true);
  int reads = 0;

  /// Rows on the list when the page was last asked for.
  int rowsWhenAsked = -1;

  _Conversations? _list;

  Future<({List<ServerConversation> items, bool ok})> read() async {
    reads++;
    rowsWhenAsked = _list?.conversations.length ?? -1;
    await held?.future;
    return answer;
  }
}

Widget _app(_Home home,
    {Key? boundary, ThemeData? theme, List<LocalRecording> recordings = const [], UsageProvider? usage}) {
  return RepaintBoundary(
      key: boundary,
      child: MultiProvider(
        providers: [
          ChangeNotifierProvider<ConversationProvider>.value(value: home.conversations),
          ChangeNotifierProvider<AppProvider>.value(value: AppProvider()),
          ChangeNotifierProvider<CaptureProvider>.value(value: home.capture),
          ChangeNotifierProvider<ConversationsV3Provider>.value(value: home.conversationsV3),
          ChangeNotifierProvider<EpisodeProvider>.value(value: home.episodes),
          ChangeNotifierProvider<LocalRecordingsProvider>.value(value: _StubLocalRecordings(recordings)),
          ChangeNotifierProvider<FolderProvider>.value(value: FolderProvider(foldersFetcher: () async => <Folder>[])),
          ChangeNotifierProvider<HomeProvider>.value(value: HomeProvider()),
          ChangeNotifierProvider<DeviceProvider>.value(value: home.device),
          ChangeNotifierProvider<PhoneCallProvider>.value(value: home.phone),
          ChangeNotifierProvider<SpeakerTagPromptsProvider>.value(
            value: SpeakerTagPromptsProvider(
              fetchPrompts: () async => const ApiSuccess(GeneratedSpeakerTagPromptsResponse()),
            ),
          ),
          ChangeNotifierProvider<SyncProvider>.value(value: home.sync),
          ChangeNotifierProvider<ConnectivityProvider>.value(value: _StubConnectivityProvider()),
          ChangeNotifierProvider<PeopleProvider>.value(
            value: PeopleProvider(loadPeople: () async => const PeopleListResponse(people: [])),
          ),
          ChangeNotifierProvider<UsageProvider>.value(value: usage ?? UsageProvider()),
          ChangeNotifierProvider<IntegrationProvider>.value(
            value: IntegrationProvider(
              fetchStatus: (_) async => null,
              saveStatus: (_, __) async => false,
              deleteStatus: (_) async => false,
              persistPref: (_, __) async {},
            ),
          ),
          ChangeNotifierProxyProvider2<AppProvider, ConversationProvider, ConversationDetailProvider>(
            create: (_) => ConversationDetailProvider(fetchConversationResult: home.detailResult),
            update: (_, app, conversations, previous) =>
                (previous?..setProviders(app, conversations)) ??
                ConversationDetailProvider(fetchConversationResult: home.detailResult),
          ),
        ],
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          theme: theme,
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: const [Locale('en')],
          home: Scaffold(
            body: ConversationsPage(
              requestInitialLoad: home.page != null,
              openDaySummary: (_) async => const ApiFailure(ApiProblem(ApiProblemKind.transport)),
              pendingWork: PendingWorkStore(
                loadPending: () async => const ApiSuccess(PendingWorkSnapshot.disabled),
                loadAttention: () async => const ApiSuccess(AttentionItemsPage.disabled),
              ),
            ),
          ),
        ),
      ));
}

Future<_Home> _pumpHome(WidgetTester tester,
    {required bool v3,
    bool remembered = true,
    Key? boundary,
    ThemeData? theme,
    Size? size,
    List<LocalRecording> recordings = const [],
    UsageProvider? usage,
    void Function(_Home home)? prepare,
    _PageGate? page,
    ConversationCacheLoader? cache,
    bool liveOpen = true,
    bool sampleConversation = false}) async {
  tester.view.physicalSize = size ?? const Size(800, 1600);
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  HomeSampleConversationGate.debugSetFlag(sampleConversation);
  addTearDown(HomeSampleConversationGate.debugReset);
  final home = _Home(v3: v3, remembered: remembered, page: page, cache: cache)..liveOpen = liveOpen;
  prepare?.call(home);
  await tester.pumpWidget(_app(home, boundary: boundary, theme: theme, recordings: recordings, usage: usage));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 300));
  await tester.pump(const Duration(milliseconds: 300));
  return home;
}

Future<void> _dispose(WidgetTester tester, _Home home) async {
  await tester.pumpWidget(const SizedBox.shrink());
  await tester.pump(const Duration(seconds: 1));
  home.capture.dispose();
  home.conversations.dispose();
  home.episodes.dispose();
  home.conversationsV3.dispose();
  home.sync.dispose();
}

class _Conversations extends ConversationProvider {
  _Conversations({_PageGate? gate, ConversationCacheLoader? cache})
      : _gate = gate,
        super(
          isSignedIn: () => gate != null,
          conversationListFetcher: gate?.read,
          conversationApi: gate?.api,
          conversationCacheLoader: cache,
          dailySummariesChecker: () async => false,
        ) {
    gate?._list = this;
  }

  final _PageGate? _gate;

  void ping() => notifyListeners();

  int listReads = 0;
  int forcedReads = 0;
  ApiViewState<List<ServerConversation>>? listStatus;

  @override
  ApiViewState<List<ServerConversation>> get apiViewState => listStatus ?? super.apiViewState;

  @override
  Future<void> forceRefreshConversations({bool reconcileHeldRecordings = false}) async {
    forcedReads++;
    listStatus = null;
    notifyListeners();
  }

  /// Where the last recent-rows re-read started; null until one runs.
  DateTime? recentSince;

  @override
  Future<bool> fetchConversations({bool restoreMergeWatches = true}) async {
    listReads++;
    if (_gate == null) return true;
    return super.fetchConversations(restoreMergeWatches: restoreMergeWatches);
  }

  // v3 Home's periodic and capture-event re-reads ask only for recent rows.
  @override
  Future<void> refreshRecentConversations(DateTime since) async {
    listReads++;
    recentSince = since;
    if (!listAnswers) return;
    _answeredAt = clock.now();
    notifyListeners();
  }

  /// False while the list read is still under way, skipped or failing.
  bool listAnswers = true;
  DateTime? _answeredAt;

  @override
  bool listAnsweredFor(ServerConversation row, {required DateTime since}) =>
      _answeredAt != null && !_answeredAt!.isBefore(since);
}

List<String> _rowIds(WidgetTester tester) =>
    tester.widgetList<ConversationListItem>(find.byType(ConversationListItem)).map((r) => r.conversation.id).toList();

Future<void> settleDetailTab(WidgetTester tester) async {
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 400));
  await tester.pump();
  await tester.pump();
}

/// The live row standing for a capture the server shows no conversation for yet (the old v3 placeholder).
final _placeholder = find.byWidgetPredicate((w) => w is HomeLiveRowView && w.row.kind == HomeLiveKind.capture);

/// Sells plans, so the locked row offers Unlock.
class _PlansUsage extends UsageProvider {
  @override
  bool get showSubscriptionUI => true;
}

LocalRecording _saved(String id, DateTime at, int seconds, LocalRecordingState state, {DateTime? uploadedAt}) =>
    LocalRecording(
      fileName: id,
      filePath: '/tmp/$id.bin',
      timerStart: at.millisecondsSinceEpoch ~/ 1000,
      codec: BleAudioCodec.opus,
      frameSize: 160,
      sizeBytes: 4096,
      seconds: seconds,
      state: state,
      uploadedAt: uploadedAt,
    );

/// Every Home row kind and state at once (SCA-5226): the live row, saved recordings in each state,
/// conversations transcribing, writing, still transcribing 90 minutes after they ended, failed and done, a day's locked
/// conversations as one row, and yesterday. The failed conversation and the waiting and failed
/// recordings are Activity's; Home shows the rest.
void _galleryRows(_Home home) {
  ServerConversation locked(String id, DateTime at) => ServerConversation(
        id: id,
        createdAt: at,
        startedAt: at,
        finishedAt: at.add(const Duration(minutes: 12)),
        structured: Structured('Locked $id', ''),
        isLocked: true,
        v3: _done,
      );
  home.conversations
    ..conversations = [
      _conversation('g-transcribing', DateTime(2026, 11, 16, 12, 0), 'Call with the venue',
          length: const Duration(minutes: 24),
          status: ConversationStatus.processing,
          v3: const ConversationV3Fields(kind: 'conversation', tileState: ConversationTileState.transcribing)),
      _conversation('g-writing', DateTime(2026, 11, 16, 11, 45), 'Hiring plan',
          length: const Duration(minutes: 35),
          status: ConversationStatus.processing,
          v3: const ConversationV3Fields(kind: 'conversation', tileState: ConversationTileState.writing)),
      _conversation('g-long-step', DateTime(2026, 11, 16, 10, 40), 'Budget walkthrough',
          length: const Duration(minutes: 20),
          status: ConversationStatus.processing,
          v3: const ConversationV3Fields(kind: 'conversation', tileState: ConversationTileState.transcribing)),
      _conversation('g-failed', DateTime(2026, 11, 16, 10, 0), 'Vendor call',
          v3: const ConversationV3Fields(kind: 'conversation', tileState: ConversationTileState.failed)),
      _conversation('g-done', DateTime(2026, 11, 16, 9, 0), 'Standup', v3: _done),
      // Its summary failed: a plain row on Home; Try Again is in the Activity log (David, 2026-12-06).
      _conversation('g-summary-failed', DateTime(2026, 11, 16, 8, 45), 'Weekly 1:1', v3: _done, summaryRetryable: true),
      locked('g-locked-1', DateTime(2026, 11, 16, 8, 10)),
      locked('g-locked-2', DateTime(2026, 11, 16, 7, 30)),
      _conversation('g-yesterday', DateTime(2026, 11, 15, 15, 0), 'Design review', v3: _done),
      _conversation('g-yesterday-2', DateTime(2026, 11, 15, 11, 10), 'Lunch with Sam', v3: _done),
    ]
    ..groupConversationsByDate();
}

final _gallerySaved = [
  _saved('s-pending', DateTime(2026, 11, 16, 12, 5), 140, LocalRecordingState.pending),
  _saved('s-processing', DateTime(2026, 11, 16, 11, 30), 95, LocalRecordingState.processing,
      uploadedAt: DateTime(2026, 11, 16, 11, 45)),
  _saved('s-failed', DateTime(2026, 11, 16, 10, 20), 62, LocalRecordingState.failed),
];

void main() {
  // Exercise the earlier layout selected by the remote off switch.
  setUp(() => ExperimentalDesign.debugOverride = false);
  tearDown(() => ExperimentalDesign.debugOverride = null);

  late RecordingAnalytics analytics;
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() async {
    AnalyticsManager.resetForTesting();
    Env.overrideApiBaseUrl('http://127.0.0.1:9/');
    SharedPreferences.setMockInitialValues({'uid': 'owner-1'});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    VisibilityDetectorController.instance.updateInterval = Duration.zero;
    analytics = RecordingAnalytics();
    AnalyticsManager.configure(analytics.adapter);
    await AnalyticsManager.init();
  });
  tearDown(() {
    Env.clearApiBaseUrlOverrideForTesting();
    AnalyticsManager.resetForTesting();
    VisibilityDetectorController.instance.updateInterval = const Duration(milliseconds: 500);
  });

  // The phone's Start is the device pill's sheet, gated only by the capture layer, so a stale server
  // row cannot hide it; Home's list just has to hand the live slot to the local microphone.
  testWidgets('a reconnect cannot borrow the cached conversation title or words', (tester) async {
    final home = await _pumpHome(tester, v3: true, prepare: (h) {
      h.device.connected = true;
      h.capture.streaming = false;
    });
    expect(find.text('Checking recording…'), findsOneWidget);
    expect(find.text('Launch checklist'), findsNothing);
    expect(find.textContaining('Priya sends'), findsNothing);
    home.capture
      ..streaming = true
      ..verified = false
      ..ping();
    await tester.pump();
    expect(find.text('Checking recording…'), findsOneWidget);
    expect(find.byKey(const Key('conversation_tile_live')), findsNothing);
    await _dispose(tester, home);
  });

  testWidgets('a stale server row gives way to the local microphone, which can still Finish', (tester) async {
    final home = await _pumpHome(tester, v3: true, prepare: (h) => h.capture.streaming = false);
    expect(find.byKey(const Key('conversation_tile_live')), findsOneWidget);
    home.capture
      ..source = 'phone'
      ..streaming = true
      ..ping();
    await tester.pump();
    expect(_placeholder, findsOneWidget);
    expect(find.byKey(const Key('conversation_tile_live')), findsNothing);
    await _dispose(tester, home);
  });

  testWidgets('the phone microphone shows its own live title only when the server names its recording', (tester) async {
    final home = await _pumpHome(tester, v3: true, prepare: (h) {
      h.capture.source = 'phone';
      h.liveRecordingIds = ['capture-1'];
      h.liveTitle = '';
    });
    expect(_placeholder, findsOneWidget);
    home.liveTitle = 'Party plans';
    await home.conversationsV3.refresh();
    await tester.pump();
    expect(find.text('Party plans'), findsOneWidget);
    expect(_placeholder, findsNothing);
    home.liveTitle = 'My birthday list';
    await home.conversationsV3.refresh();
    await tester.pump();
    expect(find.text('Party plans'), findsNothing);
    expect(find.text('My birthday list'), findsOneWidget);
    await _dispose(tester, home);
  });

  testWidgets('Today shows one heading, then the phone alert, live conversation and saved conversations',
      (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true, size: const Size(390, 844), recordings: [
        _saved('failed', _now.subtract(const Duration(hours: 2)), 62, LocalRecordingState.failed),
      ]);
      final today =
          find.byWidgetPredicate((widget) => widget is DateListItem && widget.date == DateUtils.dateOnly(_now));
      expect(today, findsOneWidget);
      final alert = tester.getRect(find.byKey(const ValueKey('phone_only_alert_card')));
      final live = tester.getRect(find.byKey(const ValueKey('live-1')));
      final saved = tester.getRect(find.byKey(const ValueKey('c-call')));
      expect(tester.getRect(today).bottom, lessThanOrEqualTo(alert.top));
      expect(alert.bottom, lessThanOrEqualTo(live.top));
      expect(live.bottom, lessThanOrEqualTo(saved.top));
      await _dispose(tester, home);
    });
  });

  testWidgets('v3: the live conversation leads an unprompted list, tiles show the pipeline', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      final heading = tester.getRect(find.byType(DateListItem).first);
      final live = tester.getRect(find.byKey(const ValueKey('live-1')));
      final prompt = tester.getRect(find.byKey(const ValueKey('today_prompt')));
      final firstSaved = tester.getRect(find.byKey(const ValueKey('c-call')));
      expect(heading.bottom, lessThanOrEqualTo(prompt.top));
      expect(prompt.bottom, lessThanOrEqualTo(live.top));
      expect(live.bottom, lessThanOrEqualTo(firstSaved.top));
      expect(home.conversationsV3.v3, isTrue);
      expect(home.liveReads, greaterThanOrEqualTo(1));

      expect(_rowIds(tester),
          ['live-1', 'c-call', 'c-transcribing', 'c-writing', 'c-today', 'c-yesterday', 'c-yesterday-2'],
          reason: 'the live conversation leads Today; the hidden one is off Home, and the failed one is in '
              'Activity with its Try Again (SCA-5226)');
      expect(find.byKey(const Key('conversation_tile_live')), findsOneWidget);
      expect(find.byKey(const Key('conversation_tile_writing')), findsOneWidget);
      expect(find.byKey(const Key('conversation_tile_transcribing')), findsOneWidget);
      expect(find.byType(ConversationWritingPen), findsOneWidget);
      expect(find.text('Television in the kitchen'), findsNothing);

      // Yesterday opens its summary; Today has no link.
      expect(find.byType(DaySummaryHeader), findsOneWidget);
      expect(find.byKey(const ValueKey('day_summary_header_2026-11-15')), findsOneWidget);
      expect(find.byKey(const ValueKey('day_summary_header_2026-11-16')), findsNothing);

      expect(home.episodeCalls, 0, reason: 'a v3 account makes no episode calls');

      // A named window keeps counting until it has a current gist.
      final length = tester.widget<Text>(find.byKey(const Key('conversation_row_live_length')));
      expect(length.data, 'Listening · 20m 0s');
      final previousClock = LiveRunningLength.now;
      addTearDown(() => LiveRunningLength.now = previousClock);
      LiveRunningLength.now = () => _now.add(const Duration(minutes: 3));
      await tester.pump(const Duration(minutes: 3));
      expect(tester.widget<Text>(find.byKey(const Key('conversation_row_live_length'))).data, 'Listening · 23m 0s');

      // Home stays uncluttered: End lives on the live conversation's detail page, not on its row.
      expect(find.byKey(const Key('live_conversation_end')), findsNothing);
      expect(_placeholder, findsNothing);
      await _dispose(tester, home);
    });
  });

  testWidgets('v3: with nothing listed, the streaming placeholder still opens Today', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      home.conversations
        ..conversations = []
        ..groupConversationsByDate();
      home.liveOpen = false;
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();
      expect(_placeholder, findsOneWidget);
      final headers = tester.widgetList<DateListItem>(find.byType(DateListItem)).toList();
      expect(headers.map((h) => h.date), [DateTime(_now.year, _now.month, _now.day)], reason: 'one header: Today');
      final today = tester.getRect(find.byType(DateListItem));
      expect(tester.getRect(_placeholder).top, greaterThanOrEqualTo(today.bottom));
      expect(find.byType(NoConversationsHero), findsNothing, reason: 'something is being captured: not a new account');
      expect(find.byType(EmptyConversationsWidget), findsNothing);
      await _dispose(tester, home);
    });
  });

  group('home-empty-listening-hint', () {
    final hint = find.byKey(const Key('home_empty_listening_hint'));
    final hero = find.byType(NoConversationsHero);
    const hintTitle = 'Your conversation shows up here';
    const hintMessage = 'Talk as usual. A summary appears a few minutes after you finish.';

    /// Home with nothing listed; [prepare] sets the capture and device before the first frame.
    Future<_Home> emptyHome(WidgetTester tester, {required bool flag, void Function(_Home home)? prepare}) async {
      HomeEmptyListeningHint.debugSetFlag(flag);
      addTearDown(HomeEmptyListeningHint.debugReset);
      final home = await _pumpHome(tester, v3: true, prepare: prepare);
      home.conversations
        ..conversations = []
        ..groupConversationsByDate();
      home.liveOpen = false;
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();
      await tester.pump(); // The closed card stays until the list has answered.
      return home;
    }

    testWidgets('connected before ownership shows checking only and disappears on disconnect', (tester) async {
      final home = await emptyHome(tester, flag: true, prepare: (h) {
        h.capture.streaming = false;
        h.device.connected = true;
      });
      expect(find.text('Checking recording…'), findsOneWidget);
      expect(find.text('Live'), findsNothing);
      expect(hint, findsNothing);
      home.device.disconnect();
      await tester.pump();
      expect(find.text('Checking recording…'), findsNothing);
      await _dispose(tester, home);
    });

    for (final flag in [true, false]) {
      testWidgets('flag ${flag ? 'on' : 'off'}: an Omi listening with nothing listed', (tester) async {
        await withClock(Clock.fixed(_now), () async {
          final home = await emptyHome(tester, flag: flag);
          expect(_placeholder, findsOneWidget, reason: 'the Listening row itself is unchanged');
          expect(find.text('No conversations yet'), findsNothing);
          if (flag) {
            expect(hint, findsOneWidget);
            expect(find.text(hintMessage), findsOneWidget);
            expect(find.text(hintTitle), findsNothing, reason: 'one plain line, no title');
            expect(hero, findsNothing, reason: 'no icon or empty-state title');
            expect(tester.widget(hint), isA<Text>());
            final gap = tester.getRect(hint).top - tester.getRect(_placeholder).bottom;
            expect(gap, inInclusiveRange(0, 16), reason: 'the line sits right under the row it explains');
          } else {
            expect(hero, findsNothing, reason: "off is today's Home: the row alone");
          }
          await _dispose(tester, home);
        });
      });

      testWidgets('flag ${flag ? 'on' : 'off'}: connected but not listening keeps No conversations yet',
          (tester) async {
        await withClock(Clock.fixed(_now), () async {
          final home = await emptyHome(tester, flag: flag, prepare: (h) => h.capture.streaming = false);
          expect(_placeholder, findsNothing);
          expect(hint, findsNothing);
          expect(find.text('No conversations yet'), findsOneWidget);
          await _dispose(tester, home);
        });
      });

      testWidgets('flag ${flag ? 'on' : 'off'}: no device keeps No conversations yet', (tester) async {
        await withClock(Clock.fixed(_now), () async {
          final home = await emptyHome(tester, flag: flag, prepare: (h) {
            h.capture.streaming = false;
            h.device.paired = null;
          });
          expect(hint, findsNothing);
          expect(find.text('No conversations yet'), findsOneWidget);
          await _dispose(tester, home);
        });
      });

      testWidgets('flag ${flag ? 'on' : 'off'}: an explicit explanation wins over the hint', (tester) async {
        await withClock(Clock.fixed(_now), () async {
          final home = await emptyHome(tester, flag: flag);
          home.conversations
            ..homeEmptyExplanation = HomeEmptyExplanation.tooShort
            ..ping();
          await tester.pump();
          expect(hint, findsNothing);
          expect(find.text(hintMessage), findsNothing);
          expect(_placeholder, findsOneWidget);
          await _dispose(tester, home);
        });
      });

      testWidgets('flag ${flag ? 'on' : 'off'}: the phone mic gets no hint', (tester) async {
        await withClock(Clock.fixed(_now), () async {
          final home = await emptyHome(tester, flag: flag, prepare: (h) => h.capture.source = 'phone');
          expect(_placeholder, findsOneWidget);
          expect(hint, findsNothing);
          await _dispose(tester, home);
        });
      });
    }

    // Review item 1: the hint follows the Omi's own Listening state, not capture ownership.
    for (final (name, change) in <(String, void Function(_Home home))>[
      ('the Omi is paused', (h) => h.capture.paused = true),
      ('the Omi is still connecting', (h) => h.capture.verified = false),
      ('the capture comes from an Apple Watch', (h) => h.capture.source = ConversationSource.apple_watch.name),
      ('a call starts', (h) => h.phone.state = PhoneCallState.active),
    ]) {
      testWidgets('flag on: the hint leaves when $name, and the Listening row stays', (tester) async {
        await withClock(Clock.fixed(_now), () async {
          final home = await emptyHome(tester, flag: true);
          expect(hint, findsOneWidget);
          change(home);
          home.capture.ping();
          home.phone.set(home.phone.state);
          await tester.pump();
          expect(hint, findsNothing);
          expect(find.text(hintMessage), findsNothing);
          await _dispose(tester, home);
        });
      });
    }

    testWidgets('flag on: a named live conversation row gets no hint, during or after a call', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final home = await emptyHome(tester, flag: true);
        expect(hint, findsOneWidget);
        home.liveOpen = true;
        await home.conversationsV3.refresh();
        await tester.pump();
        await tester.pump();
        expect(find.byKey(const ValueKey('live-1')), findsOneWidget);
        expect(hint, findsNothing);
        home.phone.set(PhoneCallState.active);
        await tester.pump();
        expect(hint, findsNothing);
        home.phone.set(PhoneCallState.idle);
        await tester.pump();
        expect(hint, findsNothing);
        await _dispose(tester, home);
      });
    });

    // The line flips in and out under the row without moving it.
    testWidgets('flag flips keep the Listening row in place', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        tester.view.physicalSize = const Size(320, 640);
        tester.view.devicePixelRatio = 1.0;
        HomeEmptyListeningHint.debugSetFlag(false);
        addTearDown(HomeEmptyListeningHint.debugReset);
        final home = await _pumpHome(tester, v3: true, size: const Size(320, 640));
        home.conversations
          ..conversations = []
          ..groupConversationsByDate();
        home.liveOpen = false;
        await home.conversationsV3.refresh();
        await tester.pump();
        await tester.pump();
        ScrollPosition position() => tester.state<ScrollableState>(find.byType(Scrollable).first).position;
        final extentOff = position().maxScrollExtent;
        final rowOff = tester.getRect(_placeholder);
        HomeEmptyListeningHint.debugSetFlag(true);
        await tester.pump();
        expect(hint, findsOneWidget);
        expect(tester.getRect(_placeholder), rowOff);
        HomeEmptyListeningHint.debugSetFlag(false);
        await tester.pump();
        expect(position().maxScrollExtent, extentOff);
        expect(tester.getRect(_placeholder), rowOff, reason: 'turning it off does not move the row');
        await _dispose(tester, home);
      });
    });

    testWidgets('at a large text scale the hint can still grow and scroll', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        tester.platformDispatcher.textScaleFactorTestValue = 3;
        addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
        final home = await emptyHome(tester, flag: true);
        expect(hint, findsOneWidget);
        expect(tester.takeException(), isNull, reason: 'no overflow: the hint takes the height it needs');
        await _dispose(tester, home);
      });
    });

    testWidgets('flag on: right after End shows no hint', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final home = await emptyHome(tester, flag: true);
        expect(hint, findsOneWidget);
        final pending = OptimisticProcessingPlaceholder.conversation(targetConversationId: 'live-1');
        home.conversationsV3.startManualFinish(pending, null, captureId: home.capture.activeRecordingId);
        await tester.pump();
        expect(hint, findsNothing);
        await _dispose(tester, home);
      });
    });

    testWidgets('the flag turning on while listening shows the hint without a rebuild of Home', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final home = await emptyHome(tester, flag: false);
        expect(hint, findsNothing);
        HomeEmptyListeningHint.debugSetFlag(true);
        await tester.pump();
        expect(hint, findsOneWidget);
        await _dispose(tester, home);
      });
    });
  });

  // The group above pins the answer, which skips the request. These leave it unpinned so Home's own ask runs.
  group('home-empty-listening-hint: Home asks for the rule itself', () {
    final hint = find.byKey(const Key('home_empty_listening_hint'));

    late List<Completer<ApiResult<List<GeneratedClientFlag>>>> requests;
    late StreamController<int> sessionChanges;
    late DateTime gateNow;
    AuthSessionSnapshot? session;

    void configure() {
      requests = [];
      sessionChanges = StreamController<int>.broadcast(sync: true);
      gateNow = DateTime(2026, 12, 8, 9);
      session = const AuthSessionSnapshot(ownerUid: 'owner-a', generation: 1);
      HomeEmptyListeningHint.debugConfigure(
        session: () => session,
        isCurrent: (s) => session != null && session!.ownerUid == s.ownerUid && session!.generation == s.generation,
        fetch: () {
          final reply = Completer<ApiResult<List<GeneratedClientFlag>>>();
          requests.add(reply);
          return reply.future;
        },
        sessionChanges: () => sessionChanges.stream,
        now: () => gateNow,
      );
      addTearDown(HomeEmptyListeningHint.debugReset);
    }

    ApiResult<List<GeneratedClientFlag>> rule(bool on) =>
        ApiSuccess([GeneratedClientFlag(key: HomeEmptyListeningHint.enabledFlag, enabled: on)]);

    Future<void> empty(WidgetTester tester, _Home home) async {
      home.conversations
        ..conversations = []
        ..groupConversationsByDate();
      home.liveOpen = false;
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();
    }

    testWidgets('eligible Home asks once; rebuilds, minutes and resume do not ask again inside the window',
        (tester) async {
      await withClock(Clock.fixed(_now), () async {
        configure();
        final home = await _pumpHome(tester, v3: true);
        expect(requests, isEmpty, reason: 'conversations are listed: not eligible, no request');
        await empty(tester, home);
        expect(_placeholder, findsOneWidget);
        expect(hint, findsNothing, reason: 'no answer yet: off');
        expect(requests, hasLength(1), reason: 'eligible: one ask');

        for (var i = 0; i < 25; i++) {
          home.capture.ping();
          home.conversations.ping();
          await tester.pump();
        }
        expect(requests, hasLength(1), reason: 'rebuilds while in flight do not ask again');

        requests.single.complete(rule(true));
        await tester.pump();
        await tester.pump();
        expect(hint, findsOneWidget);
        expect(tester.takeException(), isNull);

        for (var i = 0; i < 25; i++) {
          home.capture.ping();
          home.conversations.ping();
          await tester.pump();
        }
        // Home's one-minute rebuilds inside the window.
        for (var i = 0; i < 14; i++) {
          gateNow = gateNow.add(const Duration(minutes: 1));
          await tester.pump(const Duration(minutes: 1));
          home.conversations.ping();
          await tester.pump();
        }
        expect(requests, hasLength(1), reason: '14 minutes of rebuilds: still one ask');

        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
        await tester.pump();
        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
        await tester.pump();
        await tester.pump();
        expect(requests, hasLength(1), reason: 'resume inside the window does not ask');
        expect(hint, findsOneWidget);

        gateNow = gateNow.add(const Duration(minutes: 1));
        home.conversations.ping();
        await tester.pump();
        await tester.pump();
        expect(requests, hasLength(1), reason: 'a provider ping with the same Home snapshot does not rebuild Home');
        await tester.pump(const Duration(minutes: 1));
        await tester.pump();
        expect(requests, hasLength(2), reason: 'after 15 minutes the one-minute rebuild asks once');
        for (var i = 0; i < 5; i++) {
          await tester.pump(const Duration(minutes: 1));
          await tester.pump();
        }
        expect(requests, hasLength(2), reason: 'none while one is in flight');
        expect(hint, findsOneWidget, reason: 'the old answer holds while the refresh is in flight');
        requests.last.complete(rule(false));
        await tester.pump();
        await tester.pump();
        expect(hint, findsNothing, reason: 'rollback reaches the open Home');
        expect(tester.takeException(), isNull);
        await _dispose(tester, home);
      });
    });

    for (final (name, prepare) in <(String, void Function(_Home home))>[
      ('nothing capturing', (h) => h.capture.streaming = false),
      (
        'no device',
        (h) {
          h.capture.streaming = false;
          h.device.paired = null;
        }
      ),
      ('phone mic', (h) => h.capture.source = 'phone'),
      ('paused Omi', (h) => h.capture.paused = true),
      ('connecting Omi', (h) => h.capture.verified = false),
    ]) {
      testWidgets('not eligible ($name): no request at all', (tester) async {
        await withClock(Clock.fixed(_now), () async {
          configure();
          final home = await _pumpHome(tester, v3: true, prepare: prepare);
          await empty(tester, home);
          for (var i = 0; i < 10; i++) {
            home.capture.ping();
            home.conversations.ping();
            await tester.pump();
          }
          expect(requests, isEmpty);
          expect(hint, findsNothing);
          await _dispose(tester, home);
        });
      });
    }

    testWidgets('conversations listed under a listening Omi: no request', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        configure();
        final home = await _pumpHome(tester, v3: true);
        for (var i = 0; i < 10; i++) {
          home.capture.ping();
          home.conversations.ping();
          await tester.pump();
        }
        expect(find.byType(ConversationListItem), findsWidgets);
        expect(requests, isEmpty);
        expect(hint, findsNothing);
        await _dispose(tester, home);
      });
    });

    testWidgets('sign-out while the hint shows removes it; a late reply after dispose is harmless', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        configure();
        final home = await _pumpHome(tester, v3: true);
        await empty(tester, home);
        requests.single.complete(rule(true));
        await tester.pump();
        await tester.pump();
        expect(hint, findsOneWidget);

        // Sign-out, then the same account again (new generation).
        session = null;
        sessionChanges.add(2);
        await tester.pump();
        expect(hint, findsNothing, reason: "the old session's answer leaves at once");
        session = const AuthSessionSnapshot(ownerUid: 'owner-a', generation: 3);
        sessionChanges.add(3);
        await tester.pump(const Duration(minutes: 1));
        await tester.pump();
        expect(requests, hasLength(2), reason: 'the new session asks for itself');
        expect(hint, findsNothing);
        expect(tester.takeException(), isNull);

        await _dispose(tester, home);
        requests.last.complete(rule(true));
        await tester.pump();
        expect(tester.takeException(), isNull, reason: 'no listener left on a disposed Home');
      });
    });

    testWidgets('a conversation arriving while the hint shows replaces it; no row and hint together', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        configure();
        final home = await _pumpHome(tester, v3: true);
        final listed = List.of(home.conversations.conversations);
        await empty(tester, home);
        requests.single.complete(rule(true));
        await tester.pump();
        await tester.pump();
        expect(hint, findsOneWidget);
        expect(find.byType(ConversationListItem), findsNothing);
        final rowBefore = tester.getRect(_placeholder);

        home.conversations
          ..conversations = listed
          ..groupConversationsByDate()
          ..ping();
        await tester.pump();
        await tester.pump();
        expect(find.byType(ConversationListItem), findsWidgets);
        expect(hint, findsNothing);
        expect(tester.getRect(_placeholder), rowBefore, reason: 'the Listening row does not move');
        await _dispose(tester, home);
      });
    });
  });

  testWidgets('v3: an empty account with an Omi listening keeps the Listening row first, the sample below it',
      (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true, sampleConversation: true, prepare: (home) {
        home.conversations
          ..conversations = []
          ..groupConversationsByDate()
          ..listStatus = const ApiViewState(phase: ApiViewPhase.empty);
      });
      home.liveOpen = false;
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();
      await tester.pump(); // The closed card stays until the list has answered.
      final sample = find.byKey(const ValueKey('home_sample_conversation_row'));
      expect(_placeholder, findsOneWidget);
      expect(sample, findsOneWidget);
      expect(tester.getRect(sample).top, greaterThanOrEqualTo(tester.getRect(_placeholder).bottom));
      expect(find.byType(NoConversationsHero), findsNothing);
      expect(home.conversations.conversations, isEmpty, reason: 'the sample is never a conversation');
      await _dispose(tester, home);
    });
  });

  group('sample conversation, empty account', () {
    final sample = find.byKey(const ValueKey('home_sample_conversation_row'));

    Future<_Home> emptyHome(WidgetTester tester, {List<LocalRecording> recordings = const []}) async {
      final home = await _pumpHome(tester, v3: true, sampleConversation: true, recordings: recordings, prepare: (home) {
        home.conversations
          ..conversations = []
          ..groupConversationsByDate()
          ..listStatus = const ApiViewState(phase: ApiViewPhase.empty);
      });
      home.liveOpen = false;
      home.capture.streaming = false;
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();
      await tester.pump(); // The closed card stays until the list has answered.
      return home;
    }

    testWidgets('a saved recording listed: the recording, no sample', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final saved = _saved('s-empty', _now.subtract(const Duration(minutes: 30)), 60, LocalRecordingState.processing,
            uploadedAt: _now.subtract(const Duration(minutes: 5)));
        final home = await emptyHome(tester, recordings: [saved]);
        expect(find.byType(RecordingListItem), findsOneWidget);
        expect(sample, findsNothing);
        await _dispose(tester, home);
      });
    });

    testWidgets('Home explaining a too-short or discarded recording: the explanation, no sample', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final home = await emptyHome(tester);
        expect(sample, findsOneWidget);
        for (final explanation in [HomeEmptyExplanation.tooShort, HomeEmptyExplanation.discardedOnly]) {
          home.conversations
            ..homeEmptyExplanation = explanation
            ..ping();
          await tester.pump();
          expect(sample, findsNothing, reason: '$explanation');
          expect(find.byType(NoConversationsHero), findsOneWidget);
        }
        await _dispose(tester, home);
      });
    });
  });

  group('both flags', () {
    final sample = find.byKey(const ValueKey('home_sample_conversation_row'));
    final hint = find.byKey(const Key('home_empty_listening_hint'));

    Future<_Home> listeningEmpty(WidgetTester tester,
        {required bool hintFlag, List<ServerConversation>? listed}) async {
      HomeEmptyListeningHint.debugSetFlag(hintFlag);
      addTearDown(HomeEmptyListeningHint.debugReset);
      final home = await _pumpHome(tester, v3: true, sampleConversation: true, prepare: (home) {
        home.conversations
          ..conversations = listed ?? []
          ..groupConversationsByDate()
          ..listStatus = listed == null ? const ApiViewState(phase: ApiViewPhase.empty) : null;
      });
      home.liveOpen = false;
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();
      await tester.pump(); // The closed card stays until the list has answered.
      return home;
    }

    testWidgets('an Omi listening with only the sample: the hint under the row, the sample under the hint',
        (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final home = await listeningEmpty(tester, hintFlag: true);
        expect(_placeholder, findsOneWidget);
        expect(sample, findsOneWidget);
        expect(hint, findsOneWidget, reason: 'the sample is not a conversation');
        final row = tester.getRect(_placeholder);
        final line = tester.getRect(hint);
        expect(line.top - row.bottom, inInclusiveRange(0, 16));
        expect(tester.getRect(sample).top, greaterThanOrEqualTo(line.bottom));
        await tester.drag(sample, const Offset(-700, 0));
        await tester.pumpAndSettle();
        expect(sample, findsNothing);
        expect(hint, findsOneWidget);
        expect(tester.getRect(hint), line, reason: 'dismissing the sample does not move the line');
        await _dispose(tester, home);
      });
    });

    testWidgets('hint flag off: the sample alone under the Listening row', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final home = await listeningEmpty(tester, hintFlag: false);
        expect(sample, findsOneWidget);
        expect(hint, findsNothing);
        await _dispose(tester, home);
      });
    });

    testWidgets('an Omi listening with a real conversation listed: no hint, no sample', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final real = ServerConversation(
            id: 'real-1',
            createdAt: _now.subtract(const Duration(hours: 1)),
            structured: Structured('Real', 'A real conversation', emoji: '🗣️', category: 'other'));
        final home = await listeningEmpty(tester, hintFlag: true, listed: [real]);
        expect(_placeholder, findsOneWidget);
        expect(find.byType(ConversationListItem), findsOneWidget);
        expect(hint, findsNothing);
        expect(sample, findsNothing);
        await _dispose(tester, home);
      });
    });
  });

  testWidgets('v3: a failed live window hands the top to one Listening row and leaves Home for Activity',
      (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      final serverRow = find.byKey(const ValueKey('live-1'));
      final placeholder = _placeholder;
      expect(serverRow, findsOneWidget);
      expect(placeholder, findsNothing);
      final top = tester.getTopLeft(serverRow).dy;

      home.conversations
        ..conversations.add(_conversation(
          'live-1',
          home.liveStart,
          'Launch checklist',
          v3: const ConversationV3Fields(kind: 'conversation', tileState: ConversationTileState.failed),
        ))
        ..groupConversationsByDate();
      home.liveFailed = true;
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();
      expect(placeholder, findsOneWidget);
      expect(tester.getTopLeft(placeholder).dy, top);
      expect(serverRow, findsNothing, reason: 'a failed conversation is in Activity (SCA-5226)');

      await _dispose(tester, home);
    });
  });

  testWidgets('v3: a live window Home hides is stood in for by the placeholder; a deleted one is not', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      home.liveHidden = true;
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();
      expect(find.byKey(const ValueKey('live-1')), findsNothing);
      expect(_placeholder, findsOneWidget, reason: 'a hidden live window still reads as live');

      home.liveHidden = false;
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();
      home.conversations.memoriesToDelete['live-1'] = home.conversationsV3.live!;
      home.conversations.notifyListeners();
      await tester.pump();
      expect(find.byKey(const ValueKey('live-1')), findsNothing);
      expect(_placeholder, findsNothing, reason: 'the owner deleted it: nothing stands in');

      // Deleted and hidden at once: still nothing.
      home.liveHidden = true;
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();
      expect(_placeholder, findsNothing, reason: 'a deleted window stays gone when hidden');
      await _dispose(tester, home);
    });
  });

  testWidgets('v3: Show filtered widens the list and keeps the live row and saved recordings; a filter hides them',
      (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final saved = _saved('s-widen', _now.subtract(const Duration(minutes: 30)), 60, LocalRecordingState.processing,
          uploadedAt: _now.subtract(const Duration(minutes: 5)));
      final home = await _pumpHome(tester,
          v3: true, recordings: [saved], prepare: (home) => home.conversations.showDiscardedConversations = true);
      expect(home.conversations.showsDefaultHome, isFalse, reason: 'the list is widened');
      expect(_rowIds(tester).first, 'live-1', reason: 'widening is not a filter: the live row still leads');
      expect(find.byType(RecordingListItem), findsOneWidget);
      home.conversations.toggleStarredFilter();
      await tester.pump();
      await tester.pump();
      expect(find.byKey(const ValueKey('live-1')), findsNothing, reason: 'a filter shows only conversations');
      expect(find.byType(RecordingListItem), findsNothing);
      await _dispose(tester, home);
    });
  });

  testWidgets('v3: a live window that started before midnight still leads Today', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      home.liveStart = DateTime(_now.year, _now.month, _now.day).subtract(const Duration(minutes: 20));
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();
      expect(_rowIds(tester).first, 'live-1');
      final today =
          tester.getRect(find.byKey(ValueKey('date_${DateTime(_now.year, _now.month, _now.day).toIso8601String()}')));
      final live = tester.getRect(find.byKey(const ValueKey('live-1')));
      expect(live.top, greaterThanOrEqualTo(today.bottom));
      expect(live.top, lessThan(tester.getRect(find.byKey(const ValueKey('c-call'))).top));
      await _dispose(tester, home);
    });
  });

  testWidgets('v3: the open live title is not overwritten while the owner edits it', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      home.liveTitle = '';
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('live-1')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 500));
      final field = find.byType(ConversationTitleField);
      await tester.tap(field);
      await tester.pump();
      home.liveTitle = 'Launch checklist';
      await tester.pump(const Duration(seconds: 15));
      await tester.pump();
      await tester.pump();
      expect(tester.widget<ConversationTitleField>(field).controller!.text, '',
          reason: 'focused: the server title waits until the owner stops editing');
      await _dispose(tester, home);
    });
  });

  testWidgets('v3: the list is re-read when the conversation in progress closes', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      expect(_rowIds(tester).first, 'live-1');
      final before = home.conversations.listReads;

      home.liveOpen = false;
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();

      expect(home.conversationsV3.live, isNull);
      expect(home.conversations.listReads, before + 1,
          reason: 'the closed conversation comes back as an ordinary row from the list read');
      expect(home.conversations.recentSince!.isAfter(home.liveStart), isFalse,
          reason: 'the bounded re-read reaches back to when the closed conversation opened');

      // The pendant is still streaming with no window open: the live row's placeholder stands in.
      expect(_placeholder, findsOneWidget);
      // It sits under Today, first in the day, never above the day list (David, 2026-11-21).
      final today =
          tester.getRect(find.byKey(ValueKey('date_${DateTime(_now.year, _now.month, _now.day).toIso8601String()}')));
      final placeholder = tester.getRect(_placeholder);
      expect(placeholder.top, greaterThanOrEqualTo(today.bottom), reason: 'the placeholder is inside Today');
      expect(placeholder.top, lessThan(tester.getRect(find.byKey(const ValueKey('c-call'))).top),
          reason: 'and leads it');

      // The next window opens: its row replaces the placeholder in the same slot, so nothing jumps.
      home.liveOpen = true;
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();
      expect(_placeholder, findsNothing);
      expect(_rowIds(tester).first, 'live-1');
      expect(tester.getRect(find.byKey(const ValueKey('live-1'))).top, placeholder.top,
          reason: 'the live row takes the placeholder\'s slot');
      await _dispose(tester, home);
    });
  });

  testWidgets('first launch: a v3 account makes no episode call before the switch answers', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true, remembered: false);
      expect(home.conversationsV3.v3, isTrue);
      expect(_rowIds(tester).first, 'live-1');
      expect(home.episodeCalls, 0);
      await _dispose(tester, home);
    });
  });

  final endButton = find.byKey(const Key('live_conversation_end'));
  final finishButton = find.byKey(const Key('process_now_button'));
  final visibleHomeFinish = find.text('Finish').hitTestable();

  testWidgets('v3: Home live rows open their pages without showing a Finish pill', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      final row = find.byKey(const ValueKey('live-1'));
      expect(row, findsOneWidget);
      expect(visibleHomeFinish, findsNothing);
      expect(endButton, findsNothing);

      home.liveOpen = false;
      await home.conversationsV3.refresh();
      await tester.pump();
      expect(_placeholder, findsOneWidget);
      expect(visibleHomeFinish, findsNothing);
      expect(endButton, findsNothing);
      await _dispose(tester, home);
    });
  });

  testWidgets('Home updates the live row when only its recording IDs change', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      final row = find.byKey(const ValueKey('live-1'));
      List<String> recordingIds() => tester.widget<ConversationListItem>(row).conversation.v3!.recordingIds;
      expect(recordingIds(), ['rec-1']);

      home.liveRecordingIds = ['rec-2'];
      await home.conversationsV3.refresh();
      await tester.pump();
      expect(recordingIds(), ['rec-2']);

      await _dispose(tester, home);
    });
  });

  testWidgets('a failed End releases suppression even when ownership changes during the drain', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      home.capture.verifiedLiveServerRecordingId = 'rec-1';
      home.publishManualEnds();
      final drain = home.capture.drain = Completer<void>();
      final conversation = home.conversationsV3.live!;
      final suppression = <bool>[];
      final navigator = Navigator.of(tester.element(find.byType(ConversationsPage)));
      unawaited(navigator.push(omiPageRoute(
        builder: (_) => Scaffold(
          body: Center(
            child: LiveConversationEndButton(conversation: conversation, onEndSuppressionChanged: suppression.add),
          ),
        ),
      )));
      await settleDetailTab(tester);

      await tester.tap(endButton);
      await tester.pump();
      expect(suppression, [true]);
      home.capture
        ..verifiedLiveServerRecordingId = 'rec-2'
        ..ping();
      await tester.pump();
      expect(endButton, findsNothing);
      drain.completeError(StateError('WAL drain failed'));
      await settleDetailTab(tester);
      expect(suppression, [true, false]);

      home.capture
        ..verifiedLiveServerRecordingId = 'rec-1'
        ..ping();
      await tester.pump();
      expect(endButton.hitTestable(), findsOneWidget);
      await _dispose(tester, home);
    });
  });

  testWidgets('v3: the placeholder opens Finish for a verified capture with no transcript', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      home.liveOpen = false;
      home.capture
        ..segments = []
        ..verifiedLiveServerRecordingId = 'rec-1';
      home.publishManualEnds();
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.tap(_placeholder);
      await settleDetailTab(tester);
      expect(find.byType(LiveEpisodePage), findsOneWidget);
      expect(finishButton.hitTestable(), findsOneWidget);

      await tester.tap(finishButton);
      await settleDetailTab(tester);
      await tester.pump(const Duration(milliseconds: 500));
      expect(home.capture.finishCalls, 1);
      expect(home.capture.finishedLiveId, isNull);
      expect(find.byType(LiveEpisodePage), findsNothing);
      expect(find.byKey(const Key('home_finishing')), findsOneWidget);
      await _dispose(tester, home);
    });
  });

  testWidgets("End is hidden on a live window that is not this phone's capture", (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      // The account-wide read can load another device's window and transcript on this phone.
      home.capture
        ..segmentsFromSocket = false
        ..topConversationId = 'rec-1'
        ..verifiedLiveServerRecordingId = 'other-recording'
        ..applyInProgressConversation(home.conversationsV3.live!);
      expect(home.capture.segments, isNotEmpty);
      await tester.tap(find.text('Launch checklist'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 500));
      expect(find.byKey(const ValueKey('detail_ask_omi')), findsOneWidget);
      expect(find.byKey(const Key('live_conversation_end')), findsNothing,
          reason: "End would finalize this phone's capture, not the conversation on screen");
      expect(home.capture.endCalls, 0);
      await _dispose(tester, home);
    });
  });

  for (final overlapping in [false, true]) {
    testWidgets(
        'End is hidden on the earlier window after the server rotates its recording'
        '${overlapping ? ' even with overlapping local segments' : ''}', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final home = await _pumpHome(tester, v3: true);
        if (!overlapping) {
          home.detailSegments = [];
          home.capture.segments = [];
        }
        // The earlier window still lists the client capture ID; the verified server ID has moved on.
        home.liveRecordingIds = [home.capture.activeRecordingId!];
        await home.conversationsV3.refresh();
        home.capture.verifiedLiveServerRecordingId = 'rec-next';
        await tester.tap(find.text('Launch checklist'));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));
        await tester.pump(const Duration(milliseconds: 500));
        expect(find.byKey(const ValueKey('detail_ask_omi')), findsOneWidget);
        expect(find.byKey(const Key('live_conversation_end')), findsNothing);
        expect(home.capture.endCalls, 0);
        await _dispose(tester, home);
      });
    });
  }

  for (final verified in [false, true]) {
    testWidgets('End uses the ${verified ? 'verified server' : 'active capture'} ID with no local transcript',
        (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final home = await _pumpHome(tester, v3: true);
        home.detailSegments = [];
        home.capture.segments = [];
        if (verified) {
          home.capture.verifiedLiveServerRecordingId = 'rec-1';
        } else {
          home.liveRecordingIds = [home.capture.activeRecordingId!];
          await home.conversationsV3.refresh();
          expect(home.conversationsV3.live!.v3!.recordingIds, home.liveRecordingIds);
        }
        home.publishManualEnds();
        Future<bool> openRoute(String route, {bool Function()? canOpen}) async => false;
        HomeNavigation.register(openRoute);
        addTearDown(() => HomeNavigation.unregister(openRoute));
        await tester.tap(find.text('Launch checklist'));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));
        await tester.pump(const Duration(milliseconds: 500));
        expect(endButton.hitTestable(), findsOneWidget);
        expect(home.capture.segments, isEmpty);
        if (!verified) {
          final activeId = home.capture.activeRecordingId;
          // Remove the ownership evidence without notifying so the previous frame still has End.
          home.capture.activeRecordingId = 'replacement-capture';
          await tester.tap(endButton);
          expect(home.capture.endCalls, 0);
          home.capture.activeRecordingId = activeId;
        }
        await tester.tap(endButton);
        expect(home.capture.endCalls, 1);
        expect(home.capture.endedLiveId, 'live-1');
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));
        expect(find.byType(ConversationDetailPage), findsNothing);
        expect(find.byKey(const Key('home_finishing')), findsOneWidget);
        await _dispose(tester, home);
      });
    });
  }

  final recapSpeech = [
    TranscriptSegment(
      id: 'eligible',
      text: List.filled(300, 'speech').join(' '),
      speaker: 'SPEAKER_00',
      personId: null,
      isUser: true,
      start: 0,
      end: 60,
      translations: [],
    ),
  ];

  testWidgets('a denied live detail refresh removes a visible recap', (tester) async {
    final home = await _pumpHome(tester, v3: true);
    home.detailSegments = recapSpeech;
    LiveSummarySection.debugStream =
        (_) => Stream.value(SummaryDone(Structured('Recap', 'Visible before denial.'), _now));
    addTearDown(() => LiveSummarySection.debugStream = null);
    await tester.tap(find.text('Launch checklist'));
    await settleDetailTab(tester);
    await tester.tap(find.text('Summary'));
    await settleDetailTab(tester);
    expect(find.textContaining('Visible before denial.'), findsOneWidget);
    home.detailDenied = true;
    await tester.pump(const Duration(seconds: 15));
    await settleDetailTab(tester);
    expect(find.textContaining('Visible before denial.'), findsNothing);
    expect(find.byKey(const Key('live_summary_catch_up')), findsNothing);
    await _dispose(tester, home);
  });

  testWidgets('the first settled Summary tap can use its pending initial hydration once', (tester) async {
    final home = await _pumpHome(tester, v3: true);
    final hydrate = Completer<void>();
    home.detailBarrier = hydrate;
    home.detailSegments = recapSpeech;
    final requests = <LiveRecapRequest>[];
    int opens() => requests.length;
    LiveSummarySection.debugLiveStream = (_, recap) {
      requests.add(recap);
      return Stream.value(const SummaryFailed('synthetic'));
    };
    addTearDown(() => LiveSummarySection.debugLiveStream = null);

    await tester.tap(find.text('Launch checklist'));
    await settleDetailTab(tester);
    expect(opens(), 0);
    await tester.tap(find.text('Summary'));
    await tester.pump(const Duration(milliseconds: 100));
    expect(opens(), 0, reason: 'the tab has not settled');
    await settleDetailTab(tester);
    expect(opens(), 0, reason: 'initial authoritative data has not arrived');
    hydrate.complete();
    await settleDetailTab(tester);
    expect(opens(), 1);
    await tester.tap(find.byKey(const Key('live_summary_catch_up')));
    await settleDetailTab(tester);
    expect(opens(), 2, reason: 'a retry in the same continuous visit is a new request');
    expect(requests.first.intervalId, requests[1].intervalId);
    expect(requests.first.requestId, isNot(requests[1].requestId));
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pump(const Duration(seconds: 15));
    await settleDetailTab(tester);
    expect(opens(), 2, reason: 'resume and periodic refresh cannot spend');
    await tester.tap(find.text('Transcript'));
    await settleDetailTab(tester);
    await tester.tap(find.text('Summary'));
    await settleDetailTab(tester);
    expect(opens(), 2, reason: 'an attempted recap does not auto-retry');
    await tester.tap(find.byKey(const Key('live_summary_catch_up')));
    await settleDetailTab(tester);
    expect(opens(), 3, reason: 'explicit retry is allowed');
    expect(
        requests.map((r) => r.trigger), [LiveRecapTrigger.firstOpen, LiveRecapTrigger.retry, LiveRecapTrigger.retry]);
    expect(requests[1].intervalId, isNot(requests.last.intervalId));
    expect(requests.map((r) => r.requestId).toSet(), hasLength(3));
    await _dispose(tester, home);
  });

  testWidgets('live recap refresh requires uninterrupted foreground Summary viewing and new speech', (tester) async {
    final home = await _pumpHome(tester, v3: true);
    home.detailSegments = recapSpeech;
    final requests = <LiveRecapRequest>[];
    int opens() => requests.length;
    LiveSummarySection.debugLiveStream = (_, recap) {
      requests.add(recap);
      return Stream.value(
          SummaryDone(Structured('Recap', 'Recap ${opens()}'), _now.subtract(const Duration(minutes: 19))));
    };
    addTearDown(() => LiveSummarySection.debugLiveStream = null);
    await tester.tap(find.text('Launch checklist'));
    await settleDetailTab(tester);
    await tester.tap(find.text('Summary'));
    await settleDetailTab(tester);
    expect(opens(), 1);
    await tester.pump(const Duration(minutes: 5));
    await settleDetailTab(tester);
    expect(opens(), 1, reason: 'unchanged transcript');
    home.detailSegments = [
      ...recapSpeech,
      TranscriptSegment(
          id: 'new',
          text: 'New speech.',
          start: 661,
          end: 664,
          speaker: 'SPEAKER_00',
          isUser: true,
          personId: null,
          translations: [])
    ];
    await tester.pump(const Duration(minutes: 4));
    await settleDetailTab(tester);
    await tester.tap(find.text('Transcript'));
    await settleDetailTab(tester);
    await tester.pump(const Duration(minutes: 6));
    await tester.tap(find.text('Summary'));
    await settleDetailTab(tester);
    await tester.pump(const Duration(minutes: 4));
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    await tester.pump(const Duration(minutes: 6));
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await settleDetailTab(tester);
    final navigator = tester.state<NavigatorState>(find.byType(Navigator).first);
    await tester.pump(const Duration(minutes: 4));
    unawaited(navigator.push(MaterialPageRoute<void>(builder: (_) => const SizedBox())));
    await settleDetailTab(tester);
    await tester.pump(const Duration(minutes: 6));
    navigator.pop();
    await settleDetailTab(tester);
    await tester.pump(const Duration(minutes: 4, seconds: 58));
    await settleDetailTab(tester);
    expect(opens(), 1, reason: 'each interruption resets the five-minute interval');
    await tester.pump(const Duration(seconds: 3));
    await settleDetailTab(tester);
    expect(opens(), 2);
    await tester.pump(const Duration(minutes: 5));
    await settleDetailTab(tester);
    expect(opens(), 2, reason: 'no duplicate generation');
    expect(requests.map((r) => r.trigger), [LiveRecapTrigger.firstOpen, LiveRecapTrigger.timedRefresh]);
    expect(requests.first.intervalId, isNot(requests.last.intervalId));
    expect(requests.first.requestId, isNot(requests.last.requestId));
    final uuidV4 = RegExp(r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$');
    for (final request in requests) {
      expect(request.requestId, matches(uuidV4));
      expect(request.intervalId, matches(uuidV4));
    }
    await _dispose(tester, home);
  });

  testWidgets('hidden or ineligible live detail cancels the interval before any timed request', (tester) async {
    final home = await _pumpHome(tester, v3: true);
    home.detailSegments = recapSpeech;
    final requests = <LiveRecapRequest>[];
    LiveSummarySection.debugLiveStream = (_, recap) {
      requests.add(recap);
      return Stream.value(
          SummaryDone(Structured('Recap', 'Visible recap.'), _now.subtract(const Duration(minutes: 19))));
    };
    addTearDown(() => LiveSummarySection.debugLiveStream = null);
    await tester.tap(find.text('Launch checklist'));
    await settleDetailTab(tester);
    await tester.tap(find.text('Summary'));
    await settleDetailTab(tester);
    expect(requests, hasLength(1));

    await tester.pump(const Duration(minutes: 4));
    home.detailHidden = true;
    await tester.pump(const Duration(seconds: 15));
    await settleDetailTab(tester);
    await tester.pump(const Duration(minutes: 6));
    await settleDetailTab(tester);
    expect(requests, hasLength(1));

    home.detailHidden = false;
    home.detailSegments = _liveSoFar;
    await tester.pump(const Duration(seconds: 15));
    await settleDetailTab(tester);
    await tester.pump(const Duration(minutes: 6));
    await settleDetailTab(tester);
    expect(requests, hasLength(1), reason: 'short speech never starts an interval');
    home.detailSegments = [
      ...recapSpeech,
      TranscriptSegment(
          id: 'new',
          text: 'New eligible speech.',
          start: 661,
          end: 664,
          speaker: 'SPEAKER_00',
          isUser: true,
          personId: null,
          translations: []),
    ];
    await tester.pump(const Duration(seconds: 15));
    await settleDetailTab(tester);
    await tester.pump(const Duration(minutes: 4, seconds: 58));
    await settleDetailTab(tester);
    expect(requests, hasLength(1));
    await tester.pump(const Duration(seconds: 3));
    await settleDetailTab(tester);
    expect(requests, hasLength(2));
    expect(requests.last.trigger, LiveRecapTrigger.timedRefresh);
    expect(requests.last.intervalId, isNot(requests.first.intervalId));
    await _dispose(tester, home);
  });

  testWidgets('restoring directly to Summary does not generate a live recap', (tester) async {
    final home = await _pumpHome(tester, v3: true);
    home.detailSegments = recapSpeech;
    final restored = (await home.detailRead('live-1'))!;
    var opens = 0;
    LiveSummarySection.debugStream = (_) {
      opens++;
      return Stream.value(const SummaryFailed('synthetic'));
    };
    addTearDown(() => LiveSummarySection.debugStream = null);

    final navigator = tester.state<NavigatorState>(find.byType(Navigator).first);
    unawaited(navigator.push(MaterialPageRoute<void>(
      builder: (_) => ConversationDetailPage(conversation: restored, initialTab: ConversationTab.summary),
    )));
    await settleDetailTab(tester);
    expect(find.byKey(const Key('live_summary_catch_up')), findsNothing);
    expect(opens, 0);
    await tester.pump(const Duration(seconds: 15));
    await settleDetailTab(tester);
    expect(opens, 0, reason: 'the restored tab and its passive refresh are not deliberate selection');
    await _dispose(tester, home);
  });

  for (final retained in [false, true]) {
    testWidgets('End during hydration cancels intent and restores recap only for a retained capture: $retained',
        (tester) async {
      final home = await _pumpHome(tester, v3: true);
      home.publishManualEnds();
      final hydrate = Completer<void>();
      final drain = retained ? (home.capture.drain = Completer<void>()) : null;
      home.detailBarrier = hydrate;
      home.detailSegments = recapSpeech;
      var opens = 0;
      LiveSummarySection.debugStream = (_) {
        opens++;
        return Stream.value(const SummaryFailed('synthetic'));
      };
      addTearDown(() => LiveSummarySection.debugStream = null);

      await tester.tap(find.text('Launch checklist'));
      await settleDetailTab(tester);
      // Filtered Home cannot show Processing, so a successful End stays on detail.
      home.conversations.showStarredOnly = true;
      await tester.tap(find.text('Summary'));
      await settleDetailTab(tester);
      expect(opens, 0);
      await tester.tap(find.byKey(const Key('live_conversation_end')));
      expect(home.capture.endCalls, 1);
      hydrate.complete();
      await settleDetailTab(tester);
      expect(opens, 0);
      drain?.completeError(StateError('WAL drain failed'));
      await settleDetailTab(tester);
      expect(opens, 0, reason: 'settling End must never spend');
      await tester.tap(find.text('Transcript'));
      await settleDetailTab(tester);
      await tester.tap(find.text('Summary'));
      await settleDetailTab(tester);
      expect(opens, retained ? 1 : 0);
      await _dispose(tester, home);
    });
  }

  testWidgets('passive growth cannot upgrade a short Summary selection to a recap', (tester) async {
    final home = await _pumpHome(tester, v3: true, size: const Size(393, 852));
    var opens = 0;
    LiveSummarySection.debugStream = (_) {
      opens++;
      return Stream.value(const SummaryFailed('synthetic'));
    };
    addTearDown(() => LiveSummarySection.debugStream = null);
    await tester.tap(find.text('Launch checklist'));
    await settleDetailTab(tester);
    await tester.tap(find.text('Summary'));
    await settleDetailTab(tester);
    expect(opens, 0);
    expect(find.byKey(const Key('live_summary_recent_transcript')), findsOneWidget);
    home.detailSegments = recapSpeech;
    await tester.pump(const Duration(seconds: 15));
    await settleDetailTab(tester);
    expect(opens, 0, reason: 'passive refresh is never intent');

    await tester.tap(find.text('Transcript'));
    await settleDetailTab(tester);
    final tabs = find.byType(TabBarView);
    final pageScrollable = find.descendant(of: tabs, matching: find.byType(Scrollable)).first;
    final position = tester.state<ScrollableState>(pageScrollable).position;
    final before = position.pixels;
    final box = tester.getRect(tabs);
    // The transcript of a conversation in progress opens at its newest line, which sits just above
    // the floating bar. The swipe starts in the clear strip between that line and the bar (the bar
    // reaches 88 points up, the list's foot 136), not on a line.
    final gesture = await tester.startGesture(Offset(box.left + 72, box.bottom - 110));
    await gesture.moveBy(const Offset(30, 0));
    await tester.pump();
    await gesture.moveBy(const Offset(100, 0));
    await tester.pump(const Duration(milliseconds: 100));
    expect(position.pixels, lessThan(before), reason: 'the actual PageView is partway into a swipe');
    expect(position.pixels, greaterThan(0));
    expect(opens, 0, reason: 'a swipe in progress may prebuild Summary without permission');
    await gesture.cancel();
    await tester.pump();
    await tester.pump(const Duration(seconds: 1));
    await settleDetailTab(tester);
    expect(position.pixels, closeTo(before, 1));
    expect(opens, 0);

    await tester.tap(find.text('Summary'));
    await settleDetailTab(tester);
    expect(opens, 1, reason: 'a later deliberate settled selection is eligible');
    await _dispose(tester, home);
  });

  testWidgets('a failed initial detail read can recover without spending on hydration alone', (tester) async {
    final home = await _pumpHome(tester, v3: true);
    home.detailFails = true;
    var opens = 0;
    LiveSummarySection.debugStream = (_) {
      opens++;
      return Stream.value(const SummaryFailed('synthetic'));
    };
    addTearDown(() => LiveSummarySection.debugStream = null);
    await tester.tap(find.text('Launch checklist'));
    await settleDetailTab(tester);
    await tester.tap(find.text('Summary'));
    await settleDetailTab(tester);
    expect(opens, 0);
    expect(find.byKey(const Key('live_summary_detail_retry')), findsOneWidget);
    home.detailFails = false;
    home.detailSegments = recapSpeech;
    await tester.tap(find.byKey(const Key('live_summary_detail_retry')));
    await settleDetailTab(tester);
    expect(opens, 0);
    await tester.tap(find.text('Transcript'));
    await settleDetailTab(tester);
    await tester.tap(find.text('Summary'));
    await settleDetailTab(tester);
    expect(opens, 1);
    await _dispose(tester, home);
  });

  testWidgets('the live page opened on Transcript keeps re-reading until the summary is being written', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      await tester.tap(find.text('Launch checklist'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 500));
      expect(find.byType(SummaryTab), findsNothing, reason: 'it opens on Transcript; Summary is not built');
      final atOpen = home.detailReads;
      await tester.pump(const Duration(seconds: 15));
      await tester.pump();
      expect(home.detailReads, atOpen + 1, reason: 'the page, not the Summary tab, keeps a live window current');

      // It ended; its transcript is still arriving. The page keeps reading.
      home.detailState = ConversationTileState.transcribing;
      await tester.pump(const Duration(seconds: 15));
      await tester.pump();
      await tester.pump(const Duration(seconds: 15));
      await tester.pump();
      expect(home.detailReads, atOpen + 3);

      // Its summary is being written: the page has seen it move on and stops re-reading.
      home.detailState = ConversationTileState.writing;
      await tester.pump(const Duration(seconds: 15));
      await tester.pump();
      await tester.pump(const Duration(seconds: 15));
      await tester.pump();
      expect(home.detailReads, atOpen + 4);
      await _dispose(tester, home);
    });
  });

  testWidgets('an untitled live conversation reads Listening, and its open page takes the title when it lands',
      (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      home.liveTitle = '';
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();

      // The title stays Listening above the running length and last line.
      final live = find.byKey(const ValueKey('live-1'));
      expect(find.descendant(of: live, matching: find.text('Listening')), findsOneWidget);
      expect(tester.widget<Text>(find.byKey(const Key('conversation_row_live_length'))).data,
          startsWith('20m 0s · Priya'));
      expect(find.descendant(of: live, matching: find.textContaining('2026')), findsNothing);
      expect(find.descendant(of: live, matching: find.textContaining('Doors')), findsNothing);

      await tester.tap(live);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 500));
      final field = find.byType(ConversationTitleField);
      expect(tester.widget<ConversationTitleField>(field).hintText, 'Listening');

      // The server names it; the page's 15 s re-read brings the title into the open page.
      home.liveTitle = 'Launch checklist';
      await tester.pump(const Duration(seconds: 15));
      await tester.pump();
      await tester.pump();
      expect(tester.widget<ConversationTitleField>(field).controller!.text, 'Launch checklist');
      await _dispose(tester, home);
    });
  });

  testWidgets('only fresh speech from the matching capture hides a live gist before the next poll', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final preview = _HeardOnPhone();
      addTearDown(preview.dispose);
      final home = await _pumpHome(tester, v3: true, prepare: (h) {
        h.capture.heardOnPhone = preview;
      });
      final live = home.conversationsV3.live!;
      live.structured.overview = 'Confirm the speaker list';
      home.capture.ping();
      await tester.pump(const Duration(seconds: 1));
      expect(find.text('Confirm the speaker list'), findsOneWidget);
      preview.say('new', 'One more thing', _now);
      await tester.pump(const Duration(seconds: 1));
      expect(find.text('Confirm the speaker list'), findsOneWidget, reason: 'another device');
      home.capture.verifiedLiveServerRecordingId = 'rec-1';
      home.capture.ping();
      await tester.pump(const Duration(seconds: 1));
      expect(find.text('Launch checklist'), findsOneWidget);
      expect(find.text('Listening · 20m 0s'), findsOneWidget);
      await _dispose(tester, home);
    });
  });

  testWidgets('an old gist stays hidden while live reads fail after new speech', (tester) async {
    var now = _now;
    await withClock(Clock(() => now), () async {
      final preview = _HeardOnPhone();
      addTearDown(preview.dispose);
      final home = await _pumpHome(tester, v3: true, prepare: (h) {
        h.capture.heardOnPhone = preview;
        h.capture.verifiedLiveServerRecordingId = 'rec-1';
        h.liveOverview = 'Confirm the speaker list';
      });
      expect(find.text('Confirm the speaker list'), findsOneWidget);
      home.liveOffline = true;
      preview.say('new', 'One more thing', _now.add(const Duration(seconds: 5)));
      now = _now.add(const Duration(minutes: 3));
      await home.conversationsV3.refresh();
      home.capture.ping();
      await tester.pump(const Duration(seconds: 1));
      expect(find.text('Confirm the speaker list'), findsNothing);
      expect(find.text('Listening · 23m 0s'), findsOneWidget);
      home.liveOffline = false;
      await home.conversationsV3.refresh();
      home.capture.ping();
      await tester.pump(const Duration(seconds: 1));
      expect(find.text('Confirm the speaker list'), findsOneWidget);
      await _dispose(tester, home);
    });
  });

  testWidgets('a pendant that keeps listening gets a new row above the conversation that just closed', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      final closed = find.byKey(const ValueKey('live-1'));
      home.liveOpen = false;
      await home.conversationsV3.refresh();
      await tester.pump();
      expect(_placeholder, findsOneWidget);
      expect(find.descendant(of: closed, matching: find.text('Launch checklist')), findsOneWidget);
      expect(find.descendant(of: closed, matching: find.text('Writing summary…')), findsOneWidget);
      expect(tester.getTopLeft(closed).dy, greaterThanOrEqualTo(tester.getBottomLeft(_placeholder).dy));
      await _dispose(tester, home);
    });
  });

  testWidgets('a closed card stays until a list read has answered, also when a new recording has started',
      (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      home.conversations.listAnswers = false;
      final closed = find.byKey(const ValueKey('live-1'));
      final writing = find.descendant(of: closed, matching: find.text('Writing summary…'));
      home
        ..liveId = 'live-2'
        ..liveTitle = 'Garden plans';
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();
      expect(find.text('Garden plans'), findsOneWidget);
      expect(writing, findsOneWidget, reason: 'the list read was skipped');

      final reads = home.conversations.listReads;
      home.conversationsV3.tick();
      await tester.pump();
      expect(home.conversations.listReads, greaterThan(reads), reason: 'the tick asks again');
      expect(writing, findsOneWidget);

      home.conversations.listAnswers = true;
      home.conversationsV3.tick();
      await tester.pump();
      await tester.pump();
      expect(closed, findsNothing);
      expect(find.text('Garden plans'), findsOneWidget);
      await _dispose(tester, home);
    });
  });

  testWidgets('finishing the next recording does not take away a closed card', (tester) async {
    var now = _now;
    await withClock(Clock(() => now), () async {
      final home = await _pumpHome(tester, v3: true);
      home.conversations.listAnswers = false;
      home
        ..liveId = 'live-2'
        ..liveTitle = 'Garden plans';
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();
      now = now.add(const Duration(minutes: 1));
      home.conversationsV3
          .startManualFinish(_conversation('ending', now, ''), 'rec-next', liveConversationId: 'live-2');
      home.liveOpen = false;
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();
      expect(home.conversationsV3.finishRow, isNotNull);
      expect(find.descendant(of: find.byKey(const ValueKey('live-1')), matching: find.text('Writing summary…')),
          findsOneWidget);
      expect(find.byKey(const ValueKey('live-2')), findsNothing, reason: 'the finish row stands for it');
      await _dispose(tester, home);
    });
  });

  testWidgets('a live title stays visible on Home and detail', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      expect(home.liveTitle, 'Launch checklist');

      final live = find.byKey(const ValueKey('live-1'));
      expect(find.descendant(of: live, matching: find.text('Launch checklist')), findsOneWidget);
      expect(tester.widget<Text>(find.byKey(const Key('conversation_row_live_length'))).data, 'Listening · 20m 0s');

      await tester.tap(live);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 500));
      expect(tester.widget<Text>(find.byKey(const Key('conversation_title_at_rest'))).data, 'Launch checklist');
      await _dispose(tester, home);
    });
  });

  testWidgets('the live page opened from the placeholder reads Listening, then the server title', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      home.liveOpen = false;
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();
      await tester.tap(_placeholder);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      final title = find.byKey(const Key('live_page_v3_title'));
      expect(find.descendant(of: title, matching: find.text('Listening')), findsOneWidget);

      // Home stops re-reading while the page covers it; the page re-reads and takes the title.
      home.liveOpen = true;
      await tester.pump(const Duration(seconds: 15));
      await tester.pump();
      await tester.pump();
      expect(find.descendant(of: title, matching: find.text('Launch checklist')), findsOneWidget);
      await _dispose(tester, home);
    });
  });

  testWidgets(
      'experimental design: before the server lists the conversation, the live page has the title and the Live tag, no tabs',
      (tester) async {
    ExperimentalDesign.debugOverride = true;
    addTearDown(() => ExperimentalDesign.debugOverride = null);
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      home.liveOpen = false;
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();
      await tester.tap(_placeholder);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      expect(find.byKey(const Key('live_conversation_shell')), findsOneWidget);
      expect(find.byType(ConversationDetailPage), findsNothing);
      final title = find.byKey(const Key('live_page_v3_title'));
      expect(find.descendant(of: title, matching: find.text('Listening')), findsOneWidget);
      // No tabs until the server has the conversation (no summary before that); the Live tag
      // under the title; no jump-to-latest button.
      expect(find.byKey(const Key('conversation_tab_summary')), findsNothing);
      expect(find.byKey(const Key('conversation_tab_transcript')), findsNothing);
      final tag = find.byKey(const Key('live_conversation_shell_live_tag'));
      expect(find.descendant(of: tag, matching: find.textContaining('Live')), findsOneWidget);
      expect(tester.getTopLeft(tag).dy, greaterThan(tester.getBottomLeft(title).dy));
      // Pause on glass at the start, a flat red End at the end.
      final pause = find.byKey(const Key('capture_pause_button'));
      expect(tester.getSize(pause), const Size(56, 56));
      expect(find.descendant(of: pause, matching: find.byType(BackdropFilter)), findsOneWidget);
      expect(tester.getRect(pause).right, lessThan(tester.getRect(finishButton).left));
      expect(find.bySemanticsLabel('End Conversation'), findsOneWidget);
      // Ask Omi already in its place between them, dimmed and without a tap, until the server has
      // the conversation.
      final ask = find.byKey(const Key('live_shell_ask_omi'));
      expect(tester.getRect(ask).left, greaterThan(tester.getRect(pause).right));
      expect(tester.getRect(ask).right, lessThan(tester.getRect(finishButton).left));
      expect(tester.widget<FooterGlassSurface>(ask).onTap, isNull);
      expect(tester.widget<Text>(find.descendant(of: ask, matching: find.text('Ask Omi'))).style?.color,
          OmiColors.textTertiary);
      // Star and the menu already in the top bar, faded and without a tap, for the same reason.
      final star = find.byKey(const Key('live_shell_star'));
      final more = find.byKey(const Key('live_shell_more'));
      expect(tester.widget<OmiIconButton>(star).onPressed, isNull);
      expect(tester.widget<OmiIconButton>(more).onPressed, isNull);
      expect(tester.getRect(star).right, lessThanOrEqualTo(tester.getRect(more).left));
      final actions = find.byKey(const Key('live_shell_actions'));
      expect(tester.widget<TopBarGlass>(actions).dimmed, isTrue);
      // No press bubble while they cannot be used.
      for (final item in tester.widgetList<GlassPressItem>(
        find.descendant(of: actions, matching: find.byType(GlassPressItem)),
      )) {
        expect(item.enabled, isFalse);
      }
      expect(
          tester
              .widget<FooterGlassSurface>(find.descendant(of: actions, matching: find.byType(FooterGlassSurface)))
              .dimmed,
          isTrue);
      await tester.tap(pause);
      await tester.pump(const Duration(milliseconds: 300));
      expect(home.capture.pauseCalls, 1);
      home.capture
        ..paused = true
        ..ping();
      await tester.pump();
      expect(find.descendant(of: tag, matching: find.text('Paused')), findsOneWidget);
      expect(find.descendant(of: title, matching: find.text('Listening')), findsNothing);
      await tester.pump(const Duration(seconds: 3));
      expect(find.descendant(of: tag, matching: find.text('Paused')), findsOneWidget);
      home.capture
        ..paused = false
        ..ping();
      await tester.pump();
      expect(find.descendant(of: tag, matching: find.textContaining('Live')), findsOneWidget);
      await tester.tap(finishButton);
      await settleDetailTab(tester);
      await tester.pump(const Duration(milliseconds: 500));
      expect(home.capture.finishCalls, 1);
      expect(find.byType(LiveEpisodePage), findsNothing);
      await _dispose(tester, home);
    });
  });

  testWidgets('experimental design: the live page becomes the conversation page when the server lists it',
      (tester) async {
    ExperimentalDesign.debugOverride = true;
    addTearDown(() => ExperimentalDesign.debugOverride = null);
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      home.liveOpen = false;
      home.publishManualEnds();
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump();
      await tester.tap(_placeholder);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      expect(find.byKey(const Key('live_conversation_shell')), findsOneWidget);
      final route = ModalRoute.of(tester.element(find.byType(LiveEpisodePage)));

      // The page's own re-read finds the conversation: same route, now its conversation page.
      home.liveOpen = true;
      await tester.pump(const Duration(seconds: 15));
      // Every frame of the change is a whole page. The conversation page is first built under the
      // Listening layout, which stays on screen until that page has laid itself out, and then fades
      // away over it while Ask Omi and the top bar's buttons fade from its unusable look to usable.
      final ask = find.byKey(const ValueKey('detail_ask_omi'));
      final shell = find.byKey(const Key('live_conversation_shell'));
      double shellOpacity() => tester
          .widget<AnimatedOpacity>(find.ancestor(of: shell, matching: find.byType(AnimatedOpacity)).first)
          .opacity;
      bool askDimmed() =>
          tester.widget<FooterGlassSurface>(find.descendant(of: ask, matching: find.byType(FooterGlassSurface))).dimmed;
      var covered = 0;
      for (var frame = 0; frame < 12 && shellOpacity() == 1; frame++) {
        if (find.byType(ConversationDetailPage).evaluate().isNotEmpty) {
          covered++;
          expect(askDimmed(), isTrue);
        }
        await tester.pump();
      }
      expect(covered, greaterThanOrEqualTo(3), reason: 'the conversation page lays out before it shows');
      // The fade starts over a whole conversation page.
      expect(shell, findsOneWidget);
      expect(shellOpacity(), 0);
      expect(ask, findsOneWidget, reason: 'no frame without the footer');
      expect(find.byKey(const Key('conversation_star')), findsOneWidget, reason: 'no frame without the top bar');
      expect(find.text('Press and hold a line to name who\'s speaking.'), findsOneWidget,
          reason: 'no frame without the transcript');
      expect(askDimmed(), isFalse);
      expect(tester.widget<TopBarGlass>(find.byType(TopBarGlass).first).dimmed, isFalse);
      await tester.pump(const Duration(milliseconds: 150));
      expect(shell, findsOneWidget, reason: 'still fading');
      await tester.pump(LiveEpisodePageState.shellFade);
      await tester.pump();
      expect(shell, findsNothing);
      // The tabs came in with the page, under the fade, and stand at their full height.
      final tabs = find.byKey(const Key('conversation_tab_transcript'));
      expect(tabs, findsOneWidget);
      await tester.pump(const Duration(milliseconds: 500));
      expect(
          tester.getSize(find.ancestor(of: tabs, matching: find.byType(SizeTransition)).first).height, greaterThan(30));
      expect(find.byKey(const Key('live_conversation_shell')), findsNothing);
      expect(find.byType(ConversationDetailPage), findsOneWidget);
      expect(ModalRoute.of(tester.element(find.byType(ConversationDetailPage))), same(route));
      expect(find.byKey(const Key('live_conversation_end')), findsOneWidget);
      expect(find.byKey(const ValueKey('detail_ask_omi')), findsOneWidget);
      // The top bar's surfaces, the title and the footer share the page's 16pt side margins.
      final width = tester.getSize(find.byType(ConversationDetailPage)).width;
      final bars = find.byType(TopBarGlass);
      expect(bars, findsNWidgets(2));
      expect(tester.getRect(bars.first).left, 16);
      expect(tester.getRect(bars.last).right, width - 16);
      expect(tester.getRect(find.byKey(const Key('live_conversation_end'))).right, width - 16);

      // It stays that conversation's page when the server stops listing it as in progress.
      home.liveOpen = false;
      await home.conversationsV3.refresh();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      expect(find.byType(ConversationDetailPage), findsOneWidget);
      expect(find.byKey(const Key('live_conversation_shell')), findsNothing);
      await _dispose(tester, home);
    });
  });

  testWidgets('experimental design: the live page opens as the conversation page when the server already lists it',
      (tester) async {
    ExperimentalDesign.debugOverride = true;
    addTearDown(() => ExperimentalDesign.debugOverride = null);
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true);
      final context = tester.element(find.byType(ConversationsPage));
      unawaited(Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => const LiveEpisodePage())));
      await tester.pump();
      expect(find.byKey(const Key('live_conversation_shell')), findsNothing, reason: 'no frame of the other layout');
      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 500));
      expect(find.byType(ConversationDetailPage), findsOneWidget);
      expect(find.byKey(const Key('live_page_v3_title')), findsNothing);
      await _dispose(tester, home);
    });
  });

  testWidgets('experimental design: End is a frosted button that fits a 320pt bar and ends the capture',
      (tester) async {
    ExperimentalDesign.debugOverride = true;
    addTearDown(() => ExperimentalDesign.debugOverride = null);
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true, size: const Size(320, 640));
      home.publishManualEnds();
      await tester.tap(find.text('Launch checklist'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 500));
      expect(tester.takeException(), isNull, reason: 'no overflow in the bar');
      final end = find.byKey(const Key('live_conversation_end'));
      expect(find.descendant(of: end, matching: find.byType(FooterGlassSurface)), findsNothing, reason: 'flat red');
      expect(tester.widget<Text>(find.descendant(of: end, matching: find.text('End'))).style!.color, Colors.white);
      expect(find.bySemanticsLabel('End Conversation'), findsOneWidget, reason: 'full name for a screen reader');
      // Pause at the start, Ask Omi between, End at the end.
      final pause = find.byKey(const Key('live_conversation_pause'));
      final ask = find.byKey(const ValueKey('detail_ask_omi'));
      expect(tester.getSize(pause), const Size(56, 56));
      expect(find.bySemanticsLabel('Pause'), findsOneWidget);
      expect(tester.getRect(pause).right, lessThan(tester.getRect(ask).left));
      expect(tester.getRect(ask).right, lessThan(tester.getRect(end).left));
      expect(tester.getSize(ask).width, greaterThan(100), reason: 'Ask Omi keeps the middle');
      // Pause and Ask Omi are the frosted white buttons, with nothing drawn under the row.
      expect(find.descendant(of: pause, matching: find.byType(BackdropFilter)), findsOneWidget);
      expect(find.descendant(of: ask, matching: find.byType(BackdropFilter)), findsOneWidget);
      expect(find.byKey(const ValueKey('detail_live_tray')), findsNothing);
      await tester.tap(pause);
      await tester.pump(const Duration(milliseconds: 300));
      expect(home.capture.pauseCalls, 1);
      expect(home.capture.pauseSource, CaptureMuteSource.liveBar);
      expect(tester.getSize(end).width, lessThanOrEqualTo(320 * 0.45 + 2));
      expect(tester.getSize(end).height, 56);
      // Filtered Home cannot show Processing, so a successful End stays on detail.
      home.conversations.showStarredOnly = true;
      await tester.tap(end);
      expect(home.capture.endCalls, 1);
      await tester.pump(const Duration(milliseconds: 500));
      await _dispose(tester, home);
    });
  });

  testWidgets('a 320pt phone: the live detail bar fits Ask Omi and End', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final home = await _pumpHome(tester, v3: true, size: const Size(320, 640));
      await tester.tap(find.text('Launch checklist'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 500));
      expect(tester.takeException(), isNull, reason: 'no overflow in the bar');
      expect(find.byKey(const Key('live_conversation_end')), findsOneWidget);
      expect(tester.getSize(find.byKey(const Key('live_conversation_end'))).width, lessThanOrEqualTo(320 * 0.45 + 2),
          reason: 'at most about half the bar, border included');
      await _dispose(tester, home);
    });
  });

  group('no connect-a-device banner (the header Connect pill pairs)', () {
    const prompt = 'Pair your Omi and it captures your conversations hands-free, all day.';
    Future<void> pumpWith(WidgetTester tester, void Function(_StubDeviceProvider device) setUp) async {
      final home = await _pumpHome(tester, v3: true, prepare: (home) => setUp(home.device));
      home.capture.streaming = false;
      home.capture.notifyListeners();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
    }

    testWidgets('a cold start with a remembered pendant that is off shows no banner', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        await pumpWith(tester, (device) {
          device.paired = null;
          device.rememberedInPrefs = true;
        });
        expect(find.text(prompt), findsNothing);
      });
    });

    testWidgets('a forgotten device (empty pairing) shows no banner either', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        await pumpWith(tester, (device) => device.paired = BtDevice.empty());
        expect(find.text(prompt), findsNothing);
      });
    });
  });

  testWidgets('scrolling loads older conversations again after an empty date was opened and closed', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      List<ServerConversation> rows(int from, int to) => [
            for (var i = from; i < to; i++)
              _conversation('p$i', _now.subtract(Duration(hours: 2 + i)), 'Row $i', v3: _done),
          ];
      final page = _PageGate()..answer = (items: rows(0, 50), ok: true);
      var older = 0;
      final home = await _pumpHome(tester, v3: true, page: page, size: const Size(393, 852), prepare: (home) {
        home.conversations.conversationPageFetcherOverride = () async {
          older++;
          return (items: rows(50, 100), ok: true, truncated: false);
        };
      });
      Future<void> toTheEnd() async {
        final position = tester.state<ScrollableState>(find.byType(Scrollable).first).position;
        position.jumpTo(position.maxScrollExtent - 900);
        await settleDetailTab(tester);
      }

      await toTheEnd();
      expect(older, 1);

      page.answer = (items: <ServerConversation>[], ok: true);
      await home.conversations.filterConversationsByDateRange(DateTime(2020), null);
      await settleDetailTab(tester);
      page.answer = (items: rows(0, 50), ok: true);
      await home.conversations.clearDateFilter();
      await settleDetailTab(tester);
      expect(home.conversations.conversationServerOffset, 50);

      await toTheEnd();
      expect(older, 2);
      await _dispose(tester, home);
    });
  });

  testWidgets('scrolling loads older conversations after the server stops paging by index', (tester) async {
    // Virtual time does not reach the isolate that parses a longer page.
    final parseBytes = conversationListBackgroundParseBytes;
    conversationListBackgroundParseBytes = 1 << 30;
    addTearDown(() => conversationListBackgroundParseBytes = parseBytes);
    await withClock(Clock.fixed(_now), () async {
      final cursors = <String?>[];
      var mode = 'indexed';
      http.Response page(int from, String cursor) => http.Response(
              jsonEncode([
                for (var i = from; i < from + 50; i++)
                  _conversation('p$i', _now.subtract(Duration(hours: 2 + i)), 'Row $i', v3: _done).toJson(),
              ]),
              200,
              headers: {
                'content-type': 'application/json; charset=utf-8',
                'x-omi-conversation-page-size': '50',
                'x-omi-has-more': '${cursor != 'legacy-100'}',
                'x-omi-next-cursor': cursor,
                'x-omi-home-page-mode': mode,
              });
      final gate = _PageGate(
          api: ConversationApi(
              baseUrl: 'http://127.0.0.1:1/',
              send: (request) async {
                final cursor = Uri.parse(request.url).queryParameters['cursor'];
                cursors.add(cursor);
                return cursor == null ? page(0, '$mode-50') : page(50, '$mode-100');
              }));
      final home = await _pumpHome(tester, v3: true, page: gate, size: const Size(393, 852));
      expect(cursors, [null]);

      mode = 'legacy';
      final position = tester.state<ScrollableState>(find.byType(Scrollable).first).position;
      position.jumpTo(position.maxScrollExtent - 900);
      await settleDetailTab(tester);

      expect(cursors, [null, 'indexed-50', null, 'legacy-50']);
      expect(home.conversations.conversations.map((c) => c.id), contains('p99'));
      await _dispose(tester, home);
    });
  });

  group('render evidence (written when V3_HOME_RENDER_OUTPUT is set; a layout check otherwise)', () {
    const output = String.fromEnvironment('V3_HOME_RENDER_OUTPUT');
    final boundary = GlobalKey();

    setUpAll(_loadFonts);

    Future<void> shoot(WidgetTester tester, String name) async {
      expect(tester.takeException(), isNull, reason: '$name rendered with an exception');
      if (output.isEmpty) return;
      await tester.runAsync(() async {
        final render = boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
        final image = await render.toImage(pixelRatio: 3);
        final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
        await Directory(output).create(recursive: true);
        await File('$output/$name.png').writeAsBytes(bytes!.buffer.asUint8List());
      });
    }

    ThemeData theme([Brightness brightness = Brightness.dark]) {
      final base = buildOmiTheme(brightness: brightness);
      return base.copyWith(
        appBarTheme: base.appBarTheme.copyWith(
          titleTextStyle: base.appBarTheme.titleTextStyle?.copyWith(fontFamily: 'SF Pro Display'),
        ),
      );
    }

    for (final brightness in Brightness.values) {
      testWidgets('saved Home survives failed refresh in ${brightness.name}', (tester) async {
        await withClock(Clock.fixed(_now), () async {
          final palette = OmiColors.active;
          addTearDown(() => OmiColors.active = palette);
          OmiColors.active = OmiColors.forBrightness(brightness);
          await SharedPreferencesUtil().cacheConversations([
            _conversation('c-today', _now.subtract(const Duration(hours: 2)), 'Team standup', v3: _done),
          ]);
          final page = _PageGate()..answer = (items: <ServerConversation>[], ok: false);
          final home = await _pumpHome(tester,
              v3: true,
              page: page,
              boundary: boundary,
              theme: theme(brightness),
              size: const Size(393, 852), prepare: (home) {
            home.conversations.listStatus = const ApiViewState(
              phase: ApiViewPhase.error,
              problem: ApiProblem(ApiProblemKind.transport),
            );
          });

          await shoot(tester, 'saved-home-${brightness.name}');
          expect(find.text('Team standup'), findsOneWidget);
          expect(find.byKey(const ValueKey('omi.conversations.error')), findsNothing);
          expect(find.text("Couldn't refresh."), findsNothing);
          expect(find.text('Try Again'), findsNothing);

          final refresh = tester.widget<RefreshIndicator>(find.byType(RefreshIndicator)).onRefresh;
          final reads = page.reads;
          await refresh();
          await tester.pump();
          expect(page.reads, greaterThan(reads));
          expect(find.text('Team standup'), findsOneWidget);
          expect(find.text("Couldn't refresh."), findsNothing);
          expect(find.text('Try Again'), findsNothing);

          page.answer = (items: [_conversation('fresh', _now, 'New conversation', v3: _done)], ok: true);
          home.conversations.listStatus = null;
          await refresh();
          await tester.pump();
          expect(find.text('New conversation'), findsOneWidget);
          expect(home.conversations.conversationsLoadFailed, isFalse);
          await _dispose(tester, home);
        });
      }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));
    }

    testWidgets('Dec 11 Home live window with transcript', (tester) async {
      final palette = OmiColors.active;
      addTearDown(() => OmiColors.active = palette);
      OmiColors.active = OmiColors.forBrightness(Brightness.dark);
      await withClock(Clock.fixed(_now), () async {
        final home = await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
        await tester.pump(const Duration(milliseconds: 500));
        await shoot(tester, 'home-live');
        await _dispose(tester, home);
      });
    });

    testWidgets('Home with no recording device shows no pairing banner', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final palette = OmiColors.active;
        addTearDown(() => OmiColors.active = palette);
        OmiColors.active = OmiColors.forBrightness(Brightness.dark);
        final home = await _pumpHome(tester,
            v3: true,
            boundary: boundary,
            theme: theme(),
            size: const Size(393, 852),
            prepare: (home) => home.device.paired = null);
        home.capture.streaming = false;
        home.capture.notifyListeners();
        home.liveOpen = false;
        await home.conversationsV3.refresh();
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));

        // No banner: pairing starts from the header's Connect pill.
        expect(find.text('Pair your Omi and it captures your conversations hands-free, all day.'), findsNothing);
        expect(find.bySemanticsLabel('Start Recording'), findsNothing);
        await shoot(tester, '001-mobile-ios-connect-recording-device');
        await _dispose(tester, home);
      });
    });

    testWidgets('a list read failure keeps Try Again beside a manual finish', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
        final palette = OmiColors.active;
        addTearDown(() => OmiColors.active = palette);
        OmiColors.active = OmiColors.forBrightness(Brightness.dark);
        final home = await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
        home.conversations.conversations.clear();
        home.conversations.listStatus = const ApiViewState(
          phase: ApiViewPhase.error,
          problem: ApiProblem(ApiProblemKind.server, statusCode: 503),
        );
        home.conversations.groupConversationsByDate();
        home.publishManualEnds();
        home.capture.onManualEnd!('live-1');
        await tester.pump();

        expect(find.byKey(const ValueKey('omi.conversations.error')), findsOneWidget);
        expect(find.byKey(const Key('home_finishing')), findsOneWidget);
        await shoot(tester, '003-mobile-ios-finish-list-retry');
        await tester.tap(find.text('Try Again'));
        await tester.pump();
        expect(home.conversations.forcedReads, 1);
        expect(find.byKey(const ValueKey('omi.conversations.error')), findsNothing);
        expect(find.byKey(const Key('home_finishing')), findsOneWidget);
        await _dispose(tester, home);
        debugDefaultTargetPlatformOverride = null;
      });
    });

    testWidgets("a cold start opens on last session's rows, with no skeleton (SCA-5606)", (tester) async {
      await withClock(Clock.fixed(_now), () async {
        debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
        final palette = OmiColors.active;
        addTearDown(() => OmiColors.active = palette);
        OmiColors.active = OmiColors.forBrightness(Brightness.dark);

        // Without a cache this account wrote, the skeleton stays up until the page lands.
        var page = _PageGate()..held = Completer<void>();
        var home = await _pumpHome(tester,
            v3: true, page: page, liveOpen: false, boundary: boundary, theme: theme(), size: const Size(393, 852));
        expect(find.byType(ShimmerWithTimeout), findsWidgets);
        await shoot(tester, '002-mobile-ios-home-cold-start-skeleton-no-cache');
        await _dispose(tester, home);

        // With last session's rows cached: they are up while the page is still out.
        await SharedPreferencesUtil().cacheConversations([
          _conversation('c-today', DateTime(2026, 11, 16, 9, 0), 'Standup', v3: _done),
          _conversation('c-yesterday', DateTime(2026, 11, 15, 15, 0), 'Design review', v3: _done),
          _conversation('c-yesterday-2', DateTime(2026, 11, 15, 11, 10), 'Lunch with Sam',
              v3: const ConversationV3Fields(kind: 'conversation', tileState: ConversationTileState.done)),
          _conversation('c-writing', DateTime(2026, 11, 15, 10, 30), 'Hiring plan',
              v3: const ConversationV3Fields(kind: 'conversation', tileState: ConversationTileState.writing)),
          _conversation('c-call', DateTime(2026, 11, 14, 12, 20), 'Call from the printer', v3: null),
        ]);
        page = _PageGate()..held = Completer<void>();
        home = await _pumpHome(tester,
            v3: true, page: page, liveOpen: false, boundary: boundary, theme: theme(), size: const Size(393, 852));
        expect(page.rowsWhenAsked, 5, reason: 'the rows were up before the page was asked for');
        expect(find.text('Standup'), findsOneWidget);
        expect(find.text('Call from the printer'), findsOneWidget);
        expect(find.byType(ShimmerWithTimeout), findsNothing);
        await shoot(tester, '001-mobile-ios-home-cold-start-last-session-rows');
        await _dispose(tester, home);
        debugDefaultTargetPlatformOverride = null;
      });
    });

    testWidgets('End from a deep link stays on detail when a Home filter would hide Processing', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final home = await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
        home.publishManualEnds();
        final drain = home.capture.drain = Completer<void>();
        final context = tester.element(find.byType(ConversationsPage));
        final tabs = context.read<HomeProvider>()..setIndex(HomeProvider.tasksTab);
        home.conversations.showStarredOnly = true;
        home.capture
          ..verifiedLiveServerRecordingId = 'rec-1'
          ..keepVerifiedAfterClose = true;
        final navigator = Navigator.of(context);
        Future<bool> openRoute(String route, {bool Function()? canOpen}) async {
          unawaited(navigator.push(omiPageRoute(
            builder: (_) => ConversationDetailPage(conversation: home.conversationsV3.live!),
          )));
          return true;
        }

        HomeNavigation.register(openRoute);
        addTearDown(() => HomeNavigation.unregister(openRoute));
        expect(await HomeNavigation.openRoute('/conversation/live-1', navigator: navigator), isTrue);
        await settleDetailTab(tester);
        await tester.tap(find.byKey(const Key('live_conversation_end')));
        await settleDetailTab(tester);
        drain.complete();
        await settleDetailTab(tester);
        await tester.pump(const Duration(milliseconds: 500));
        expect(find.byType(ConversationDetailPage), findsOneWidget, reason: 'starred Home cannot show Processing');
        expect(tabs.selectedIndex, HomeProvider.tasksTab);
        final calls = home.capture.endCalls;
        final end = find.byKey(const Key('live_conversation_end'));
        expect(end, findsOneWidget, reason: 'the verified recording still owns this detail');
        await tester.tap(end, warnIfMissed: false);
        await tester.pump();
        expect(home.capture.endCalls, calls, reason: 'a closed window keeps End latched');

        // The detached server finalize fails: End is released for a retry.
        expect(home.conversationsV3.settleManualFinish(home.conversationsV3.finishRow!, null), isTrue);
        await tester.pump();
        await tester.pump();
        home.capture.drain = null;
        await tester.tap(end, warnIfMissed: false);
        await tester.pump();
        expect(home.capture.endCalls, calls + 1, reason: 'an unsuccessful settlement releases End');
        home.conversations.showStarredOnly = false;
        await _dispose(tester, home);
      });
    });

    testWidgets('End from a deep link selects Home after the drain', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
        final palette = OmiColors.active;
        addTearDown(() => OmiColors.active = palette);
        OmiColors.active = OmiColors.forBrightness(Brightness.dark);
        final home = await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
        home.publishManualEnds();
        final drain = home.capture.drain = Completer<void>();
        final context = tester.element(find.byType(ConversationsPage));
        final tabs = context.read<HomeProvider>()..setIndex(HomeProvider.tasksTab);
        final navigator = Navigator.of(context);
        Future<bool> openRoute(String route, {bool Function()? canOpen}) async {
          unawaited(navigator.push(omiPageRoute(
            builder: (_) => ConversationDetailPage(conversation: home.conversationsV3.live!),
          )));
          return true;
        }

        HomeNavigation.register(openRoute);
        addTearDown(() => HomeNavigation.unregister(openRoute));
        expect(await HomeNavigation.openRoute('/conversation/live-1', navigator: navigator), isTrue);
        await settleDetailTab(tester);
        final end = find.byKey(const Key('live_conversation_end'));
        await tester.tap(end);
        await settleDetailTab(tester);
        expect(end, findsOneWidget, reason: 'End stays until the close succeeds');
        expect(tabs.selectedIndex, HomeProvider.tasksTab);

        drain.complete();
        await settleDetailTab(tester);
        await tester.pump(const Duration(milliseconds: 500));
        expect(tabs.selectedIndex, HomeProvider.homeTab);
        expect(find.byType(ConversationDetailPage), findsNothing);
        expect(find.byKey(const Key('home_finishing')), findsOneWidget);
        await shoot(tester, '004-mobile-ios-end-returns-home');
        await _dispose(tester, home);
        debugDefaultTargetPlatformOverride = null;
      });
    });

    testWidgets('a failed drain after publishing Processing leaves End available to retry', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
        final palette = OmiColors.active;
        addTearDown(() => OmiColors.active = palette);
        OmiColors.active = OmiColors.forBrightness(Brightness.dark);
        final home = await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
        home.publishManualEnds();
        final drain = home.capture.drain = Completer<void>();
        await tester.tap(find.text('Launch checklist'));
        await settleDetailTab(tester);
        final end = find.byKey(const Key('live_conversation_end'));
        await tester.tap(end);
        await settleDetailTab(tester);
        expect(home.conversationsV3.finishRow, isNotNull);
        expect(end, findsOneWidget);
        await tester.tap(end);
        expect(home.capture.endCalls, 1, reason: 'only one drain can run at a time');

        drain.completeError(StateError('WAL drain failed'));
        await settleDetailTab(tester);
        expect(home.conversationsV3.finishRow, isNull);
        expect(find.byType(ConversationDetailPage), findsOneWidget);
        expect(end, findsOneWidget);
        expect(find.byType(SnackBar), findsNothing);
        await tester.tap(find.text('Summary'));
        await settleDetailTab(tester);
        expect(find.text('Recent transcript'), findsOneWidget);
        await shoot(tester, '005-mobile-ios-end-retry-after-drain');

        home.capture.drain = Completer<void>();
        await tester.tap(end);
        expect(home.capture.endCalls, 2);
        expect(home.conversationsV3.finishRow, isNotNull);
        home.capture.drain!.completeError(StateError('WAL drain failed again'));
        await settleDetailTab(tester);
        await _dispose(tester, home);
        debugDefaultTargetPlatformOverride = null;
      });
    });

    // Nik, 2026-11-30 (TestFlight 1.0.603 build 1658): End must keep him on the conversation, which shows its
    // title and then its summary. Reliability experiment fast_end_feedback.
    testWidgets('fast_end_feedback: End keeps the conversation page and turns it to Summary', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
        addTearDown(() => debugDefaultTargetPlatformOverride = null);
        ReliabilityExperiments.overrideForTesting({'fast_end_feedback'});
        addTearDown(() => ReliabilityExperiments.overrideForTesting(null));
        final palette = OmiColors.active;
        addTearDown(() => OmiColors.active = palette);
        OmiColors.active = OmiColors.forBrightness(Brightness.dark);
        final home = await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
        home.capture.segments = [];
        home.detailSegments = [];
        home.liveRecordingIds = [home.capture.activeRecordingId!];
        home.publishManualEnds();
        Future<bool> openRoute(String route, {bool Function()? canOpen}) async => false;
        HomeNavigation.register(openRoute);
        addTearDown(() => HomeNavigation.unregister(openRoute));
        await home.conversationsV3.refresh();
        await tester.pump();
        await tester.tap(find.text('Launch checklist'));
        await settleDetailTab(tester);
        await tester.pump(const Duration(milliseconds: 500));

        await tester.tap(endButton);
        await settleDetailTab(tester);
        await tester.pump(const Duration(milliseconds: 500));
        expect(home.capture.endCalls, 1);
        expect(find.byType(ConversationDetailPage), findsOneWidget, reason: 'End does not return to Home');
        expect(find.byKey(const Key('live_summary_writing')), findsOneWidget,
            reason: 'the Summary tab is in front and says the summary is being written');
        expect(find.byKey(const Key('home_processing_row')), findsNothing);
        expect(find.byKey(const Key('conversation_when_live')), findsNothing, reason: 'the header stops saying Live');
        expect(endButton, findsNothing, reason: 'an accepted End leaves nothing to end on this page');
        await shoot(tester, '006-mobile-ios-end-keeps-conversation-page');
        await _dispose(tester, home);
        debugDefaultTargetPlatformOverride = null;
      });
    });

    testWidgets('experimental design with fast_end_feedback: End reveals Summary on the conversation page',
        (tester) async {
      await withClock(Clock.fixed(_now), () async {
        debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
        addTearDown(() => debugDefaultTargetPlatformOverride = null);
        ReliabilityExperiments.overrideForTesting({'fast_end_feedback'});
        ExperimentalDesign.debugOverride = true;
        addTearDown(() => ExperimentalDesign.debugOverride = null);
        addTearDown(() => ReliabilityExperiments.overrideForTesting(null));
        final palette = OmiColors.active;
        addTearDown(() => OmiColors.active = palette);
        OmiColors.active = OmiColors.forBrightness(Brightness.dark);
        final home = await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
        home.capture.segments = [];
        home.detailSegments = [];
        home.liveRecordingIds = [home.capture.activeRecordingId!];
        home.publishManualEnds();
        Future<bool> openRoute(String route, {bool Function()? canOpen}) async => false;
        HomeNavigation.register(openRoute);
        addTearDown(() => HomeNavigation.unregister(openRoute));
        await home.conversationsV3.refresh();
        await tester.pump();
        await tester.tap(find.text('Launch checklist'));
        await settleDetailTab(tester);
        await tester.pump(const Duration(milliseconds: 500));

        await tester.tap(endButton);
        await settleDetailTab(tester);
        await tester.pump(const Duration(milliseconds: 500));
        expect(home.capture.endCalls, 1);
        expect(find.byType(ConversationDetailPage), findsOneWidget, reason: 'End does not return to Home');
        expect(find.byKey(const Key('live_summary_writing')), findsOneWidget,
            reason: 'the Summary tab is in front and says the summary is being written');
        expect(find.byKey(const Key('home_processing_row')), findsNothing);
        expect(find.byKey(const Key('conversation_when_live')), findsNothing, reason: 'the header stops saying Live');
        expect(endButton, findsNothing, reason: 'an accepted End leaves nothing to end on this page');
        await shoot(tester, '007-mobile-ios-end-keeps-conversation-page-experimental');
        await _dispose(tester, home);
        debugDefaultTargetPlatformOverride = null;
      });
    });

    testWidgets('End on a live detail with no local segments returns to Processing', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
        addTearDown(() => debugDefaultTargetPlatformOverride = null);
        final palette = OmiColors.active;
        addTearDown(() => OmiColors.active = palette);
        OmiColors.active = OmiColors.forBrightness(Brightness.dark);
        final home = await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
        home.capture.segments = [];
        home.detailSegments = [];
        home.liveRecordingIds = [home.capture.activeRecordingId!];
        home.publishManualEnds();
        // The test harness already supplies Home as its root route.
        Future<bool> openRoute(String route, {bool Function()? canOpen}) async => false;
        HomeNavigation.register(openRoute);
        addTearDown(() => HomeNavigation.unregister(openRoute));
        await home.conversationsV3.refresh();
        await tester.pump();
        expect(visibleHomeFinish, findsNothing);
        await tester.tap(find.text('Launch checklist'));
        await settleDetailTab(tester);
        await tester.pump(const Duration(milliseconds: 500));
        expect(home.capture.segments, isEmpty);
        expect(endButton.hitTestable(), findsOneWidget);
        await shoot(tester, '001-mobile-ios-live-detail-end');

        await tester.tap(endButton);
        await settleDetailTab(tester);
        await tester.pump(const Duration(milliseconds: 500));
        expect(home.capture.endCalls, 1);
        expect(home.capture.endedLiveId, 'live-1');
        expect(find.byType(ConversationDetailPage), findsNothing);
        expect(find.byKey(const Key('home_finishing')), findsOneWidget);
        expect(find.byType(SnackBar), findsNothing);
        await shoot(tester, '003-mobile-ios-home-processing-after-end');
        await _dispose(tester, home);
        debugDefaultTargetPlatformOverride = null;
      });
    });

    for (final placeholder in [false, true]) {
      testWidgets('the next live ${placeholder ? 'placeholder' : 'server row'} can finish while Home shows Processing',
          (tester) async {
        await withClock(Clock.fixed(_now), () async {
          debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
          addTearDown(() => debugDefaultTargetPlatformOverride = null);
          final palette = OmiColors.active;
          addTearDown(() => OmiColors.active = palette);
          OmiColors.active = OmiColors.forBrightness(Brightness.dark);
          final home =
              await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
          home.capture
            ..verifiedLiveServerRecordingId = 'rec-1'
            ..keepVerifiedAfterClose = true;
          home.publishManualEnds();
          Future<bool> openRoute(String route, {bool Function()? canOpen}) async => false;
          HomeNavigation.register(openRoute);
          addTearDown(() => HomeNavigation.unregister(openRoute));

          await tester.tap(find.byKey(const ValueKey('live-1')));
          await settleDetailTab(tester);
          await tester.tap(endButton);
          await settleDetailTab(tester);
          final firstFinish = home.conversationsV3.finishRow!;
          expect(home.capture.endedLiveId, 'live-1');
          expect(
              home.conversationsV3.settleManualFinish(
                firstFinish,
                _conversation('rec-1', _now, '', v3: const ConversationV3Fields(recording: true)),
              ),
              isTrue);
          home.capture.closedRecordingIds.add('rec-1');
          expect(find.byKey(const Key('home_finishing')), findsOneWidget);

          // The pendant keeps its client capture ID. Home reads the successor before
          // the socket delivers its new conversation_session event.
          home.liveId = 'live-2';
          home.liveTitle = '';
          home.liveStart = _now.subtract(const Duration(minutes: 10));
          home.liveRecordingIds = ['rec-2'];
          final nextLine = _said('next-line', 'The sound check starts at five.', 0, 2);
          home.detailSegments = [nextLine];
          home.capture
            ..recordingToProcess = 'rec-2'
            ..segments = [nextLine]
            ..segmentsFromSocket = false
            ..ping();
          await home.conversationsV3.refresh();
          await settleDetailTab(tester);

          if (placeholder) {
            // Home hides the window and offers the local capture page. The window
            // still lists the active capture ID, the only available ownership evidence.
            home.liveHidden = true;
            final activeId = home.capture.activeRecordingId!;
            home.liveRecordingIds = [activeId];
            home.capture
              ..recordingToProcess = activeId
              ..segments = []
              ..verifiedLiveServerRecordingId = null
              ..ping();
            await home.conversationsV3.refresh();
            await settleDetailTab(tester);
          }
          final nextRow = placeholder ? _placeholder : find.byKey(const ValueKey('live-2'));
          expect(nextRow, findsOneWidget);
          expect(find.descendant(of: nextRow, matching: find.text('Listening')), findsOneWidget);
          expect(find.byKey(const Key('home_finishing')), findsOneWidget);
          if (!placeholder) {
            await tester.drag(nextRow, const Offset(-200, 0));
            await settleDetailTab(tester);
            expect(visibleHomeFinish, findsNothing);
            await shoot(tester, '004-mobile-ios-listening-and-processing');
          }
          await tester.tap(nextRow);
          await settleDetailTab(tester);
          await tester.pump(const Duration(milliseconds: 500));
          expect(placeholder ? find.byType(LiveEpisodePage) : find.byType(ConversationDetailPage), findsOneWidget);
          final action = placeholder ? finishButton : endButton;
          if (!placeholder) {
            expect(action, findsNothing, reason: 'the account-wide transcript alone cannot prove ownership');
            home.capture
              ..segmentsFromSocket = true
              ..ping();
            await settleDetailTab(tester);
          }
          expect(action.hitTestable(), findsOneWidget);
          await shoot(
              tester, placeholder ? '006-mobile-ios-next-placeholder-finish' : '005-mobile-ios-next-detail-end');
          await tester.tap(action);
          await settleDetailTab(tester);
          if (placeholder) {
            expect(home.capture.finishCalls, 1);
            expect(home.capture.finishedRecordingId, home.capture.activeRecordingId);
            expect(home.capture.finishedLiveId, 'live-2');
            expect(home.capture.endCalls, 1);
          } else {
            expect(home.capture.endCalls, 2);
            expect(home.capture.endedLiveId, 'live-2');
          }
          expect(home.conversationsV3.finishRow, isNotNull);
          expect(home.conversationsV3.finishRow, isNot(same(firstFinish)));
          await _dispose(tester, home);
          debugDefaultTargetPlatformOverride = null;
        });
      });
    }

    // Reliability experiment instant_live_text: speaking straight after an End, the owner saw no live row
    // for up to two minutes although the phone's recogniser already had the words.
    for (final on in [false, true]) {
      testWidgets(
          'experiment instant_live_text ${on ? 'on: words heard after an End bring the Listening row back' : 'off: the Listening row stays hidden after an End'}',
          (tester) async {
        final date = DateTime.now();
        final todayAtNoon = DateTime(date.year, date.month, date.day, 12);
        await withClock(Clock.fixed(todayAtNoon), () async {
          if (on) ReliabilityExperiments.overrideForTesting({'instant_live_text'});
          addTearDown(() => ReliabilityExperiments.overrideForTesting(null));
          final home =
              await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
          final heard = _HeardOnPhone();
          home.capture
            ..heardOnPhone = heard
            ..ping();
          final placeholder = _placeholder;
          final processing = find.byKey(const Key('home_finishing'));

          home.publishManualEnds();
          final pending = home.capture.onManualEnd!('live-1');
          await tester.pump();
          expect(placeholder, findsNothing);
          expect(processing, findsOneWidget);

          // The ended conversation's own last words are still in the recogniser's list: not new speech.
          heard.say('old', 'that is all for the plan', todayAtNoon.subtract(const Duration(seconds: 6)));
          await tester.pump();
          await tester.pump();
          expect(placeholder, findsNothing);

          heard.say('new', 'next, the budget', todayAtNoon.add(const Duration(seconds: 3)));
          await tester.pump();
          await tester.pump();
          expect(placeholder, on ? findsOneWidget : findsNothing);
          expect(processing, findsOneWidget);
          if (on) {
            expect(tester.getBottomLeft(placeholder).dy, lessThanOrEqualTo(tester.getTopLeft(processing).dy));
          }

          // The server accepts the End a moment later: the row does not go away again.
          home.conversationsV3.settleManualFinish(pending, null, alreadyClosed: true);
          await tester.pump();
          expect(placeholder, on ? findsOneWidget : findsNothing);
          await _dispose(tester, home);
        });
      });
    }

    // Reliability experiment early_title_icon: after an End the server fixes the conversation's title and
    // emoji with its outline, seconds before the summary; Home's tile showed a pen until the summary.
    for (final on in [false, true]) {
      testWidgets(
          'experiment early_title_icon ${on ? 'on: the ended row shows its emoji before the summary' : 'off: the ended row shows a pen until the summary'}',
          (tester) async {
        final date = DateTime.now();
        final todayAtNoon = DateTime(date.year, date.month, date.day, 12);
        await withClock(Clock.fixed(todayAtNoon), () async {
          if (on) ReliabilityExperiments.overrideForTesting({'early_title_icon'});
          addTearDown(() => ReliabilityExperiments.overrideForTesting(null));
          final home =
              await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
          home.liveStart = todayAtNoon.subtract(const Duration(minutes: 20));
          final processing = find.byKey(const Key('home_finishing'));
          final row = find.byKey(const ValueKey('live-1'));
          Finder inRow(Finder what) => find.descendant(of: row, matching: what);
          ServerConversation ended(ConversationTileState state, {required bool outlined}) =>
              _conversation('live-1', home.liveStart, outlined ? 'Venue and speaker plan' : 'Okay launch checklist',
                  status: ConversationStatus.processing,
                  v3: ConversationV3Fields(kind: 'conversation', tileState: state, titleLocked: outlined))
                ..structured.emoji = outlined ? '🚀' : '💬';

          home.publishManualEnds();
          home.capture.onManualEnd!('live-1');
          await tester.pump();
          expect(find.descendant(of: processing, matching: find.text('Finishing up…')), findsOneWidget);
          expect(row, findsNothing);

          // The server lists the conversation as ended while its audio is still being transcribed: the
          // title is the one made from its first words and the emoji is the default, neither fixed yet.
          home.liveOpen = false;
          await home.conversationsV3.refresh();
          home.conversations
              .upsertConversation(ended(ConversationTileState.transcribing, outlined: false), preserveHomeStep: false);
          await tester.pump();
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 300));
          expect(processing, findsNothing, reason: 'the server row takes the place of Processing…');
          expect(inRow(find.text('Okay launch checklist')), findsOneWidget);
          expect(inRow(find.byKey(const Key('conversation_tile_transcribing'))), findsOneWidget);
          expect(inRow(find.byKey(const Key('conversation_tile_emoji'))), findsNothing);
          expect(inRow(find.byKey(const ValueKey('conversation_row_status_transcribing'))), findsOneWidget);

          // The outline is committed: title and emoji are final, the summary is still being written.
          home.conversations
              .upsertConversation(ended(ConversationTileState.writing, outlined: true), preserveHomeStep: false);
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 300));
          expect(inRow(find.text('Venue and speaker plan')), findsOneWidget);
          expect(inRow(find.byKey(const ValueKey('conversation_row_status_writing'))), findsOneWidget,
              reason: 'the line under the title says what is still being done');
          expect(inRow(find.byKey(const Key('conversation_tile_emoji'))), on ? findsOneWidget : findsNothing);
          expect(inRow(find.text('🚀')), on ? findsOneWidget : findsNothing);
          expect(inRow(find.byKey(const Key('conversation_tile_writing'))), on ? findsNothing : findsOneWidget);
          // The fixture's other row in the pipeline has no fixed title: it keeps its pen either way.
          expect(
              find.descendant(
                  of: find.byKey(const ValueKey('c-writing')),
                  matching: find.byKey(const Key('conversation_tile_writing'))),
              findsOneWidget);
          if (on) await shoot(tester, '010-mobile-ios-v3-emoji-before-summary');

          // The summary is stored: the same emoji, and the time and length where the status was.
          home.conversations.upsertConversation(
              _conversation('live-1', home.liveStart, 'Venue and speaker plan', v3: _done)..structured.emoji = '🚀',
              preserveHomeStep: false);
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 300));
          expect(inRow(find.text('🚀')), findsOneWidget);
          expect(inRow(find.byKey(const ValueKey('conversation_row_status_writing'))), findsNothing);
          expect(inRow(find.byKey(const ValueKey('conversation_row_meta'))), findsOneWidget);
          await _dispose(tester, home);
        });
      }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));
    }

    testWidgets('a new live row leads Today while the previous window is processing', (tester) async {
      final date = DateTime.now();
      final todayAtNoon = DateTime(date.year, date.month, date.day, 12);
      await withClock(Clock.fixed(todayAtNoon), () async {
        final palette = OmiColors.active;
        addTearDown(() => OmiColors.active = palette);
        OmiColors.active = OmiColors.forBrightness(Brightness.dark);
        final home = await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
        // The date label uses the device clock, so seed a finished row on its Today.
        home.conversations.conversations = [
          _conversation('today-call', todayAtNoon.subtract(const Duration(minutes: 5)), 'Call from the printer',
              v3: null),
        ];
        home.conversations.groupConversationsByDate();
        final today = find.text('Today');
        final listening = find.text('Listening');
        final processing = find.byKey(const Key('home_finishing'));
        final call = find.byKey(const ValueKey('today-call'));

        void expectOrder(List<Finder> rows) {
          for (final row in rows) {
            expect(row, findsOneWidget);
          }
          for (var i = 1; i < rows.length; i++) {
            expect(tester.getBottomLeft(rows[i - 1]).dy, lessThanOrEqualTo(tester.getTopLeft(rows[i]).dy));
          }
        }

        home.publishManualEnds();
        final pending = home.capture.onManualEnd!('live-1');
        await tester.pump();
        expect(home.conversationsV3.finishRow, same(pending));
        expect(find.byKey(const ValueKey('live-1')), findsNothing);
        expect(_placeholder, findsNothing);
        expectOrder([today, processing, call]);
        expect(find.descendant(of: processing, matching: find.text('Finishing up…')), findsOneWidget);

        home.liveOpen = false;
        await home.conversationsV3.refresh();
        home.capture.activeRecordingId = 'capture-2';
        home.capture.ping();
        await tester.pump();
        final placeholder = _placeholder;
        expect(find.descendant(of: placeholder, matching: listening), findsOneWidget);
        expectOrder([today, placeholder, processing, call]);

        home.liveId = 'live-2';
        home.liveTitle = '';
        home.liveOpen = true;
        await home.conversationsV3.refresh();
        await tester.pump();
        final serverLive = find.byKey(const ValueKey('live-2'));
        expect(home.conversationsV3.finishRow, same(pending));
        expect(placeholder, findsNothing);
        expect(find.descendant(of: serverLive, matching: listening), findsOneWidget);
        expectOrder([today, serverLive, processing, call]);
        await shoot(tester, '001-mobile-ios-v3-listening-above-processing');
        await _dispose(tester, home);
      });
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('a manual Finish 404 clears the Home filter and hands Processing off to its result', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
        final palette = OmiColors.active;
        addTearDown(() => OmiColors.active = palette);
        OmiColors.active = OmiColors.forBrightness(Brightness.dark);
        final home = await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
        final v3 = home.conversationsV3;
        home.conversations
          ..showDiscardedConversations = true
          ..toggleStarredFilter();
        final pending = OptimisticProcessingPlaceholder.conversation(targetConversationId: 'live-1');
        v3.startManualFinish(pending, null, captureId: home.capture.activeRecordingId);
        expect(v3.settleManualFinish(pending, null, alreadyClosed: true), isTrue);
        await tester.pump();
        expect(find.byKey(const Key('home_finishing')), findsNothing);
        presentFinishOutcome(
          tester.element(find.byType(ConversationsPage)),
          const FinishAwaitingResult(),
          entry: FinishEntry.home,
        );
        await tester.pump();
        expect(home.conversations.showDiscardedConversations, isTrue);
        expect(home.conversations.showsDefaultHome, isFalse);
        expect(find.text('Launch checklist'), findsNothing);
        expect(find.byKey(const Key('home_finishing')), findsOneWidget);
        expect(_placeholder, findsNothing);
        final processing = find.byKey(const Key('home_finishing'));
        final navigator = Navigator.of(tester.element(processing));
        await tester.tap(processing);
        await tester.pump();
        expect(navigator.canPop(), isFalse, reason: 'the placeholder has no result page yet');
        home.liveOpen = false;
        await v3.refresh();
        final reads = home.conversations.listReads;
        await tester.pump(const Duration(minutes: 3));
        v3.tick();
        await tester.pump();
        expect(home.conversations.listReads, greaterThan(reads));
        expect(find.byKey(const Key('home_finishing')), findsOneWidget);
        await shoot(tester, '001-mobile-ios-finish-404-processing');

        home.conversations.showDiscardedConversations = false;
        home.conversations.upsertConversation(
          _conversation('live-1', home.liveStart, 'Launch checklist',
              v3: const ConversationV3Fields(kind: 'conversation', tileState: ConversationTileState.writing)),
          preserveHomeStep: false,
        );
        await tester.pump();
        await tester.pump();
        expect(find.byKey(const Key('home_finishing')), findsNothing);
        expect(find.text('Launch checklist'), findsOneWidget);
        expect(v3.finishRow, isNull);
        expect(_placeholder, findsNothing);
        await shoot(tester, '002-mobile-ios-v3-manual-finish-summary');

        home.capture.activeRecordingId = 'capture-2';
        home.capture.ping();
        await tester.pump();
        expect(_placeholder, findsOneWidget,
            reason: 'the next capture can show Listening before its live window exists');
        await _dispose(tester, home);
        debugDefaultTargetPlatformOverride = null;
      });
    });

    // Reliability experiment end_open_conversation: the server stored the End before its conversation
    // existed, so no id names the result. The row is handed to the conversation that carries the same
    // End time, and goes after two minutes when none comes.
    testWidgets('a stored End with no conversation yet hands Processing to the one closed at that time',
        (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final home = await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
        final v3 = home.conversationsV3;
        final endedAt = home.liveStart.add(const Duration(minutes: 3));
        final pending = OptimisticProcessingPlaceholder.conversation(targetConversationId: 'listening-recording');
        v3.startManualFinish(pending, 'listening-recording', captureId: home.capture.activeRecordingId);
        expect(v3.settleManualFinish(pending, null, alreadyClosed: true, endStoredAt: endedAt), isTrue);
        home.liveOpen = false;
        await v3.refresh();
        await tester.pump();
        expect(find.byKey(const Key('home_finishing')), findsOneWidget);

        // The conversation an earlier End closed is not this End's result.
        home.conversations.upsertConversation(
          _conversation('earlier', home.liveStart.subtract(const Duration(minutes: 9)), 'Earlier talk',
              v3: ConversationV3Fields(
                  kind: 'conversation',
                  tileState: ConversationTileState.done,
                  manualCutAt: endedAt.subtract(const Duration(seconds: 21)))),
          preserveHomeStep: false,
        );
        await tester.pump();
        await tester.pump();
        expect(find.text('Earlier talk'), findsOneWidget);
        expect(find.byKey(const Key('home_finishing')), findsOneWidget);

        home.conversations.upsertConversation(
          _conversation('closed-by-end', home.liveStart, 'Launch checklist',
              v3: ConversationV3Fields(
                  kind: 'conversation', tileState: ConversationTileState.done, manualCutAt: endedAt)),
          preserveHomeStep: false,
        );
        await tester.pump();
        await tester.pump();
        expect(find.byKey(const Key('home_finishing')), findsNothing);
        expect(find.text('Launch checklist'), findsOneWidget);
        expect(v3.finishRow, isNull);
        await _dispose(tester, home);
      });
    });

    testWidgets('a stored End whose conversation never comes drops Processing after two minutes', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final home = await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
        final v3 = home.conversationsV3;
        final pending = OptimisticProcessingPlaceholder.conversation(targetConversationId: 'listening-recording');
        v3.startManualFinish(pending, 'listening-recording', captureId: home.capture.activeRecordingId);
        expect(v3.settleManualFinish(pending, null, alreadyClosed: true, endStoredAt: home.liveStart), isTrue);
        home.liveOpen = false;
        await v3.refresh();
        await tester.pump();
        expect(find.byKey(const Key('home_finishing')), findsOneWidget);

        final reads = home.conversations.listReads;
        await tester.pump(OptimisticProcessingPlaceholder.timeout + const Duration(seconds: 1));
        await tester.pump();
        await tester.pump();
        expect(find.byKey(const Key('home_finishing')), findsNothing);
        expect(v3.finishRow, isNull);
        expect(home.conversations.listReads, greaterThan(reads), reason: 'Home reads its list once');
        await _dispose(tester, home);
      });
    });

    // Reliability experiment end_open_conversation: the server stored the End before its conversation
    // existed, so no id names the result. The row is handed to the conversation that carries the same
    // End time, and goes after two minutes when none comes.
    testWidgets('a stored End with no conversation yet hands Processing to the one closed at that time',
        (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final home = await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
        final v3 = home.conversationsV3;
        final endedAt = home.liveStart.add(const Duration(minutes: 3));
        final pending = OptimisticProcessingPlaceholder.conversation(targetConversationId: 'listening-recording');
        v3.startManualFinish(pending, 'listening-recording', captureId: home.capture.activeRecordingId);
        expect(v3.settleManualFinish(pending, null, alreadyClosed: true, endStoredAt: endedAt), isTrue);
        home.liveOpen = false;
        await v3.refresh();
        await tester.pump();
        expect(find.byKey(const Key('home_finishing')), findsOneWidget);

        // The conversation an earlier End closed is not this End's result.
        home.conversations.upsertConversation(
          _conversation('earlier', home.liveStart.subtract(const Duration(minutes: 9)), 'Earlier talk',
              v3: ConversationV3Fields(
                  kind: 'conversation',
                  tileState: ConversationTileState.done,
                  manualCutAt: endedAt.subtract(const Duration(seconds: 21)))),
          preserveHomeStep: false,
        );
        await tester.pump();
        await tester.pump();
        expect(find.text('Earlier talk'), findsOneWidget);
        expect(find.byKey(const Key('home_finishing')), findsOneWidget);

        home.conversations.upsertConversation(
          _conversation('closed-by-end', home.liveStart, 'Launch checklist',
              v3: ConversationV3Fields(
                  kind: 'conversation', tileState: ConversationTileState.done, manualCutAt: endedAt)),
          preserveHomeStep: false,
        );
        await tester.pump();
        await tester.pump();
        expect(find.byKey(const Key('home_finishing')), findsNothing);
        expect(find.text('Launch checklist'), findsOneWidget);
        expect(v3.finishRow, isNull);
        await _dispose(tester, home);
      });
    });

    testWidgets('a stored End whose conversation never comes drops Processing after two minutes', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final home = await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
        final v3 = home.conversationsV3;
        final pending = OptimisticProcessingPlaceholder.conversation(targetConversationId: 'listening-recording');
        v3.startManualFinish(pending, 'listening-recording', captureId: home.capture.activeRecordingId);
        expect(v3.settleManualFinish(pending, null, alreadyClosed: true, endStoredAt: home.liveStart), isTrue);
        home.liveOpen = false;
        await v3.refresh();
        await tester.pump();
        expect(find.byKey(const Key('home_finishing')), findsOneWidget);

        final reads = home.conversations.listReads;
        await tester.pump(OptimisticProcessingPlaceholder.timeout + const Duration(seconds: 1));
        await tester.pump();
        await tester.pump();
        expect(find.byKey(const Key('home_finishing')), findsNothing);
        expect(v3.finishRow, isNull);
        expect(home.conversations.listReads, greaterThan(reads), reason: 'Home reads its list once');
        await _dispose(tester, home);
      });
    });

    for (final (caseName, image) in [
      ('failed summary', '003-mobile-ios-v3-manual-finish-failed'),
      ('legacy failed projection', null),
      ('hidden result', '001-mobile-ios-hidden-finish'),
      ('20-minute deadline', '002-mobile-ios-finish-deadline'),
      ('20-minute deadline off Home', null),
      ('20-minute deadline followed by a result', null),
    ]) {
      testWidgets('a $caseName settles the manual finish and stops list polling', (tester) async {
        await withClock(Clock.fixed(_now), () async {
          debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
          final palette = OmiColors.active;
          addTearDown(() => OmiColors.active = palette);
          OmiColors.active = OmiColors.forBrightness(Brightness.dark);
          final home =
              await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
          final v3 = home.conversationsV3;
          final recording = home.conversations.conversations.firstWhere((row) => row.id == 'rec-1');
          home.conversations.conversations.removeWhere((row) =>
              row.v3?.tileState == ConversationTileState.transcribing ||
              row.v3?.tileState == ConversationTileState.writing);
          home.conversations.groupConversationsByDate();
          final pending = OptimisticProcessingPlaceholder.conversation(targetConversationId: recording.id);
          v3.startManualFinish(pending, recording.id, captureId: home.capture.activeRecordingId);
          expect(v3.settleManualFinish(pending, recording), isTrue);
          home.liveOpen = false;
          await v3.refresh();
          await tester.pump();
          expect(find.byKey(const Key('home_finishing')), findsOneWidget,
              reason: 'the unrelated failed conversation must not settle this finish');

          final resultAfterTimeout = caseName == '20-minute deadline followed by a result';
          int? forcedBefore;
          if (caseName.startsWith('20-minute deadline')) {
            await tester.pump(const Duration(minutes: 19, seconds: 59));
            expect(v3.finishRow, same(pending));
            forcedBefore = home.conversations.forcedReads;
            expect(find.byKey(const Key('home_finishing')), findsOneWidget);
            if (caseName == '20-minute deadline off Home' || resultAfterTimeout) {
              final tabs = tester.element(find.byType(ConversationsPage)).read<HomeProvider>();
              tabs.setIndex(HomeProvider.tasksTab);
              await tester.pump(const Duration(seconds: 1));
              expect(v3.finishRow, isNull);
              expect(find.byType(SnackBar), findsNothing);
              if (resultAfterTimeout) {
                home.conversations.upsertConversation(
                  _conversation('live-1', home.liveStart, 'Launch checklist', v3: _done),
                  preserveHomeStep: false,
                );
                await tester.pump();
              }
              tabs.setIndex(HomeProvider.homeTab);
            } else {
              await tester.pump(const Duration(seconds: 1));
            }
          } else if (caseName == 'legacy failed projection') {
            home.conversations.upsertConversation(
              _conversation('live-1', home.liveStart, 'Launch checklist', status: ConversationStatus.processing)
                  .withHomeStep('failed'),
              preserveHomeStep: false,
            );
          } else {
            home.conversations.upsertConversation(
              _conversation('live-1', home.liveStart, 'Launch checklist',
                  v3: ConversationV3Fields(
                      kind: caseName == 'hidden result' ? 'media' : 'conversation',
                      homeHidden: caseName == 'hidden result',
                      tileState:
                          caseName == 'hidden result' ? ConversationTileState.done : ConversationTileState.failed,
                      recordingIds: const ['rec-1'])),
            );
          }
          await tester.pump();
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 300));
          expect(v3.finishRow, isNull);
          expect(find.byKey(const Key('home_finishing')), findsNothing);
          expect(find.byType(SnackBar), findsNothing);
          // A failed result is in Activity, not on Home (SCA-5226); neither is the fixture's own failure.
          expect(find.byKey(const Key('conversation_summary_failed_indicator')), findsNothing);
          expect(find.byKey(const ValueKey('live-1')), resultAfterTimeout ? findsOneWidget : findsNothing);
          if (forcedBefore != null) {
            expect(home.conversations.forcedReads, forcedBefore + 1, reason: 'the deadline reconciles the list once');
          }
          if (image != null) await shoot(tester, image);

          await tester.pump(const Duration(minutes: 3));
          final reads = home.conversations.listReads;
          v3.tick();
          await tester.pump();
          expect(home.conversations.listReads, reads);
          await _dispose(tester, home);
          debugDefaultTargetPlatformOverride = null;
        });
      });
    }

    testWidgets('visible Summary opens its first live recap', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
        final palette = OmiColors.active;
        addTearDown(() {
          OmiColors.active = palette;
          debugDefaultTargetPlatformOverride = null;
          LiveSummarySection.debugStream = null;
        });
        OmiColors.active = OmiColors.forBrightness(Brightness.dark);
        final home = await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
        home.detailSegments = recapSpeech;
        final events = StreamController<SummaryStreamEvent>();
        var opens = 0;
        LiveSummarySection.debugStream = (_) {
          opens++;
          return events.stream;
        };
        await tester.tap(find.text('Launch checklist'));
        await settleDetailTab(tester);
        expect(opens, 0);
        await tester.tap(find.text('Summary'));
        await settleDetailTab(tester);
        expect(opens, 1);
        await shoot(tester, '007-mobile-ios-v3-summary-opens-recap');
        events.add(SummaryDone(
          Structured('Launch checklist', 'The team confirmed Thursday’s launch. Sam will send the final checklist.'),
          _now.subtract(const Duration(minutes: 9)),
        ));
        await settleDetailTab(tester);
        expect(find.textContaining('The team confirmed Thursday’s launch.'), findsOneWidget);
        expect(find.textContaining('Summary through'), findsOneWidget);
        await shoot(tester, '008-mobile-ios-v3-summary-live-recap');
        await _dispose(tester, home);
        debugDefaultTargetPlatformOverride = null;
        unawaited(events.close());
      });
    });

    testWidgets('Home, and opening the conversation in progress', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
        final palette = OmiColors.active;
        addTearDown(() => OmiColors.active = palette);
        OmiColors.active = OmiColors.forBrightness(Brightness.dark);
        var summaryOpens = 0;
        final sections = StreamController<SummaryStreamEvent>();
        LiveSummarySection.debugStream = (_) {
          summaryOpens++;
          return sections.stream;
        };
        final home = await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));
        expect(find.byKey(const Key('live_conversation_end')), findsNothing);
        await shoot(tester, '001-mobile-ios-v3-home-live-row');

        await tester.tap(find.text('Launch checklist'));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));
        await tester.pump(const Duration(milliseconds: 500));
        expect(find.byType(ConversationDetailPage), findsOneWidget);
        _expectLiveDetail(tester);
        await shoot(tester, '002-mobile-ios-v3-live-detail-end');

        // Opening Summary shows the available recent transcript without a model write.
        await tester.tap(find.text('Summary'));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));
        expect(find.byKey(const Key('live_summary_in_progress')), findsOneWidget);
        expect(find.text('Recent transcript'), findsOneWidget);
        expect(find.byKey(const Key('live_summary_recent_transcript')), findsOneWidget);
        expect(find.byKey(const Key('live_summary_catch_up')), findsNothing);
        expect(find.text('Writing your summary…'), findsNothing);
        expect(find.byKey(const Key('live_summary_open_transcript')), findsNothing);
        expect(summaryOpens, 0, reason: 'a conversation still in progress has no summary to write yet');
        await shoot(tester, '006-mobile-ios-v3-live-detail-summary-tab');

        // The ⋯ menu offers nothing that writes, edits, shares or deletes an unfinished conversation.
        await tester.tap(find.byKey(const Key('conversation_more')));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));
        expect(find.text('Search'), findsOneWidget);
        for (final hidden in ['Reprocess Conversation', 'Summary Template', 'Copy Summary', 'Share Audio', 'Delete']) {
          expect(find.text(hidden), findsNothing, reason: '$hidden waits until the conversation ends');
        }
        await tester.tapAt(const Offset(20, 700));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));

        await tester.tap(find.byKey(const Key('live_conversation_end')));
        await tester.pump();
        expect(home.capture.endCalls, 1, reason: "the pendant double-tap's action");
        expect(find.byKey(const Key('live_conversation_end')), findsNothing,
            reason: 'nothing is left on this phone to end');

        LiveSummarySection.debugStream = null;
        unawaited(sections.close());
        await tester.pageBack();
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));

        // Between windows the live row's placeholder holds the place, not the pendant capture card.
        home.capture.segments = [
          TranscriptSegment(
              id: 's2',
              text: 'Next item.',
              speaker: 'SPEAKER_00',
              isUser: true,
              personId: null,
              start: 0,
              end: 2,
              translations: []),
        ];
        home.liveOpen = false;
        await home.conversationsV3.refresh();
        await tester.pump();
        await tester.pump();
        expect(_placeholder, findsOneWidget);
        await shoot(tester, '003-mobile-ios-v3-home-live-placeholder');

        debugDefaultTargetPlatformOverride = null;
        await _dispose(tester, home);
      });
    });

    testWidgets('the live row in Today: placeholder, its page, untitled, then titled', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
        final palette = OmiColors.active;
        addTearDown(() => OmiColors.active = palette);
        OmiColors.active = OmiColors.forBrightness(Brightness.dark);
        final home = await _pumpHome(tester, v3: true, boundary: boundary, theme: theme(), size: const Size(393, 852));

        // Streaming with neither a local transcript nor a server window: the placeholder leads Today.
        home.capture
          ..segments = []
          ..verifiedLiveServerRecordingId = 'rec-1';
        home.liveOpen = false;
        await home.conversationsV3.refresh();
        await tester.pump();
        await tester.pump();
        expect(_placeholder, findsOneWidget);
        expect(visibleHomeFinish, findsNothing);
        await shoot(tester, '009-mobile-ios-v3-placeholder-in-today');

        // Its page reads Listening until the server names the conversation.
        await tester.tap(_placeholder);
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));
        expect(find.descendant(of: find.byKey(const Key('live_page_v3_title')), matching: find.text('Listening')),
            findsOneWidget);
        expect(finishButton.hitTestable(), findsOneWidget);
        await shoot(tester, '002-mobile-ios-placeholder-page-finish');
        await tester.pageBack();
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));

        // The server window opens untitled: same slot, "Listening" over "Live · 11m", no date.
        home.liveTitle = '';
        home.liveOpen = true;
        await home.conversationsV3.refresh();
        await tester.pump();
        await tester.pump();
        expect(_placeholder, findsNothing);
        expect(find.descendant(of: find.byKey(const ValueKey('live-1')), matching: find.text('Listening')),
            findsOneWidget);
        await shoot(tester, '011-mobile-ios-v3-live-row-untitled');

        // Named: the real title, same slot.
        home.liveTitle = 'Launch checklist';
        await home.conversationsV3.refresh();
        await tester.pump();
        await tester.pump();
        expect(find.descendant(of: find.byKey(const ValueKey('live-1')), matching: find.text('Launch checklist')),
            findsOneWidget);
        await shoot(tester, '012-mobile-ios-v3-live-row-titled');
        debugDefaultTargetPlatformOverride = null;
        await _dispose(tester, home);
      });
    });

    testWidgets('Home, light', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
        final palette = OmiColors.active;
        addTearDown(() => OmiColors.active = palette);
        OmiColors.active = OmiColors.forBrightness(Brightness.light);
        final home = await _pumpHome(tester,
            v3: true, boundary: boundary, theme: theme(Brightness.light), size: const Size(393, 852));
        await shoot(tester, '004-mobile-ios-v3-home-light');

        await tester.tap(find.text('Launch checklist'));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));
        await tester.pump(const Duration(milliseconds: 500));
        _expectLiveDetail(tester);
        await shoot(tester, '005-mobile-ios-v3-live-detail-light');
        debugDefaultTargetPlatformOverride = null;
        await _dispose(tester, home);
      });
    });
  });

  // Real renders of every Home row (SCA-5226), written when HOME_ROWS_RENDER_OUTPUT names a directory;
  // otherwise a layout and overflow check.
  group('Home rows render', () {
    const output = String.fromEnvironment('HOME_ROWS_RENDER_OUTPUT');
    final boundary = GlobalKey();
    setUpAll(_loadFonts);

    Future<void> shoot(WidgetTester tester, String name) async {
      expect(tester.takeException(), isNull, reason: '$name rendered with an exception');
      if (output.isEmpty) return;
      await tester.runAsync(() async {
        final render = boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
        final image = await render.toImage(pixelRatio: 3);
        final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
        await Directory(output).create(recursive: true);
        await File('$output/$name.png').writeAsBytes(bytes!.buffer.asUint8List());
      });
    }

    ThemeData theme(Brightness brightness) {
      final base = buildOmiTheme(brightness: brightness);
      return base.copyWith(
        appBarTheme: base.appBarTheme.copyWith(
          titleTextStyle: base.appBarTheme.titleTextStyle?.copyWith(fontFamily: 'SF Pro Display'),
        ),
      );
    }

    Future<_Home> pumpGallery(WidgetTester tester, Brightness brightness, {Size size = const Size(393, 1560)}) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      final palette = OmiColors.active;
      addTearDown(() => OmiColors.active = palette);
      OmiColors.active = OmiColors.forBrightness(brightness);
      return _pumpHome(tester,
          v3: true,
          boundary: boundary,
          theme: theme(brightness),
          size: size,
          recordings: _gallerySaved,
          usage: _PlansUsage(),
          prepare: _galleryRows);
    }

    for (final brightness in Brightness.values) {
      testWidgets('every row kind on one Home (${brightness.name})', (tester) async {
        await withClock(Clock.fixed(_now), () async {
          final home = await pumpGallery(tester, brightness);
          expect(_rowIds(tester).first, 'live-1', reason: 'the live row leads Today');
          expect(find.text('Taking longer than usual'), findsNothing, reason: 'Home never warns about a running step');
          // s-processing was uploaded 45 minutes before the clock: past the old 30-minute warning.
          expect(find.text('Uploaded · processing on Omi'), findsOneWidget);
          expect(find.text('2 recordings waiting'), findsOneWidget);
          // Anything that needs the reader is in Activity (SCA-5226).
          expect(find.text('Vendor call'), findsNothing);
          expect(find.text('Weekly 1:1'), findsOneWidget, reason: 'a failed summary stays on Home as a plain row');
          expect(find.text('Summary failed'), findsNothing, reason: 'its Try Again is in the Activity log');
          expect(
              find.byWidgetPredicate((w) => w is RecordingListItem && w.recording.id != 's-processing'), findsNothing);
          expect(find.byWidgetPredicate((w) => w is RecordingListItem && w.recording.id == 's-processing'),
              findsOneWidget);
          // One row height for every kind, with or without an action (SCA-5226 UI sweep).
          final cards = [
            ...find.byKey(const ValueKey('conversation_card')).evaluate(),
            // The card inside the shell's 8pt gap above it.
            for (final shell in find.byType(HomeRowShell).evaluate())
              find.descendant(of: find.byWidget(shell.widget), matching: find.byType(Material)).evaluate().first,
          ];
          final heights = {for (final e in cards) (e.size!.height * 2).round() / 2};
          expect(cards.length, greaterThanOrEqualTo(9));
          expect(heights, hasLength(1), reason: 'rows differ in height: $heights');
          await shoot(
              tester, '00${brightness == Brightness.dark ? 1 : 2}-mobile-ios-home-every-row-${brightness.name}');
          await _dispose(tester, home);
          debugDefaultTargetPlatformOverride = null;
        });
      });
    }

    for (final brightness in Brightness.values) {
      testWidgets('an End turns the Listening row into Finishing (${brightness.name})', (tester) async {
        await withClock(Clock.fixed(_now), () async {
          debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
          final palette = OmiColors.active;
          addTearDown(() => OmiColors.active = palette);
          OmiColors.active = OmiColors.forBrightness(brightness);
          final home = await _pumpHome(tester,
              v3: true,
              boundary: boundary,
              theme: theme(brightness),
              size: const Size(393, 852),
              prepare: (home) => home.liveTitle = '');
          expect(find.byKey(const Key('home_finishing')), findsNothing);
          expect(find.textContaining('Listening'), findsWidgets);
          await shoot(tester, 'home-after-live-activity-end-before-${brightness.name}');
          home.conversationsV3.startManualFinish(OptimisticProcessingPlaceholder.conversation(), 'live-1',
              captureId: home.capture.activeRecordingId);
          await tester.pump();
          expect(find.byKey(const Key('home_finishing')), findsOneWidget);
          expect(find.textContaining('Listening'), findsNothing);
          await shoot(tester, 'home-after-live-activity-end-after-${brightness.name}');
          await _dispose(tester, home);
          debugDefaultTargetPlatformOverride = null;
        });
      });
    }

    testWidgets('the Activity log holds the failed conversation and recordings on this phone', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final home = await pumpGallery(tester, Brightness.dark, size: const Size(393, 852));
        final store = PendingWorkStore(
          loadPending: () async => const ApiSuccess(PendingWorkSnapshot.disabled),
          loadAttention: () async => const ApiSuccess(AttentionItemsPage.disabled),
        );
        unawaited(Navigator.of(tester.element(find.byType(ConversationsPage))).push(MaterialPageRoute<void>(
            builder: (_) => ActivityLogPage(
                  pendingWork: store,
                  probeDreamReport: () async => false,
                  loadChanges: ({cursor}) async => const ApiSuccess(ReviewChangesPage(changes: [])),
                ))));
        for (var i = 0; i < 6; i++) {
          await tester.pump(const Duration(milliseconds: 100));
        }
        expect(find.byKey(const ValueKey('activity_failed_g-failed')), findsOneWidget);
        expect(find.byKey(const Key('activity_on_this_phone')), findsOneWidget);
        expect(find.text('2 recordings, kept only on this phone'), findsOneWidget);
        expect(find.byKey(const Key('activity_transcribe_all')), findsOneWidget);
        expect(find.byKey(const ValueKey('activity_rec_s-pending')), findsOneWidget);
        expect(find.byKey(const ValueKey('activity_rec_s-failed')), findsOneWidget);
        expect(find.byKey(const ValueKey('activity_rec_s-processing')), findsNothing,
            reason: 'one being processed is on Home');
        await shoot(tester, '006-mobile-ios-activity-needs-you');
        await _dispose(tester, home);
        store.dispose();
        debugDefaultTargetPlatformOverride = null;
      });
    });

    testWidgets('a row that fails while Home is on screen says where it went', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final home = await pumpGallery(tester, Brightness.dark, size: const Size(393, 852));
        expect(find.text('Hiring plan'), findsOneWidget);
        home.conversations.upsertConversation(
          _conversation('g-writing', DateTime(2026, 11, 16, 11, 45), 'Hiring plan',
              v3: const ConversationV3Fields(kind: 'conversation', tileState: ConversationTileState.failed)),
          preserveHomeStep: false,
        );
        await tester.pump();
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));
        expect(find.text('Hiring plan'), findsNothing, reason: 'it left Home for Activity');
        expect(find.text('Couldn\'t finish “Hiring plan”'), findsOneWidget);
        expect(find.text('View'), findsOneWidget);
        await _dispose(tester, home);
        debugDefaultTargetPlatformOverride = null;
      });
    });

    // SCA-6169: Finishing up claims no step of its own. The server's row for it takes its place as soon
    // as Home shows it, from the processing rows before the list catches up, and says its own step.
    testWidgets('Finishing up claims no step and hands off to its own processing row', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final home = await pumpGallery(tester, Brightness.dark, size: const Size(393, 852));
        final v3 = home.conversationsV3;
        final pending = OptimisticProcessingPlaceholder.conversation(targetConversationId: 'live-1');
        v3.startManualFinish(pending, 'rec-1', liveConversationId: 'live-1', captureId: home.capture.activeRecordingId);
        home.liveOpen = false;
        await v3.refresh();
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));
        final finishing = find.byKey(const Key('home_finishing'));
        final own = find.byKey(const ValueKey('live-1'));
        Finder inFinish(String text) => find.descendant(of: finishing, matching: find.textContaining(text));
        ServerConversation server(String id, String title, ConversationTileState state) =>
            _conversation(id, home.liveStart, title,
                status: ConversationStatus.processing,
                v3: ConversationV3Fields(kind: 'conversation', tileState: state));
        Future<void> show({List<ServerConversation> processing = const [], List<ServerConversation>? listed}) async {
          home.conversations.processingConversations = processing;
          if (listed != null) {
            for (final c in listed) {
              home.conversations.upsertConversation(c, preserveHomeStep: false);
            }
          }
          home.conversations.ping();
          await tester.pump();
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 300));
        }

        // Local only: its length and no step, since the transcript may still be queued.
        expect(finishing, findsOneWidget);
        expect(inFinish('Writing summary'), findsNothing);
        expect(inFinish('Transcribing'), findsNothing);
        await shoot(tester, '013-mobile-ios-finish-local-no-step');

        // Another conversation's progress is not this Finish's: it stays, and claims nothing.
        await show(processing: [server('other-1', 'Vendor call', ConversationTileState.writing)]);
        expect(finishing, findsOneWidget);
        expect(inFinish('Writing summary'), findsNothing);
        expect(own, findsNothing);

        // Its own conversation reaches the processing rows: that row takes its place and says its step.
        await show(processing: [server('live-1', 'Launch checklist', ConversationTileState.transcribing)]);
        expect(finishing, findsNothing, reason: 'the server row replaced it');
        expect(own, findsOneWidget, reason: 'one row for this conversation');
        expect(find.descendant(of: own, matching: find.textContaining('Transcribing')), findsOneWidget);
        await shoot(tester, '014-mobile-ios-finish-handed-to-processing-row');

        // The list catches up while it writes its notes: still one row, still no Finishing up.
        final writing = server('live-1', 'Launch checklist', ConversationTileState.writing);
        await show(processing: [writing], listed: [writing]);
        expect(finishing, findsNothing);
        expect(own, findsOneWidget);
        expect(find.descendant(of: own, matching: find.textContaining('Writing summary')), findsOneWidget);
        await shoot(tester, '015-mobile-ios-finish-handed-row-writing');

        // Tapping that row opens the conversation.
        final navigator = Navigator.of(tester.element(own));
        await tester.tap(own);
        await tester.pump();
        expect(navigator.canPop(), isTrue);
        await _dispose(tester, home);
        debugDefaultTargetPlatformOverride = null;
      });
    });

    testWidgets('Home on a phone screen, then Finishing up after End', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final home = await pumpGallery(tester, Brightness.dark, size: const Size(393, 852));
        await shoot(tester, '003-mobile-ios-home-phone-top');
        final v3 = home.conversationsV3;
        final pending = OptimisticProcessingPlaceholder.conversation(targetConversationId: 'live-1');
        v3.startManualFinish(pending, 'rec-1', liveConversationId: 'live-1', captureId: home.capture.activeRecordingId);
        home.liveOpen = false;
        await v3.refresh();
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));
        expect(find.byKey(const Key('home_finishing')), findsOneWidget);
        await shoot(tester, '004-mobile-ios-home-finishing-after-end');
        await _dispose(tester, home);
        debugDefaultTargetPlatformOverride = null;
      });
    });

    testWidgets('swiping a row shows its delete mark centred', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final home = await pumpGallery(tester, Brightness.dark, size: const Size(393, 852));
        final row = find.byKey(const ValueKey('g-done'));
        await tester.ensureVisible(row);
        await tester.pump();
        final gesture = await tester.startGesture(tester.getCenter(row));
        for (var i = 0; i < 10; i++) {
          await gesture.moveBy(const Offset(-14, 0));
          await tester.pump(const Duration(milliseconds: 16));
        }
        await tester.pump(const Duration(milliseconds: 200));
        final button = find.descendant(of: row, matching: find.byKey(const ValueKey('conversation_swipe_delete')));
        expect(button, findsOneWidget, reason: 'the swipe reveals the delete mark');
        final mark = find.descendant(of: button, matching: find.byType(FaIcon));
        final circle = tester.getRect(button);
        final icon = tester.getRect(mark);
        expect((icon.center - circle.center).distance, lessThan(1), reason: 'the delete mark is centred');
        await shoot(tester, '005-mobile-ios-home-swipe-delete');
        await gesture.up();
        await tester.pump(const Duration(milliseconds: 400));
        await _dispose(tester, home);
        debugDefaultTargetPlatformOverride = null;
      });
    });
  });

  group('cold start: last session\'s rows stand in for the skeleton (SCA-5606)', () {
    final standup = DateTime(2026, 11, 16, 9, 0);
    final review = DateTime(2026, 11, 15, 15, 0);

    testWidgets('v3: Home opens on last session\'s rows, and the first page replaces them in place', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        // What last session left, as the app writes it.
        await SharedPreferencesUtil().cacheConversations([
          _conversation('c-today', standup, 'Standup', v3: _done),
          _conversation('c-yesterday', review, 'Design review', v3: _done),
        ]);
        final page = _PageGate()..held = Completer<void>();

        final home = await _pumpHome(tester, v3: true, page: page, liveOpen: false);

        expect(page.reads, 1, reason: 'the first page is out');
        expect(page.rowsWhenAsked, 2, reason: 'and it was asked for only once the rows were up');
        expect(_rowIds(tester), ['c-today', 'c-yesterday']);
        expect(find.text('Standup'), findsOneWidget);
        expect(find.text('Design review'), findsOneWidget);
        expect(find.byType(ShimmerWithTimeout), findsNothing, reason: 'no skeleton, and no loader under the rows');

        page.answer = (
          items: [
            _conversation('c-new', DateTime(2026, 11, 16, 11, 0), 'Hiring plan', v3: _done),
            _conversation('c-today', standup, 'Standup, renamed since', v3: _done),
            _conversation('c-yesterday', review, 'Design review', v3: _done),
          ],
          ok: true
        );
        page.held!.complete();
        for (var i = 0; i < 6; i++) {
          await tester.pump(const Duration(milliseconds: 100));
          expect(find.byType(ShimmerWithTimeout), findsNothing, reason: 'never a flash back to the skeleton');
        }
        expect(_rowIds(tester), ['c-new', 'c-today', 'c-yesterday']);
        expect(find.text('Standup, renamed since'), findsOneWidget);
        expect(find.text('Standup'), findsNothing);

        await _dispose(tester, home);
      });
    });

    for (final fromBeforeStamps in [false, true]) {
      testWidgets(
          'v3: without a cache this account wrote, the skeleton stays until the page lands (older cache: $fromBeforeStamps)',
          (tester) async {
        await withClock(Clock.fixed(_now), () async {
          if (fromBeforeStamps) {
            // Written before accounts were stamped: not known whose rows these are.
            await SharedPreferencesUtil().saveStringList('cachedConversations', [
              jsonEncode(_conversation('c-today', standup, 'Standup', v3: _done).toJson()),
            ]);
          }
          final page = _PageGate()..held = Completer<void>();

          final home = await _pumpHome(tester, v3: true, page: page, liveOpen: false);

          expect(page.reads, 1);
          expect(_rowIds(tester), isEmpty);
          expect(find.byType(ShimmerWithTimeout), findsWidgets, reason: "the skeleton is Home's loading state");

          page.answer = (items: [_conversation('c-today', standup, 'Standup', v3: _done)], ok: true);
          page.held!.complete();
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 600));
          expect(_rowIds(tester), ['c-today']);
          expect(find.byType(ShimmerWithTimeout), findsNothing);

          await _dispose(tester, home);
        });
      });
    }

    testWidgets('v3: a cache read that throws leaves the skeleton, and the first page still loads', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        await SharedPreferencesUtil().cacheConversations([_conversation('c-today', standup, 'Standup', v3: _done)]);
        final page = _PageGate()
          ..held = Completer<void>()
          ..answer = (items: [_conversation('c-fresh', standup, 'Fresh from the page', v3: _done)], ok: true);

        final home = await _pumpHome(tester,
            v3: true, page: page, liveOpen: false, cache: () async => throw StateError('cache unreadable'));
        await tester.pump();

        expect(_rowIds(tester), isEmpty);
        expect(find.byType(ShimmerWithTimeout), findsWidgets, reason: 'nothing could be painted');
        expect(page.reads, 1, reason: 'and the first page is still asked for');
        expect(tester.takeException(), isNull);

        page.held!.complete();
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 600));
        expect(_rowIds(tester), ['c-fresh']);
        expect(find.byType(ShimmerWithTimeout), findsNothing);

        await _dispose(tester, home);
      });
    });

    testWidgets('v3: a failed first page keeps cached rows without a refresh notice', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        await SharedPreferencesUtil().cacheConversations([
          _conversation('c-today', standup, 'Standup', v3: _done),
        ]);
        final page = _PageGate()..answer = (items: <ServerConversation>[], ok: false);

        final home = await _pumpHome(tester, v3: true, page: page, liveOpen: false);

        expect(page.reads, 1);
        expect(_rowIds(tester), ['c-today']);
        expect(find.text('Standup'), findsOneWidget);
        expect(find.byType(ShimmerWithTimeout), findsNothing);
        expect(find.text("Couldn't refresh."), findsNothing);
        expect(find.text('Try Again'), findsNothing);
        await _dispose(tester, home);
      });
    });
  });

  for (final showPlans in [true, false]) {
    testWidgets('Home held-audio row emits only when it offers Unlock (plans=$showPlans)', (tester) async {
      await withClock(Clock.fixed(_now), () async {
        final startedAt = _now.subtract(const Duration(hours: 2)).millisecondsSinceEpoch ~/ 1000;
        final usage = UsageProvider()
          ..debugSetSubscription(allowanceSubscription(showSubscriptionUi: showPlans, heldAudio: {
            'state': 'paused',
            'seconds': 500,
            'count': 2,
            'reset_at': startedAt + 100000,
            'retain_live': true,
            'recordings': [
              {'id': 'held-1', 'started_at': startedAt, 'seconds': 300},
              {'id': 'held-2', 'started_at': startedAt - 600, 'seconds': 200},
            ],
          }));
        addTearDown(usage.dispose);
        final home = await _pumpHome(tester, v3: true, usage: usage);
        final row = find.byType(HomeLockedRowView);
        expect(row, findsOneWidget);
        await tester.ensureVisible(row);
        await tester.pump();
        expect(find.descendant(of: row, matching: find.text('Unlock')), showPlans ? findsOneWidget : findsNothing);
        if (showPlans) {
          analytics.expectSingle('Allowance Block Shown', {
            'source': 'held_audio',
            'current_plan': 'basic',
            'reason': 'plan_allowance_exhausted',
          });
        } else {
          expect(analytics.propertiesOf('Allowance Block Shown'), isEmpty);
        }
        await _dispose(tester, home);
      });
    });
  }

  group('prompt slot yields to a locked row only when it is today\'s', () {
    ServerConversation locked(String id, DateTime at) => ServerConversation(
          id: id,
          createdAt: at,
          startedAt: at,
          finishedAt: at.add(const Duration(minutes: 12)),
          structured: Structured('Locked $id', ''),
          isLocked: true,
          v3: _done,
        );

    Future<bool> slotLockedToday(WidgetTester tester, DateTime lockedAt) async {
      late bool value;
      await withClock(Clock.fixed(_now), () async {
        final home = await _pumpHome(tester,
            v3: true,
            prepare: (h) => h.conversations
              ..conversations = [
                _conversation('done', DateTime(2026, 11, 16, 9, 0), 'Standup', v3: _done),
                locked('locked', lockedAt),
              ]
              ..groupConversationsByDate());
        expect(find.byWidgetPredicate((widget) => widget is DateListItem && widget.date == DateUtils.dateOnly(_now)),
            findsOneWidget);
        value = tester.widget<HomePromptSlot>(find.byType(HomePromptSlot)).lockedToday;
        await _dispose(tester, home);
      });
      return value;
    }

    testWidgets('locked row today', (tester) async {
      expect(await slotLockedToday(tester, DateTime(2026, 11, 16, 8, 10)), isTrue);
    });

    testWidgets('locked row only yesterday', (tester) async {
      expect(await slotLockedToday(tester, DateTime(2026, 11, 15, 8, 10)), isFalse);
    });
  });
}

/// The live conversation's page as it opens: on its transcript, a live chip with the speech so far,
/// no Share, and End beside Ask Omi.
void _expectLiveDetail(WidgetTester tester) {
  expect(find.textContaining('Deposit is due Friday', findRichText: true), findsWidgets,
      reason: 'it opens on the transcript');
  expect(find.byKey(const Key('conversation_when_live')), findsOneWidget);
  expect(find.text('Live · 11m'), findsOneWidget, reason: "the speech so far, the length its Home row shows");
  expect(find.byKey(const Key('conversation_share')), findsNothing, reason: 'nothing to share until it ends');
  expect(find.byKey(const Key('conversation_star')), findsOneWidget);
  expect(find.byKey(const Key('live_conversation_end')), findsOneWidget);
}

Future<void> _loadFonts() async {
  final manifest = jsonDecode(await rootBundle.loadString('FontManifest.json')) as List;
  for (final family in manifest) {
    final loader = FontLoader(family['family'] as String);
    for (final font in family['fonts'] as List) {
      loader.addFont(rootBundle.load(font['asset'] as String));
    }
    await loader.load();
  }
  for (final family in [
    '.SF UI Text',
    '.SF UI Display',
    '.SF Pro Text',
    '.SF Pro Display',
    'SF Pro Display',
    'CupertinoSystemText',
    'CupertinoSystemDisplay',
    'FlutterTest',
    'Roboto'
  ]) {
    final loader = FontLoader(family);
    for (final font in ['REGULAR', 'MEDIUM', 'BOLD']) {
      loader.addFont(sfProFont('SFPRODISPLAY$font.OTF'));
    }
    await loader.load();
  }
}

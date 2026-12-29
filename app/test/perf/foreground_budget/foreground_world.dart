// SCA-9455 (Neon lag review, 2026-12-16): what the phone does in front, counted.
//
// M8's foreground lag was countable work on the UI isolate: a retention sweep
// that compared every row's path against every doomed file (3.4M splits for
// 6,800 rows and 500 doomed), a citation repair on every unrelated provider
// tick, Offline Sync regrouping its whole list per build, and history-sized
// work in build(). Each scenario here scripts one screen at two history sizes
// and counts that work. It never measures time.

import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_speakers.dart';
import 'package:omi/backend/schema/episode.dart';
import 'package:omi/backend/schema/folder.dart';
import 'package:omi/backend/schema/gen/speaker_tag_prompts_wire.g.dart';
import 'package:omi/backend/schema/pending_work.dart';
import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/conversation_summary_selection.dart';
import 'package:omi/pages/conversation_detail/page.dart' show ConversationDetailPage;
import 'package:omi/pages/conversations/auto_sync_page.dart';
import 'package:omi/pages/conversations/conversations_page.dart';
import 'package:omi/pages/conversations/recording_blocks.dart';
import 'package:omi/pages/conversations/widgets/conversation_list_item.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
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
import 'package:omi/providers/synced_history_pager.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/storage_clear.dart' show StorageAmounts;
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_cold_history.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../../../integration_test/visual_audit/fakes.dart';
import '../../helpers/render_shells.dart';
import '../support/counting_io.dart';

/// One scenario at one history size: [counters] over the scripted window, [facts] that size the budgets.
class ForegroundRun {
  ForegroundRun(this.scenario, this.size, this.counters, this.facts);

  final String scenario;
  final int size;
  final Map<String, int> counters;

  /// What the window did (visible rows, opens, revisions, rows, doomed): the `per` budgets scale with these.
  final Map<String, int> facts;
}

/// Counters every scenario reports: UI-isolate file and SQLite work, budgeted at zero.
const foregroundCommonCounters = ['ui_sync_fs_calls', 'ui_directory_listings', 'ui_sqlite_opens'];

class _Counts implements IoCounter {
  final counters = <String, int>{for (final name in foregroundCommonCounters) name: 0};
  bool _on = false;
  late int _sqliteOpens;

  void add(String name, [int by = 1]) {
    if (_on) counters[name] = (counters[name] ?? 0) + by;
  }

  @override
  void syncCall(String path) => add('ui_sync_fs_calls');

  @override
  void listing(String path) => add('ui_directory_listings');

  /// Counts File, Directory and SQLite work on this isolate while [body] runs.
  Future<T> during<T>(Future<T> Function() body) async {
    _sqliteOpens = WalSqliteStore.opensForTesting;
    _on = true;
    try {
      return await IOOverrides.runWithIOOverrides(body, CountingIOOverrides(this));
    } finally {
      add('ui_sqlite_opens', WalSqliteStore.opensForTesting - _sqliteOpens);
      _on = false;
    }
  }
}

/// Builds of [type] while [body] runs, and the distinct widgets of that type whose box was on screen.
Future<({int builds, int visible})> _rowsDuring(
  WidgetTester tester,
  Type type,
  Object Function(Widget widget) identity,
  Future<void> Function(Future<void> Function() frame) body,
) async {
  var builds = 0;
  final seen = <Object>{};
  final previous = debugOnRebuildDirtyWidget;
  debugOnRebuildDirtyWidget = (element, builtOnce) {
    if (element.widget.runtimeType == type) builds++;
    previous?.call(element, builtOnce);
  };
  final screen = Offset.zero & (tester.view.physicalSize / tester.view.devicePixelRatio);
  void sample() {
    for (final element in find.byType(type).evaluate()) {
      final box = element.renderObject;
      if (box is! RenderBox || !box.hasSize || !box.attached) continue;
      final rect = box.localToGlobal(Offset.zero) & box.size;
      if (rect.overlaps(screen)) seen.add(identity(element.widget));
    }
  }

  try {
    sample();
    await body(() async {
      await tester.pump(const Duration(microseconds: 16667));
      sample();
    });
  } finally {
    debugOnRebuildDirtyWidget = previous;
  }
  return (builds: builds, visible: seen.length);
}

// ---- Home and conversation detail ---------------------------------------------------------------

final _seedNow = DateTime(2026, 10, 21, 12, 30);

TranscriptSegment _segment(int i) => TranscriptSegment(
      id: 'seg-$i',
      text: 'Line $i of a long conversation about rollout lanes and capacity.',
      speaker: 'SPEAKER_0',
      isUser: true,
      personId: null,
      translations: [],
      start: i * 8.0,
      end: i * 8.0 + 7,
    );

ServerConversation _conversation(int i, {int segmentCount = 2}) {
  final created = _seedNow.subtract(Duration(hours: 3 * i));
  final structured = Structured('Conversation $i', '', emoji: '🧠', category: 'other');
  if (segmentCount > 2) {
    // Notes whose citations the detail page repairs for display ([seg-n] and one unknown id).
    for (var s = 0; s < 4; s++) {
      structured.sections.add(Section.fromJson({
        'heading': 'Topic $s',
        'body_markdown': 'Point $s about capacity [seg-${s * 3}] and lanes [seg-${s * 3 + 1}] [s0999999].',
        'kind': 'topic',
      }));
    }
  }
  return ServerConversation(
    id: 'conv-$i',
    speakerResolution: const ConversationSpeakers(status: 'resolved', participantSpeakerIds: [0]),
    createdAt: created,
    startedAt: created,
    finishedAt: created.add(const Duration(minutes: 22)),
    structured: structured,
    transcriptSegments: [for (var j = 0; j < segmentCount; j++) _segment(j)],
  );
}

class _StubDeviceProvider extends ChangeNotifier implements DeviceProvider {
  @override
  bool get hasRememberedDevice => true;
  @override
  BtDevice? get connectedDevice => null;
  @override
  BtDevice? get pairedDevice => null;
  @override
  bool get isConnected => false;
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
  @override
  PhoneCallState get callState => PhoneCallState.idle;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _StubSyncProvider extends ChangeNotifier implements SyncProvider {
  @override
  SyncState get syncState => const SyncState();
  @override
  bool get isSyncing => false;
  @override
  List<Wal> get allWals => const [];
  @override
  List<Wal> get uploadedWals => const [];
  @override
  List<Wal> get displaySortedWals => const [];
  @override
  bool get isRateLimited => false;
  @override
  ({int doneSeconds, int totalSeconds, bool tracked}) get offlineServerProcessingSeconds =>
      (doneSeconds: 0, totalSeconds: 0, tracked: false);
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _StubLocalRecordings extends ChangeNotifier implements LocalRecordingsProvider {
  @override
  List<LocalRecording> get recordings => const [];
  @override
  Future<void> refresh() async {}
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

class _HomeSyncs {
  final phone = _PhoneSync();
}

class _HomeWalService implements IWalService {
  @override
  dynamic getSyncs() => _HomeSyncs();
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _IdleCapture extends CaptureProvider {
  _IdleCapture()
      : super(
          walService: _HomeWalService(),
          connectivity: CaptureConnectivityBoundary(
              initiallyConnected: true, changes: const Stream.empty(), isConnected: () => true),
          bleListeners: _NoopBle(),
          inProgressConversationLoader: () async {},
          localSegmentStore: LocalSegmentStore.disabled(),
        );
}

class _Home {
  _Home(int count, {this.detailSegments = 2}) {
    conversations = ConversationProvider(isSignedIn: () => false)
      ..conversations = [for (var i = 0; i < count; i++) _conversation(i)]
      ..groupConversationsByDate()
      ..conversationDetailsFetcherOverride =
          (id) async => _conversation(int.parse(id.substring('conv-'.length)), segmentCount: detailSegments);
  }

  final int detailSegments;
  late final ConversationProvider conversations;
  final app = AppProvider();
  final capture = _IdleCapture();
  final episodes = EpisodeProvider(
    fetchPage: (from, to, {cursor}) async => const ApiSuccess(EpisodePageRead(enabled: true)),
    fetchLive: () async => const ApiSuccess(EpisodeRead.disabled),
    lookup: (_) async => const ApiSuccess(EpisodeRead.disabled),
    wrapUp: (id, {conversationId}) async => const ApiFailure(ApiProblem(ApiProblemKind.transport)),
    dismiss: (id, itemId) async => const ApiFailure(ApiProblem(ApiProblemKind.transport)),
    clock: () => _seedNow,
  );

  Widget build() => MultiProvider(
        providers: [
          ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
          ChangeNotifierProvider<AppProvider>.value(value: app),
          ChangeNotifierProvider<CaptureProvider>.value(value: capture),
          ChangeNotifierProvider<EpisodeProvider>.value(value: episodes),
          ChangeNotifierProvider<LocalRecordingsProvider>.value(value: _StubLocalRecordings()),
          ChangeNotifierProvider<FolderProvider>.value(value: FolderProvider(foldersFetcher: () async => <Folder>[])),
          ChangeNotifierProvider<HomeProvider>.value(value: HomeProvider()),
          ChangeNotifierProvider<DeviceProvider>.value(value: _StubDeviceProvider()),
          ChangeNotifierProvider<PhoneCallProvider>.value(value: _StubPhoneCallProvider()),
          ChangeNotifierProvider<SpeakerTagPromptsProvider>.value(
            value: SpeakerTagPromptsProvider(
              fetchPrompts: () async => const ApiSuccess(GeneratedSpeakerTagPromptsResponse()),
            ),
          ),
          ChangeNotifierProvider<SyncProvider>.value(value: _StubSyncProvider()),
          ChangeNotifierProvider<ConnectivityProvider>.value(value: _StubConnectivityProvider()),
          ChangeNotifierProvider<PeopleProvider>.value(
            value: PeopleProvider(loadPeople: () async => const PeopleListResponse(people: [])),
          ),
          ChangeNotifierProvider<UsageProvider>.value(value: UsageProvider()),
          ChangeNotifierProvider<IntegrationProvider>.value(
            value: IntegrationProvider(
              fetchStatus: (_) async => null,
              saveStatus: (_, __) async => false,
              deleteStatus: (_) async => false,
              persistPref: (_, __) async {},
            ),
          ),
          // The production proxy (lib/main.dart): the detail provider follows both upstreams.
          ChangeNotifierProxyProvider2<AppProvider, ConversationProvider, ConversationDetailProvider>(
            create: (_) => ConversationDetailProvider(),
            update: (_, app, conversations, previous) =>
                (previous?..setProviders(app, conversations)) ?? ConversationDetailProvider(),
          ),
        ],
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: const [Locale('en')],
          home: Scaffold(
            body: ConversationsPage(
              requestInitialLoad: false,
              pendingWork: PendingWorkStore(
                loadPending: () async => const ApiSuccess(PendingWorkSnapshot.disabled),
                loadAttention: () async => const ApiSuccess(AttentionItemsPage.disabled),
              ),
            ),
          ),
        ),
      );
}

Future<_Home> _pumpHome(WidgetTester tester, int conversations, {int detailSegments = 2}) async {
  tester.view.physicalSize = const Size(800, 1600);
  tester.view.devicePixelRatio = 1.0;
  final home = _Home(conversations, detailSegments: detailSegments);
  await tester.pumpWidget(home.build());
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 300));
  expect(find.byType(ConversationListItem), findsWidgets, reason: 'Home must list conversations');
  return home;
}

Future<void> _unmount(WidgetTester tester) async {
  await tester.pump(const Duration(seconds: 1));
  await tester.pumpWidget(const SizedBox.shrink());
  await tester.pump(const Duration(seconds: 1));
  tester.view.resetPhysicalSize();
  tester.view.resetDevicePixelRatio();
}

/// Home with [conversations] rows, flung three screens down: rows built against rows seen.
Future<ForegroundRun> runHomeScroll(WidgetTester tester, {required int conversations}) async {
  await _pumpHome(tester, conversations);
  final counts = _Counts();
  final rows = await counts.during(() => _rowsDuring(
        tester,
        ConversationListItem,
        (widget) => (widget as ConversationListItem).conversation.id,
        (frame) async {
          for (var fling = 0; fling < 3; fling++) {
            await tester.fling(find.byType(CustomScrollView).first, const Offset(0, -700), 2500);
            for (var f = 0; f < 40; f++) {
              await frame();
            }
          }
        },
      ));
  counts.counters['row_builds'] = rows.builds;
  await _unmount(tester);
  return ForegroundRun('home_scroll', conversations, counts.counters, {'visible_rows': rows.visible});
}

/// Opens one conversation of [segments] transcript lines from Home, then ticks both upstream
/// providers about something else: citation repair passes on the open and on the ticks.
Future<ForegroundRun> runConversationOpen(WidgetTester tester, {required int segments}) async {
  final home = await _pumpHome(tester, 20, detailSegments: segments);
  final counts = _Counts();
  int passes() => ConversationSummarySelection.citationRepairPassesForTesting;
  var before = passes();
  await counts.during(() async {
    await tester.tap(find.byKey(const ValueKey('conv-3')));
    for (var i = 0; i < 4; i++) {
      await tester.pump(const Duration(milliseconds: 400));
    }
  });
  expect(find.byType(ConversationDetailPage), findsOneWidget, reason: 'the conversation must open');
  counts.counters['citation_repair_passes_on_open'] = passes() - before;
  before = passes();
  const unrelated = 2;
  await counts.during(() async {
    // An app-wide tick and another conversation's update: neither touches the open conversation.
    home.app.notifyListeners();
    await tester.pump(const Duration(milliseconds: 100));
    home.conversations.updateConversationInSortedList(_conversation(11));
    await tester.pump(const Duration(milliseconds: 100));
    await tester.pump(const Duration(milliseconds: 400));
  });
  counts.counters['citation_repair_passes_on_unrelated_notify'] = passes() - before;
  Navigator.of(tester.element(find.byType(ConversationDetailPage))).pop();
  await tester.pump(const Duration(seconds: 1));
  await _unmount(tester);
  return ForegroundRun('conversation_open', segments, counts.counters, {'opens': 1, 'unrelated_notifies': unrelated});
}

// ---- Offline Sync ------------------------------------------------------------------------------

/// One synced 4-minute recording every 3 hours, newest first, ending an hour ago.
List<Wal> _history(int count) {
  final newest = DateTime.now().subtract(const Duration(hours: 1)).millisecondsSinceEpoch ~/ 1000;
  return [
    for (var i = 0; i < count; i++)
      Wal(
        timerStart: newest - i * 3 * 3600,
        codec: BleAudioCodec.opus,
        seconds: 240,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        device: 'omi-1',
        deviceModel: 'Omi',
        ownerUid: 'owner',
        filePath: 'audio_omi_$i.bin',
        syncedAt: newest - i * 3 * 3600 + 600,
      ),
  ];
}

/// SyncProvider as Offline Sync reads it: the working set in RAM, every notify a new revision.
class _OfflineSync extends InertSyncProvider {
  _OfflineSync(this.wals);
  final List<Wal> wals;
  int revisions = 1;
  @override
  void notifyListeners() {
    revisions++;
    super.notifyListeners();
  }

  @override
  SyncState get syncState => const SyncState();
  @override
  List<Wal> get allWals => wals;
  @override
  List<Wal> get displaySortedWals => wals;
  @override
  List<Wal> walsForDisplayFilter(WalDisplayFilter filter) =>
      filter == WalDisplayFilter.synced ? wals.where(walDisplaySynced).toList() : const [];
  @override
  StorageAmounts get storageAmounts {
    final cold = syncedHistory?.summary?.amounts;
    return cold == null ? StorageAmounts.of(wals) : StorageAmounts.of(wals).plus(cold);
  }

  @override
  bool canPlayOrShareWal(Wal wal) => true;
}

/// wal_index.sqlite's cold rows, newest first, a page at a time.
class _Cold implements WalColdHistory {
  _Cold(this.rows);
  final List<Wal> rows;
  final pages = <int>[];
  @override
  bool get hasColdHistory => rows.isNotEmpty;
  @override
  int get coldHistoryRevision => 1;
  @override
  Future<WalColdPage> coldHistoryPage({WalColdCursor? after, int limit = walColdHistoryPageSize}) async {
    final start = after == null ? 0 : rows.indexWhere((w) => w.filePath == after.rowKey) + 1;
    final page = rows.skip(start).take(limit).toList();
    pages.add(page.length);
    final more = start + page.length < rows.length;
    return WalColdPage(page, next: more ? (timerStart: page.last.timerStart, rowKey: page.last.filePath!) : null);
  }

  @override
  Future<T> coldHistorySummary<T>(T Function(List<Wal> rows) summarize) async => summarize(rows);
}

/// The recent rows a phone keeps in RAM; the rest of [recordings] live in SQLite.
const offlineSyncWarmRows = 10;

/// Opens Offline Sync over [recordings] synced recordings, shows Synced, and scrolls to the end
/// until one page of older history loads: grouping passes against list revisions, rows built
/// against rows seen.
Future<ForegroundRun> runOfflineSync(WidgetTester tester, {required int recordings}) async {
  final rows = _history(recordings);
  final sync = _OfflineSync(rows.take(offlineSyncWarmRows).toList());
  final cold = _Cold(rows.skip(offlineSyncWarmRows).toList());
  if (cold.rows.isNotEmpty) sync.syncedHistory = SyncedHistoryPager(sync.notifyListeners)..observe(cold);
  final counts = _Counts();
  final groupsBefore = groupRecordingBlocksCallsForTesting;
  final revisionsBefore = sync.revisions;
  final seen = await counts.during(() => _rowsDuring(
        tester,
        Dismissible,
        (widget) => (widget as Dismissible).key!,
        (frame) async {
          await pumpRenderApp(tester, const AutoSyncPage(),
              providers: [ChangeNotifierProvider<SyncProvider>.value(value: sync)]);
          await tester.tap(find.text('Synced'));
          for (var f = 0; f < 10; f++) {
            await frame();
          }
          final scrollable = find.byType(Scrollable).first;
          for (var drag = 0; drag < 12 && (cold.rows.isEmpty || cold.pages.isEmpty); drag++) {
            await tester.drag(scrollable, const Offset(0, -600));
            for (var f = 0; f < 10; f++) {
              await frame();
            }
          }
          for (var f = 0; f < 20; f++) {
            await frame();
          }
        },
      ));
  if (cold.rows.isNotEmpty) {
    expect(cold.pages, isNotEmpty, reason: 'scrolling to the end of Synced must load one page of older history');
  }
  counts.counters['group_recording_blocks_calls'] = groupRecordingBlocksCallsForTesting - groupsBefore;
  counts.counters['row_builds'] = seen.builds;
  await tester.pumpWidget(const SizedBox.shrink());
  await tester.pump(const Duration(seconds: 1));
  return ForegroundRun('offline_sync', recordings, counts.counters, {
    'revisions': sync.revisions - revisionsBefore + 1,
    'visible_rows': seen.visible,
    'cold_pages': cold.pages.length,
  });
}

// ---- Foreground retention sweep ----------------------------------------------------------------

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

const _day = 86400;
const _mb = 1024 * 1024;

/// Measure the same expired file count with replaceable playback copies.
/// Every other row has an original but no server receipt.
Future<ForegroundRun> runRetentionSweep({required int recordings, required int doomed}) async {
  TestWidgetsFlutterBinding.ensureInitialized();
  final documents = await Directory.systemTemp.createTemp('omi-foreground-retention-');
  final sqliteBefore = walSqliteStoreOverride;
  try {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (call) async => call.method == 'getApplicationDocumentsDirectory' ? documents.path : null,
    );
    walSqliteStoreOverride = true;
    await WalFileManager.resetIndexStoreForTesting();
    await WalFileManager.init();
    var free = 768 * _mb - doomed;
    final sync = LocalWalSyncImpl(
      _Listener(),
      freeDiskBytes: () async => free,
      walFileLength: (_) async => 1,
      retentionPayload: () async => null,
      retentionV2Off: () => false,
      playbackCopyPath: (filePath) async => '${documents.path}/$filePath',
    );
    SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    await Directory('${documents.path}/$walPlaybackCopyDirectory').create();
    final expired = <Wal>[];
    final kept = <Wal>[];
    final originals = <File, List<int>>{};
    for (var i = 0; i < recordings; i++) {
      final cache = i < doomed;
      final start = now - 9 * _day + i;
      final id = cache ? null : LiveWalReceipt.newId();
      final name = id == null
          ? '$walPlaybackCopyDirectory/pc_$i.bin'
          : LiveWalReceipt.uniqueName('audio_device_opus_16000_1_fs160_${start}_$i.bin', id);
      final wal = Wal(
        timerStart: start,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        filePath: name,
        syncedAt: start,
        ownerUid: 'owner',
        playbackCopy: cache,
      );
      final file = File('${documents.path}/$name');
      if (cache) {
        expired.add(wal);
        file.writeAsBytesSync([1]);
      } else {
        wal.liveFileWriteId = id;
        // An old job can have this status without proving the bytes.
        wal.audioEvidence = i.isEven ? WalAudioEvidence.serverAudio : WalAudioEvidence.transcriptOnly;
        kept.add(wal);
        originals[file] = [i & 255, i >> 8];
        file.writeAsBytesSync(originals[file]!);
      }
    }
    sync.testWals = [...kept, ...expired];

    final counts = _Counts();
    final visitsBefore = walReferenceCheckVisitsForTesting;
    final basenamesBefore = Wal.basenameComputations;
    await counts.during(sync.enforceSyncedCopyRetentionForTesting);
    counts.counters['reference_check_visits'] = walReferenceCheckVisitsForTesting - visitsBefore;
    counts.counters['basename_computations'] = Wal.basenameComputations - basenamesBefore;
    void checkOriginals() {
      expect(sync.testWals, orderedEquals(kept));
      for (final entry in originals.entries) {
        expect(entry.key.readAsBytesSync(), entry.value);
      }
    }

    checkOriginals();
    for (final wal in expired) {
      expect(File('${documents.path}/${wal.filePath}').existsSync(), isFalse, reason: 'expired playback copy');
    }
    free = 768 * _mb + 1;
    expect(await sync.enforceSyncedCopyRetentionForTesting(), 0);
    checkOriginals();
    return ForegroundRun('retention_sweep', recordings, counts.counters, {'rows': recordings, 'doomed': doomed});
  } finally {
    walSqliteStoreOverride = sqliteBefore;
    await WalFileManager.resetIndexStoreForTesting();
    await documents.delete(recursive: true);
  }
}

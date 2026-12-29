// The phone ledger owns unconfirmed audio. Producers use addExternalWal and never upload or delete
// audio themselves (CUSTODY.md). Accepted deletion clears the owner's ledger, server-held replay
// staging and legacy pendant recordings.
import 'package:omi/utils/wal_sync_upload.dart';
import 'package:omi/services/telemetry/capture_intervals.dart';
import 'package:omi/services/telemetry/phone_resource_observations.dart';
import 'package:omi/services/capture/local_stt_custody.dart';
import 'package:omi/services/experiments/locked_park_v2.dart';
import 'package:omi/services/capture/transcription_allowance_cache.dart';
import 'package:omi/services/capture/stt_mode_resolver.dart';
import 'dart:async';
import 'package:omi/services/on_device/held_replay_queue.dart';
import 'receipt_waiter.dart';
import 'native_custody_diagnostics.dart';
import 'ring_custody_diagnostics.dart';
import 'recording_inventory.dart';
import 'orphan_dry_run_report.dart';
import 'live_wal_receipt.dart';
import 'package:path/path.dart' as path;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/services/experiments/orphan_audio_recovery.dart';
import 'package:omi/services/experiments/orphan_audio_reclaim.dart';
import 'package:omi/utils/analytics/lag_work_registry.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
// TypedEvents must resolve through its registry library, not the legacy re-export.
// ignore: unnecessary_import
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/wals/native_recording_directory.dart' show purgeNativeRecordings;
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/services/wals/storage_clear.dart' show StorageClearScope, walSafeForFreeUpSpace;
import 'package:omi/services/wals/watch_live_coverage.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/services/capture/native_batch_geolocation.dart';
import 'dart:collection';
import 'package:collection/collection.dart' show HeapPriorityQueue;
import 'dart:io';
import 'dart:convert';
import 'package:uuid/uuid.dart';
import 'package:crypto/crypto.dart';
import 'dart:math';
import 'package:omi/services/experiments/wal_source_positions.dart';
import 'package:omi/services/wals/wal_ring_position.dart';
import 'wal_active_slices.dart';
import 'wal_index_inventory.dart';
import 'wal_worker_mode.dart';
import 'wal_history_summary.dart';
import 'package:omi/services/playback/local_conversation_audio.dart';
import 'package:omi/services/wals/wal_cold_history.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart';
import 'package:omi/utils/free_disk_space.dart';
import 'package:omi/utils/hot_path.dart';
import 'package:omi/utils/wal_cleanup_worker.dart';
import 'package:omi/utils/wal_index_worker.dart';
import 'package:flutter/foundation.dart' show listEquals;
import 'package:flutter/gestures.dart' show GestureBinding, PointerDownEvent, PointerEvent, PointerMoveEvent;
import 'package:flutter/widgets.dart';

import 'package:path_provider/path_provider.dart';

import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/http/api/sync_job_cancel.dart';
import 'package:omi/services/wals/server_cancel_pause.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/wal_frame_encoder.dart';
import 'package:omi/services/wals/device_capture_clock.dart';
import 'package:omi/services/wals/storage_download_checkpoint.dart';
import 'package:omi/services/wals/storage_packet_spool.dart';
import 'package:omi/services/wals/wal_backlog_telemetry.dart';
import 'package:omi/services/telemetry/client_telemetry.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/services/experiments/wal_delta_index_gate.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/batch_ring_proof.dart';
import 'package:omi/services/wals/mobile_batch_upload_hold.dart';
import 'package:omi/services/wals/native_batch_file_lock.dart';
import 'package:omi/services/wals/mobile_held_wal_signal.dart';
import 'package:omi/services/experiments/mobile_batch_upload_hold_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/cv1_wal_repair.dart';
import 'package:omi/services/experiments/cv1_wal_repair_gate.dart';
import 'dart:typed_data';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/legacy_pendant_cleanup.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_job_poller.dart';
import 'package:omi/services/wals/sync_job_policy.dart';
import 'package:omi/services/wals/sync_upload_batch.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/on_device/on_device_overflow_intake.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/backend/http/api/conversations.dart'
    show purgeWalCoverageWaitsForOwner, syncWalCoverageReady, syncWalCoverageTurn, syncWalHasUnresolvedCoverage;
import 'package:omi/services/wals/wal_coverage_waits.dart' show WalCoverageTurn;
import 'package:omi/backend/http/api/sync_upload_refusal.dart';
import 'package:omi/services/wals/wal_evidence_runs.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/reliability_experiments.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart' show walMinPlausibleTimerStartSeconds;
import 'package:omi/utils/wal_file_manager.dart';

import 'capture_committed_journal.dart';
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/services/experiments/client_refactor_flags.dart';
import 'package:omi/services/wals/upload_trace.dart';
import 'package:omi/services/wals/upload_health.dart';
import 'package:omi/services/wals/local_audio_retention.dart';
import 'package:omi/services/wals/retention_permit.dart';
import 'package:omi/services/phone_first/phone_first.dart';

part 'capture_committed_custody.dart';
part 'on_device_prepared_upload.dart';
part 'wal_policy.dart';
part 'live_wal_receipt_replay.dart';
part 'wal_job_reconciliation.dart';
part 'wal_index_persistence.dart';
part 'device_chunk_persistence.dart';
part 'wal_account_purge.dart';
part 'wal_cleanup.dart';
part 'wal_discard.dart';
part 'wal_orphan_recovery.dart';
part 'wal_orphan_reclaim.dart';
part 'wal_server_cancel.dart';
part 'conversation_wal_snapshot.dart';
part 'pendant_playback_copy.dart';
part 'pendant_tail_schedule.dart';
part 'wal_phone_first_custody.dart';
part 'phone_recording_review.dart';
part 'phone_recording_handoff.dart';
part 'cv1_wal_repair_pass.dart';
part 'wal_working_set.dart';

class LocalWalSyncImpl with WidgetsBindingObserver implements LocalWalSync, WalColdHistory {
  MobileBatchUploadHold? mobileBatchUploadHold;

  /// A cheap view invalidation signal: unrelated live/device sync changes do
  /// not make Home walk the complete WAL index and stat its manual files.
  final ValueNotifier<int> heldRevision = ValueNotifier(0);
  final ValueNotifier<SyncLocalFilesResponse?> conversationCompletions = ValueNotifier(null);
  DeviceType? sourceDeviceType;
  Future<void> configureDeviceAudio(
    BleAudioCodec codec,
    String deviceId,
    BtDevice device,
  ) async {
    sourceDeviceType = device.type;
    await onAudioCodecChanged(
      codec,
      deviceInfo: (id: deviceId, model: device.modelNumber),
    );
  }

  DeviceType? _bufferDeviceType;
  late final CaptureCommittedJournal captureCommits = CaptureCommittedJournal(
    getApplicationDocumentsDirectory,
  );
  late final WatchLiveCoverage watchCoverage = WatchLiveCoverage(
    getApplicationDocumentsDirectory,
    now: _now,
  );
  late final NativeRecordingIntake nativeIntake = NativeRecordingIntake(
    this,
    coverage: watchCoverage,
  );
  Future<void> intakeNativeRecordings() async {
    final generation = _sessionGeneration;
    final uid = SharedPreferencesUtil().uid;
    await walReady;
    if (!_isCurrent(generation) || uid != SharedPreferencesUtil().uid) return;
    await intakeOnDeviceOverflow(this, now: _now);
    if (!_isCurrent(generation) || uid != SharedPreferencesUtil().uid) return;
    await nativeIntake.scan();
    if (!_isCurrent(generation) || uid != SharedPreferencesUtil().uid) return;
    await _rehydrateForCurrentUser();
  }

  Future<void> sealForRouteChange() => _sealForRouteChange();

  /// A minute recovery receipt can arrive before the normal flush timer. Seal
  /// its live tail first, keeping the active session identity and capture route.
  Future<void> checkpointWatchAudio() {
    final generation = _sessionGeneration;
    return _enqueueBuffer(() async {
      if (!_isCurrent(generation) || _bufferDeviceType != DeviceType.appleWatch) return;
      await _finalizeCurrentSession(generation);
      await _flush(generation);
    });
  }

  void _onNativeRecordingFinalized(String _) {
    invalidateOnDeviceOverflowIntake(this);
    _runNativeIntake();
  }

  void _runNativeIntake() {
    unawaited(
      intakeNativeRecordings().then((_) async {
        await RecordingTransferCoordinator.instance.wake(
          WakeTrigger.cooldownElapsed,
        );
      }).catchError((e) {
        Logger.debug('Native recording intake deferred: $e');
      }),
    );
  }

  final _indexInventory = WalIndexInventory();
  _PhoneReviewIndex? _phoneReviewIndex;
  late WalTrackedList _activeWals = _indexInventory.track([]);
  List<Wal> get _wals => _activeWals;

  bool hasCommittedIndexedEndPrefix(Wal closing) => hasCommittedEndPrefix(closing, _wals);
  set _wals(List<Wal> value) {
    final previous = _activeWals;
    _phoneReviewIndex = null;
    _activeWals = _indexInventory.track(value);
    previous.clear();
  }

  bool _pendingPhoneOnly = false;
  var _trackedFrames = _TrackedFrameList();
  List<WalFrame> get _frames => _trackedFrames;
  set _frames(List<WalFrame> value) => _trackedFrames = value is _TrackedFrameList ? value : _TrackedFrameList(value);

  String? _captureEvidenceRoot;
  int _captureEvidenceGeneration = 0;
  int _nextSourceFramePosition = 0;
  int _sourceClockEpoch = 0;
  List<bool> _frameSynced = [];

  Timer? _chunkingTimer;
  Timer? _flushingTimer;
  Timer? _pendantTimer;
  DateTime? _protectedSince;
  late final void Function() _tailFlagListener = _syncTailSchedule;
  late final void Function(String) _tailCustodyListener = _tailCustodyChanged;

  /// The pendant/phone-mic drain timer's period.
  static const pendantDrainInterval = Duration(seconds: 10);

  /// In the background, while the pendant's firmware ring holds every live frame until ADVANCE
  /// ([PendantRingCustody.livePersistActive]), the pendant tail is drained this often instead. A
  /// process death loses nothing still in memory: the ring replays it on the next read.
  static const backgroundRingCustodyDrainInterval = Duration(seconds: 30);

  bool _appBackground = false;
  DateTime? _lastUserTouchAt;
  // One closure, so the global pointer route added at start is the one removed at stop.
  late final void Function(PointerEvent) _touchRoute = _noteUserTouch;
  bool _touchRouteAdded = false;
  int _pendantTicksSinceDrain = 0;
  DateTime? _lastOrphanRecoveryWake;
  bool _lastOrphanRecoveryCancelled = false;

  /// When the last live audio frame was buffered; the orphan census backs off while audio streams.
  DateTime? _lastLiveFrameAt;

  @visibleForTesting
  set testLastOrphanRecoveryWake(DateTime? value) => _lastOrphanRecoveryWake = value;

  /// Whether the foreground orphan census may start now, from this sync's own clocks.
  @visibleForTesting
  bool get orphanRecoveryDueNow => orphanRecoveryDue(
        now: _now(),
        lastRun: _effectiveOrphanRecoveryWake(),
        lastLiveFrame: _lastLiveFrameAt,
      );
  Future<RecordingOrphanCensus?>? _orphanRecoveryInFlight;
  Future<void>? _orphanReclaimInFlight;
  DateTime? _orphanReclaimDue;
  // What a file-reference count read: ledger membership, every row's file path, and the cold set.
  Object get _referenceRevision => (
        _coldBefore,
        _coldHistoryRevision,
        _activeWals,
        _activeWals.revision,
        _retiredWals.revision,
        _foreignWals.revision,
        Wal.filePathWrites,
      );
  // The census already took the full memory snapshot. Invalidate it on any
  // membership or persisted field change instead of copying it per unlink.
  Object get _retentionRevision => (
        _activeWals,
        _activeWals.revision,
        _retiredWals.revision,
        _foreignWals.revision,
        _indexInventory.changes,
      );

  /// Audio exports in progress (Save All, SCA-8066). While any runs, orphan reclaim's fence stops it
  /// before an unlink, so a file the export listed is still there when its WAV is built.
  int _audioExportHolds = 0;

  /// Runs [body], an export that reads audio files in place, with orphan reclaim held off.
  Future<T> holdingReclaimForExport<T>(Future<T> Function() body) async {
    _audioExportHolds++;
    try {
      return await body();
    } finally {
      _audioExportHolds--;
    }
  }

  /// Paced censuses in flight. Leaving the foreground cancels them: the
  /// foreground fence discards a census that finishes in the background anyway.
  final Set<RecordingCensusCancellation> _orphanCensusCancellations = {};
  final Future<bool> Function()? _orphanReclaimOffOverride;
  final void Function()? _orphanReclaimAfterTombstone;
  final void Function(Map<String, Object?>)? _orphanReclaimTelemetry;
  OrphanAudioFrameCache _orphanFrameCache = const OrphanAudioFrameCache.empty();
  final Future<RecordingOrphanCensus> Function()? _orphanCensusOverride;
  final Future<bool> Function()? _orphanRecoveryOffOverride;
  final bool Function()? _orphanForegroundOverride;
  final void Function(Map<String, Object?>)? _orphanTelemetryOverride;

  static const stopTailDrainEnabled = !bool.fromEnvironment(
    'OMI_WAL_STOP_TAIL_DRAIN_OFF',
  );
  static const _maxStopFlushes = 8;
  int _startEpoch = 0;
  bool _stopIngressClosed = false;
  Future<void>? _stopDrain;
  Timer? _stopRetryTimer;
  final void Function(WalStopDrain)? _stopDrainTelemetry;
  final void Function(WalWriteReceipt)? _liveWalReceiptTelemetry;

  Future<void> _bufferQueue = Future.value();
  Future<void>? _initializationInFlight;
  bool _initialIndexAdmissionPending = false;
  bool _headlessIndexLoad = false;
  Set<String> _deletedAccountReceiptPurgeOwners = <String>{};
  LiveWalPurgeSnapshot? _deletedAccountReceiptPurgeSnapshot;
  bool _deletedAccountReceiptPurgeReferencesComplete = true;
  Future<void>? _deletedAccountReceiptPurgeInFlight;

  @visibleForTesting
  Future<void> get deletedAccountReceiptPurgeForTesting => _deletedAccountReceiptPurgeInFlight ?? Future<void>.value();

  Future<T> _enqueueBuffer<T>(Future<T> Function() op) {
    final prev = _bufferQueue;
    final completer = Completer<T>();
    _bufferQueue = prev.then((_) async {
      try {
        completer.complete(await op());
      } catch (e, st) {
        completer.completeError(e, st);
      }
    });
    return completer.future;
  }

  IWalSyncListener listener;

  /// Called after the server accepts an upload, with that upload's recording.
  /// The end-of-recording reporter uses it to say when nothing is left to send.
  void Function(String? recordingSessionId)? onRecordingUploadAccepted;

  /// Sealed files of [recordingSessionId] the server has not accepted yet,
  /// limited to audio that starts at or before [through] when given. An
  /// unknown clock cannot prove it starts after the end, so stays pending.
  int pendingWalsForRecording(String recordingSessionId, {DateTime? through}) => _wals
      .where(
        (wal) =>
            wal.recordingSessionId == recordingSessionId &&
            !captureEndAccepted(wal) &&
            (through == null ||
                wal.timerStart <= 0 ||
                wal.timerStart <= through.millisecondsSinceEpoch ~/ 1000 ||
                wal.timerStart > _now().millisecondsSinceEpoch ~/ 1000 ||
                wal.uploadRejectionReason == WalUploadRejection.invalidCaptureTime),
      )
      .length;

  int _framesPerSecond = 100;
  BleAudioCodec _codec = BleAudioCodec.opus;
  BleAudioCodec get currentCodec => _codec;
  String? _deviceId;
  String? _deviceModel;
  String? _recordingOwner;
  // Only populated on a failed account cutover. These private rows use the ordinary flush.
  final _pendingRetiredMicrophone = Set<Wal>.identity();

  String get _bufferOwner =>
      _deviceId == 'phone-mic' && _recordingOwner != null ? _recordingOwner! : _currentWalOwnerUid();
  Geolocation? _sessionGeolocation;
  int? _sessionGeolocationSetAt;
  String? _activeRecordingSessionId;
  bool _parkedWithoutSession = false;
  String? _conversationStampRecordingId;
  // Weak identity reservations keep an unresolved close from being claimed
  // by the next conversation without retaining removed WALs indefinitely.
  var _conversationWalReservations = _ConversationWalReservations();
  // Snapshot the presence of the persisted hold at load, independently of
  // the mutable recovery label used to group and report uploads.
  final _journalRecoveredHolds = Expando<bool>();
  final _reopenedWals = Expando<bool>();

  String? _uploadProvenance(List<Wal> wals) {
    final sources = wals.map((wal) {
      if (wal.storage == WalStorage.sdcard ||
          wal.storage == WalStorage.flashPage ||
          wal.originalStorage == WalStorage.sdcard ||
          wal.originalStorage == WalStorage.flashPage) {
        return 'device_storage';
      }
      if (isMobileStandardBatchWal(wal)) return 'batch_journal';
      if (wal.deviceType == DeviceType.omi || _isPendantWal(wal)) return 'safety_wal';
      return null;
    }).toSet();
    if (sources.length != 1 || sources.single == null) return null;
    final source = sources.single!;
    final reopened = wals.where((wal) => _reopenedWals[wal] == true || wal.recoveredMobileBatchHold).length;
    if (source == 'device_storage' || reopened == wals.length) return '$source:recovery';
    if (reopened == 0) return '$source:fresh';
    return '$source:mixed';
  }

  WalJournalRecovery _journalRecoveryForUpload(List<Wal> wals) {
    final recovered = _journalRecoveredHolds[wals.first] == true;
    if (wals.any((wal) => (_journalRecoveredHolds[wal] == true) != recovered)) {
      return WalJournalRecovery.mixed;
    }
    return recovered ? WalJournalRecovery.recovered : WalJournalRecovery.fresh;
  }

  /// A park boundary leaves BLE subscribed. Detach the existing frames under
  /// their original identity before the next packet can join the buffer.
  void changeParkRecordingSession(String? recordingSessionId) {
    final detached = recordingSessionId == null;
    if (_activeRecordingSessionId == recordingSessionId && _parkedWithoutSession == detached) return;
    _sealCurrentSession(_sessionGeneration, retainUnconfirmed: true, notifyListeners: false);
    setActiveRecordingSessionId(recordingSessionId);
    _parkedWithoutSession = detached;
  }

  void setActiveRecordingSessionId(String? recordingSessionId) {
    _parkedWithoutSession = false;
    final trimmed = recordingSessionId?.trim();
    final next = (trimmed == null || trimmed.isEmpty) ? null : trimmed;
    if (next == _activeRecordingSessionId) return;
    _activeRecordingSessionId = next;
    _recordingOwner = next == null ? null : _currentWalOwnerUid();
  }

  /// Recording id captured before a flush. [stampConversationId] keeps its
  /// original signature so session spies do not have to learn a new argument.
  void prepareConversationStamp(String? recordingSessionId) {
    final trimmed = recordingSessionId?.trim();
    _conversationStampRecordingId = (trimmed == null || trimmed.isEmpty) ? null : trimmed;
  }

  bool _isCancelled = false;

  /// Per-recording batch share of the drain cap, carried across passes for
  /// [drainRecordingShareWindowSeconds]; see [maxBatchesPerRecordingPerDrain].
  /// A rate-limit break ends a pass before the cap fires, so a pass-local
  /// counter let the oldest recording re-enter every pass at the head and
  /// starve the recordings behind it without ever deferring (#14688).
  final Map<String, int> _drainGroupBatchCounts = {};
  final Map<String, int> _drainGroupCountedAt = {};

  /// Session fence. Incremented on logout so in-flight chunk/flush/sync cannot
  /// publish retired-account WALs into the successor via [listener.onWalUpdated].
  int _sessionGeneration = 0;

  /// Durable inventory moved off the published list on logout. Saves write
  /// both this and [_wals] so disk is not wiped; [getAllWals] returns [_wals]
  /// only. Adopting the current generation is not a fix.
  late final WalTrackedList _retiredWals = _indexInventory.track([]);

  /// Durable inventory parked at load: records whose [Wal.ownerUid] names a
  /// different account. Never rendered/uploaded in this session, but tracked
  /// by the shared index owner: parking must never delete another account's
  /// recordings from disk.
  late final WalTrackedList _foreignWals = _indexInventory.track([]);

  // Cold history (wal_working_set.dart): rows wal_index.sqlite holds outside this working set.
  int _coldHistoryRevision = 0;
  final _coldReferenceCache = <String, int>{};
  // Source-frame high-water marks of evicted rows, so a capture root never reuses an ordinal.
  final _evictedCaptureHighWater = <String, ({int epoch, int next})>{};

  @override
  bool get hasColdHistory => _coldBefore != null;

  @override
  int get coldHistoryRevision => _coldHistoryRevision;

  @override
  Future<WalColdPage> coldHistoryPage({WalColdCursor? after, int limit = walColdHistoryPageSize}) =>
      _coldHistoryPage(after, limit);

  @override
  Future<ColdHistorySummary> coldHistorySummary() => _coldHistorySummary();

  /// Manage Storage reads the cold rows a clear of [scope] targets into the
  /// ledger first, so its targets, deletes and read-back see all of them.
  /// Holds the retention lock ([_retentionSweepInFlight]) while it reads: it waits out a running
  /// sweep, and a sweep triggered meanwhile joins the read and is skipped.
  Future<void> prepareStorageClear(StorageClearScope scope) async {
    if (_coldBefore == null || scope.isNotUploaded) return;
    for (var sweep = _retentionSweepInFlight; sweep != null; sweep = _retentionSweepInFlight) {
      await sweep.then((_) {}, onError: (Object _) {});
    }
    final read = _hydrateCold(WalColdQuery(
      owners: _sessionOwners,
      statuses: scope == StorageClearScope.uploaded ? const ['synced'] : null,
    ));
    _retentionSweepInFlight =
        read.then((_) => 0, onError: (Object _) => 0).whenComplete(() => _retentionSweepInFlight = null);
    await read;
  }

  /// Drops clean history read in for an operation back out of RAM.
  int evictColdHistory() => _evictCold();

  @visibleForTesting
  Set<String> coldShadowKeysForTesting() => _coldShadowKeys(_coldBefore!);

  DateTime? _lowPhoneStorageSince;
  ({WeakReference<Wal> row, int bytes})? _refusedRecordingWrite;
  DateTime? get lowPhoneStorageSince => _lowPhoneStorageSince;
  WalRetentionRisk? _retentionRisk;

  WalRetentionRisk? get retentionRisk => _retentionRisk;

  bool _isCurrent(int generation) => generation == _sessionGeneration;

  final Future<void> Function(String) _purgeCoverageWaits;
  final _deletedOwners = <String>{};

  /// Load admission for a disk record: it belongs to this session when it
  /// predates owner stamping (null — pre-upgrade data), was marked shared
  /// ('legacy'), or was created by the current account.

  bool _walAdmittedAtLoad(Wal wal) {
    final owner = wal.ownerUid;
    if (_deletedOwners.contains(owner)) return false;
    // Native migration must resolve receipt ownership before any reader/drain sees it.
    if (walNeedsBatchOwner(wal)) return false;
    return (owner ?? _ownerlessOwnerUid()) == _currentWalOwnerUid() || owner == 'legacy';
  }

  /// The one owner of every ownerless (pre-stamping) row: the account whose sign-out stamp
  /// has not committed ([WalFileManager.pendingOwnerStamp]), else the signed-in one. Admission
  /// (so display, playback and upload) and account purge both ask it, so no account sees,
  /// uploads or deletes another's ownerless audio; it stays on disk until that stamp commits.
  String _ownerlessOwnerUid() {
    final pending = WalFileManager.pendingOwnerStamp;
    return pending.isEmpty ? _currentWalOwnerUid() : pending;
  }

  /// Partitions a freshly-loaded disk index into current-session records and
  /// foreign-owner records. Both buckets remain in the shared durable index.
  /// Load preserves pending capture rows alongside the published/parked inventories.
  void _admitLoadedWals(List<Wal> loaded) {
    // Capture can flush audio while startup reads the index. These rows have
    // bytes on disk but no index commit yet; preserve them without claiming
    // that the load confirmed their durability.
    final pending = [..._wals, ..._foreignWals];
    final loadedKeys = pending.isEmpty ? const <String>{} : loaded.map(_durableKey).toSet();
    _indexInventory.primeLoaded(loaded);
    final admitted = <Wal>[];
    final foreign = <Wal>[];
    for (final wal in loaded) {
      // Its journal is the deletion proof. Never promote a deleted owner's replay into the index.
      if (wal.recoveredBatchJournal && _deletedOwners.contains(wal.ownerUid)) continue;
      _reopenedWals[wal] = true;
      if (wal.mobileBatchHold != null) _journalRecoveredHolds[wal] = true;
      wal.recoveredMobileBatchHold = MobileBatchUploadHold.indexedLabel(wal) != 'none';
      if (_walAdmittedAtLoad(wal)) {
        admitted.add(wal);
      } else {
        foreign.add(wal);
      }
    }
    _wals = admitted;
    heldRevision.value++;
    _foreignWals
      ..clear()
      ..addAll(foreign);
    _confirmedDurableWalKeys
      ..clear()
      ..addAll(
        loaded
            .where(
              (w) => w.storage == WalStorage.disk && !w.recoveredBatchJournal,
            )
            .map(_durableKey),
      );
    for (final wal in pending) {
      // Distinct mem rows can share a derived name until flush allocates a
      // collision-free file. Never deduplicate their unflushed payloads.
      if (wal.storage == WalStorage.mem || !loadedKeys.contains(_durableKey(wal))) {
        (_walAdmittedAtLoad(wal) ? _wals : _foreignWals).add(wal);
      }
    }
  }

  void _notifyUpdated(int generation) {
    if (!_isCurrent(generation)) return;
    listener.onWalUpdated();
    _receiptWaiter?.refresh();
  }

  @override
  void clearUserData({String? ownerUid}) {
    // The clock may already have been behind at startup. Include every
    // existing recording. Cold rows start before the working set's cutoff.
    final latestStart = _ledgerRows.fold<int>(_coldBefore ?? 0,
        (latest, wal) => wal.playbackCopy || wal.audioReclaimed ? latest : max(latest, wal.timerStart));
    SharedPreferencesUtil().retireRecordingsThrough(
      currentEpochSeconds,
      latestStart: latestStart,
      incomplete: !fleetInventoryReady,
      clock: _nowOverride ?? DateTime.now,
    );
    mobileBatchUploadHold?.clear();
    _backlogTelemetry.clearUserData();
    _heldWalSignal.clearUserData();
    _orphanFrameCache = const OrphanAudioFrameCache.empty();
    stopReceiptWait();
    RetentionPermit.cancel();
    _sessionGeneration++;
    _onDeviceClaims.clear();
    DrainedAudioCustody.clearApproval();
    _cancelStopRetry();
    _drainGroupBatchCounts.clear();
    _drainGroupCountedAt.clear();
    conversationCompletions.value = null;
    _lastStaleWalReportAt = null;
    cancelSync();
    // A direct switch can install new credentials during the microphone seal.
    // Stamp both resident and cold rows with the owner captured before it.
    final droppedAtSignOut = _dropPlaybackCopiesForSignOut() | _dropOnDeviceTranscriptsForSignOut();
    // Cold history (wal_working_set.dart) is not in [_wals]: stamp it in SQLite. Keys are
    // taken before the loop below re-keys the ledger's own rows, which its save writes.
    // The outgoing uid is recorded first, so a stamp this process never finishes is completed with it.
    final signingOut = ownerUid ?? _currentWalOwnerUid(), coldBefore = _coldBefore;
    unawaited(WalFileManager.stampOwnerlessCold(signingOut,
        exclude: coldBefore == null ? const {} : _coldShadowKeys(coldBefore),
        signOut: true,
        admissionPending: _initialIndexAdmissionPending));
    for (final wal in _wals) {
      wal.ownerUid ??= signingOut;
    }
    _retiredWals.addAll(_wals);
    _wals = [];
    // Whose history is cold changes with the account.
    _coldChanged();
    _frames = [];
    _pendingPhoneOnly = false;
    _frameSynced = [];
    _activeRecordingSessionId = null;
    _parkedWithoutSession = false;
    _recordingOwner = null;
    _conversationStampRecordingId = null;
    _conversationWalReservations = _ConversationWalReservations();
    _captureEvidenceRoot = null;
    _captureEvidenceGeneration++;
    _nextSourceFramePosition = 0;
    _sourceClockEpoch = 0;
    _refusedRecordingWrite = null;
    _admissionReservations.clear();
    _lowPhoneStorageSince = null;
    _retentionRisk = null;
    _liveProofPendingWalIds.clear();
    _pendantBlockedByStorage = false;
    _pendantStorageBackpressureActive = false;
    _receiptlessDirectorySyncPending.clear();
    _forceIndexWrite = true;
    heldRevision.value++;
    // What was dropped must not come back from the index if the app dies before the next save.
    if (droppedAtSignOut) {
      unawaited(
        _saveWalsToFile(
          _sessionGeneration,
        ).then((_) {}, onError: (Object _) {}),
      );
    }
  }

  /// Completes when _initializeWals() finishes loading WALs from disk.
  final Completer<void> _walReady = Completer<void>();

  /// Future that resolves when WALs are loaded and ready to query.
  Future<void> get walReady => _walReady.future;

  bool get fleetInventoryReady => _walReady.isCompleted && !_initialIndexAdmissionPending;

  bool _reportedPendantWal(Wal wal, CaptureIntervals report) =>
      wal.ownerUid == report.owner &&
      wal.timerStart * 1000 >= report.consent &&
      wal.storage == WalStorage.disk &&
      !wal.playbackCopy &&
      !wal.holdForUser &&
      !wal.onDeviceOnly &&
      wal.capturedOnDeviceOnly != true &&
      (wal.deviceType == DeviceType.omi || (wal.deviceModel == 'Omi' && isMobileStandardBatchWal(wal)));

  int? pendingPendantWals(CaptureIntervals report) => !fleetInventoryReady
      ? null
      : _wals.where((wal) => wal.status == WalStatus.miss && _reportedPendantWal(wal, report)).length;

  void _observePendantWals(List<Wal> wals, {bool persisted = false, bool accepted = false}) {
    final report = CaptureIntervals.active;
    if (report == null || wals.isEmpty || !wals.every((w) => _reportedPendantWal(w, report))) return;
    report.transfer(report.owner,
        persisted: persisted ? wals.fold<int>(0, (n, wal) => n + wal.totalFrames) : 0,
        attempts: persisted || accepted ? 0 : 1,
        receipts: accepted ? wals.length : 0);
  }

  /// Accumulated conversation IDs from completed batches during an ongoing sync.
  /// Accessible so that cancel can retrieve partial results.
  SyncLocalFilesResponse? _accumulatedResponse;
  SyncLocalFilesResponse? get accumulatedResponse => _accumulatedResponse;

  final SyncUploadGate? _uploadGateOverride;
  SyncUploadGate get _uploadGate => _uploadGateOverride ?? SyncUploadGate.instance;

  // Deterministic-replay seams: null means production wall clock, dart:async
  // periodic timers, and the shared HTTP job-status endpoint.
  final DateTime Function()? _nowOverride;
  final Timer Function(Duration, void Function(Timer))? _periodicOverride;
  final Timer Function(Duration, void Function()) _once;
  final Future<SyncJobFetch> Function(String jobId)? _jobStatusFetcherOverride;
  final Future<SyncJobCancelResult> Function(String jobId)? _serverCancelOverride;
  final WalServerCancelStore _serverCancelStore;
  Completer<void>? _serverCancelBusy;
  final ReceiptWaitFetcher? _receiptWaitFetcherOverride;
  final Future<void> Function(List<Wal> wals)? _persistWalsOverride;
  final Future<bool> Function()? _deltaIndexAllowedOverride;
  final Future<List<Wal>> Function()? _loadWalsOverride;
  final WalCoverageTelemetryEmitter? _coverageTelemetryOverride;
  final WalCoverageTelemetryEmitter? _staleWalTelemetry;
  DateTime? _lastStaleWalReportAt;
  final Future<int?> Function()? _freeDiskBytesOverride;
  final Future<int?> Function(Wal wal)? _walFileLengthOverride;
  final Future<Object?> Function()? _retentionPayloadOverride;
  final bool Function()? _playbackCopyEnabledOverride;
  final bool Function()? _retentionV2OffOverride;
  final bool Function()? _workerMutationsOff;
  bool get _useSqliteWorker => WalFileManager.sqliteIndexActive && walWorkerEnabled(_workerMutationsOff);
  final Future<bool?> Function()? _existingRetentionOff;
  final Future<String?> Function(String? filePath)? _playbackCopyPathOverride;
  final Future<void> Function(String path, List<int> bytes)? _playbackCopyWriteOverride;

  /// Pendant playback copies (`pendant_playback_copy.dart`): one write queue, the open file's row.
  Future<void> _playbackCopyQueue = Future.value();
  Wal? _playbackCopyWal;
  int _playbackCopySavedSeconds = 0;

  /// Completes when every queued playback-copy write has landed (tests).
  @visibleForTesting
  Future<void> get playbackCopyIdle => _playbackCopyQueue;
  final Future<void> Function(Duration duration)? _sleepOverride;
  final WalBacklogTelemetry _backlogTelemetry;
  late final MobileHeldWalSignal _heldWalSignal = MobileHeldWalSignal(
    holdLabel: (wal) => mobileBatchUploadHold?.label(wal),
  );
  final PendantRingCustody _custody;
  final Future<DeviceConnection?> Function(String deviceId)? _connectionResolver;

  DateTime _now() => _nowOverride?.call() ?? DateTime.now();
  bool _isRecordingWaiting(Wal wal) => _isRecordingWaitingWith(
        wal,
        coverage: syncWalCoverageTurn(),
        recordingWaits: _uploadGate.hasActiveRecordingWaits,
      );

  /// The coverage-wait name of [wal]'s file, or '' without a file (never tracked).
  static String _coverageName(Wal wal) {
    final path = wal.filePath;
    return path == null || path.isEmpty ? '' : wal.fileBasename;
  }

  /// [_isRecordingWaiting] for a drain turn that resolved its coverage view and
  /// the recording "any waits" flag once for every pending WAL. A turn with no
  /// tracked coverage file answers both coverage checks without a lookup.
  /// [groupWaits] memoizes the recording-group answer within one synchronous
  /// turn: a grouped wait key ignores the file path, so every WAL of one
  /// recording shares it.
  bool _isRecordingWaitingWith(
    Wal wal, {
    required WalCoverageTurn coverage,
    required bool recordingWaits,
    Map<String, bool>? groupWaits,
  }) {
    final coverageWaits = coverage.hasAny;
    final name = coverageWaits ? _coverageName(wal) : '';
    if (coverageWaits && coverage.isPaced(name)) return true;
    if (!recordingWaits) return false;
    // Daily coverage recovery bypasses transient waits, never a daily probe deadline or park.
    if (coverageWaits && coverage.recoveryDue(name)) return _uploadGate.blocksFileRecovery(wal.filePath);
    if (_uploadGate.isRecordingWaiting(filePath: wal.filePath)) return true;
    final group = recordingWaitGroupKey(wal);
    if (group == null) return false;
    if (groupWaits == null) {
      return _uploadGate.isRecordingWaiting(recordingGroup: group);
    }
    return groupWaits[group] ??= _uploadGate.isRecordingWaiting(recordingGroup: group, filePath: wal.filePath);
  }

  /// The long record wait keeps a recording out of the automatic drain only. A deliberate
  /// single-recording upload and the daily coverage recovery still go through.
  bool _recordWaitHolds(Wal wal, int nowSeconds, [WalCoverageTurn? coverage]) =>
      wal.recordWaitHolds(nowSeconds) && !(coverage ?? syncWalCoverageTurn()).recoveryDue(_coverageName(wal));

  /// Keeps each recording's record-wait streak in step with the answer its upload just got.
  /// The gate's own pre-dispatch wait is not an answer and changes nothing.
  void _noteUploadAnswer(Iterable<Wal> wals, SyncUploadHttpException e) {
    if (e is SyncRecordingWaitException) return;
    final recordWait = isRecordingScopedSyncWaitReasonCode(e.reasonCode);
    final longest = (e.recordingWaitSeconds ?? 0) >= RecordingWaitDeferrals.maxServerWaitSeconds;
    final nowSeconds = _now().millisecondsSinceEpoch ~/ 1000;
    for (final wal in wals) {
      if (wal.status != WalStatus.miss) continue;
      recordWait ? wal.noteRecordWait(nowSeconds: nowSeconds, longestServerHint: longest) : wal.clearRecordWait();
    }
  }

  Future<void> _sleep(Duration duration) => (_sleepOverride ?? Future<void>.delayed)(duration);

  Timer Function(Duration, void Function(Timer)) get _periodic => _periodicOverride ?? Timer.periodic;

  final SyncJobPoller? _jobPollerOverride;
  late final SyncJobPoller _jobPoller = _jobPollerOverride ??
      (_jobStatusFetcherOverride == null
          ? (SyncJobPoller.instance..persistMissingWith(PreferencesSyncJobMissingStore()))
          : SyncJobPoller(clock: _now));
  Future<SyncJobFetch> _jobStatusFetcher(String jobId) {
    final fetch = _jobPoller.fetch(
      jobId,
      _jobStatusFetcherOverride ?? fetchSyncJobStatus,
    );
    // Baseline: the caller receives the poller's future, errors included.
    if (!ReliabilityExperiments.enabled('status_fetch_failure_isolated')) return fetch;
    return () async {
      try {
        return await fetch;
      } on SyncRateLimitedException catch (limit) {
        return SyncJobFetch.throttled(limit);
      } on Exception catch (error) {
        // The poller already deferred this job. A failed GET must not abandon
        // the remaining jobs or the state changes made earlier in this pass.
        Logger.debug(
          'LocalWalSync: status fetch for $jobId failed: ${error.runtimeType}',
        );
        return const SyncJobFetch(SyncJobFetchOutcome.transient);
      }
    }();
  }

  ReceiptWaiter? _receiptWaiter;

  void stopReceiptWait() {
    _receiptWaiter?.stop();
    _receiptWaiter = null;
  }

  void startReceiptWait(Future<void> Function(SyncLocalFilesResponse) surface) {
    // The only place a waiter is created: with the experiment off none exists,
    // so refresh/stop/handles below are no-ops and the endpoint is never called.
    if (!ReliabilityExperiments.enabled('receipt_long_poll')) return;
    final generation = _sessionGeneration;
    _receiptWaiter ??= ReceiptWaiter(
      fetch: _receiptWaitFetcherOverride,
      jobs: () => {
        for (final w in _indexInventory.uploaded)
          if (_activeWals.containsIdentity(w) && w.jobId?.isNotEmpty == true && !w.serverHeld) w.jobId!,
      },
      uploadTimes: () {
        final times = <String, int>{};
        for (final w in _indexInventory.uploaded) {
          if (!_activeWals.containsIdentity(w) || w.jobId?.isNotEmpty != true || w.serverHeld) continue;
          final known = times[w.jobId!];
          if (known == null || w.uploadedAt > known) times[w.jobId!] = w.uploadedAt;
        }
        return times;
      },
      apply: (receipts) async {
        // Serialize mutations with any legacy/older-server reconciliation.
        while (_reconcileInFlight != null) {
          await _reconcileInFlight;
        }
        if (!_isCurrent(generation)) return;
        final pass = _reconcileUploadedWals(receipts: receipts);
        _reconcileInFlight = pass;
        late final SyncLocalFilesResponse result;
        try {
          result = await pass;
        } finally {
          if (identical(_reconcileInFlight, pass)) _reconcileInFlight = null;
        }
        if (_isCurrent(generation) &&
            (result.newConversationIds.isNotEmpty || result.updatedConversationIds.isNotEmpty)) {
          await surface(result);
        }
      },
    );
    _receiptWaiter!.refresh();
  }

  bool get hasUploadedWals => _indexInventory.uploaded.any(_activeWals.containsIdentity);
  Future<SyncLocalFilesResponse>? _reconcileInFlight;
  DateTime? _nextReconcilePassAt;
  // Per-job request backoff remains in SyncJobPoller. This separate pass gate
  // also bounds inventory scans when every job is already deferred.
  static const reconcilePassInterval = Duration(seconds: 20);

  LocalWalSyncImpl(
    this.listener, {
    Future<void> Function(String) purgeCoverageWaits = purgeWalCoverageWaitsForOwner,
    Future<RecordingOrphanCensus> Function()? orphanCensus,
    Future<bool> Function()? orphanRecoveryOff,
    Future<bool> Function()? orphanReclaimOff,
    void Function()? orphanReclaimAfterTombstone,
    void Function(Map<String, Object?>)? orphanReclaimTelemetry,
    bool Function()? orphanForeground,
    void Function(Map<String, Object?>)? orphanTelemetry,
    SyncUploadGate? uploadGate,
    SyncJobPoller? jobPoller,
    WalBacklogTelemetry? backlogTelemetry,
    DateTime Function()? now,
    Timer Function(Duration, void Function(Timer))? periodic,
    Timer Function(Duration, void Function())? once,
    Future<SyncJobFetch> Function(String jobId)? jobStatusFetcher,
    Future<SyncJobCancelResult> Function(String jobId)? serverCancel,
    WalServerCancelStore? serverCancelStore,
    ReceiptWaitFetcher? receiptWaitFetcher,
    Future<void> Function(List<Wal> wals)? persistWals,
    Future<bool> Function()? deltaIndexAllowed,
    Future<List<Wal>> Function()? loadWals,
    WalCoverageTelemetryEmitter? coverageTelemetry,
    WalCoverageTelemetryEmitter? staleWalTelemetry,
    void Function(WalStopDrain)? stopDrainTelemetry,
    void Function(WalWriteReceipt)? liveWalReceiptTelemetry,
    Future<int?> Function()? freeDiskBytes,
    Future<int?> Function(Wal wal)? walFileLength,
    Future<Object?> Function()? retentionPayload,
    bool Function()? playbackCopyEnabled,
    bool Function()? retentionV2Off,
    bool Function()? workerMutationsOff,
    Future<bool?> Function()? existingRetentionOff,
    Future<String?> Function(String? filePath)? playbackCopyPath,
    Future<void> Function(String path, List<int> bytes)? playbackCopyWrite,
    Future<void> Function(Duration duration)? sleep,
    PendantRingCustody? custody,
    Future<DeviceConnection?> Function(String deviceId)? connectionResolver,
  })  : _orphanCensusOverride = orphanCensus,
        _orphanRecoveryOffOverride = orphanRecoveryOff,
        _orphanReclaimOffOverride = orphanReclaimOff,
        _orphanReclaimAfterTombstone = orphanReclaimAfterTombstone,
        _orphanReclaimTelemetry = orphanReclaimTelemetry,
        _orphanForegroundOverride = orphanForeground,
        _orphanTelemetryOverride = orphanTelemetry,
        _jobPollerOverride = jobPoller,
        _backlogTelemetry = backlogTelemetry ?? WalBacklogTelemetry(),
        _uploadGateOverride = uploadGate,
        _nowOverride = now,
        _periodicOverride = periodic,
        _once = once ?? Timer.new,
        _jobStatusFetcherOverride = jobStatusFetcher,
        _serverCancelOverride = serverCancel,
        _serverCancelStore = serverCancelStore ?? PreferencesWalServerCancelStore(),
        _receiptWaitFetcherOverride = receiptWaitFetcher,
        _purgeCoverageWaits = purgeCoverageWaits,
        _persistWalsOverride = persistWals,
        _deltaIndexAllowedOverride = deltaIndexAllowed,
        _loadWalsOverride = loadWals,
        _coverageTelemetryOverride = coverageTelemetry,
        _staleWalTelemetry = staleWalTelemetry,
        _stopDrainTelemetry = stopDrainTelemetry,
        _liveWalReceiptTelemetry = liveWalReceiptTelemetry,
        _freeDiskBytesOverride = freeDiskBytes,
        _walFileLengthOverride = walFileLength,
        _retentionPayloadOverride = retentionPayload,
        _playbackCopyEnabledOverride = playbackCopyEnabled,
        _retentionV2OffOverride = retentionV2Off,
        _workerMutationsOff = workerMutationsOff,
        _existingRetentionOff = existingRetentionOff,
        _playbackCopyPathOverride = playbackCopyPath,
        _playbackCopyWriteOverride = playbackCopyWrite,
        _sleepOverride = sleep,
        _custody = custody ?? PendantRingCustody.shared,
        _connectionResolver = connectionResolver;

  @override
  int get sessionGeneration => _sessionGeneration;

  @override
  int get captureEvidenceGeneration => _captureEvidenceGeneration;

  @visibleForTesting
  List<WalFrame> get testFrames => _frames;

  /// Whether the most recent [onFrameCaptured] admitted the frame, before
  /// shutdown closed ingress or pendant storage pressure refused it.
  bool get lastFrameAccepted => _lastFrameAccepted;
  bool _lastFrameAccepted = true;

  /// Strict durability of [frame] (as returned by [onFrameCaptured]): its
  /// bytes were written to a disk WAL by a flush of the CURRENT generation and
  /// that flush's index save completed. Anything else (buffered, in a memory
  /// WAL, written but index not yet saved, a superseded generation) is false.
  /// Read-only; used by the local-preview custody copies.
  bool isFrameDurable(WalFrame frame) => _durableFlushGeneration[frame.payload] == _sessionGeneration;

  /// Payload object -> generation whose flush made it durable (weak keys).
  final Expando<int> _durableFlushGeneration = Expando<int>(
    'durableFlushGeneration',
  );

  /// Test seam: take the existing storage-blocked refusal branch.
  @visibleForTesting
  bool debugRefusePendantFrames = false;

  @visibleForTesting
  List<bool> get testFrameSynced => _frameSynced;

  @visibleForTesting
  List<Wal> get testWals => _wals;

  @visibleForTesting
  set testWals(List<Wal> wals) => _wals = wals;

  @visibleForTesting
  List<Wal> get testForeignWals => _foreignWals;

  @visibleForTesting
  List<Wal> get testRetiredWals => _retiredWals;

  /// Test seam: a future that completes when every WAL buffer operation
  /// already enqueued (seals, drains, flushes, index saves) has finished.
  /// Lets tests await fire-and-forget paths such as the lifecycle-pause seal
  /// deterministically, without wall-clock sleeps and without performing the
  /// work themselves.
  @visibleForTesting
  Future<void> get testWalIoQuiescent => _bufferQueue;

  @visibleForTesting
  Future<void> testQueueWalIo(Future<void> barrier) => _enqueueBuffer(() => barrier);

  int _syncCancellationEpoch = 0;
  final Set<Completer<void>> _activeUploadAbortSignals = {};

  @override
  void cancelSync() {
    _syncCancellationEpoch++;
    _isCancelled = true;
    for (final abort in _activeUploadAbortSignals.toList()) {
      if (!abort.isCompleted) abort.complete();
    }
  }

  @override
  Future<void> addExternalWal(
    Wal wal, {
    required int admittedGeneration,
  }) async {
    if (!_isCurrent(admittedGeneration)) return;
    // Cover all four external callers: any record admitted into this session
    // is owned by the signed-in account. Stamp only when unstamped so a
    // record surfaced by native recovery keeps its original owner.
    wal.ownerUid ??= _currentWalOwnerUid();
    wal.repairLegacyImportedCustody();
    // Native-storage recovery can surface old WALs while a new recording is
    // active. Only inherit the current session's location for WALs that began
    // at (or after) this session, never for historical recordings.
    if (wal.geolocation == null &&
        _sessionGeolocation != null &&
        _sessionGeolocationSetAt != null &&
        wal.timerStart >= _sessionGeolocationSetAt! - 60) {
      wal.geolocation = _copyGeolocation(_sessionGeolocation);
    }
    final coldBefore = _coldBefore;
    if (coldBefore != null && wal.timerStart < coldBefore && !_wals.any((w) => w.id == wal.id)) {
      // A duplicate of a cold row (native recovery re-surfacing old audio) must
      // meet the same check as a warm one: read it in first. A cold row's wal_id
      // carries its start, so a recording at or after the boundary has none.
      await _hydrateCold(WalColdQuery(walId: wal.id));
      if (!_isCurrent(admittedGeneration)) return;
    }
    final existingIndex = _wals.indexWhere((w) => w.id == wal.id);
    if (existingIndex >= 0) {
      final existing = _wals[existingIndex];
      final sameRecord = existing.codec == wal.codec &&
          existing.timerStart == wal.timerStart &&
          existing.seconds == wal.seconds &&
          existing.totalFrames == wal.totalFrames;
      final sameFile = wal.filePath != null && existing.filePath == wal.filePath;
      if (sameRecord && sameFile && await _localFileExists(existing)) {
        Logger.debug("LocalWalSync: WAL ${wal.id} already exists, skipping");
        // Nothing new lands on disk: give back what the caller reserved for it.
        final reservedBytes = await _walFileLength(wal);
        if (reservedBytes != null) _consumeAdmission(reservedBytes);
        if (!_confirmedDurableWalKeys.contains(_durableKey(existing))) {
          await _saveWalsToFile(admittedGeneration);
        }
        if (_isCurrent(admittedGeneration) &&
            await hasDurableWal(
              existing,
              admittedGeneration: admittedGeneration,
            )) {
          await _reportDurableBatchWal(existing, admittedGeneration);
        }
        return;
      }
      Logger.debug(
        "LocalWalSync: WAL id collision on ${wal.id}; admitting both on distinct file paths",
      );
    }
    if (!_isCurrent(admittedGeneration)) return;
    if (_walAdmittedAtLoad(wal)) {
      _wals.add(wal);
    } else {
      _foreignWals.add(wal);
    }
    final reservedBytes = await _walFileLength(wal);
    if (reservedBytes != null) _consumeAdmission(reservedBytes);
    await _evaluateRetentionPressure();
    await _saveWalsToFile(admittedGeneration);
    if (_isCurrent(admittedGeneration) && await hasDurableWal(wal, admittedGeneration: admittedGeneration)) {
      _observePendantWals([wal], persisted: true);
      await _reportDurableBatchWal(wal, admittedGeneration);
    }
    _notifyUpdated(admittedGeneration);
    if (_isCurrent(admittedGeneration) && wal.holdForUser && _wals.contains(wal)) heldRevision.value++;
    Logger.debug(
      "LocalWalSync: Added external WAL ${wal.id} (${wal.seconds}s)",
    );
  }

  @override
  void start() {
    // Boot recovery can start the same singleton again while its init tail saves.
    if (_flushingTimer?.isActive ?? false) return;
    _startEpoch++;
    _cancelStopRetry();
    _stopIngressClosed = false;
    _stopDrain = null;
    if (_initializationInFlight == null) _initialIndexAdmissionPending = true;
    _headlessIndexLoad = false;
    final startupGeneration = _sessionGeneration;
    unawaited(
      _logTickFailure(
        'receipt replay',
        _initializeWals().then(
          (_) => _enqueueBuffer(() => _persistCaptureCommits(startupGeneration, includeReleased: true)),
        ),
      ),
    );
    BleBridge.instance.addBatchRecordingFinalizedListener(
      _onNativeRecordingFinalized,
    );
    _runNativeIntake();
    _chunkingTimer = _periodic(
      const Duration(seconds: chunkSizeInSeconds + newFrameSyncDelaySeconds),
      (t) async {
        final generation = _sessionGeneration;
        await _enqueueBuffer(() async => _chunk(generation));
      },
    );
    _flushingTimer = _periodic(
      const Duration(
        seconds: flushIntervalInSeconds + newFrameSyncDelaySeconds,
      ),
      (t) async {
        final generation = _sessionGeneration;
        await _logTickFailure(
          'flush',
          _enqueueBuffer(() => _flush(generation)),
        );
      },
    );
    _custody.addLiveListener(_tailCustodyListener);
    AnalyticsManager().featureFlagRefreshes.addListener(_tailFlagListener);
    _syncTailSchedule();
    try {
      WidgetsBinding.instance.addObserver(this);
      if (!_touchRouteAdded) {
        GestureBinding.instance.pointerRouter.addGlobalRoute(_touchRoute);
        _touchRouteAdded = true;
      }
    } catch (_) {}
  }

  /// Timer ticks have no caller: a failed index save (e.g. disk full) keeps its rows for the next tick, never uncaught.
  Future<void> _logTickFailure(String tick, Future<void> work) => work.catchError((Object e) {
        Logger.debug('LocalWalSync: periodic $tick failed: $e');
      });

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      if (_appBackground && _orphanReclaimDue != null) {
        _orphanReclaimDue = _now().add(const Duration(minutes: 1));
      }
      _appBackground = false;
    }
    if (state == AppLifecycleState.paused || state == AppLifecycleState.hidden || state == AppLifecycleState.detached) {
      _appBackground = true;
    }
    _syncTailSchedule();
    if (state == AppLifecycleState.resumed) {
      // Protected files may have become readable since background startup.
      if (_initialIndexAdmissionPending && !_headlessIndexLoad) {
        unawaited(_logTickFailure('resume index admission', _retryAdmissionOnResume()));
      }
      invalidateOnDeviceOverflowIntake(this);
      _runNativeIntake();
      _maybeRecoverOrphanAudio();
      final generation = _sessionGeneration;
      unawaited(_reportStaleWalsWhenReady(generation));
    }
    if (state == AppLifecycleState.hidden || state == AppLifecycleState.paused || state == AppLifecycleState.detached) {
      _cancelOrphanCensuses();
    }
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.inactive ||
        state == AppLifecycleState.detached) {
      final generation = _sessionGeneration;
      _pendantTicksSinceDrain = 0;
      unawaited(
        _drainPendantTail(
          generation,
          retainUnconfirmed: stopTailDrainEnabled,
        ).catchError((e) {
          Logger.debug(
            'LocalWalSync: lifecycle pendant drain failed: ${e.runtimeType}',
          );
        }),
      );
      // Seal the live phone-mic tail the same way: suspension may follow, and
      // the ordinary timers may never run again.
      unawaited(
        _drainPhoneTail(generation).catchError((e) {
          Logger.debug('LocalWalSync: lifecycle phone-mic seal failed: $e');
        }),
      );
      // Coalesced pendant custody progress must not wait out a suspension.
      unawaited(_custody.flushDeferred());
    }
  }

  /// The pendant-tail drain period right now: [backgroundRingCustodyDrainInterval] only in the
  /// background while firmware ring custody covers the live stream, else [pendantDrainInterval]
  /// (legacy firmware, phone mic, watch and the foreground).
  @visibleForTesting
  Duration get pendantTailDrainInterval {
    final deviceId = _deviceId;
    final ringCustody =
        _appBackground && deviceId != null && deviceId.isNotEmpty && _custody.livePersistActive(deviceId);
    return ringCustody ? backgroundRingCustodyDrainInterval : pendantDrainInterval;
  }

  /// Counts drain-timer ticks; true when this tick should drain the pendant tail.
  bool _pendantTailDrainDue() {
    final every = pendantTailDrainInterval.inMilliseconds ~/ pendantDrainInterval.inMilliseconds;
    _pendantTicksSinceDrain++;
    if (_pendantTicksSinceDrain < every) return false;
    _pendantTicksSinceDrain = 0;
    return true;
  }

  Future<void> _reportStaleWalsWhenReady(int generation) async {
    await _walReady.future;
    if (!_isCurrent(generation) || _initialIndexAdmissionPending) return;
    _heldWalSignal.foreground(_wals, _now());
    reportStaleMissingWals(trigger: 'foreground');
  }

  /// Reports durable local backlog separately from retry attempts. Age starts
  /// at the WAL's end, so a long current recording cannot look stuck early.
  /// A successful upload of one file never hides another stale recording.
  void reportStaleMissingWals({required String trigger}) {
    final now = _now();
    final cutoff = now.subtract(const Duration(minutes: 15)).millisecondsSinceEpoch ~/ 1000;
    final failures = LocalWalFailures();
    final stale = <Wal>[];
    for (final w in _wals) {
      failures.consider(w);
      if (w.holdForUser || w.status != WalStatus.miss || w.storage != WalStorage.disk) continue;
      if (walAudioSeconds(w) > 0 && w.timerStart > 0 && w.timerStart + w.seconds <= cutoff) stale.add(w);
    }
    unawaited(_backlogTelemetry.localFailures(failures, now));
    unawaited(_backlogTelemetry.refusalRecovery(_uploadGate.takeRefusalRecovery, now));
    if (stale.isEmpty) {
      _lastStaleWalReportAt = null;
      return;
    }
    if (_lastStaleWalReportAt != null && now.difference(_lastStaleWalReportAt!) < const Duration(minutes: 5)) return;
    _lastStaleWalReportAt = now;
    final oldestEnd = stale.map((w) => w.timerStart + w.seconds).reduce(min);
    final fields = <String, Object?>{
      'trigger': trigger,
      'pending_wal_count': stale.length,
      'pending_audio_seconds': stale.fold<double>(
        0.0,
        (total, w) => total + walAudioSeconds(w),
      ),
      'oldest_pending_age_seconds': now.millisecondsSinceEpoch ~/ 1000 - oldestEnd,
      'exhausted_retry_count': stale.where((w) => w.retryCount >= walMaxAutoRetries).length,
      'coverage_wait_count': stale.where((w) => syncWalHasUnresolvedCoverage(w.filePath)).length,
      'on_device_only_count': stale.where((w) => w.onDeviceOnly).length,
      'kept_linked_count': stale.where((w) => w.onDeviceOnly && w.keptForAllowance && w.conversationId != null).length,
      'processing': walProcessingCounts(stale),
    };
    try {
      if (_staleWalTelemetry != null) {
        _staleWalTelemetry!(fields);
      } else {
        DebugLogManager.logEvent('wal_stale_missing', fields);
        AnalyticsManager().track('Local WAL Stuck', properties: fields);
      }
    } catch (_) {
      // Reporting cannot change custody or prevent retry.
    }
  }

  /// Headless transcription loads custody without starting cloud-audio timers or migrations.
  Future<void> loadForOnDeviceWorker() async {
    _initialIndexAdmissionPending = true;
    _headlessIndexLoad = true;
    await _initializeWals();
    if (_initialIndexAdmissionPending) throw StateError('WAL index admission unavailable');
  }

  Future<void> _retryAdmissionOnResume() async {
    final generation = _sessionGeneration, epoch = _startEpoch;
    // Unlock can race the failure of the read started in the background.
    await _initializationInFlight;
    if (_isCurrent(generation) &&
        epoch == _startEpoch &&
        (_flushingTimer?.isActive ?? false) &&
        !_appBackground &&
        !_headlessIndexLoad &&
        _initialIndexAdmissionPending) {
      await _initializeWals();
    }
  }

  Future<void> _initializeWals() => _initializationInFlight ??= _initializeWalsOnce().whenComplete(() {
        _initializationInFlight = null;
      });

  Future<void> _initializeWalsOnce() async {
    final generation = _sessionGeneration;
    List<Wal> loaded;
    try {
      _deletedOwners.addAll(await readErasableAccountUids());
      await WalFileManager.init(followDiskAuthority: _headlessIndexLoad);
      loaded = !_headlessIndexLoad && _loadWalsOverride != null
          ? await _loadWalsOverride!()
          : await WalFileManager.loadWals();
      if (!_isCurrent(generation)) {
        if (!_walReady.isCompleted) _walReady.complete();
        return;
      }
      // This migration writes a full snapshot from loaded. Keep all other
      // index writers fenced until its reload can merge pending capture rows.
      if (!_headlessIndexLoad) {
        final migratedCount = await WalFileManager.migrateLegacyLimitlessFiles(
          loaded,
        );
        if (migratedCount > 0) {
          loaded = _loadWalsOverride != null ? await _loadWalsOverride!() : await WalFileManager.loadWals();
          DebugLogManager.logInfo('WAL migration completed', {
            'migratedCount': migratedCount,
          });
        }
        if (!_isCurrent(generation)) {
          if (!_walReady.isCompleted) _walReady.complete();
          return;
        }
      }
      await StorageDownloadCheckpoint.recoverAtStartup(loaded);
      if (!_isCurrent(generation)) {
        if (!_walReady.isCompleted) _walReady.complete();
        return;
      }
      _admitLoadedWals(loaded);
      _initialIndexAdmissionPending = false;
      // Ownerless cold rows are this account's, as its sign-out would stamp them (wal_working_set.dart).
      // Stamp them now, so a sign-out interrupted before its own stamp leaves none to the next account,
      // except after a sign-out whose stamp never committed: those rows are the outgoing account's.
      final pending = WalFileManager.pendingOwnerStamp, coldBefore = _coldBefore;
      final owner = pending.isNotEmpty ? pending : SharedPreferencesUtil().uid;
      if (coldBefore != null && owner.isNotEmpty && !_headlessIndexLoad) {
        unawaited(WalFileManager.stampOwnerlessCold(owner, exclude: _coldShadowKeys(coldBefore)));
      }
    } catch (e) {
      // Keep capture timers alive: flush still fsyncs new audio, but no writer
      // may replace the existing index until a later save retries admission.
      Logger.debug(
        'LocalWalSync: initial index admission failed; will retry on save: $e',
      );
      DebugLogManager.logEvent('wal_initial_admission_failed', {
        'retry': 'next_save',
      });
      return;
    }
    await _recoverLiveWalReceipts(generation);
    if (_headlessIndexLoad) {
      if (!_walReady.isCompleted) _walReady.complete();
      return;
    }
    if (!_isCurrent(generation)) {
      if (!_walReady.isCompleted) _walReady.complete();
      return;
    }
    Logger.debug("wal service start: ${_wals.length}");

    final missingCount = _wals.where((w) => w.status == WalStatus.miss).length;
    final syncedCount = _wals.where((w) => w.status == WalStatus.synced).length;
    DebugLogManager.logEvent('wal_initialized', {
      'totalWals': _wals.length,
      'missing': missingCount,
      'synced': syncedCount,
    });

    if (!await _purgeDeletedAccountWalsAtLoad(generation)) return;

    await WalFileManager.migrateInconsistentWals(_wals, persist: () async => _saveWalsToFile(generation));
    await _reconcileConfirmedLiveOnDeviceWals(generation);
    if (!_isCurrent(generation)) {
      if (!_walReady.isCompleted) _walReady.complete();
      return;
    }

    // Journal replay fsynced the file, but it did not commit an index entry.
    // Only recovered batch proof needs this startup save; ordinary startup
    // continues to avoid speculative index writes.
    if (batchRingProofEnabled &&
        _wals.any(
          (w) => w.recoveredBatchJournal && w.batchLiveSession != null,
        )) {
      try {
        if (await _saveWalsToFile(generation)) {
          for (final wal in _wals.where((w) => w.batchLiveSession != null).toList()) {
            if (!_isCurrent(generation)) break;
            await _reportDurableBatchWal(wal, generation);
          }
        }
      } catch (e) {
        Logger.debug('Batch proof recovery index unavailable: $e');
      }
    }

    await _evaluateRetentionPressure();

    if (_isCurrent(generation)) {
      _heldWalSignal.startup(_wals, _now());
      reportStaleMissingWals(trigger: 'startup');
    }
    if (!_walReady.isCompleted) _walReady.complete();
    final deletedOwners = _deletedAccountReceiptPurgeOwners;
    _deletedAccountReceiptPurgeOwners = <String>{};
    if (deletedOwners.isNotEmpty && _isCurrent(generation)) {
      final snapshot = _deletedAccountReceiptPurgeSnapshot;
      final referenceScanComplete = _deletedAccountReceiptPurgeReferencesComplete;
      _deletedAccountReceiptPurgeSnapshot = null;
      _deletedAccountReceiptPurgeReferencesComplete = true;
      final purge = _purgeDeletedAccountReceiptsAfterReady(
        deletedOwners,
        generation,
        initialReferenceSnapshot: snapshot,
        initialReferenceScanComplete: referenceScanComplete,
      );
      _deletedAccountReceiptPurgeInFlight = purge;
      unawaited(
        purge.then<void>(
          (_) {
            if (identical(_deletedAccountReceiptPurgeInFlight, purge)) {
              _deletedAccountReceiptPurgeInFlight = null;
            }
          },
          onError: (Object _, StackTrace __) {
            if (identical(_deletedAccountReceiptPurgeInFlight, purge)) {
              _deletedAccountReceiptPurgeInFlight = null;
            }
          },
        ),
      );
    }
    _notifyUpdated(generation);

    // Retention runs after the ready gate: a ledger of tens of thousands of rows must never hold
    // startup. A sweep failure keeps every record for the next hook.
    if (_isCurrent(generation)) {
      unawaited(
        _removeExpiredSyncedCopies().then(
          (_) {},
          onError: (Object e) {
            Logger.debug('synced-copy auto-remove sweep failed: $e');
          },
        ),
      );
    }
  }

  @override
  Future<void> stop() async {
    final pending = _stopDrain;
    if (pending != null) return pending;
    _orphanFrameCache = const OrphanAudioFrameCache.empty();
    final generation = _sessionGeneration;
    BleBridge.instance.removeBatchRecordingFinalizedListener(
      _onNativeRecordingFinalized,
    );
    _chunkingTimer?.cancel();
    _orphanReclaimDue = null;
    _flushingTimer?.cancel();
    _custody.removeLiveListener(_tailCustodyListener);
    AnalyticsManager().featureFlagRefreshes.removeListener(_tailFlagListener);
    _pendantTimer?.cancel();
    _pendantTimer = null;
    _protectedSince = null;
    _cancelOrphanCensuses();
    try {
      WidgetsBinding.instance.removeObserver(this);
      if (_touchRouteAdded) {
        _touchRouteAdded = false;
        GestureBinding.instance.pointerRouter.removeGlobalRoute(_touchRoute);
      }
    } catch (_) {}

    if (!stopTailDrainEnabled) {
      await _drainPendantTail(generation);
      await _enqueueBuffer(() async => _chunk(generation));
      await _enqueueBuffer(() => _flush(generation));
      _frames = [];
      _pendingPhoneOnly = false;
      _frameSynced = [];
      return;
    }

    await _queueStopDrain(generation, _startEpoch);
  }

  Future<void> _queueStopDrain(
    int generation,
    int startEpoch, {
    bool retry = false,
  }) async {
    final currentDrain = _stopDrain;
    if (currentDrain != null) return currentDrain;
    final drain = _enqueueBuffer(
      () => _drainOnStop(generation, startEpoch, retry: retry),
    );
    _stopDrain = drain;
    try {
      await drain;
    } finally {
      if (identical(_stopDrain, drain)) _stopDrain = null;
    }
  }

  void _cancelStopRetry() {
    _stopRetryTimer?.cancel();
    _stopRetryTimer = null;
  }

  void _retryStoppedLedger(int generation, int startEpoch) {
    _stopRetryTimer ??= _periodic(const Duration(seconds: 10), (timer) async {
      if (!identical(timer, _stopRetryTimer) || !_isCurrent(generation) || _startEpoch != startEpoch) {
        timer.cancel();
        return;
      }
      if (_stopDrain != null) return;
      try {
        await _queueStopDrain(generation, startEpoch, retry: true);
      } catch (error) {
        Logger.debug('LocalWalSync: stop retry failed: ${error.runtimeType}');
      }
    });
  }

  Future<void> _drainOnStop(
    int generation,
    int startEpoch, {
    required bool retry,
  }) async {
    bool current() => _isCurrent(generation) && _startEpoch == startEpoch;
    var result = WalStopDrainResult.superseded;
    var lateFramesIndexed = 0;
    try {
      for (var pass = 0; pass < _maxStopFlushes && current(); pass++) {
        final lateFrames = pass == 0 ? const <WalFrame>[] : List<WalFrame>.of(_frames);
        // Normally producers already stopped. A source that fails to quiesce
        // cannot extend shutdown forever: seal the last admitted tail now.
        if (pass == _maxStopFlushes - 1) _stopIngressClosed = true;
        _sealPendantTail(generation, retainUnconfirmed: true);
        if (_frames.isEmpty) {
          await _flush(generation);
        } else {
          await _finalizeCurrentSession(generation, retainUnconfirmed: true);
        }
        if (!current()) break;
        lateFramesIndexed += lateFrames.where(isFrameDurable).length;
        // Refused audio writes and unavailable index admission can leave WALs
        // in memory without throwing. Keep both those WALs and newly arrived
        // frames for retry, and do not spin during shutdown.
        if (_pendingRetiredMicrophone.isNotEmpty ||
            _wals.any((wal) => wal.storage == WalStorage.mem || wal.data.isNotEmpty)) {
          result = WalStopDrainResult.pending;
          break;
        }
        if (_frames.isEmpty) {
          result = WalStopDrainResult.drained;
          break;
        }
      }
    } catch (_) {
      result = WalStopDrainResult.failed;
      rethrow;
    } finally {
      // The last empty check and closure must have no await between them.
      if (current()) {
        _stopIngressClosed = true;
        if (_frames.isEmpty) _pendingPhoneOnly = false;
        if (result == WalStopDrainResult.drained) {
          _cancelStopRetry();
        } else {
          _retryStoppedLedger(generation, startEpoch);
        }
      }
      // Record the initial result and eventual durability once, not every
      // retry while the same stopped ledger is waiting for storage.
      if (!retry || result == WalStopDrainResult.drained) {
        try {
          final event = WalStopDrain(
            lateFramesIndexed: lateFramesIndexed,
            result: result,
          );
          if (_stopDrainTelemetry case final emit?) {
            emit(event);
          } else {
            const TypedEvents().emit(event);
          }
        } catch (_) {
          /* Diagnostics never affect custody. */
        }
      }
    }
  }

  @override
  Future onAudioCodecChanged(
    BleAudioCodec codec, {
    ({String id, String model})? deviceInfo,
  }) async {
    final generation = _sessionGeneration;
    await _enqueueBuffer(() async {
      if (!_isCurrent(generation)) return;
      // Seal the old pendant tail and advance the boundary without yielding.
      // Native BLE can deliver orphan frames during the fsync below, even on
      // a same-codec reconnect. Those must stay in the new buffer.
      _sealPendantTail(generation);
      _chunk(generation);
      _frames = [];
      _pendingPhoneOnly = false;
      _frameSynced = [];
      _bufferDeviceType = sourceDeviceType;
      if (deviceInfo != null) setDeviceInfo(deviceInfo.id, deviceInfo.model);
      _framesPerSecond = codec.getFramesPerSecond();
      _codec = codec;
      _sourceClockEpoch++;
      _nextSourceFramePosition = 0;
      _captureEvidenceGeneration++;
      await _flush(generation);
    });
  }

  @override
  void setDeviceInfo(String? deviceId, String? deviceModel) {
    if (deviceId == 'phone-mic') sourceDeviceType = null;
    _bufferDeviceType = sourceDeviceType;
    if (deviceId != _deviceId) _refusedRecordingWrite = null;
    _deviceId = deviceId;
    _deviceModel = deviceModel;
    _syncTailSchedule();
  }

  @override
  void setSessionGeolocation(Geolocation? geolocation) {
    _sessionGeolocation = _copyGeolocation(geolocation);
    _sessionGeolocationSetAt = geolocation == null ? null : _now().millisecondsSinceEpoch ~/ 1000;
  }

  Geolocation? _copyGeolocation(Geolocation? geolocation) =>
      geolocation == null ? null : Geolocation.fromJson(geolocation.toJson());

  void _chunk(int generation) {
    if (!_isCurrent(generation)) return;
    if (_frames.isEmpty) {
      Logger.debug("Frames are empty");
      return;
    }

    final now = _now();
    var timerEnd = now.millisecondsSinceEpoch ~/ 1000 - newFrameSyncDelaySeconds;
    var pivot = _frames.length - newFrameSyncDelaySeconds * _framesPerSecond;
    if (pivot <= 0) {
      return;
    }

    var high = pivot;
    var low = 0;
    final evidenceFrames = _frames.sublist(low, high);
    final evidence = stableCaptureEvidence(evidenceFrames);
    var chunk = _frames.sublist(low, high).map((f) => f.payload).toList();
    var timerStart = timerEnd - (high - low) ~/ _framesPerSecond;
    var chunkFrameCount = high - low;

    if (partitionsEvidenceRuns(true, _codec, evidenceFrames)) {
      _storeSelectedRuns(
        evidenceFrames,
        _frameSynced.sublist(low, high),
        captureSelectionStartSeconds(
          now.subtract(const Duration(seconds: newFrameSyncDelaySeconds)),
          chunkFrameCount,
          _framesPerSecond,
        ),
        generation,
        extendMemWal: true,
        legacySelectionTimerStart: timerStart,
      );
    } else {
      final live = _liveEvidenceFor(evidenceFrames);

      bool shouldStored = _keepsLiveSafetyCopy || SharedPreferencesUtil().unlimitedLocalStorageEnabled;
      if (!shouldStored) {
        shouldStored = _frameSynced.sublist(low, high).any((synced) => !synced);
      }

      if (shouldStored) {
        final syncedOffset = syncedPrefixCount(_frameSynced.sublist(low, high));
        Logger.debug(
          "$low - $high - $syncedOffset - $chunkFrameCount - $_framesPerSecond",
        );

        Wal wal;
        var walIdx = _wals.indexWhere(
          (w) =>
              w.storage == WalStorage.mem &&
              w.onDeviceOnly == _pendingPhoneOnly &&
              w.parkedWithoutSession == _parkedWithoutSession &&
              _conversationWalReservations[w] == null &&
              w.timerStart == timerStart &&
              w.device == (_deviceId ?? "omi") &&
              w.codec == _codec,
        );
        if (walIdx < 0) {
          wal = Wal(
            codec: _codec,
            timerStart: timerStart,
            data: chunk,
            storage: WalStorage.mem,
            onDeviceOnly: _pendingPhoneOnly,
            capturedOnDeviceOnly: _pendingPhoneOnly,
            status: syncedOffset == chunkFrameCount ? WalStatus.synced : WalStatus.miss,
            device: _deviceId ?? "omi",
            deviceModel: _deviceModel ?? "Omi",
            deviceType: _bufferDeviceType,
            seconds: chunkFrameCount ~/ _framesPerSecond,
            totalFrames: chunkFrameCount,
            syncedFrameOffset: syncedOffset,
            ownerUid: _bufferOwner,
            captureRoot: evidence.root,
            sourceFrameStart: evidence.start,
            sourceClockEpoch: evidence.epoch,
            geolocation: _copyGeolocation(_sessionGeolocation),
            recordingSessionId: _activeRecordingSessionId,
            parkedWithoutSession: _parkedWithoutSession,
            liveRingId: live.ringId,
            liveOrdinalStart: live.start,
            liveOrdinalEnd: live.end,
          );
          wal.liveConnectionEpoch = live.epoch;
          // Transport-only sync (socket send) must NOT start the retention
          // clock: syncedAt stays 0 so the sweep never treats an
          // unacknowledged streamed copy as server-confirmed.
          _wals.add(wal);
        } else {
          wal = _wals[walIdx];
          final contiguousEvidence = evidence.root != null &&
              wal.captureRoot == evidence.root &&
              wal.sourceClockEpoch == evidence.epoch &&
              wal.sourceFrameStart != null &&
              wal.sourceFrameStart! + wal.totalFrames == evidence.start;
          final oldFrameCount = wal.totalFrames;
          wal.data.addAll(chunk);
          wal.storage = WalStorage.mem;
          wal.totalFrames = contiguousEvidence ? oldFrameCount + chunkFrameCount : chunkFrameCount;
          if (!contiguousEvidence) {
            wal.captureRoot = null;
            wal.sourceFrameStart = null;
            wal.sourceClockEpoch = null;
          }
          if (live.start != null &&
              live.end != null &&
              wal.liveRingId == live.ringId &&
              wal.liveOrdinalEnd == live.start &&
              wal.liveConnectionEpoch == live.epoch) {
            wal.liveOrdinalEnd = live.end;
          } else {
            wal.liveRingId = null;
            wal.liveOrdinalStart = null;
            wal.liveOrdinalEnd = null;
            wal.liveConnectionEpoch = null;
          }
          wal.syncedFrameOffset = syncedOffset;
          wal.status = syncedOffset == chunkFrameCount ? WalStatus.synced : WalStatus.miss;
          if (wal.status != WalStatus.synced) {
            // New unacknowledged frames invalidate the retention clock: the
            // next server-confirmed transition must re-stamp syncedAt so the
            // whole WAL ages from fresh confirmation, not a prior one.
            wal.syncedAt = 0;
          }
          // Transport-only sync (socket send) never starts the retention clock:
          // syncedAt stays 0 until a server-confirmed transition stamps it.
          _wals[walIdx] = wal;
        }

        if (wal.status == WalStatus.synced && _isCurrent(generation)) {
          listener.onWalSynced(wal);
        }
        _notifyUpdated(generation);
      } else if (evidenceFrames.isNotEmpty && _isPendantFrame(evidenceFrames.first)) {
        // Delivered live: not custody. A playback copy only (new-install policy).
        _keepPlaybackCopy(evidenceFrames, endSeconds: timerEnd);
      }
    }

    Logger.debug("_chunk wals ${_wals.length}");

    _frames.removeRange(0, pivot);
    _frameSynced.removeRange(0, pivot);
  }

  void _storeSelectedRuns(
    List<WalFrame> selection,
    List<bool> selectionSynced,
    double selectionStartSeconds,
    int generation, {
    required bool extendMemWal,
    required int legacySelectionTimerStart,
    bool retainUnconfirmed = false,
    bool? onDeviceOnly,
    bool notifyListeners = true,
  }) {
    for (final run in walEvidenceRunRanges(selection)) {
      final runFrames = selection.sublist(run.start, run.end);
      final runSynced = selectionSynced.sublist(run.start, run.end);
      final shouldStored = retainUnconfirmed ||
          _keepsLiveSafetyCopy ||
          SharedPreferencesUtil().unlimitedLocalStorageEnabled ||
          runSynced.any((synced) => !synced);
      if (!shouldStored) {
        if (_isPendantFrame(runFrames.first)) {
          _keepPlaybackCopy(
            runFrames,
            endSeconds: (selectionStartSeconds + run.end / _framesPerSecond).floor(),
          );
        }
        continue;
      }
      final syncedOffset = syncedPrefixCount(runSynced);
      final frameCount = run.end - run.start;
      final timerStart = run.claimable
          ? (selectionStartSeconds + run.start / _framesPerSecond).floor()
          : legacySelectionTimerStart + run.start ~/ _framesPerSecond;
      final first = runFrames.first;
      final phoneOnly = onDeviceOnly ?? _pendingPhoneOnly;
      final tail = _newTailDisposition(
        first,
        retainUnconfirmed,
        syncedOffset == frameCount,
        phoneOnly,
      );
      final live = _liveEvidenceFor(runFrames);
      final micStart = first.micSampleStart;
      final micSamples = run.claimable &&
              micStart != null &&
              runFrames.indexed.every((item) =>
                  item.$2.micEpoch == first.micEpoch &&
                  (_codec == BleAudioCodec.pcm16
                      ? item.$2.payload.length == 320
                      : _deviceId == 'phone-mic' && _codec == BleAudioCodec.opus) &&
                  item.$2.micSampleStart == micStart + 160 * item.$1)
          ? micStart
          : null;
      Wal wal;
      var walIdx = -1;
      if (extendMemWal) {
        walIdx = _wals.indexWhere(
          (w) =>
              w.storage == WalStorage.mem &&
              w.onDeviceOnly == phoneOnly &&
              w.parkedWithoutSession == _parkedWithoutSession &&
              _conversationWalReservations[w] == null &&
              w.timerStart == timerStart &&
              w.device == (_deviceId ?? "omi") &&
              w.codec == _codec &&
              walExtendsRun(w, run, first),
        );
      }
      if (walIdx < 0) {
        wal = Wal(
          codec: _codec,
          timerStart: timerStart,
          data: runFrames.map((f) => f.payload).toList(),
          storage: WalStorage.mem,
          onDeviceOnly: phoneOnly,
          capturedOnDeviceOnly: phoneOnly,
          holdForUser: tail.held,
          status: tail.status,
          device: _deviceId ?? "omi",
          deviceModel: _deviceModel ?? "Omi",
          deviceType: _bufferDeviceType,
          seconds: frameCount ~/ _framesPerSecond,
          totalFrames: frameCount,
          syncedFrameOffset: syncedOffset,
          ownerUid: _bufferOwner,
          captureRoot: run.claimable ? first.captureRoot : null,
          sourceFrameStart: run.claimable ? first.sourceFramePosition : null,
          micSampleStart: micSamples,
          micEpoch: micSamples == null ? null : first.micEpoch,
          sourceClockEpoch: run.claimable ? first.sourceClockEpoch : null,
          geolocation: _copyGeolocation(_sessionGeolocation),
          recordingSessionId: _activeRecordingSessionId,
          parkedWithoutSession: _parkedWithoutSession,
          liveRingId: live.ringId,
          liveOrdinalStart: live.start,
          liveOrdinalEnd: live.end,
        );
        wal.liveConnectionEpoch = live.epoch;
        if (run.claimable) {
          wal.filePath = walEvidenceRunFileName(
            wal,
            selectionStartSeconds,
            run.start,
            _framesPerSecond,
          );
        }
        _wals.add(wal);
      } else {
        wal = _wals[walIdx];
        final priorTotal = wal.totalFrames;
        final priorPrefix = wal.syncedFrameOffset;
        if (wal.micEpoch != first.micEpoch ||
            wal.micSampleStart == null ||
            micSamples != wal.micSampleStart! + priorTotal * 160) {
          wal.micSampleStart = null;
        }
        wal.data.addAll(runFrames.map((f) => f.payload).toList());
        wal.storage = WalStorage.mem;
        wal.totalFrames = priorTotal + frameCount;
        wal.seconds = wal.totalFrames ~/ _framesPerSecond;
        wal.syncedFrameOffset = priorPrefix == priorTotal ? priorTotal + syncedOffset : priorPrefix;
        if (live.start != null &&
            live.end != null &&
            wal.liveRingId == live.ringId &&
            wal.liveOrdinalEnd == live.start &&
            wal.liveConnectionEpoch == live.epoch) {
          wal.liveOrdinalEnd = live.end;
        } else {
          wal.liveRingId = null;
          wal.liveOrdinalStart = null;
          wal.liveOrdinalEnd = null;
          wal.liveConnectionEpoch = null;
        }
        wal.status = wal.syncedFrameOffset == wal.totalFrames ? WalStatus.synced : WalStatus.miss;
        if (wal.status != WalStatus.synced) {
          wal.syncedAt = 0;
        }
        _wals[walIdx] = wal;
      }
      if (notifyListeners && wal.status == WalStatus.synced && _isCurrent(generation)) {
        listener.onWalSynced(wal);
      }
    }
    if (notifyListeners) _notifyUpdated(generation);
  }

  ({WalStatus status, bool held}) _newTailDisposition(
    WalFrame first,
    bool retainUnconfirmed,
    bool fullySent,
    bool phoneOnly,
  ) {
    if (!fullySent) return (status: WalStatus.miss, held: false);
    final preferences = SharedPreferencesUtil();
    if (!retainUnconfirmed || _keepsLiveSafetyCopy || preferences.unlimitedLocalStorageEnabled) {
      return (status: WalStatus.synced, held: false);
    }
    // A socket send does not confirm custody. For ordinary pendant capture,
    // use the existing pending queue and let a server receipt settle the copy.
    final automatic = _isPendantFrame(first) && !phoneOnly;
    return (status: WalStatus.miss, held: !automatic);
  }

  ({int? start, int? end, int? ringId, int? epoch}) _liveEvidenceFor(
    List<WalFrame> frames,
  ) =>
      stableLiveWalEvidence(frames, _deviceId, _custody);

  void _removeFrameIndices(List<int> indices) {
    for (var i = indices.length - 1; i >= 0; i--) {
      _frames.removeAt(indices[i]);
      _frameSynced.removeAt(indices[i]);
    }
  }

  Future<void> _drainPendantTail(
    int generation, {
    bool retainUnconfirmed = false,
  }) =>
      _enqueueBuffer(() async {
        if (_sealPendantTail(generation, retainUnconfirmed: retainUnconfirmed)) await _flush(generation);
      });

  /// The phone-mic twin of the pendant 10-second drain: a process death must
  /// never leave more than one drain interval of live frames un-stored, so the
  /// whole buffer is finalized and flushed on the same cadence the pendant
  /// ring uses (and that [checkpointWatchAudio] uses on demand).
  Future<void> _drainPhoneTail(int generation) => _enqueueBuffer(() async {
        if (!_isCurrent(generation) || _deviceId != 'phone-mic' || _frames.isEmpty) return;
        try {
          await _finalizeCurrentSession(generation);
          await _flush(generation);
        } on FileSystemException {
          if (_isCurrent(generation)) _pendantBlockedByStorage = true;
          rethrow;
        }
      });

  /// Move the complete pendant tail into WAL custody before any I/O yields.
  bool _sealPendantTail(int generation, {bool retainUnconfirmed = false}) {
    if (!_isCurrent(generation)) return false;
    final indices = <int>[];
    for (var i = 0; i < _frames.length; i++) {
      if (_isPendantFrame(_frames[i])) indices.add(i);
    }
    if (indices.isEmpty) return false;
    final frames = indices.map((i) => _frames[i]).toList();
    final synced = indices.map((i) => _frameSynced[i]).toList();

    var shouldStore = retainUnconfirmed || SharedPreferencesUtil().unlimitedLocalStorageEnabled;
    if (!shouldStore) shouldStore = synced.any((s) => !s);
    if (!shouldStore) {
      _keepPlaybackCopy(
        frames,
        endSeconds: _now().millisecondsSinceEpoch ~/ 1000,
      );
      _removeFrameIndices(indices);
      return false;
    }
    final syncedOffset = syncedPrefixCount(synced);

    final frameCount = frames.length;
    final now = _now();
    var timerEnd = now.millisecondsSinceEpoch ~/ 1000;
    var timerStart = timerEnd - frameCount ~/ _framesPerSecond;
    final evidence = stableCaptureEvidence(frames);
    final live = _liveEvidenceFor(frames);

    if (partitionsEvidenceRuns(true, _codec, frames)) {
      _storeSelectedRuns(
        frames,
        synced,
        captureSelectionStartSeconds(now, frameCount, _framesPerSecond),
        generation,
        extendMemWal: false,
        legacySelectionTimerStart: timerStart,
        retainUnconfirmed: retainUnconfirmed,
      );
    } else {
      final tail = _newTailDisposition(
        frames.first,
        retainUnconfirmed,
        syncedOffset == frameCount,
        _pendingPhoneOnly,
      );
      final wal = Wal(
        codec: _codec,
        timerStart: timerStart,
        data: frames.map((f) => f.payload).toList(),
        storage: WalStorage.mem,
        onDeviceOnly: _pendingPhoneOnly,
        capturedOnDeviceOnly: _pendingPhoneOnly,
        holdForUser: tail.held,
        status: tail.status,
        device: _deviceId ?? "omi",
        deviceModel: _deviceModel ?? "Omi",
        deviceType: _bufferDeviceType,
        seconds: frameCount ~/ _framesPerSecond,
        totalFrames: frameCount,
        syncedFrameOffset: syncedOffset,
        ownerUid: _bufferOwner,
        captureRoot: evidence.root,
        sourceFrameStart: evidence.start,
        sourceClockEpoch: evidence.epoch,
        geolocation: _copyGeolocation(_sessionGeolocation),
        recordingSessionId: _activeRecordingSessionId,
        parkedWithoutSession: _parkedWithoutSession,
        liveRingId: live.ringId,
        liveOrdinalStart: live.start,
        liveOrdinalEnd: live.end,
      );
      wal.liveConnectionEpoch = live.epoch;
      _wals.add(wal);
    }
    _removeFrameIndices(indices);
    _notifyUpdated(generation);
    return true;
  }

  Future<String> _uniqueStorageFileName(Wal wal, {String? writeId}) async {
    final claimable = captureEvidenceWalClaimable(wal);
    final planned = wal.filePath;
    final name = claimable && planned != null && planned.isNotEmpty ? _walBasename(planned) : wal.getFileName();
    if (writeId != null) return LiveWalReceipt.uniqueName(name, writeId);
    for (;;) {
      // Receiptless live files still need a census-visible marker. Otherwise a
      // crash between audio flush and index commit leaves an ordinary filename
      // that a later account could adopt through the legacy owner heuristic.
      final candidate = LiveWalReceipt.uniqueName(name, LiveWalReceipt.newId());
      if (!_fileReferencedByOtherWal(wal, candidate) && !await _localFileExistsByName(candidate)) {
        return candidate;
      }
    }
  }

  Future<bool> _localFileExistsByName(String fileName) async {
    final path = await Wal.getFilePath(fileName);
    if (path == null) return false;
    return File(path).exists();
  }

  Future _flush(
    int generation, {
    void Function(String stage)? onIndexSave,
  }) async {
    _backlogTelemetry.flushPendantDrops();
    Logger.debug("_flushing");
    int flushedCount = 0;
    final durableWals = <Wal>[];
    _pendingRetiredMicrophone.removeWhere((w) => w.data.isEmpty || !_isTrackedWal(w));
    final wals = [..._wals, ..._pendingRetiredMicrophone.where((w) => !_wals.contains(w))];
    for (var i = 0; i < wals.length; i++) {
      final wal = wals[i];

      if (wal.storage == WalStorage.mem) {
        if (!_pendingRetiredMicrophone.contains(wal) &&
            wal.status == WalStatus.miss &&
            !wal.holdForUser &&
            !wal.onDeviceOnly &&
            wal.totalFrames > 0 &&
            wal.syncedFrameOffset == wal.totalFrames) {
          // Ordinary live tails use the same raw consent checks as recovered
          // audio. Malformed settings must not turn into automatic permission.
          try {
            wal.holdForUser = _cloudUploadNeedsHold(
              await SharedPreferences.getInstance(),
            );
          } catch (_) {
            wal.holdForUser = true;
          }
          if (!_isCurrent(generation)) return;
        }
        // A policy edge may share a partially filled chunk with previously sent
        // frames. Conservatively retain the whole chunk; never upload its local tail.
        // Custody was latched when these frames were captured.
        final owner = wal.ownerUid;
        final writeId = LiveWalReceipt.writeEnabled && owner != null && owner.isNotEmpty && owner != 'legacy'
            ? LiveWalReceipt.newId()
            : null;
        final data = _isPendantWal(wal) ? encodeWalFrames(wal.data) : encodeLegacyWalFrames(wal.data);
        final retryReceiptlessName = _receiptlessDirectorySyncPending[wal.id];
        var retryReceiptlessFile = false;
        if (retryReceiptlessName != null) {
          final retryPath = await Wal.getFilePath(retryReceiptlessName);
          if (retryPath != null) {
            final retryFile = File(retryPath);
            try {
              retryReceiptlessFile = await retryFile.exists() &&
                  sha256.convert(await retryFile.readAsBytes()).toString() == sha256.convert(data).toString();
            } on FileSystemException {
              retryReceiptlessFile = false;
            }
          }
          if (!retryReceiptlessFile) _receiptlessDirectorySyncPending.remove(wal.id);
        }
        final fileName =
            retryReceiptlessFile ? retryReceiptlessName! : await _uniqueStorageFileName(wal, writeId: writeId);
        String? filePath = await Wal.getFilePath(fileName);
        if (filePath == null) {
          DebugLogManager.logError(
            'LocalWalSync flush error: Flush failed: cannot get file path',
            null,
            null,
            {'walId': wal.id, 'timerStart': wal.timerStart},
          );
          throw Exception('Flushing to storage failed. Cannot get file path.');
        }

        if (!await _checkStorageAdmission(
          recording: wal,
          bytes: data.length,
          admittedGeneration: generation,
          failClosedOnUnknownSpace: false,
        )) {
          if (_isPendantWal(wal)) {
            _pendantBlockedByStorage = true;
            _setPendantStorageBackpressure(true);
          }
          break;
        }
        final file = File(filePath);
        if (writeId != null && !retryReceiptlessFile) _liveWalWrites.add(fileName);
        var receiptlessWrite = retryReceiptlessFile || writeId == null;
        var directorySyncFailureReported = false;
        void reportDirectorySyncFailure(Object error) {
          final syncFailure = switch (error) {
            LiveWalDirectorySyncException failure => failure,
            LiveWalReceiptPublicationException failure => failure.directorySyncFailure,
            _ => null,
          };
          if (syncFailure == null || !_isCurrent(generation)) return;
          final circuitTrip = LiveWalReceipt.consumeDirectorySyncCircuitTrip();
          if (!directorySyncFailureReported && (syncFailure.reportFailure || circuitTrip)) {
            _emitLiveWalReceipt(WalWriteReceiptResult.directorySyncFailed);
            directorySyncFailureReported = true;
          }
        }

        try {
          if (WalSourcePositions.enabled && wal.liveRingId != null) {
            wal.ringPosition = _custody
                .sourceMarks(
                  wal.device,
                  wal.liveConnectionEpoch,
                  wal.liveRingId,
                )
                ?.forWal(
                  wal.captureRoot,
                  wal.sourceClockEpoch,
                  wal.sourceFrameStart,
                  wal.totalFrames,
                  wal.liveRingId!,
                );
          }
          String? digest;
          if (retryReceiptlessFile) {
            // The prior write completed, but its parent barrier failed. Keep
            // the exact file and retry only the barrier before index admission.
            await LiveWalReceipt.syncAudioParentDirectory(file);
            _receiptlessDirectorySyncPending.remove(wal.id);
          } else if (writeId != null) {
            // Exclusive creation keeps a failed receipt from falling through
            // to an overwrite. Use the reserved name even without a receipt:
            // the index may still commit, and an interrupted write cannot
            // fall through to heuristic ownership under a different account.
            await file.create(exclusive: true);
            try {
              digest = await LiveWalReceipt.prepare(file, wal, writeId, data);
            } catch (error) {
              if (_isCurrent(generation)) _emitLiveWalReceipt(WalWriteReceiptResult.publishFailed);
              reportDirectorySyncFailure(error);
              // The exclusively reserved managed name and owner-stamped index
              // row preserve custody when the sidecar channel is unavailable.
              // Never overwrite audio protected by a sidecar left from an
              // ambiguous publication failure. The audio fallback is admitted
              // only after its own parent-directory barrier succeeds.
              if (await LiveWalReceipt.hasPendingReceipt(file)) {
                // prepare() has not written audio yet. If an ambiguous sidecar
                // survived cleanup, remove this empty exclusive reservation
                // before leaving the WAL in memory for a later retry.
                try {
                  if (await file.length() == 0) {
                    await withNativeBatchFileLocks([file], () async {
                      await file.delete();
                      await LiveWalReceipt.syncAudioParentDirectory(file);
                    });
                  }
                } catch (cleanupError) {
                  reportDirectorySyncFailure(cleanupError);
                }
                rethrow;
              }
              receiptlessWrite = true;
              await LiveWalReceipt.writeReceiptlessAudio(file, data);
            }
          }
          if (writeId == null) {
            await LiveWalReceipt.writeReceiptlessAudio(file, data);
          } else if (digest != null) {
            try {
              await LiveWalReceipt.writeAudio(file, data);
            } catch (error, stackTrace) {
              var completeAndFlushed = false;
              if (owner != null) {
                final binding = (id: writeId, owner: owner, digest: digest);
                try {
                  if (await LiveWalReceipt.matchesPublishedAudio(
                    file,
                    data.length,
                    digest,
                  )) {
                    // A write can report a late close/flush error after all
                    // bytes landed. Verify the receipt digest, then retry the
                    // file barrier before admitting it to the index.
                    await LiveWalReceipt.flushAudio(file);
                    completeAndFlushed = true;
                  } else {
                    await LiveWalReceipt.retireIncompleteAudioWrite(
                      file,
                      binding,
                    );
                  }
                } catch (recoveryError) {
                  reportDirectorySyncFailure(recoveryError);
                  Logger.debug(
                    'LocalWalSync: failed audio write cleanup deferred for ${wal.id}: $recoveryError',
                  );
                }
              }
              if (!completeAndFlushed) Error.throwWithStackTrace(error, stackTrace);
            }
          }
          if (!retryReceiptlessFile) PhoneWorkCounters.walWritten += data.length;
          wal.fileSha256 =
              digest ?? (wal.liveRingId == null && wal.micSampleStart == null ? null : sha256.convert(data).toString());
          wal.liveFileWriteId = digest == null ? null : writeId;
          if (wal.liveRingId != null) wal.liveDeviceId = wal.device;
          wal.filePath = fileName;
          wal.storage = WalStorage.disk;
          final proofId = writeId ?? LiveWalReceipt.managedId(fileName);
          if (proofId != null && owner != null && owner.isNotEmpty && owner != 'legacy') {
            final proofDigest = digest ?? sha256.convert(data).toString();
            LiveWalReceipt.rememberWriterProof(wal, fileName, data.length, (
              id: proofId,
              owner: owner,
              digest: proofDigest,
            ));
          }
        } catch (e) {
          if (_isCurrent(generation) && receiptlessWrite && e is LiveWalDirectorySyncException) {
            try {
              if (await file.exists() &&
                  sha256.convert(await file.readAsBytes()).toString() == sha256.convert(data).toString()) {
                _receiptlessDirectorySyncPending[wal.id] = fileName;
              }
            } on FileSystemException {
              // Keep the WAL in memory; do not claim or delete uncertain bytes.
            }
          }
          reportDirectorySyncFailure(e);
          Logger.debug('LocalWalSync: flush write failed for ${wal.id}: $e');
          _releaseAdmission(data.length);
          if (_isPendantWal(wal)) {
            _pendantBlockedByStorage = true;
            _setPendantStorageBackpressure(true);
          }
          break;
        } finally {
          if (writeId != null) _liveWalWrites.remove(fileName);
        }
        _consumeAdmission(data.length);
        if (wal.liveRingId != null && wal.liveOrdinalStart != null) {
          _liveProofPendingWalIds.add(_durableKey(wal));
        }

        Logger.debug("_flush file ${wal.filePath}");
        flushedCount++;
        durableWals.add(wal);
      } else if (wal.storage == WalStorage.disk && wal.data.isNotEmpty) {
        // An earlier flush fsynced these bytes while index admission failed.
        // Release their RAM copy only after a later index save succeeds.
        durableWals.add(wal);
      }
    }

    if (flushedCount > 0) {
      DebugLogManager.logInfo('Flushed WALs from memory to disk', {
        'count': flushedCount,
      });
    }

    // Never rescan the whole backlog every flush: see _persistFlushedCaptureCommits.
    await _persistFlushedCaptureCommits(generation, durableWals);
    await _evaluateRetentionPressure();
    onIndexSave?.call('index_save_started');
    final indexSaved = await _saveWalsToFile(generation);
    onIndexSave?.call('index_save_finished');
    final hasPendingPendantStorageWrites = _memWals().any(_isPendantWal);
    if (indexSaved && _pendantBlockedByStorage && !hasPendingPendantStorageWrites) {
      _pendantBlockedByStorage = false;
      _setPendantStorageBackpressure(false);
    }

    if (indexSaved) {
      for (final wal in durableWals) {
        // Recorded before the in-memory copy is released; observational only.
        if (_isCurrent(generation)) {
          _observePendantWals([wal], persisted: true);
          for (final payload in wal.data) {
            _durableFlushGeneration[payload] = generation;
          }
        }
        if (wal.deviceType == DeviceType.appleWatch && wal.ownerUid != null && _isCurrent(generation)) {
          try {
            await watchCoverage.record(
              wal.ownerUid!,
              wal.timerStart.toDouble(),
              wal.timerStart + wal.totalFrames * wal.frameSize / wal.sampleRate,
              serverReachable: watchWalConfirmedForDedupe(wal),
            );
          } catch (e) {
            Logger.debug('Watch coverage journal unavailable: $e');
          }
        }
        wal.data = [];
        _pendingRetiredMicrophone.remove(wal);
      }
      for (final wal in _liveProofPendingWalIds.isEmpty ? const <Wal>[] : List<Wal>.from(_wals)) {
        if (!_liveProofPendingWalIds.contains(_durableKey(wal))) continue;
        await _reportDurableLiveWal(wal, generation);
        _liveProofPendingWalIds.remove(_durableKey(wal));
      }
      if (_isCurrent(generation)) {
        if (durableWals.any((wal) => wal.holdForUser)) heldRevision.value++;
        if (durableWals.any(
          (wal) => wal.totalFrames > 0 && wal.syncedFrameOffset == wal.totalFrames && isAutoUploadEligible(wal),
        )) {
          unawaited(
            RecordingTransferCoordinator.instance.wake(
              WakeTrigger.liveTailDurable,
            ),
          );
        }
      }
    }
  }

  Future<void> _reportDurableBatchWal(Wal wal, int generation) async {
    if (!batchRingProofEnabled || wal.batchLiveSession == null || !_isCurrent(generation)) return;
    await _custody.recordDurableBatchWal(wal);
    if (!_isCurrent(generation)) return;
    final device = wal.liveDeviceId;
    if (device == null || wal.liveRingId != _custody.currentRingId(device)) return;
    final epoch = _custody.latestEpoch(device);
    if (epoch != null) await _maybeAdvanceCustody(device, epoch, wal.liveRingId);
  }

  Future<void> _reportDurableLiveWal(Wal wal, int generation) async {
    final ringId = wal.liveRingId;
    final start = wal.liveOrdinalStart;
    final end = wal.liveOrdinalEnd;
    final epoch = wal.liveConnectionEpoch;
    final deviceId = wal.device;
    if (ringId == null || start == null || end == null || epoch == null) return;
    if (!_isCurrent(generation)) return;
    final fileName = wal.filePath ?? wal.getFileName();
    var fileBytes = 0;
    try {
      final path = await Wal.getFilePath(fileName);
      if (path != null) fileBytes = await File(path).length();
    } catch (_) {}
    await _custody.recordDurableLiveFrames(
      deviceId,
      epoch,
      start,
      end,
      CustodyWalRef(
        fileName: fileName,
        bytes: fileBytes,
        frames: wal.totalFrames,
        liveRingId: ringId,
        liveOrdinalStart: start,
        liveOrdinalEnd: end,
        ownerUid: wal.ownerUid,
        liveDeviceId: deviceId,
        fileSha256: wal.fileSha256,
      ),
    );
    DebugLogManager.logEvent('pendant_custody', {
      'action': 'live_durable',
      'device': deviceId,
      'ring_id': ringId,
      'ordinal_start': start,
      'ordinal_end': end,
      'file_bytes': fileBytes,
    });
    RingCustodyDiagnostics.shared.route(
      deviceId,
      RingCaptureRoute.ordinaryWal,
      frames: wal.totalFrames,
      proofPublished: true,
    );
    await _maybeAdvanceCustody(deviceId, epoch, ringId);
  }

  Future<void> _maybeAdvanceCustody(
    String deviceId,
    int epoch,
    int? proofRingId,
  ) async {
    final generation = _sessionGeneration;
    final owner = _currentWalOwnerUid();
    bool current() => _isCurrent(generation) && owner == _currentWalOwnerUid();
    final target = await _custody.validatedAdvanceTarget(
      deviceId,
      epoch,
      proofRingId,
    );
    if (target == null || !current()) return;
    DeviceConnection? connection;
    try {
      connection =
          await (_connectionResolver?.call(deviceId) ?? ServiceManager.instance().device.ensureConnection(deviceId));
    } catch (e) {
      Logger.debug('LocalWalSync: custody advance skipped, no connection: $e');
      return;
    }
    if (connection == null || !current()) return;
    if (connection.ringCustodyEpoch != epoch) return;
    final ack = await connection.advanceRingCustody(
      target,
      expectedEpoch: epoch,
      expectedRingId: proofRingId,
    );
    if (ack == null) return;
    if (ack.isOk) {
      await _custody.markAdvanced(deviceId, epoch, target);
      DebugLogManager.logEvent('pendant_custody', {
        'action': 'live_advance',
        'device': deviceId,
        'ring_id': proofRingId,
        'seq': target,
      });
      return;
    }
    if (ack.isSeqOutOfRange) {
      final info = await connection.getRingInfo();
      if (connection.ringCustodyEpoch != epoch || info == null) return;
      _custody.noteInfo(deviceId, epoch, info);
      if ((proofRingId == null || info.ringId == proofRingId) && target <= info.readSeq) {
        await _custody.markAdvanced(deviceId, epoch, target);
      }
      return;
    }
    if (ack.isRingIdMismatch) {
      _custody.noteMismatch(deviceId, epoch);
      DebugLogManager.logWarning(
        'pendant_custody ring_id mismatch; refusing release',
        {
          'action': 'advance_mismatch',
          'device': deviceId,
          'ring_id': proofRingId,
        },
      );
    }
  }

  // Foreign-owner audio is another account's: it never counts as this account's pressure.
  // Pending means not yet acknowledged by the backend — exactly status !=
  // synced. A synced status is set only by backend acknowledgement (job
  // resolution, upload fast-path, capture-committed receipt, transcript
  // coverage) or by delivery of every frame over a connected socket. A synced
  // WAL with syncedAt == 0 (a transport-only streamed copy, or a record synced
  // before the field existed) is acknowledged but of unknown age: unknown age
  // protects deletion — _removeExpiredSyncedCopies never touches syncedAt == 0
  // — and must not manufacture retention pressure.
  int get _pendingDiskWalCount => _retiredWals.where(_isPendingDisk).length + _wals.where(_isPendingDisk).length;
  static bool _isPendingDisk(Wal w) => w.storage == WalStorage.disk && w.status != WalStatus.synced;

  /// Surfaces the bounded-retention pressure once per cap-engagement event.
  /// Pending (unsynced) copies are never evicted and admission is not refused
  /// for count; only the disk reserve refuses new audio.
  ///
  /// Synced WALs are excluded because their lifecycle is governed by the
  /// user's local-storage preference; this policy specifically bounds audio
  /// retained because the backend has not acknowledged it.
  Future<int> _evaluateRetentionPressure() async {
    final retained = _pendingDiskWalCount;
    if (retained < maxRetainedCaptureWalCount) {
      if (_retentionRisk?.reason == 'count_cap') _retentionRisk = null;
      return 0;
    }
    if (_retentionRisk == null) {
      _admissionBlockedCount = 0;
      _retentionRisk = WalRetentionRisk(
        engagedAt: _now(),
        retainedCount: retained,
        blockedCount: 0,
        reason: 'count_cap',
      );
      // Once per episode, as documented above: the flush timer re-evaluates
      // every few seconds while the cap stays engaged, and per-block counts
      // already arrive with wal_admission_blocked.
      DebugLogManager.logEvent('wal_admission_pressure', {
        'policy': 'admission_count_cap',
        'cap': maxRetainedCaptureWalCount,
        'retained_count': retained,
        'blocked_count': _admissionBlockedCount,
      });
    }
    return retained - maxRetainedCaptureWalCount;
  }

  int _admissionBlockedCount = 0;

  @override
  Future<bool> ensureStorageAdmission({
    required int bytes,
    required int admittedGeneration,
  }) =>
      _checkStorageAdmission(
        bytes: bytes,
        admittedGeneration: admittedGeneration,
        failClosedOnUnknownSpace: true,
      );

  Future<void> _admissionQueue = Future.value();
  final List<int> _admissionReservations = [];
  final Map<Object, int> _spoolReservations = {};

  @override
  Future<void Function()?> reserveStorageSpool(int bytes, {required int admittedGeneration}) async {
    final reservation = Object();
    if (!await _enqueueAdmission(() => _checkStorageAdmissionLocked(
          bytes: bytes,
          admittedGeneration: admittedGeneration,
          failClosedOnUnknownSpace: true,
          spoolReservation: reservation,
        ))) {
      return null;
    }
    return () => _spoolReservations.remove(reservation);
  }

  Future<T> _enqueueAdmission<T>(Future<T> Function() op) {
    final prev = _admissionQueue;
    final completer = Completer<T>();
    _admissionQueue = prev.then((_) async {
      try {
        completer.complete(await op());
      } catch (e, st) {
        completer.completeError(e, st);
      }
    });
    return completer.future;
  }

  void _consumeAdmission(int bytes) {
    final i = _admissionReservations.indexOf(bytes);
    if (i >= 0) _admissionReservations.removeAt(i);
  }

  Future<int?> _walFileLength(Wal wal) async {
    final name = wal.filePath;
    if (name == null) return null;
    try {
      final path = await Wal.getFilePath(name);
      if (path == null) return null;
      return File(path).length();
    } catch (_) {
      return null;
    }
  }

  void _releaseAdmission(int bytes) => _consumeAdmission(bytes);

  @override
  void releaseStorageAdmission(int bytes) => _releaseAdmission(bytes);

  Future<bool> _checkStorageAdmission({
    Wal? recording,
    required int bytes,
    required int admittedGeneration,
    required bool failClosedOnUnknownSpace,
  }) {
    return _enqueueAdmission(
      () => _checkStorageAdmissionLocked(
        recording: recording,
        bytes: bytes,
        admittedGeneration: admittedGeneration,
        failClosedOnUnknownSpace: failClosedOnUnknownSpace,
      ),
    );
  }

  @override
  Future<bool> hasDurableWal(Wal wal, {required int admittedGeneration}) async {
    if (!_isCurrent(admittedGeneration)) return false;
    if (!_isTrackedWal(wal) || wal.storage != WalStorage.disk) return false;
    if (!_confirmedDurableWalKeys.contains(_durableKey(wal))) return false;
    return _localFileExists(wal);
  }

  /// Auto-remove preference sweep: deletes phone-local copies of synced
  /// recordings whose [Wal.syncedAt] is older than the retention window.
  /// Cloud storage keeps the data — the server ack is what makes the local
  /// copy redundant. A copy released by its transcript alone has no such ack
  /// and is excluded from every sweep.
  /// Never remove copies with unknown sync time (syncedAt == 0), including legacy records
  /// and live streams with only a socket send. Once synced, they no longer count toward
  /// [_pendingDiskWalCount], which tracks acknowledgement regardless of age.
  ///
  /// Best-effort and quiet: a record whose file delete fails stays for the
  /// next hook. Returns the number of local copies removed.
  @visibleForTesting
  Future<int> enforceSyncedCopyRetentionForTesting() => _removeExpiredSyncedCopies();

  @visibleForTesting
  Future<int>? get retentionSweepInFlightForTesting => _retentionSweepInFlight;

  @override
  Future<int> applySyncedCopyRetention() => _removeExpiredSyncedCopies();

  /// Files the conversation player is reading: retention leaves them until released. A user delete
  /// or account purge still removes them (and the player falls back or stops).
  final Map<String, int> _playbackLeases = {};

  void leasePlayback(Iterable<String> walIds) {
    for (final id in walIds) {
      _playbackLeases.update(id, (n) => n + 1, ifAbsent: () => 1);
    }
  }

  void releasePlayback(Iterable<String> walIds) {
    for (final id in walIds) {
      final n = (_playbackLeases[id] ?? 0) - 1;
      if (n <= 0) {
        _playbackLeases.remove(id);
      } else {
        _playbackLeases[id] = n;
      }
    }
  }

  Future<int>? _recentRetentionInFlight;
  Future<int>? _legacyRetentionInFlight;
  Future<int>? _existingRetentionInFlight;
  int _existingRetentionPasses = 0;
  bool _lowDiskRelief = false;
  DateTime? _lastLowDiskRetentionAt;

  /// The 7-day / 2 GB policy (new installs; [LocalAudioRetention]). One pass at a time.
  Future<int> _applyRecentAudioRetention() => _recentRetentionInFlight ??= () async {
        try {
          return await _runRecentAudioRetention();
        } finally {
          _recentRetentionInFlight = null;
        }
      }();

  // Before the phone kept its settings, signing out restored 30 days from confirmation.
  // Intersect that protection with the chosen policy after selection, never substitute another file.
  bool _pastSignOutWindow(Wal wal, int now) {
    if (wal.playbackCopy) return true;
    final prefs = SharedPreferencesUtil();
    if (!prefs.observeRecordingTime(now) ||
        prefs.recordingBoundaryPending ||
        wal.timerStart > now ||
        wal.syncedAt > now ||
        wal.uploadedAt > now) {
      return false;
    }
    final boundary = prefs.recordingsAtSignOut;
    return boundary == 0 ||
        wal.timerStart > boundary ||
        (wal.syncedAt <= now - 30 * Duration.secondsPerDay &&
            !LocalAudioRetention.speechAgeProtected(wal, now) &&
            !LocalAudioRetention.keepsUploadWindow(wal, now, null));
  }

  Future<int> _runRecentAudioRetention() async {
    final generation = _sessionGeneration;
    final revision = RetentionPermit.revision;
    bool currentPolicy() => revision == RetentionPermit.revision && !_retentionV2Off;
    Object? payload;
    try {
      payload = await (_retentionPayloadOverride?.call() ??
          AnalyticsManager().getFeatureFlagPayload(LocalAudioRetention.remoteFlag).timeout(const Duration(seconds: 2)));
    } catch (_) {
      payload = null; // Unknown tuning keeps the compiled defaults.
    }
    if (!_isCurrent(generation) || !currentPolicy()) return 0;
    final policy = LocalAudioRetention.fromPayload(payload);
    // Cold history is retained audio too: read every row the policy could delete.
    if (_coldBefore != null) {
      await _hydrateRetentionCandidates();
      if (!_isCurrent(generation)) return 0;
    }
    // All three durable buckets share the phone's storage, as in the legacy sweep. One pass over
    // the rows; no per-row I/O unless the cap or low disk is actually in play.
    final rows = [
      ..._retiredWals,
      ..._foreignWals,
      ..._wals,
    ];
    final nowSeconds = currentEpochSeconds;
    // Even an older copy on hold must not redirect pressure to a fresh confirmation.
    final hasOlder = rows.any((wal) =>
        wal.storage == WalStorage.disk &&
        !wal.playbackCopy &&
        !wal.audioReclaimed &&
        wal.syncedAt > 0 &&
        wal.syncedAt <= nowSeconds - LocalAudioRetention.confirmationGraceSeconds);
    rows.retainWhere(LocalAudioRetention.deletable);
    if (rows.isEmpty) return 0;
    final free = await _freeDiskBytes();
    if (!_isCurrent(generation)) return 0;
    rows.removeWhere((wal) => LocalAudioRetention.keepsUploadWindow(wal, nowSeconds, free));
    final cutoff = nowSeconds - policy.days * Duration.secondsPerDay;
    final keptByAge = rows
        .where((wal) => wal.timerStart + wal.seconds > cutoff || LocalAudioRetention.ageProtected(wal, nowSeconds))
        .toList();
    final estimatedKept = keptByAge.fold<int>(
      0,
      (total, wal) => total + LocalAudioRetention.estimatedBytes(wal),
    );
    final lowDisk = policy.lowDiskEnabled && _recordingDeficit(free) > 0;
    final sizes = HashMap<Wal, int>.identity();
    if (estimatedKept > policy.capBytes * 0.8 || lowDisk) {
      // Use real sizes for recent and speech-protected audio when approaching a storage limit.
      sizes.addAll(await _probeCopies(keptByAge, generation));
      if (!_isCurrent(generation)) return 0;
    }
    int sizeOf(Wal wal) => sizes[wal] ?? LocalAudioRetention.estimatedBytes(wal);
    final doomed = policy
        .select(
          rows,
          nowSeconds: nowSeconds,
          sizeOf: sizeOf,
          freeBytes: lowDisk ? free : null,
          protectedIds: _playbackLeases.keys.toSet(),
        )
        .where((wal) => _pastSignOutWindow(wal, nowSeconds))
        .where((wal) =>
            !hasOlder || wal.playbackCopy || wal.syncedAt <= nowSeconds - LocalAudioRetention.confirmationGraceSeconds)
        .toList();
    if (doomed.isEmpty) {
      _reportSpeechRetention(rows, 'recent_audio', 0, sizeOf);
      return 0;
    }
    final protectedAtSelection = HashSet<Wal>.identity()
      ..addAll(doomed.where((wal) => LocalAudioRetention.speechAgeProtected(wal, nowSeconds)));
    final ageRemovals = HashSet<Wal>.identity()..addAll(doomed.where((wal) => policy.expiresByAge(wal, nowSeconds)));
    bool early(Wal wal) =>
        !wal.playbackCopy &&
        (!ageRemovals.contains(wal) || LocalAudioRetention.keepsUploadWindow(wal, nowSeconds, null));
    final pending = _refusedRecordingWrite;
    await _limitEarlyRemoval(doomed, early, generation);
    if (!_isCurrent(generation) || doomed.isEmpty) return 0;
    var flaggedEarlyAgeRemovals = 0;
    final result = await _deleteRetainedBatch(
      doomed,
      generation,
      currentPolicy: currentPolicy,
      stillDeletable: (wal) =>
          _pastSignOutWindow(wal, currentEpochSeconds) &&
          (!early(wal) || _stillRecording(pending)) &&
          LocalAudioRetention.deletable(wal) &&
          !_playbackLeases.containsKey(wal.id) &&
          (!LocalAudioRetention.speechAgeProtected(wal, nowSeconds) || protectedAtSelection.contains(wal)) &&
          (!ageRemovals.contains(wal) || policy.expiresByAge(wal, nowSeconds)),
      sizeOf: sizeOf,
      onRemoved: (wal) {
        if (ageRemovals.contains(wal) && LocalAudioRetention.speechAgeProtected(wal, nowSeconds)) {
          flaggedEarlyAgeRemovals++;
        }
      },
    );
    _reportSpeechRetention(rows, 'recent_audio', flaggedEarlyAgeRemovals, sizeOf);
    if (result.removed == 0) return 0;
    DebugLogManager.logEvent('wal_synced_copy_autoremove', {
      'policy': 'recent_audio',
      'days': policy.days,
      'cap_bytes': policy.capBytes,
      'removed': result.removed,
      'removed_bytes': result.bytes,
    });
    return result.removed;
  }

  /// Deletes retained recordings in one pass: one reference count, one list rebuild, one index
  /// save. Each row is re-checked with [stillDeletable] at delete time. A file another row still
  /// names is kept, and the last row naming it unlinks it; a file already gone counts as deleted.
  Future<({int removed, int bytes})> _deleteRetainedBatch(
    List<Wal> doomed,
    int generation, {
    required bool Function(Wal wal) stillDeletable,
    bool Function()? currentPolicy,
    int Function(Wal wal)? sizeOf,
    void Function(Wal wal)? onRemoved,
  }) async {
    String nameOf(Wal wal) => walStoredFileKey(wal.fileBasename);
    final documents = (await getApplicationDocumentsDirectory()).path;
    if (!_isCurrent(generation)) return (removed: 0, bytes: 0);
    await _refreshWatchCoverageFor(doomed);
    if (!_isCurrent(generation)) return (removed: 0, bytes: 0);
    if (_useSqliteWorker) {
      final removed = await _cleanupRows(doomed, generation, eligible: stillDeletable, currentPolicy: currentPolicy);
      if (removed.isEmpty) return (removed: 0, bytes: 0);
      if (onRemoved != null) removed.forEach(onRemoved);
      final bytes = removed.fold<int>(0, (total, wal) => total + (sizeOf?.call(wal) ?? 0));
      await _saveWalsToFile(_sessionGeneration);
      _notifyUpdated(generation);
      return (removed: removed.length, bytes: bytes);
    }
    final names = doomed.map(nameOf).toSet();
    final gone = HashSet<Wal>.identity();
    var bytes = 0;
    var references = <String, int>{};
    Object? countedAt;
    // O(1) membership through the tracked lists' identity maps; `_isTrackedWal` scans.
    bool inList(List<Wal> list, Wal wal) =>
        list is WalTrackedList ? list.containsIdentity(wal) : list.any((w) => identical(w, wal));
    bool tracked(Wal wal) => inList(_wals, wal) || inList(_retiredWals, wal) || inList(_foreignWals, wal);
    void claim(Wal wal, String name) {
      references.update(name, (n) => n - 1, ifAbsent: () => 0);
      gone.add(wal);
      bytes += sizeOf?.call(wal) ?? 0;
    }

    /// Unlinks the row's file, or only retires its live-write receipt when another row still names
    /// the file. True when the row may go.
    Future<bool> release(Wal wal, {required bool shared}) async {
      final filePath = wal.filePath;
      if (filePath == null || filePath.isEmpty) return true;
      final fullPath = wal.playbackCopy
          ? await (_playbackCopyPathOverride ?? Wal.getFilePath)(filePath)
          : '$documents/${wal.fileBasename}';
      if (fullPath == null) return false;
      final file = File(fullPath);
      if (shared) {
        try {
          return wal.liveFileWriteId == null || await LiveWalReceipt.retireForSharedDeletion(file, wal);
        } catch (e) {
          // A malformed receipt keeps this row and its file; the pass goes on.
          Logger.debug('Retention receipt retire failed for ${wal.id}: $e');
          return false;
        }
      }
      final stamp = wal.playbackCopy ? null : await _verifiedCopy(file, wal);
      if (!wal.playbackCopy && stamp == null) return false;
      // After the last await: the counts hold only at their revision, and a lease may be new.
      if (_referenceRevision != countedAt || !stillDeletable(wal) || currentPolicy?.call() == false) return false;
      if (!wal.playbackCopy && SharedPreferencesUtil().unlimitedLocalStorageEnabled) return false;
      // Absence permits forgetting the old row, never unlinking a file that has since taken its name.
      if (stamp?.type == FileSystemEntityType.notFound) return true;
      try {
        await withNativeBatchFileLocks([file], () async {
          await file.delete();
          if (wal.liveFileWriteId != null) await LiveWalReceipt.retireAfterFileDeletion(file, wal);
        });
      } on PathNotFoundException {
        return true; // Already gone. Any later sidecar may belong to a replacement.
      } catch (e) {
        Logger.debug('Retention delete failed: $e');
        return false;
      }
      if (wal.fileBasename.contains('omibatch')) {
        final sidecar = File(nativeBatchGeolocationSidecarPath(fullPath));
        try {
          final owner = File('$fullPath.owner.json');
          if (await owner.exists()) await owner.delete();
          if (await sidecar.exists()) await sidecar.delete();
        } catch (_) {}
      }
      return true;
    }

    // Rows naming each doomed file, cold and warm, at one [_referenceRevision]: the cold read, then
    // the warm rows with no await in between. Unknown is not zero. A change to what the counts read
    // (during the cold read or mid-pass) recounts at once, at most 3 times a trigger; then the
    // completed work is saved and the next trigger continues.
    // Small concurrent batches: file I/O overlaps, and the isolate yields between batches and
    // every ~4 ms of single-row deletes, so a long sweep never holds a frame.
    const batchSize = 25;
    final slice = Stopwatch()..start();
    for (var count = 0; count < 4; count++) {
      final pending = doomed.where((wal) => !gone.contains(wal)).toList();
      if (pending.isEmpty || !_isCurrent(generation) || _accountPurges > 0) break;
      final revision = _referenceRevision, before = _coldBefore;
      references = <String, int>{};
      if (before != null) {
        if (!_coldScansAllowed) break;
        final Map<String, int> cold;
        try {
          cold = await WalFileManager.coldFileReferences(names, exclude: _coldShadowKeys(before));
        } catch (e) {
          // A failed recount stops the pass; the unlinks it already made are saved below.
          if (gone.isEmpty) rethrow;
          Logger.debug('Retention recount failed: $e');
          break;
        }
        if (!_isCurrent(generation)) break;
        if (revision != _referenceRevision) continue;
        references.addAll(cold);
      }
      for (final wal in _ledgerRows) {
        walReferenceCheckVisitsForTesting++;
        final name = nameOf(wal);
        // Rows this pass already let go no longer name their file.
        if (names.contains(name) && !gone.contains(wal)) references.update(name, (n) => n + 1, ifAbsent: () => 1);
      }
      countedAt = revision;
      var changed = false;
      for (var start = 0; start < pending.length && !changed; start += batchSize) {
        if (start > 0) await Future<void>.delayed(Duration.zero);
        // An account purge waits for this sweep: stop at the next row and let it run.
        if (!_isCurrent(generation) || _accountPurges > 0 || currentPolicy?.call() == false) break;
        final batch = <(Wal, String)>[];
        for (final wal in pending.skip(start).take(batchSize)) {
          if (slice.elapsedMilliseconds >= 4) {
            await Future<void>.delayed(Duration.zero);
            slice.reset();
          }
          changed = _referenceRevision != countedAt;
          if (changed || _accountPurges > 0 || currentPolicy?.call() == false) break;
          if (!stillDeletable(wal) || !tracked(wal)) continue;
          if (!wal.playbackCopy && SharedPreferencesUtil().unlimitedLocalStorageEnabled) continue;
          walReferenceCheckVisitsForTesting++;
          final name = nameOf(wal);
          final shared = (references[name] ?? 0) > 1;
          // A live-write receipt is retired in row order, so the last reference is known.
          if (wal.liveFileWriteId != null) {
            if (await release(wal, shared: shared)) claim(wal, name);
          } else if (shared) {
            claim(wal, name);
          } else {
            batch.add((wal, name));
          }
        }
        final results = await Future.wait([
          for (final (wal, _) in batch) release(wal, shared: false),
        ]);
        for (var i = 0; i < batch.length; i++) {
          final (wal, name) = batch[i];
          if (results[i] && tracked(wal) && nameOf(wal) == name) claim(wal, name);
        }
        if (!_isCurrent(generation)) break;
        changed = changed || _referenceRevision != countedAt;
      }
      if (!changed) break;
    }
    if (gone.isEmpty) return (removed: 0, bytes: 0);
    if (onRemoved != null) gone.forEach(onRemoved);
    _wals.removeWhere(gone.contains);
    _retiredWals.removeWhere(gone.contains);
    _foreignWals.removeWhere(gone.contains);
    await _saveWalsToFile(_sessionGeneration);
    _notifyUpdated(generation);
    return (removed: gone.length, bytes: bytes);
  }

  /// Kill switch for the 7-day policy: only an explicit `true` restores the 30-day sweep.
  bool get _retentionV2Off {
    final override = _retentionV2OffOverride;
    if (override != null) return override();
    try {
      return AnalyticsManager().isBooleanFeatureEnabledCached(
        LocalAudioRetention.killSwitchFlag,
      );
    } catch (_) {
      return false;
    }
  }

  /// Low disk frees retained audio at once rather than at the next sweep.
  void _maybeFreeRetainedAudio(int? freeBytes, {bool recordingBlocked = false}) {
    if (freeBytes == null || freeBytes >= LocalAudioRetention.lowDiskFloorBytes) return;
    if (SharedPreferencesUtil().unlimitedLocalStorageEnabled) return;
    final last = _lastLowDiskRetentionAt;
    final now = _now();
    if (!recordingBlocked && last != null && now.difference(last) < const Duration(minutes: 10)) return;
    _lastLowDiskRetentionAt = now;
    _lowDiskRelief = true; // May read cold history even in the background (wal_working_set.dart).
    unawaited(_removeExpiredSyncedCopies().catchError((Object _) => 0).whenComplete(() => _lowDiskRelief = false));
  }

  @override
  Future<int> purgeAccountWals(String uid) => _pendingRetiredMicrophone.any((w) => w.ownerUid == uid)
      ? _enqueueBuffer(() => _purgeAccountWals(uid))
      : _purgeAccountWals(uid);
  @override
  void accountRestored(String uid) {
    if (_deletedOwners.remove(uid)) unawaited(_rehydrateForCurrentUser());
  }

  @override
  Future<void> rehydrateForCurrentUser() => _rehydrateForCurrentUser();

  Future<int>? _retentionSweepInFlight;
  int _accountPurges = 0;
  Future<void> _purgeTail = Future<void>.value();

  /// One sweep at a time: a second trigger joins the running sweep. A sweep asked for during an
  /// account purge is skipped; the next trigger runs it.
  Future<int> _removeExpiredSyncedCopies() {
    if (_accountPurges > 0) return Future<int>.value(0);
    return _retentionSweepInFlight ??=
        _removeExpiredSyncedCopiesOnce().whenComplete(() => _retentionSweepInFlight = null);
  }

  Future<int> _removeExpiredSyncedCopiesOnce() async {
    try {
      final prefs = SharedPreferencesUtil();
      prefs.observeRecordingTime(currentEpochSeconds);
      return await WalFileManager.duringRetention(
        _sweepRetainedCopies,
        clockValid: () => prefs.observeRecordingTime(currentEpochSeconds),
      );
    } finally {
      // Rows a sweep read in and kept go back to SQLite only.
      _evictCold();
    }
  }

  Future<int> _sweepRetainedCopies() async {
    final prefs = SharedPreferencesUtil();
    final generation = _sessionGeneration, uid = prefs.uid;
    final identity = AnalyticsManager.identityChanges.value;
    var removed = await _prunePlaybackCopies();
    final flags = AnalyticsManager().featureFlagRefreshes;
    while (_isCurrent(generation) &&
        AnalyticsManager.identityChanges.value == identity &&
        prefs.uid == uid &&
        !prefs.savingAudioRetention &&
        !prefs.retentionWriteRejected &&
        !prefs.unlimitedLocalStorageEnabled &&
        _accountPurges == 0) {
      final recent = prefs.localAudioRetention == SharedPreferencesUtil.localAudioRecent;
      final policy = _retentionFlagInputs(recent);
      var changed = false;
      void onRefresh() {
        if (changed || _retentionFlagInputs(recent) == policy) return;
        changed = true;
        RetentionPermit.cancel();
      }

      AnalyticsManager.identityChanges.addListener(RetentionPermit.cancel);
      flags.addListener(onRefresh);
      try {
        removed += await _applyRetentionPolicy(recent, generation, uid);
      } finally {
        flags.removeListener(onRefresh);
        AnalyticsManager.identityChanges.removeListener(RetentionPermit.cancel);
      }
      // Replan after acknowledging any completed unlinks, in the same joined
      // sweep. Low disk must not wait for the ten-minute trigger cooldown.
      if (!changed) break;
    }
    return removed;
  }

  Future<int> _applyRetentionPolicy(bool recent, int generation, String uid) async {
    if (recent && !_retentionV2Off) return _applyRecentAudioRetention();
    final prefs = SharedPreferencesUtil();
    final revision = RetentionPermit.revision;
    final existing = !recent && await ExistingSyncedAudioRetention.enabled(read: _existingRetentionOff);
    if (!_isCurrent(generation) ||
        prefs.uid != uid ||
        revision != RetentionPermit.revision ||
        prefs.unlimitedLocalStorageEnabled) {
      return 0;
    }
    if (existing) {
      return _existingRetentionInFlight ??=
          _runExistingRetention().whenComplete(() => _existingRetentionInFlight = null);
    }
    // Legacy Auto-Remove; also what the kill switch restores for new installs (30 days after
    // confirmation, whatever the hidden toggle says).
    if (!recent && !prefs.autoRemoveSyncedCopies) return 0;
    final days = recent ? 30 : prefs.autoRemoveSyncedCopiesDays;
    return _applyLegacyAudioRetention(recent: recent, days: days);
  }

  Future<int> _runExistingRetention() async {
    _existingRetentionPasses++; // _hydrateCold re-reads across a pass (wal_working_set.dart).
    final generation = _sessionGeneration, uid = SharedPreferencesUtil().uid;
    final now = currentEpochSeconds;
    final prefs = SharedPreferencesUtil();
    final policyRevision = RetentionPermit.revision;
    bool allowed() =>
        policyRevision == RetentionPermit.revision &&
        (_existingRetentionOff != null || _upgradeRetentionEnabled) &&
        _isCurrent(generation) &&
        prefs.uid == uid &&
        !_headlessIndexLoad &&
        !_initialIndexAdmissionPending &&
        _walReady.isCompleted &&
        !_appBackground &&
        _audioExportHolds == 0 &&
        !prefs.unlimitedLocalStorageEnabled &&
        prefs.autoRemoveSyncedCopies &&
        prefs.localAudioRetention.isEmpty;
    if (!allowed()) return 0;
    final documents = (await getApplicationDocumentsDirectory()).path;
    final sqlite = WalFileManager.sqliteIndexActive;
    final worker = _useSqliteWorker;
    final selection = sqlite
        ? await WalFileManager.retainedCopies(now - LocalAudioRetention.defaultDays * Duration.secondsPerDay)
        : null;
    if (!allowed()) return 0;

    // All buckets reserve basenames, including case and old container aliases.
    // SQLite also reserves rows outside this engine's working set.
    final memory = <String, Wal?>{};
    for (final wal in [..._wals, ..._retiredWals, ..._foreignWals]) {
      if (wal.audioReclaimed) continue;
      final name = _walBasename(wal.custodyPath).toLowerCase();
      memory[name] = memory.containsKey(name) ? null : wal;
    }
    bool eligible(Wal wal) =>
        _pastSignOutWindow(wal, currentEpochSeconds) &&
        LocalAudioRetention.existingInstallEligible(wal, now) &&
        !_playbackLeases.containsKey(wal.id);
    final candidates = <(Wal, Map<String, dynamic>?)>[];
    if (selection == null) {
      for (final wal in memory.values.whereType<Wal>().where(eligible)) {
        candidates.add((wal, null));
      }
    } else {
      final revision = _retentionRevision;
      for (final (i, row) in selection.rows.indexed) {
        if (i > 0 && i % 128 == 0) {
          await Future<void>.delayed(Duration.zero);
          if (!allowed() || revision != _retentionRevision) return 0;
        }
        final Wal stored;
        try {
          stored = Wal.fromJson(row);
        } catch (_) {
          continue;
        }
        if (!eligible(stored)) continue;
        final name = _walBasename(stored.filePath!).toLowerCase();
        if (!memory.containsKey(name)) {
          candidates.add((stored, row));
          continue;
        }
        final live = memory[name];
        if (live != null &&
            live.ownerUid == stored.ownerUid &&
            live.filePath == stored.filePath &&
            live.id == stored.id &&
            eligible(live)) {
          candidates.add((live, null));
        }
      }
    }
    if (candidates.isEmpty) return 0;
    var revision = _retentionRevision;
    await _refreshWatchCoverageFor(candidates.map((c) => c.$1));
    final cold = <int, Map<String, dynamic>>{}, originals = <int, Map<String, dynamic>>{};
    var removed = 0;
    try {
      for (var start = 0; start < candidates.length; start += orphanReclaimBatchSize) {
        if (start != 0) await Future<void>.delayed(const Duration(milliseconds: 16));
        if (!allowed() || !await ExistingSyncedAudioRetention.enabled(read: _existingRetentionOff)) break;
        final batch = candidates.skip(start).take(orphanReclaimBatchSize).toList();
        void acknowledge(int i) {
          final (wal, original) = batch[i];
          wal.markAudioReclaimed();
          revision = _retentionRevision;
          if (original != null) {
            originals[removed] = original;
            cold[removed] = {...original, 'file_path': null, 'audio_reclaimed': true};
          }
          removed++;
        }

        String fullPath(Wal wal) => '$documents/${_walBasename(wal.filePath!)}';
        final verified = <Wal, FileStat?>{};
        if (selection == null || !worker) {
          for (final (wal, _) in batch) {
            verified[wal] = await _verifiedCopy(File(fullPath(wal)), wal);
          }
        }
        void unlink() {
          for (final (i, (wal, _)) in batch.indexed) {
            final stamp = verified[wal];
            if (stamp == null) continue;
            if (!allowed() || revision != _retentionRevision) return;
            if (eligible(wal) && reclaimConfirmedCopy(fullPath(wal), wal.liveFileWriteId, stamp)) acknowledge(i);
          }
        }

        if (selection == null) {
          unlink();
        } else if (worker) {
          if (!allowed() || revision != _retentionRevision) break;
          final indexes = [
            for (final (i, (wal, _)) in batch.indexed)
              if (eligible(wal) && !_liveWalWrites.contains(wal.fileBasename)) i
          ];
          final requests = <List<Object?>>[
            for (final i in indexes)
              [
                fullPath(batch[i].$1),
                batch[i].$1.filePath,
                batch[i].$1.liveFileWriteId,
                batch[i].$1.custodyDigest,
                DateTime.now().microsecondsSinceEpoch
              ],
          ];
          final result = await WalFileManager.cleanupBatch(selection.generation, requests, {}, reclaim: true);
          if (result == null) break;
          final changed = !_isCurrent(generation) || revision != _retentionRevision;
          for (final i in result.removed) {
            final wal = batch[indexes[i]].$1;
            if (wal.filePath == requests[i][1] && wal.liveFileWriteId == requests[i][2]) acknowledge(indexes[i]);
          }
          if (changed) break;
        } else if (!await WalFileManager.withRetentionFence(selection.generation, unlink)) {
          break;
        }
        if (revision != _retentionRevision) break;
      }
    } finally {
      // Sign-out moves the same rows to the retired list. Persist the worker's
      // acknowledgements even if permission ended midway through the batch.
      if (removed > cold.length) {
        await _saveWalsToFile(_sessionGeneration);
        _notifyUpdated(generation);
      }
      if (cold.isNotEmpty) {
        // Unloaded rows have no inventory token. Rebase their exact originals
        // via the ordinary durable writer, preserving every other field.
        await WalFileManager.commitSqliteDelta(
            WalIndexDelta(cold, [], [], [], originals), null, (generation: selection!.generation, rebased: true));
      }
    }
    return removed;
  }

  /// Legacy synced-copy retention. One pass at a time, matching [_applyRecentAudioRetention].
  Future<int> _applyLegacyAudioRetention({required bool recent, required int days}) =>
      _legacyRetentionInFlight ??= () async {
        try {
          return await _runLegacyAudioRetention(recent: recent, days: days);
        } finally {
          _legacyRetentionInFlight = null;
        }
      }();

  Future<int> _runLegacyAudioRetention({required bool recent, required int days}) async {
    final generation = _sessionGeneration;
    final nowSeconds = _now().millisecondsSinceEpoch ~/ 1000;
    final revision = RetentionPermit.revision;
    final cutoff = nowSeconds - days * Duration.secondsPerDay;
    int? free;
    final pending = _refusedRecordingWrite;
    bool early(Wal wal) => LocalAudioRetention.keepsUploadWindow(wal, nowSeconds, null);
    bool pastAge(Wal wal) =>
        (!early(wal) || _stillRecording(pending)) &&
        _pastSignOutWindow(wal, currentEpochSeconds) &&
        LocalAudioRetention.deletable(wal) &&
        !LocalAudioRetention.keepsUploadWindow(wal, nowSeconds, free) &&
        !wal.audioReclaimed &&
        _audioExportHolds == 0 &&
        wal.syncedAt <= cutoff &&
        !LocalAudioRetention.speechAgeProtected(wal, nowSeconds) &&
        // An on-device result's audio is its only copy: the server holds text, not audio.
        wal.onDeviceConversation == null &&
        !wal.playbackCopy &&
        !_playbackLeases.containsKey(wal.id);
    // All three durable buckets: retired (logged-out) and foreign-owner
    // (parked at load) records occupy the same device storage as the active
    // account's, so the retention preference applies to them too — matching
    // the device-wide scope of _enforceRetentionPolicy.
    bool keptUnlessFull(Wal wal) =>
        wal.syncedAt <= cutoff && LocalAudioRetention.keepsUploadWindow(wal, nowSeconds, null);
    if (_coldBefore != null || [_retiredWals, _foreignWals, _wals].any((wals) => wals.any(keptUnlessFull))) {
      free = await _freeDiskBytes();
      if (!_isCurrent(generation)) return 0;
    }
    if (_coldBefore != null) {
      await _hydrateRetentionCandidates(syncedAtMax: cutoff);
      if (!_isCurrent(generation)) return 0;
    }
    final rows = [..._retiredWals, ..._foreignWals, ..._wals];
    final expired = rows.where(pastAge).toList();
    if (expired.isEmpty) {
      _reportSpeechRetention(rows, 'synced_age_days', 0, LocalAudioRetention.estimatedBytes);
      return 0;
    }
    await _limitEarlyRemoval(expired, early, generation);
    if (!_isCurrent(generation) || expired.isEmpty) return 0;
    var flaggedEarlyAgeRemovals = 0;
    final result = await _deleteRetainedBatch(
      expired,
      generation,
      currentPolicy: () => revision == RetentionPermit.revision,
      stillDeletable: pastAge,
      onRemoved: (wal) {
        if (LocalAudioRetention.speechAgeProtected(wal, nowSeconds)) flaggedEarlyAgeRemovals++;
      },
    );
    _reportSpeechRetention(rows, 'synced_age_days', flaggedEarlyAgeRemovals, LocalAudioRetention.estimatedBytes);
    if (result.removed == 0) return 0;
    DebugLogManager.logEvent('wal_synced_copy_autoremove', {
      'policy': recent ? 'recent_audio_off' : 'synced_age_days',
      'days': days,
      'removed': result.removed,
    });
    return result.removed;
  }

  DateTime? _lastSpeechRetentionReport;

  void _reportSpeechRetention(
    Iterable<Wal> rows,
    String policy,
    int earlyAgeRemovals,
    int Function(Wal) sizeOf,
  ) {
    final now = _now();
    final lastReport = _lastSpeechRetentionReport;
    if (earlyAgeRemovals == 0 && lastReport != null && now.difference(lastReport) < const Duration(days: 1)) return;
    var count = 0;
    var bytes = 0;
    for (final wal in rows) {
      if (wal.speechDetectedNoText && LocalAudioRetention.deletable(wal)) {
        count++;
        bytes += sizeOf(wal);
      }
    }
    if (count == 0 && earlyAgeRemovals == 0) return;
    _lastSpeechRetentionReport = now;
    final fields = {
      'policy': policy,
      'flagged_count': count,
      'flagged_estimated_bytes': bytes,
      'flagged_early_age_removals': earlyAgeRemovals,
    };
    DebugLogManager.logEvent('wal_speech_retention', fields);
    try {
      const TypedEvents().emit(WalSpeechRetentionObserved(
        flaggedCount: count,
        flaggedEstimatedBytes: bytes,
        flaggedEarlyAgeRemovals: earlyAgeRemovals,
      ));
    } catch (_) {
      // Retention must succeed even when analytics is unavailable.
    }
  }

  @visibleForTesting
  Future<int> enforceRetentionPolicyForTesting() => _evaluateRetentionPressure();

  Future<WalIndexWorker>? _indexWorker;
  bool _rebuildIndexWorker = false;
  // Read once per process so one launch never mixes the two writers.
  late final Future<bool> _deltaIndexAllowed = (_deltaIndexAllowedOverride ?? WalDeltaIndexGate.deltaWriterAllowed)();
  @visibleForTesting
  Future<WalIndexWorker>? get indexWorkerForTesting => _indexWorker;
  Future<void>? _indexWriteInFlight;
  bool _forceIndexWrite = true;

  String _durableKey(Wal wal) => '${wal.id}|${wal.filePath ?? wal.getFileName()}';

  String _uploadTelemetrySource(List<Wal> wals) => ClientTelemetry.uploadSourceForBatch([
        for (final wal in wals)
          (
            storage: wal.storage.name,
            originalStorage: wal.originalStorage?.name,
            device: wal.device,
          ),
      ]);

  /// In the `upload` phase [kept] holds only the members an upload accepted (HTTP 200/202).
  void _emitWalTranscriptCoverage({
    required int generation,
    required String phase,
    List<Wal> covered = const [],
    List<Wal> kept = const [],
    String? failClosedReason,
  }) {
    if (!_isCurrent(generation)) return;
    double audioSeconds(List<Wal> wals) => wals.fold(0.0, (sum, wal) => sum + walAudioSeconds(wal));
    final fields = <String, Object?>{
      'policy': 'retain_covered_upload_gaps',
      'phase': phase,
      'retained_covered_count': covered.length,
      'retained_covered_seconds': audioSeconds(covered),
      'kept_count': kept.length,
      'kept_seconds': audioSeconds(kept),
      'kept_uploaded_count': phase == 'upload' ? kept.length : 0,
      'kept_uploaded_seconds': phase == 'upload' ? audioSeconds(kept) : 0.0,
      if (failClosedReason != null) 'fail_closed_reason': failClosedReason,
    };
    final override = _coverageTelemetryOverride;
    if (override != null) {
      override(fields);
      return;
    }
    DebugLogManager.logEvent('wal_transcript_coverage', fields);
  }

  Future<bool> _deleteWal(
    Wal wal, {
    required int generation,
    bool accountPurge = false,
    bool confirmedOnly = false,
    LiveWalPurgeSnapshot? liveWalPurgeSnapshot,
  }) async {
    if (!_isCurrent(generation) || !_isTrackedWal(wal)) return false;
    final recordedFilePath = wal.filePath;
    // This name is retained only after the completed receiptless bytes were verified on disk.
    final pendingReceiptlessName = accountPurge ? _receiptlessDirectorySyncPending[wal.id] : null;
    final filePath =
        pendingReceiptlessName ?? (recordedFilePath != null && recordedFilePath.isNotEmpty ? recordedFilePath : null);
    if (filePath != null && filePath.isNotEmpty) {
      try {
        final fullPath = await Wal.getFilePath(filePath);
        if (fullPath == null) return false;
        if (!_isCurrent(generation) || !_isTrackedWal(wal)) return false;
        final type = await FileSystemEntity.type(fullPath, followLinks: false);
        if (!_isCurrent(generation) || !_isTrackedWal(wal)) return false;
        if (type == FileSystemEntityType.file || type == FileSystemEntityType.link) {
          // Unindexed batch recovery has its own journal/foreign-index proof. If it
          // still exists after that pass, it was not authorized for deletion.
          if (accountPurge && wal.recoveredBatchJournal && !_confirmedDurableWalKeys.contains(_durableKey(wal))) {
            return false;
          }
          final file = File(fullPath);
          if (accountPurge &&
              LiveWalReceipt.isManagedBasename(path.basename(fullPath)) &&
              !_confirmedDurableWalKeys.contains(_durableKey(wal)) &&
              pendingReceiptlessName != filePath) {
            final snapshot = liveWalPurgeSnapshot;
            if (snapshot == null ||
                !await WalFileManager.matchesPendingLiveWalPurge(
                  file,
                  wal,
                  snapshot,
                ) ||
                !_isCurrent(generation) ||
                !_isTrackedWal(wal)) {
              return false;
            }
          }
          final fileName = fullPath.split('/').last;
          // Null: the cold count is unknown. Keep the file and the row; the delete can be retried.
          bool? shared = _fileReferencedByOtherWal(wal, fileName);
          if (!shared && _coldBefore != null) {
            final cold = await _coldFileReferenced(fileName);
            // Warm rows again after the read: a row it raced into the ledger was excluded from it.
            shared = cold == null ? null : cold || _fileReferencedByOtherWal(wal, fileName);
          }
          FileStat? stamp;
          if (confirmedOnly && !wal.playbackCopy) {
            final revision = _referenceRevision;
            stamp = await _verifiedCopy(file, wal);
            if (stamp == null || revision != _referenceRevision) return false;
          }
          if (!_isCurrent(generation) || !_isTrackedWal(wal) || shared == null) return false;
          if (shared) {
            if (wal.liveFileWriteId != null && !await LiveWalReceipt.retireForSharedDeletion(file, wal)) return false;
          } else if (stamp?.type != FileSystemEntityType.notFound) {
            await withNativeBatchFileLocks([file], () async {
              await file.delete();
              if (wal.liveFileWriteId != null) await LiveWalReceipt.retireAfterFileDeletion(file, wal);
            });
            if (wal.fileBasename.startsWith('audio_omibatch')) {
              final owner = File('$fullPath.owner.json');
              if (await owner.exists()) await owner.delete();
            }
            final sidecar = File(nativeBatchGeolocationSidecarPath(fullPath));
            if (await sidecar.exists()) await sidecar.delete();
            if (!_isCurrent(generation)) return false;
          }
        } else if (type != FileSystemEntityType.notFound) {
          return false;
        }
      } catch (e) {
        Logger.debug(e.toString());
        return false;
      }
    }

    final removed = _wals.remove(wal) | _retiredWals.remove(wal) | _foreignWals.remove(wal);
    if (removed &&
        pendingReceiptlessName == filePath &&
        _receiptlessDirectorySyncPending[wal.id] == pendingReceiptlessName) {
      _receiptlessDirectorySyncPending.remove(wal.id);
    }
    if (removed && wal.holdForUser && _isCurrent(generation)) heldRevision.value++;
    return removed;
  }

  /// Deletes the recording. An uploaded, unprocessed one also cancels its server job (see
  /// `wal_server_cancel.dart`); the result is that server's answer, null when none was needed.
  @override
  Future<SyncJobCancelResult?> deleteWal(Wal wal) async {
    final generation = _sessionGeneration;
    Wal? target;
    for (final candidate in _wals) {
      if (identical(candidate, wal)) {
        target = candidate;
        break;
      }
    }
    // A row from an Offline Sync history page lives only in SQLite: read it in to delete it. Read by its
    // stored row key, never by id: an SD-card copy and its phone copy share an id, and a recovered
    // orphan's id is not its wal_id. The read skips rows the ledger holds; the match below picks the row.
    if (target == null && _coldBefore != null) {
      await _hydrateCold(WalColdQuery(rowKey: walRowKey(wal)));
      if (!_isCurrent(generation)) return null;
    }
    target ??= _wals.where((w) => _matchesDeleteTarget(w, wal)).singleOrNull;
    if (target == null || target.isRingMarker) {
      _notifyUpdated(generation);
      return null;
    }
    // Re-checked here, at the moment of deletion: a caller's row can be stale
    // by the time its confirmation resolves, and audio that is mid-upload is
    // never deleted under a refusal label that belongs to another member.
    if (target.isSyncing) {
      Logger.debug('deleteWal skipped ${target.id}: still uploading');
      _notifyUpdated(generation);
      return null;
    }
    final serverJob = target.status == WalStatus.uploaded ? target.jobId : null;
    if (serverJob == null || serverJob.isEmpty) {
      if (await _deleteWal(target, generation: generation)) await _saveWalsToFile(generation);
      _notifyUpdated(generation);
      return null;
    }
    final deleted = await _deleteWalWithServerCancel(target, serverJob, generation);
    _notifyUpdated(generation);
    if (!deleted) return const SyncJobCancelResult(SyncJobCancelOutcome.retryLater);
    final pass = await _drainServerCancels(generation, only: serverJob);
    return pass.answered[serverJob] ?? const SyncJobCancelResult(SyncJobCancelOutcome.retryLater);
  }

  @override
  Future<List<Wal>> getMissingWals() async {
    return _wals.where((w) => w.status == WalStatus.miss && !w.isRingMarker).toList();
  }

  /// Returns unsynced WALs whose timerStart falls within [sessionStartSeconds, now].
  /// Used by the live capture screen to show inline audio safety indicators.
  ///
  /// The live screen reads this on every capture notify, inside a frame build; walking 14k+
  /// WALs took ~8 ms there. The rows matching everything but the `now` bound are cached on the
  /// list's identity and revision and on every WAL field change; the `now` bound is applied
  /// to them on each call.
  List<Wal> getSessionUnsyncedWals(int sessionStartSeconds) {
    final now = _now().millisecondsSinceEpoch ~/ 1000;
    final key = (
      _activeWals,
      _activeWals.revision,
      _indexInventory.changes,
      sessionStartSeconds,
    );
    if (_sessionUnsyncedKey != key) {
      _sessionUnsyncedKey = key;
      _sessionUnsyncedCandidates = [
        for (final w in _activeWals)
          if (w.status == WalStatus.miss &&
              w.storage == WalStorage.disk &&
              w.timerStart >= sessionStartSeconds &&
              !w.isRingMarker)
            w,
      ];
    }
    return [
      for (final w in _sessionUnsyncedCandidates)
        if (w.timerStart <= now) w,
    ];
  }

  Object? _sessionUnsyncedKey;
  List<Wal> _sessionUnsyncedCandidates = const [];

  /// All disk WALs of the session window — synced ones included — so callers
  /// can render a pending/total backlog count that drains as uploads finish.
  /// Same window and storage scope as [getSessionUnsyncedWals].
  List<Wal> getSessionWals(int sessionStartSeconds) {
    final now = _now().millisecondsSinceEpoch ~/ 1000;
    return _wals
        .where(
          (w) =>
              w.storage == WalStorage.disk &&
              w.timerStart >= sessionStartSeconds &&
              w.timerStart <= now &&
              !w.isRingMarker,
        )
        .toList();
  }

  /// Mark a WAL as synced and persist the change to disk.
  Future<void> markWalSyncedAndPersist(Wal wal) async {
    final generation = _sessionGeneration;
    wal.status = WalStatus.synced;
    if (wal.syncedAt == 0) {
      wal.syncedAt = _now().millisecondsSinceEpoch ~/ 1000;
    }
    await _saveWalsToFile(generation);
    _notifyUpdated(generation);
  }

  /// Force-drain all in-flight frames (including the tail buffer that _chunk() normally
  /// keeps in memory) and flush everything to disk. Call this when a capture session ends
  /// to ensure no audio is lost in memory.
  Future<void> finalizeCurrentSession() async {
    final generation = _sessionGeneration;
    await _enqueueBuffer(() => _finalizeCurrentSession(generation));
  }

  /// Detach accepted audio from a retiring generation before it clears its frame list.
  /// The next flush writes these same WAL objects, even while another account is signed in.
  void parkMicrophoneTailForRetry({required String owner, required String recording}) {
    if (_deviceId == 'phone-mic' && _recordingOwner == owner && _activeRecordingSessionId == recording) {
      _sealCurrentSession(_sessionGeneration, retainUnconfirmed: true, notifyListeners: false);
    }
    final pending = _wals
        .where((w) =>
            w.device == 'phone-mic' && w.ownerUid == owner && w.recordingSessionId == recording && w.data.isNotEmpty)
        .toList();
    _pendingRetiredMicrophone.addAll(pending);
    _wals.removeWhere(pending.contains);
    _retiredWals.addAll(pending);
  }

  /// A clean manual End requires both the payload and its owner-scoped index.
  Future<void> finishRecording(String recording, String owner, {bool retiring = false}) {
    final generation = _sessionGeneration;
    bool ownsBuffer() =>
        _isCurrent(generation) &&
        owner == _bufferOwner &&
        recording == _activeRecordingSessionId &&
        (retiring || owner == SharedPreferencesUtil().uid);
    return _enqueueBuffer(() async {
      if (!ownsBuffer()) {
        throw StateError('Recording owner changed');
      }
      _sealCurrentSession(generation, retainUnconfirmed: true);
      for (var attempt = 0; attempt < 2; attempt++) {
        try {
          await _flush(generation);
        } catch (_) {
          if (attempt == 1) rethrow;
          continue;
        }
        if (!ownsBuffer()) {
          throw StateError('Recording owner changed');
        }
        if (!_wals.any((w) =>
            w.ownerUid == owner &&
            w.recordingSessionId == recording &&
            (w.storage == WalStorage.mem || w.data.isNotEmpty))) {
          return;
        }
      }
      throw StateError('Recording audio is still waiting for durable storage');
    });
  }

  /// Seal this conversation's admitted frames before yielding, then persist
  /// its exclusive WAL set. The opaque result belongs to this ledger/account.
  Future<ConversationWalSnapshot?> finalizeAndSnapshotSession({
    required int sessionStartSeconds,
    String? recordingSessionId,
  }) =>
      _finalizeAndSnapshotSession(sessionStartSeconds, recordingSessionId);

  /// Link only the exact closed cut returned by [finalizeAndSnapshotSession].
  Future<void> stampConversationSnapshot(
    ConversationWalSnapshot snapshot,
    String conversationId,
  ) =>
      _stampConversationSnapshot(snapshot, conversationId);

  /// Recordings the reader discarded whose WAL was uploading at the time; see [_WalDiscard].
  final Set<String> _discardedRecordingSessionIds = {};

  /// Throws away a phone recording the reader discarded (Undo on Home's recording bar); see
  /// [_WalDiscard]. Returns how many WALs were removed.
  Future<int> discardRecording(String recordingSessionId) => _discardRecording(recordingSessionId);

  Future<void> _finalizeCurrentSession(
    int generation, {
    bool retainUnconfirmed = false,
  }) async {
    final sealed = _sealCurrentSession(
      generation,
      retainUnconfirmed: retainUnconfirmed,
    );
    if (sealed == null) return;

    await _flush(generation);
    _notifyUpdated(generation);
    Logger.debug(
      'finalizeCurrentSession: drained ${sealed.frames} frames (stored=${sealed.stored}), flushed to disk',
    );
  }

  /// The admission boundary is synchronous: a queued flush must never drain
  /// frames delivered after the caller closed its conversation.
  ({int frames, bool stored})? _sealCurrentSession(
    int generation, {
    bool retainUnconfirmed = false,
    bool notifyListeners = true,
  }) {
    if (!_isCurrent(generation) || _frames.isEmpty) return null;

    final high = _frames.length;
    if (high <= 0) return null;

    final now = _now();
    var timerEnd = now.millisecondsSinceEpoch ~/ 1000;
    final evidenceFrames = _frames.sublist(0, high);
    final frameSynced = _frameSynced.sublist(0, high);
    final phoneOnly = _pendingPhoneOnly;
    final evidence = stableCaptureEvidence(evidenceFrames);
    var chunk = _frames.sublist(0, high).map((f) => f.payload).toList();
    var timerStart = timerEnd - high ~/ _framesPerSecond;
    var chunkFrameCount = high;

    // Same shouldStored check as _chunk(): one unconfirmed frame is enough to
    // retain the session. A transport send is not transcript confirmation.
    bool shouldStored =
        retainUnconfirmed || _keepsLiveSafetyCopy || SharedPreferencesUtil().unlimitedLocalStorageEnabled;
    if (!shouldStored) {
      shouldStored = frameSynced.any((synced) => !synced);
    }

    // Detach ingress before notifying listeners, which may synchronously
    // capture a successor frame or close another conversation.
    _frames = [];
    _pendingPhoneOnly = false;
    _frameSynced = [];

    if (shouldStored) {
      if (partitionsEvidenceRuns(true, _codec, evidenceFrames)) {
        _storeSelectedRuns(
          evidenceFrames,
          frameSynced,
          captureSelectionStartSeconds(now, chunkFrameCount, _framesPerSecond),
          generation,
          extendMemWal: false,
          legacySelectionTimerStart: timerStart,
          retainUnconfirmed: retainUnconfirmed,
          onDeviceOnly: phoneOnly,
          notifyListeners: notifyListeners,
        );
      } else {
        final syncedOffset = syncedPrefixCount(frameSynced);
        final tail = _newTailDisposition(
          evidenceFrames.first,
          retainUnconfirmed,
          syncedOffset == chunkFrameCount,
          phoneOnly,
        );

        // Use a distinct timerStart so we don't collide with WALs from _chunk().
        // This is the tail buffer that _chunk() left behind.
        final tailWal = Wal(
          codec: _codec,
          timerStart: timerStart,
          data: chunk,
          storage: WalStorage.mem,
          onDeviceOnly: phoneOnly,
          capturedOnDeviceOnly: phoneOnly,
          holdForUser: tail.held,
          status: tail.status,
          device: _deviceId ?? "omi",
          deviceModel: _deviceModel ?? "Omi",
          deviceType: _bufferDeviceType,
          seconds: chunkFrameCount ~/ _framesPerSecond,
          totalFrames: chunkFrameCount,
          syncedFrameOffset: syncedOffset,
          ownerUid: _bufferOwner,
          captureRoot: evidence.root,
          sourceFrameStart: evidence.start,
          sourceClockEpoch: evidence.epoch,
          geolocation: _copyGeolocation(_sessionGeolocation),
          recordingSessionId: _activeRecordingSessionId,
          parkedWithoutSession: _parkedWithoutSession,
        );
        // Transport-only sync (socket send) must NOT start the retention
        // clock: syncedAt stays 0 so the sweep never treats an
        // unacknowledged streamed tail copy as server-confirmed.
        _wals.add(tailWal);
      }
    } else if (evidenceFrames.isNotEmpty && _isPendantFrame(evidenceFrames.first)) {
      _keepPlaybackCopy(evidenceFrames, endSeconds: timerEnd);
    }

    return (frames: chunkFrameCount, stored: shouldStored);
  }

  /// Stamp all session WALs with the given conversationId and persist to disk.
  /// This makes WAL→conversation linkage survive app kill.
  ///
  /// A WAL created for the recording passed to [prepareConversationStamp] is
  /// stamped even when its backdated [Wal.timerStart] is earlier than
  /// [sessionStartSeconds]. A WAL that already belongs to a different recording
  /// is left alone, so a session roll during the flush cannot attach the next
  /// recording to this conversation.
  Future<void> stampConversationId(
    int sessionStartSeconds,
    String conversationId,
  ) async {
    final generation = _sessionGeneration;
    final now = _now().millisecondsSinceEpoch ~/ 1000;
    final recordingId = _conversationStampRecordingId;
    _conversationStampRecordingId = null;
    final matchRecording = recordingId != null && recordingId.isNotEmpty;
    int stamped = 0;
    for (final wal in _wals) {
      if (!_canStampConversationWal(wal)) continue;
      final walRecording = wal.recordingSessionId;
      final foreignRecording = walRecording != null && walRecording.isNotEmpty && walRecording != recordingId;
      if (foreignRecording) continue;
      final matchesRecording = matchRecording && walRecording == recordingId;
      final inWindow = wal.timerStart >= sessionStartSeconds && wal.timerStart <= now;
      if (matchesRecording || inWindow) {
        wal.conversationId = conversationId;
        stamped++;
      }
    }
    if (stamped > 0) {
      if (await _saveWalsToFile(generation)) {
        try {
          await refreshWatchCoverage(watchCoverage);
        } catch (e) {
          Logger.debug('Watch journal promotion deferred: $e');
        }
      }
      Logger.debug(
        'stampConversationId: stamped $stamped WALs with conversation $conversationId',
      );
    }
  }

  /// Returns WALs that have a conversationId but haven't been synced yet.
  /// Used for startup recovery after app kill.
  List<Wal> getOrphanedWals() {
    return _wals.where((w) => isAutoUploadEligible(w) && w.conversationId != null).toList();
  }

  /// Persist retry metadata (retryCount, lastRetryAt) for a WAL after failed sync attempts.
  Future<void> persistRetryMetadata(Wal wal) async {
    final generation = _sessionGeneration;
    await _saveWalsToFile(generation);
  }

  /// Re-arm recordings that spent their transient retry budget when the
  /// network returns. Permanent audio/lookback failures use terminal statuses
  /// and are intentionally untouched.
  Future<int> resetExhaustedAutoRetries() async {
    final generation = _sessionGeneration;
    var reset = 0;
    for (final wal in _wals) {
      if (wal.holdForUser ||
          wal.status != WalStatus.miss ||
          wal.storage != WalStorage.disk ||
          wal.retryCount < walMaxAutoRetries) {
        continue;
      }
      wal.retryCount = 0;
      wal.lastRetryAt = 0;
      reset++;
    }
    if (reset > 0) {
      await _saveWalsToFile(generation);
      _notifyUpdated(generation);
      DebugLogManager.logInfo(
        'Re-armed exhausted WAL retries after connectivity restored',
        {'count': reset},
      );
    }
    return reset;
  }

  void _keepForTranscriptRepair(Wal wal) {
    wal.status = WalStatus.miss;
    wal.syncedAt = 0;
    wal.keptForTranscriptRecovery = true;
  }

  /// Returns the approximate duration (in seconds) of UNSYNCED audio frames
  /// still in memory. Frames already delivered via WebSocket are excluded so
  /// the "Audio Saved Locally" indicator only appears when data is at risk.
  int getInFlightSeconds() {
    if (_framesPerSecond <= 0) return 0;
    int unsyncedCount = 0;
    for (int i = 0; i < _frameSynced.length; i++) {
      if (!_frameSynced[i]) unsyncedCount++;
    }
    return unsyncedCount ~/ _framesPerSecond;
  }

  /// Commit result before publishing it; stale-account work cannot rewrite the index.
  /// [serverConfirmed]: the server holds this transcript (from-segments, read back by id), so
  /// drained device audio enters synced retention in the same save (CUSTODY rule 2: release only
  /// on confirmation; only the synced-copy retention policy deletes its bytes). [alsoFor] are the
  /// other chunks of a grouped conversation, written in the same save so a crash never leaves
  /// part of a group to be transcribed again.
  Future<bool> persistOnDeviceConversation(
    Wal wal,
    Map<String, dynamic> conversation,
    int generation, {
    bool serverConfirmed = false,
    List<Wal> alsoFor = const [],
  }) async {
    final members = [wal, ...alsoFor];
    if (!_isCurrent(generation) ||
        members.any(
          (member) => !_wals.contains(member) || !member.onDeviceOnly,
        )) {
      return false;
    }
    final syncedAt = _now().millisecondsSinceEpoch ~/ 1000;
    for (final member in members) {
      member.onDeviceConversation = conversation;
      member.onDevicePreparedUpload = null;
      member.conversationId = conversation['id'] as String?;
      if (serverConfirmed &&
          (member.originalStorage == WalStorage.sdcard || member.originalStorage == WalStorage.flashPage)) {
        member.status = WalStatus.synced;
        if (member.syncedAt == 0) member.syncedAt = syncedAt;
      }
    }
    await _saveWalsToFile(generation);
    await _enqueueServerCancelAfterLocalConfirm(members, generation);
    _notifyUpdated(generation);
    return true;
  }

  /// WALs the on-device runner is transcribing now. A manual cloud Sync never releases them.
  final Set<Wal> _onDeviceClaims = Set.identity();

  void claimForOnDevice(Iterable<Wal> wals) => _onDeviceClaims.addAll(wals);

  void unclaimForOnDevice(Iterable<Wal> wals) => _onDeviceClaims.removeAll(wals);

  /// The user confirmed a manual cloud Sync: drained device audio still waiting for on-device
  /// transcription returns to the ordinary upload path, whatever mode is selected now (so audio
  /// drained under on-device STT is never stranded after a mode change). Only that explicit
  /// action calls this; a mode switch never rewrites custody. Phone-captured on-device audio
  /// (overflow, live capture) and WALs the runner is transcribing are never released here.
  Future<int> releaseDrainedDeviceAudioForUpload() =>
      _releasePhoneRows(_wals.where((w) => w.processing == WalProcessing.phoneDrain), _sessionGeneration);

  List<Wal>? _publishedWals;
  WalTrackedList? _publishedSource;
  int _publishedRevision = -1;

  @override
  Future<List<Wal>> getAllWals() async {
    if (!identical(_publishedSource, _activeWals) || _publishedRevision != _activeWals.revision) {
      _publishedSource = _activeWals;
      _publishedRevision = _activeWals.revision;
      _publishedWals = List.unmodifiable(_activeWals);
    }
    return _publishedWals!;
  }

  /// Synchronous metadata snapshot only: no lock, flush, load, repair or save.
  /// Export aggregation/JSON decoding happens off the UI isolate.
  Map<String, List<RecordingInventoryRow>> get recordingInventorySnapshot => {
        for (final bucket in [
          ('active', _wals),
          ('retired', _retiredWals),
          ('foreign', _foreignWals),
        ])
          bucket.$1: [
            for (final wal in bucket.$2)
              RecordingInventoryRow(
                status: wal.status.name,
                captureSeconds: wal.timerStart,
                audioSeconds: wal.totalFrames > 0
                    ? wal.totalFrames / wal.codec.getFramesPerSecond()
                    : wal.seconds >= 0
                        ? wal.seconds.toDouble()
                        : null,
                indexBytes: wal.storageTotalBytes.clamp(0, 1 << 62),
                disk: wal.storage == WalStorage.disk && !wal.audioReclaimed,
                filePath:
                    wal.filePath ?? (wal.storage == WalStorage.disk && !wal.audioReclaimed ? wal.getFileName() : null),
                owner: wal.ownerUid,
                onDeviceOnly: wal.onDeviceOnly && !wal.audioReclaimed,
                holdForUser: wal.holdForUser && !wal.audioReclaimed,
              ),
          ],
      };

  /// True while any recording is being uploaded, whoever started it (the
  /// coordinator, a row's Sync button, or a live-session retry calling
  /// [syncWal] directly). A bulk clear waits for this to clear.
  bool get hasUploadInFlight => _wals.any(_uploadInFlight);

  /// Corrupted, out-of-window and unsupported recordings never upload, so a
  /// leftover syncing flag on one must not lock it.
  static bool _uploadInFlight(Wal w) =>
      w.isSyncing &&
      w.status != WalStatus.corrupted &&
      w.status != WalStatus.outsideRecoveryWindow &&
      w.status != WalStatus.unsupportedAudio;

  /// Deletes [wals] one at a time, reporting progress after each. A bulk clear
  /// of thousands of recordings otherwise gives the user nothing to watch.
  /// A recording still uploading is skipped: the server may accept it, and its
  /// row is what reconciles that job. The clear's read-back reports it as left.
  Future<void> _deleteEach(
    List<Wal> wals,
    int generation,
    WalDeleteProgress? onProgress, {
    bool confirmedOnly = false,
  }) async {
    onProgress?.call(0, wals.length);
    if (_coldBefore != null) await _prefetchColdReferences(wals.map(_WalWorkingSet._fileNameOf));
    for (var i = 0; i < wals.length; i++) {
      if (!_isCurrent(generation)) break;
      if (!_uploadInFlight(wals[i])) await _deleteWal(wals[i], generation: generation, confirmedOnly: confirmedOnly);
      onProgress?.call(i + 1, wals.length);
    }
  }

  @override
  Future<void> deleteAllSyncedWals({
    WalDeleteProgress? onProgress,
    bool includeUnconfirmed = false,
  }) async {
    final generation = _sessionGeneration;
    if (_coldBefore != null) {
      await _hydrateCold(WalColdQuery(owners: _sessionOwners, statuses: const ['synced']));
      if (!_isCurrent(generation)) return;
    }
    // Only Delete everything includes custody receipts, even if an old build marked one missing.
    final syncedWals = _wals.where((w) {
      if (w.isRingMarker) return includeUnconfirmed && (w.status == WalStatus.synced || w.status == WalStatus.miss);
      return w.status == WalStatus.synced && (includeUnconfirmed || walSafeForFreeUpSpace(w));
    }).toList();
    await _refreshWatchCoverageFor(syncedWals);
    await _deleteEach(syncedWals, generation, onProgress, confirmedOnly: !includeUnconfirmed);
    await _saveWalsToFile(generation);
    _notifyUpdated(generation);
  }

  /// [includeAccepted] also removes uploads the server accepted but has not
  /// settled. Manage Storage passes false: that audio is not "not uploaded",
  /// and its row is the only handle reconciliation has on the server job.
  @override
  Future<void> deleteAllPendingWals({
    WalDeleteProgress? onProgress,
    bool includeAccepted = true,
    bool Function(Wal wal)? where,
  }) async {
    final generation = _sessionGeneration;
    final pendingWals = _wals
        .where((w) =>
            (w.status == WalStatus.miss || (includeAccepted && w.status == WalStatus.uploaded && w.syncedAt == 0)) &&
            !w.isRingMarker &&
            (where?.call(w) ?? true))
        .toList();
    await _deleteEach(pendingWals, generation, onProgress);
    await _saveWalsToFile(generation);
    _notifyUpdated(generation);
  }

  /// Removes terminally unavailable recordings when the user explicitly
  /// clears all local recordings. They are intentionally excluded from the
  /// retryable Pending action.
  @override
  Future<void> deleteAllCorruptedWals({WalDeleteProgress? onProgress}) async {
    final generation = _sessionGeneration;
    if (_coldBefore != null) {
      await _hydrateCold(
          WalColdQuery(owners: _sessionOwners, statuses: const ['outsideRecoveryWindow', 'unsupportedAudio']));
      if (!_isCurrent(generation)) return;
    }
    final corruptedWals = _wals
        .where(
          (w) =>
              w.status == WalStatus.corrupted ||
              w.status == WalStatus.outsideRecoveryWindow ||
              w.status == WalStatus.unsupportedAudio ||
              w.status == WalStatus.uploadRejected,
        )
        .toList();
    await _deleteEach(corruptedWals, generation, onProgress);
    await _saveWalsToFile(generation);
    _notifyUpdated(generation);
  }

  @override
  @hotPath
  WalFrame onFrameCaptured(WalFrame frame, {String? captureRoot}) {
    final blockedMicrophone = _deviceId == 'phone-mic' &&
        (_pendantBlockedByStorage || _retentionRisk?.reason == 'disk_reserve') &&
        _frames.length +
                _wals
                    .where((w) => w.device == _deviceId && w.data.isNotEmpty)
                    .fold<int>(0, (n, w) => n + w.totalFrames) >=
            _maxPendantBufferedFrames;
    if (_stopIngressClosed || blockedMicrophone) {
      _lastFrameAccepted = false;
      return frame;
    }
    if (captureRoot != _captureEvidenceRoot) {
      _captureEvidenceRoot = captureRoot;
      // A restored WAL for the same root is the durable high-water mark.
      // Never reuse an ordinal after an app restart or an index reload.
      final prior = _wals
          .where(
            (wal) => wal.captureRoot == captureRoot && wal.sourceFrameStart != null,
          )
          .toList();
      // Rows evicted to cold history keep their mark (wal_working_set.dart).
      final evicted = captureRoot == null ? null : _evictedCaptureHighWater[captureRoot];
      if (evicted != null) {
        _sourceClockEpoch = max(evicted.epoch, prior.map((wal) => wal.sourceClockEpoch ?? 0).fold<int>(0, max));
        _nextSourceFramePosition = max(
            evicted.epoch == _sourceClockEpoch ? evicted.next : 0,
            prior
                .where((wal) => wal.sourceClockEpoch == _sourceClockEpoch)
                .map((wal) => wal.sourceFrameStart! + wal.totalFrames)
                .fold<int>(0, max));
      } else if (captureRoot != null && prior.isNotEmpty) {
        _sourceClockEpoch = prior.map((wal) => wal.sourceClockEpoch ?? 0).reduce(max);
        _nextSourceFramePosition = prior
            .where((wal) => wal.sourceClockEpoch == _sourceClockEpoch)
            .map((wal) => wal.sourceFrameStart! + wal.totalFrames)
            .reduce(max);
      } else {
        _nextSourceFramePosition = 0;
        _sourceClockEpoch = 0;
      }
    }
    int? liveOrdinal;
    int? liveEpoch;
    int? liveRingId;
    if (_isPendantFrame(frame)) {
      final pendantBuffered = _countPendantBuffered();
      if (_pendantBlockedByStorage && pendantBuffered >= _maxPendantBufferedFrames) {
        _setPendantStorageBackpressure(true);
      }
      const storageBackpressureLimit = _maxPendantBufferedFrames + _maxPendantStorageBackpressureFrames;
      if (debugRefusePendantFrames ||
          (_pendantBlockedByStorage && pendantBuffered >= storageBackpressureLimit) ||
          (!_pendantBlockedByStorage &&
              _retentionRisk != null &&
              _retentionRisk!.reason != 'count_cap' &&
              pendantBuffered >= _maxPendantBufferedFrames)) {
        _backlogTelemetry.pendantFrameDropped(
          retentionReason: _retentionRisk?.reason,
          storageWriteBlocked: _pendantBlockedByStorage,
        );
        _lastFrameAccepted = false;
        return frame;
      }
      final counter = _packetCounterOf(frame);
      final fragment = _fragmentIndexOf(frame);
      if (counter != null && fragment != null) {
        liveEpoch = _custody.latestEpoch(_deviceId!);
        liveOrdinal = _custody.observeLiveFrameLatest(
          _deviceId!,
          counter,
          fragment,
        );
        liveRingId = liveOrdinal != null ? _custody.currentRingId(_deviceId!) : null;
        if (liveOrdinal == null || liveRingId == null) {
          liveEpoch = null;
          liveOrdinal = null;
          liveRingId = null;
        }
      }
    }
    final ordinal = captureRoot == null ? null : _nextSourceFramePosition++;
    final mark = WalSourcePositions.enabled && liveOrdinal != null && captureRoot != null
        ? _custody.sourceMarks(_deviceId!, liveEpoch, liveRingId)?.frame(
              _deviceId!,
              liveRingId!,
              liveOrdinal,
              captureRoot,
              _sourceClockEpoch,
              ordinal!,
              frame.payload.length,
              recordingSession: _activeRecordingSessionId,
              owner: _currentWalOwnerUid(),
            )
        : null;
    final positioned = WalFrame(
      payload: frame.payload,
      syncKey: frame.syncKey,
      captureRoot: captureRoot,
      sourceFramePosition: ordinal,
      ringMark: mark,
      micSampleStart: frame.micSampleStart,
      micEpoch: frame.micEpoch,
      sourceClockEpoch: captureRoot == null ? null : _sourceClockEpoch,
      connectionEpoch: liveEpoch,
      livePacketCounter: liveOrdinal != null ? _packetCounterOf(frame) : null,
      liveFragmentIndex: liveOrdinal != null ? _fragmentIndexOf(frame) : null,
      liveOrdinal: liveOrdinal,
      liveRingId: liveRingId,
    );
    // Route belongs to the accepted frames, never to the entire historical
    // buffer. Split synchronously even on fallback or a rapid second switch.
    final phoneOnly = LocalSttCustody.keepsPhoneAudio || OnDeviceTranscriptionController.instance.shouldKeepAudioLocal;
    if (_frames.isNotEmpty && _pendingPhoneOnly != phoneOnly) {
      _sealCurrentSession(_sessionGeneration, retainUnconfirmed: true, notifyListeners: false);
    }
    _pendingPhoneOnly = phoneOnly;
    _frames.add(positioned);
    if (_protectedSince != null && _pendantTimer == null) _armProtectedTail();
    _frameSynced.add(false);
    final recovered = !_lastFrameAccepted;
    _lastFrameAccepted = true;
    if (recovered && _deviceId != null && LockedParkV2.enabled) _custody.notifyCustodyProgress(_deviceId!);
    _lastLiveFrameAt = _now();
    if (_isPendantFrame(frame) && _deviceId != null) {
      RingCustodyDiagnostics.shared.route(
        _deviceId!,
        RingCaptureRoute.ordinaryWal,
      );
    }
    return positioned;
  }

  /// Live safety-copy buffers (phone mic, Apple Watch) always keep a durable
  /// chunk. A transport send is not server confirmation, so the copy stays
  /// recoverable until the session transcript or an upload confirms it.
  bool get _keepsLiveSafetyCopy => _bufferDeviceType == DeviceType.appleWatch || _deviceId == 'phone-mic';

  bool _isPendantFrame(WalFrame frame) =>
      frame.syncKey.bytes.length == 3 && _deviceId != null && _deviceId!.isNotEmpty && _deviceId != 'phone';

  int? _packetCounterOf(WalFrame frame) {
    final b = frame.syncKey.bytes;
    if (b.length < 2) return null;
    return b[0] | (b[1] << 8);
  }

  int? _fragmentIndexOf(WalFrame frame) {
    final b = frame.syncKey.bytes;
    return b.length == 3 ? b[2] : null;
  }

  static const _maxPendantBufferedFrames = 2000;
  static const _maxPendantStorageBackpressureFrames = 256;

  final Set<String> _confirmedDurableWalKeys = {};

  bool _pendantBlockedByStorage = false;
  bool _pendantStorageBackpressureActive = false;
  bool get pendantStorageBackpressureActive => _pendantStorageBackpressureActive;
  // Informational only: legacy pendant firmware drops muted packets instead
  // of retaining them, so storage pressure must not pause the capture source.
  void Function(bool active)? onPendantStorageBackpressureChanged;

  final Map<String, String> _receiptlessDirectorySyncPending = {};

  void _setPendantStorageBackpressure(bool active) {
    if (_pendantStorageBackpressureActive == active) return;
    _pendantStorageBackpressureActive = active;
    onPendantStorageBackpressureChanged?.call(active);
  }

  final Set<String> _liveProofPendingWalIds = {};
  final Set<String> _liveWalWrites = {};

  bool _isPendantWal(Wal wal) =>
      _deviceId != null && _deviceId!.isNotEmpty && _deviceId != 'phone' && wal.device == _deviceId;

  @override
  void markFrameSynced(FrameSyncKey key) {
    if (_pendingPhoneOnly || LocalSttCustody.keepsPhoneAudio) return;
    for (int i = _frames.length - 1; i >= 0; i--) {
      if (_frames[i].syncKey == key) {
        _frameSynced[i] = true;
        break;
      }
    }
  }

  /// Feeds [UploadHealth] (status display only). A per-recording refusal, a recording-scoped
  /// wait and rate limiting are not "uploads failing"; a server error and an account refusal are.
  void _observeUploadHealth(
    SyncUploadHttpException e, {
    required bool definitive,
    required bool scopedWait,
  }) {
    if (definitive || scopedWait || e.statusCode == 429) return;
    if (e.statusCode == 401 || e.statusCode == 403) {
      UploadHealth.instance.recordFailure(UploadFailureKind.auth);
    } else if (e.statusCode >= 500 && (e.retryAfterSeconds ?? 0) <= 0) {
      UploadHealth.instance.recordFailure(UploadFailureKind.server);
    }
  }

  void _clearRecoveryMarkers(List<Wal> accepted, int generation) {
    if (!_isCurrent(generation)) return;
    final marked = accepted.where((wal) => wal.keptForTranscriptRecovery).toList();
    if (marked.isEmpty) return;
    for (final wal in marked) {
      wal.keptForTranscriptRecovery = false;
    }
    _emitWalTranscriptCoverage(
      generation: generation,
      phase: 'upload',
      kept: marked,
    );
  }

  @override
  Future<SyncLocalFilesResponse?> syncAll({
    IWalSyncProgressListener? progress,
  }) =>
      _syncAll(progress: progress, liveCaptureOnly: false);

  /// Uploads live-capture phone audio only. [maxCaptureAge] narrows that further to audio captured
  /// within the age (thermal/unplugged backlog pacing, backlog_pacing.dart).
  Future<SyncLocalFilesResponse?> syncLiveCaptureOnly({
    IWalSyncProgressListener? progress,
    Duration? maxCaptureAge,
  }) =>
      _syncAll(progress: progress, liveCaptureOnly: true, maxCaptureAge: maxCaptureAge);

  /// Uploads pending phone WALs within a bounded burst window during a parked
  /// background uplink so large historical backlogs yield back to radio sleep.
  /// Always finishes the in-flight batch and bypasses the budget when
  /// retention risk can refuse audio. The count cap refuses none, so its
  /// backlog keeps the budget.
  Future<SyncLocalFilesResponse?> syncParkedBurst({
    IWalSyncProgressListener? progress,
    required Duration burstBudget,
  }) =>
      _syncAll(progress: progress, liveCaptureOnly: false, burstBudget: burstBudget);

  /// Longest a drain trusts its last full candidate scan for WALs it found waiting.
  static const drainPendingRescanSeconds = 30;

  /// Per-WAL pending checks and full candidate scans made by drains, for tests.
  @visibleForTesting
  static int drainPendingChecksForTesting = 0;
  @visibleForTesting
  static int drainPendingFullScansForTesting = 0;

  @visibleForTesting
  static int get drainCandidateVisitsForTesting => SyncUploadDrain.candidateVisits;
  @visibleForTesting
  static set drainCandidateVisitsForTesting(int value) => SyncUploadDrain.candidateVisits = value;

  Future<SyncLocalFilesResponse?> _syncAll({
    IWalSyncProgressListener? progress,
    required bool liveCaptureOnly,
    Duration? maxCaptureAge,
    Duration? burstBudget,
  }) async {
    final drain = SyncUploadDrain(refusedBefore: (wal) => _uploadGate.isDailyProbe(wal.filePath));
    try {
      return await _drainUploads(drain, progress, liveCaptureOnly, maxCaptureAge, burstBudget);
    } finally {
      drain.dispose();
    }
  }

  /// Files a permission check can name, oldest first: they reach the server's age limit first.
  /// Past that limit an upload cannot succeed, so those files are left out.
  Iterable<ParkedRecordingFile> _parkedRecheckCandidates(Iterable<Wal> wals) {
    final nowSeconds = _now().millisecondsSinceEpoch ~/ 1000;
    final rows = [
      for (final wal in wals)
        if ((wal.filePath?.isNotEmpty ?? false) &&
            (wal.conversationId?.trim().isNotEmpty ?? false) &&
            (wal.recordingSessionId?.trim().isNotEmpty ?? false))
          wal,
    ]..sort((a, b) => a.timerStart.compareTo(b.timerStart));
    return rows.map((wal) => (
          path: wal.filePath!,
          conversationId: wal.conversationId!,
          recordingSessionId: wal.recordingSessionId!,
          askable: wal.timerStart > nowSeconds - serverSyncLookbackSeconds &&
              isAutoUploadEligible(wal, nowSeconds: nowSeconds) &&
              !_isDiscardedRecording(wal),
        ));
  }

  Future<SyncLocalFilesResponse?> _drainUploads(
    SyncUploadDrain drain,
    IWalSyncProgressListener? progress,
    bool liveCaptureOnly,
    Duration? maxCaptureAge,
    Duration? burstBudget,
  ) async {
    bool withinAge(Wal wal, int nowSeconds) =>
        maxCaptureAge == null || nowSeconds - wal.timerStart <= maxCaptureAge.inSeconds;
    final generation = _sessionGeneration;
    final session = SharedPreferencesUtil().accountSession;
    bool current() => _isCurrent(generation) && session == SharedPreferencesUtil().accountSession;
    final cancellationEpoch = _syncCancellationEpoch;
    bool passCancelled() => cancellationEpoch != _syncCancellationEpoch;
    // Start the pass before yielding to queued IO. A cancel during the flush
    // belongs to this pass and must never be cleared when the flush completes.
    _isCancelled = false;
    final preamble = Stopwatch()..start();
    void notePreamble(String stage) {
      if (!liveCaptureOnly) return;
      DebugLogManager.logEvent('local_upload_preamble', {
        'stage': stage,
        'elapsed_ms': preamble.elapsedMilliseconds,
      });
    }

    notePreamble('buffer_queued');
    await _enqueueBuffer(() async {
      if (!_isCurrent(generation) || passCancelled()) return;
      notePreamble('flush_started');
      await _flush(
        generation,
        onIndexSave: liveCaptureOnly ? notePreamble : null,
      );
      notePreamble('flush_finished');
    });
    if (!current() || passCancelled()) return null;
    notePreamble('discard_started');
    await _dropDiscardedWals(generation);
    notePreamble('discard_finished');
    if (!_isCurrent(generation) || passCancelled()) return null;
    _accumulatedResponse = null;

    final batchHold = mobileBatchUploadHold;
    batchHold?.tick();
    final holdLabel =
        batchHold?.label ?? (MobileBatchUploadHoldGate.enabled() ? MobileBatchUploadHold.indexedLabel : null);
    final initialNowSeconds = _now().millisecondsSinceEpoch ~/ 1000;
    final wals = drain.initial;
    var eligibleCount = 0;
    for (final wal in _autoUploadCandidateWals()) {
      SyncUploadDrain.candidateVisits++;
      if (!isAutoUploadEligible(wal, nowSeconds: initialNowSeconds) ||
          _isDiscardedRecording(wal) ||
          (liveCaptureOnly && !isLiveCaptureWal(wal, initialNowSeconds)) ||
          !withinAge(wal, initialNowSeconds)) {
        continue;
      }
      eligibleCount++;
      if (!(batchHold?.isHeld(wal) ?? false)) wals.add(wal);
    }
    if (wals.isEmpty) {
      final heldOnly = eligibleCount > 0;
      if (heldOnly) {
        DebugLogManager.logEvent('local_upload_held', {
          'walCount': eligibleCount,
        });
      } else {
        Logger.debug("All synced!");
        DebugLogManager.logInfo('Local upload: no files to sync');
      }
      // Expired synced copies still age out on a pass with no uploads.
      try {
        await _removeExpiredSyncedCopies();
      } catch (e) {
        Logger.warning('Synced-copy retention sweep failed: $e');
      }
      return heldOnly
          ? SyncLocalFilesResponse(
              newConversationIds: [],
              updatedConversationIds: [],
              localUploadHeldOnly: true,
            )
          : null;
    }

    if (SyncRateLimiter.instance.isLimited) {
      Logger.debug(
        'Local upload: rate-limited until ${SyncRateLimiter.instance.until}, skipping',
      );
      DebugLogManager.logEvent('local_upload_rate_limited', {
        'until': '${SyncRateLimiter.instance.until}',
      });
      return null;
    }

    DebugLogManager.logEvent('local_upload_started', {'walCount': wals.length});

    var resp = SyncLocalFilesResponse(
      newConversationIds: [],
      updatedConversationIds: [],
    );
    _accumulatedResponse = resp;

    int batchesCompleted = 0;
    int batchesFailed = 0;
    int corruptedCount = 0;
    // Consecutive 5xx refusals without server pacing guidance. Each unmetered
    // retry spends a full multipart body upload against a server that just
    // said it cannot serve; a short growing pause breaks that loop while the
    // gate-level Retry-After cooldown handles the scoped variants.
    int serverUnavailableStreak = 0;
    final totalFilesToUpload = wals.length;

    final attemptedWalIds = <String>{};
    final attemptedBaseIds = <String>{};
    final isolateAfterRefusal = <String>{};
    var refusalRetries = 0;
    String walAttemptKey(Wal wal) => captureEvidenceWalClaimable(wal) ? _durableKey(wal) : wal.id;
    bool attempted(Wal wal) => attemptedBaseIds.contains(wal.id) && attemptedWalIds.contains(walAttemptKey(wal));
    // A conversation whose first batch uploaded unclaimed stays unclaimable for
    // the rest of the drain: the manifest is immutable per conversation, so a
    // later remainder must not claim one covering only part of it.
    final unclaimableConversationIds = <String>{};
    // Per-recording share carried across passes; see [maxBatchesPerRecordingPerDrain].
    // deferredGroups stays pass-local: it only yields a group's turn within
    // one pass — every deferred group resumes once the waiting groups drain.
    final deferredGroups = <String>{};
    final shareWindowStart = initialNowSeconds - drainRecordingShareWindowSeconds;
    _drainGroupBatchCounts.removeWhere(
      (group, _) => (_drainGroupCountedAt[group] ?? 0) < shareWindowStart,
    );
    _drainGroupCountedAt.removeWhere(
      (_, countedAt) => countedAt < shareWindowStart,
    );
    final burstDeadline = burstBudget != null && retentionRisk?.refusesAudio != true ? _now().add(burstBudget) : null;
    bool burstExpired() => burstDeadline != null && !_now().isBefore(burstDeadline);
    // Let one batch finish even when preparation used the whole burst window;
    // aborting and retrying a large multipart body every burst can make no progress.
    bool burstBudgetReached() => (batchesCompleted + batchesFailed) > 0 && burstExpired();
    // Each turn reads coverage waits from memory; load the durable copy first.
    await syncWalCoverageReady();
    // Keep wait decisions for at most 30s. Recheck the selected batch before
    // upload and newly stamped siblings before claim. Before exit, scan again
    // only if a wait ended or a left-out row changed since the last scan.
    int? lastFullScanSeconds;
    var forceRescan = false;
    var staleStreak = 0;
    var scannedReleases = -1;
    while (true) {
      if (!_isCurrent(generation) || passCancelled() || burstBudgetReached()) break;
      // Re-snapshot between batches so a newly captured WAL can preempt an
      // hours-long historical drain without waiting for the original list.
      final batchNowSeconds = _now().millisecondsSinceEpoch ~/ 1000;
      // One coverage view per turn: per-WAL checks below are map lookups only.
      final coverage = syncWalCoverageTurn();
      final hasCoverageWaits = coverage.hasAny;
      final hasRecordingWaits = _uploadGate.hasActiveRecordingWaits;
      final checkWait = hasCoverageWaits || hasRecordingWaits;
      final groupWaits = <String, bool>{};
      // [hold] without the wait-store lookups: per-WAL fields only.
      bool eligible(Wal wal) =>
          (!liveCaptureOnly || isLiveCaptureWal(wal, batchNowSeconds)) &&
          withinAge(wal, batchNowSeconds) &&
          isAutoUploadEligible(wal, nowSeconds: batchNowSeconds) &&
          !(batchHold?.isHeld(wal) ?? false) &&
          !_isDiscardedRecording(wal) &&
          !attempted(wal) &&
          (wal.status != WalStatus.uploadRejected || refusalRetries < walMaxRefusalRetriesPerDrain);
      int hold(Wal wal) {
        drainPendingChecksForTesting++;
        // A phone batch hold ends on an event this drain does not see.
        if (batchHold?.isHeld(wal) ?? false) return SyncUploadDrain.unbounded;
        if (!eligible(wal)) return _refusalRetryAt(wal, batchNowSeconds);
        final waits = checkWait &&
            _isRecordingWaitingWith(
              wal,
              coverage: coverage,
              recordingWaits: hasRecordingWaits,
              groupWaits: groupWaits,
            );
        return waits || _recordWaitHolds(wal, batchNowSeconds, coverage)
            ? _waitEndsAt(wal, coverage, batchNowSeconds)
            : SyncUploadDrain.ready;
      }

      bool admits(Wal wal) => hold(wal) == SyncUploadDrain.ready;

      void fullScan() {
        drainPendingFullScansForTesting++;
        lastFullScanSeconds = batchNowSeconds;
        forceRescan = false;
        staleStreak = 0;
        scannedReleases = _uploadGate.recordingWaitReleases;
        drain.refresh(_activeWals, batchNowSeconds, hold, fullScan: true);
      }

      var scanned = forceRescan ||
          lastFullScanSeconds == null ||
          batchNowSeconds < lastFullScanSeconds! ||
          batchNowSeconds - lastFullScanSeconds! >= drainPendingRescanSeconds;
      if (scanned) {
        fullScan();
      } else {
        drain.refresh(_activeWals, batchNowSeconds, hold, fullScan: false);
      }

      bool pending(Wal wal) {
        if (!drain.admitted(wal)) return false;
        if (scanned) return true;
        if (!eligible(wal)) {
          // Isolated retries remove their attempt keys before this turn.
          // A temporary hold can lift again, so only retire spent attempts.
          if (attempted(wal)) drain.retire(wal);
          return false;
        }
        return !wal.recordWaitHolds(batchNowSeconds) || admits(wal);
      }

      if (!scanned &&
          drain.pending(pending).isEmpty &&
          (_uploadGate.recordingWaitReleases != scannedReleases ||
              drain.mayAdmit(_now().millisecondsSinceEpoch, hold))) {
        fullScan();
        scanned = true;
      }
      final clockRecoveryTurn = drain.recoveryDue(pending);
      bool inClockTurn(Wal wal) =>
          !clockRecoveryTurn || walCaptureTimeClass(wal, batchNowSeconds) == WalCaptureTimeClass.unknown;
      final lead = drain.pending(pending).where(inClockTurn).firstOrNull;
      if (lead == null) break;
      // Refused files sort last, except near the server's age limit. Outside their
      // turn they neither join a batch nor count as recordings waiting behind one.
      final refusedTurn = drain.refused(lead);
      bool inTurn(Wal wal) => inClockTurn(wal) && drain.refused(wal) == refusedTurn;
      // Deferred groups rejoin once all other groups in this turn have drained.
      final turn = drain.pending(pending).where(inTurn);
      bool waiting(Wal wal) => !deferredGroups.contains(drain.group(wal));
      final yieldDeferred = deferredGroups.isNotEmpty && turn.any(waiting);
      bool selected(Wal wal) => inTurn(wal) && (!yieldDeferred || waiting(wal));
      final first = turn.where(selected).firstOrNull;
      if (first == null) break;
      var batch = drain.batch(first, batchNowSeconds, pending, selected, holdLabel);
      if (batch.isEmpty) break;
      // Between scans only the chosen batch re-runs the wait lookups: catches
      // new coverage/recording waits or a WAL stamped into another recording
      // without rescanning thousands of backlog rows. Three stale recordings
      // in a row mean many decisions are old: take them all again in one scan.
      if (!scanned) {
        if (drain.excludeHeld(batch, hold)) {
          if (++staleStreak >= 3) forceRescan = true;
          continue;
        }
        staleStreak = 0;
      }
      final dueRecovery = hasCoverageWaits ? batch.indexWhere((wal) => coverage.recoveryDue(_coverageName(wal))) : -1;
      if (dueRecovery >= 0) {
        batch = [batch[dueRecovery]];
      } else if (batch.any(
        (wal) =>
            wal.status == WalStatus.uploadRejected ||
            (isolateAfterRefusal.isNotEmpty && isolateAfterRefusal.contains(walAttemptKey(wal))),
      )) {
        batch = [batch.first];
      }
      final batchConversationId = batch.first.conversationId;
      // The live-capture manifest is immutable: a sibling skipped since the
      // last scan whose wait has lapsed (including one stamped with this
      // conversationId after the scan) must join before anything is claimed.
      if (!scanned && batchConversationId != null && drain.rejoinSiblings(batchConversationId, batchNowSeconds, hold)) {
        continue;
      }
      final drainGroup = drain.group(batch.first);
      if (!clockRecoveryTurn && (_drainGroupBatchCounts[drainGroup] ?? 0) >= maxBatchesPerRecordingPerDrain) {
        final behind = turn.where((wal) => drain.group(wal) != drainGroup && waiting(wal)).length;
        if (behind > 0) {
          deferredGroups.add(drainGroup);
          DebugLogManager.logEvent('local_upload_recording_deferred', {
            'group': drainGroup,
            'batchesAttempted': _drainGroupBatchCounts[drainGroup],
            'pendingBehind': behind,
          });
          continue;
        }
      }
      _drainGroupBatchCounts[drainGroup] = (_drainGroupBatchCounts[drainGroup] ?? 0) + 1;
      _drainGroupCountedAt[drainGroup] = batchNowSeconds;
      // Compute same-conversation candidates before updating attempt IDs and
      // refusalRetries, so a distinct-file sibling sharing wal.id still passes admits().
      final canClaim = batchConversationId != null &&
          !unclaimableConversationIds.contains(batchConversationId) &&
          isLiveCaptureWal(batch.first, batchNowSeconds);
      final conversationCandidates = <Wal>[];
      var hasHeldSibling = false;
      if (canClaim) {
        // Holds can change without a ledger edit. Check them in the same
        // conversation walk, including rows outside automatic admission.
        for (final wal in drain.conversation(batchConversationId)) {
          if (batchHold?.isHeld(wal) ?? false) {
            hasHeldSibling = true;
            break;
          }
          if (pending(wal) &&
              (selected(wal) || drain.refused(wal)) &&
              (scanned || batch.contains(wal) || admits(wal))) {
            conversationCandidates.add(wal);
            if (conversationCandidates.length > batch.length) break;
          }
        }
      }
      if (batch.first.status == WalStatus.uploadRejected) refusalRetries++;
      for (final wal in batch) {
        attemptedBaseIds.add(wal.id);
        attemptedWalIds.add(walAttemptKey(wal));
      }
      final claimLiveCapture = canClaim &&
          !hasHeldSibling &&
          canClaimLiveCapture(
            batch,
            conversationCandidates,
            batchNowSeconds,
          );
      if (!claimLiveCapture && batchConversationId != null) {
        unclaimableConversationIds.add(batchConversationId);
      }
      if (_isCancelled) {
        Logger.debug("LocalWalSync: Upload cancelled");
        DebugLogManager.logWarning('Local upload cancelled', {
          'batchesUploaded': batchesCompleted,
          'batchesFailed': batchesFailed,
          'walsRemaining': wals.where((w) => w.status == WalStatus.miss).length,
        });
        // Clear the transient syncing flag on WALs not yet uploaded. Do NOT
        // touch status: any WAL already marked `uploaded` is safe on the
        // server and the reconciler will finish it — reverting it here would
        // cause a needless re-upload.
        for (final w in wals) {
          if (w.status != WalStatus.uploaded) {
            w.isSyncing = false;
            w.syncStartedAt = null;
            w.syncEtaSeconds = null;
          }
        }
        await _saveWalsToFile(generation);
        _notifyUpdated(generation);
        break;
      }
      List<File> files = [];
      List<Wal> batchWals = [];
      for (final wal in batch) {
        Logger.debug("sync id ${wal.id} ${wal.timerStart}");
        if (wal.filePath == null) {
          Logger.debug("file path is not found. wal id ${wal.id}");
          wal.markCorrupted();
          corruptedCount++;
          DebugLogManager.logWarning('WAL corrupted: file path missing', {
            'walId': wal.id,
          });
          continue;
        }

        final fullPath = await Wal.getFilePath(wal.filePath);
        if (!_isCurrent(generation) ||
            !_activeWals.containsIdentity(wal) ||
            !isAutoUploadEligible(wal, nowSeconds: batchNowSeconds)) {
          continue;
        }
        Logger.debug("sync wal: ${wal.id} file: $fullPath");

        try {
          if (fullPath == null) {
            Logger.debug("could not construct file path for wal id ${wal.id}");
            wal.markCorrupted();
            corruptedCount++;
            DebugLogManager.logWarning('WAL corrupted: cannot construct path', {
              'walId': wal.id,
            });
            continue;
          }

          File file = File(fullPath);
          if (!file.existsSync()) {
            Logger.debug("file $fullPath does not exist");
            wal.markCorrupted();
            corruptedCount++;
            DebugLogManager.logWarning(
              'WAL corrupted: file not found on disk',
              {'walId': wal.id, 'filePath': wal.filePath ?? ''},
            );
            continue;
          }
          if (wal.isSyncing) continue;
          files.add(file);
          wal.isSyncing = true;
          batchWals.add(wal);
        } catch (e) {
          wal.markCorrupted();
          corruptedCount++;
          Logger.debug(e.toString());
          DebugLogManager.logError(
            e,
            null,
            'WAL corrupted: unexpected error - ${e.toString()}',
            {'walId': wal.id},
          );
        }
      }

      if (files.isEmpty) {
        Logger.debug("Files are empty");
        continue;
      }
      if (await keepIfKnownOutOfMinutes(batchWals, generation)) continue;

      void reportUploadProgress() {
        if (!_isCurrent(generation)) return;
        final done = drain.doneCount;
        progress?.onWalSyncedProgress(
          totalFilesToUpload > 0 ? done / totalFilesToUpload : 0.0,
          phase: SyncPhase.uploadingToCloud,
          currentFile: done,
          totalFiles: totalFilesToUpload,
        );
      }

      reportUploadProgress();

      _notifyUpdated(generation);
      var clockRecoveryAttempted = false;
      try {
        // Upload only — return as soon as the server acknowledges. We do NOT
        // wait for server-side processing here; the reconciler resolves the
        // job_id later. Only WALs that actually became files (batchWals) are
        // mutated — corrupted ones already short-circuited above.
        if (!await reserveRefusalRetries(
          batchWals,
          generation,
          batchNowSeconds,
        )) {
          return resp;
        }
        if (drain.needsClockCheck(_activeWals) &&
            !await reserveClockRecoveryBudget(
              batchWals,
              generation,
              batchNowSeconds,
            )) {
          return resp;
        }
        if (!current() || passCancelled() || burstBudgetReached()) {
          for (final wal in batchWals) {
            wal.isSyncing = false;
          }
          break;
        }
        final audioBounds = syncUploadAudioBounds(batchWals);
        clockRecoveryAttempted = walCaptureTimeClass(batchWals.first, batchNowSeconds) == WalCaptureTimeClass.unknown;
        final oldest = batchWals.reduce(
          (a, b) => a.timerStart <= b.timerStart ? a : b,
        );
        final mobileBatch = isMobileStandardBatchWal(oldest);
        final holdState = mobileBatch ? holdLabel?.call(oldest) ?? 'none' : null;
        final holdRelease = batchHold?.releaseFor(oldest);
        final journalRecovery = mobileBatch ? _journalRecoveryForUpload(batchWals) : null;
        // Use the same original for the seal clock and state. Legacy or
        // mixed files cannot qualify the upload for a latency comparison.
        final pairedSeal = mobileBatch &&
            journalRecovery != WalJournalRecovery.mixed &&
            batchWals.every(
              (wal) =>
                  isMobileStandardBatchWal(wal) &&
                  (wal.sealedAtMs ?? 0) > 0 &&
                  (holdLabel?.call(wal) ?? 'none') == holdState &&
                  wal.recoveredMobileBatchHold == oldest.recoveredMobileBatchHold,
            );
        UploadTrace.instance.prepare(
          firstFilePath: files.first.path,
          oldestId: oldest.id,
          sealedAtSeconds: oldest.timerStart + oldest.seconds,
          holdState: holdState,
          holdSealedAtMs: MobileBatchUploadHold.oldestSealedAtMs(batchWals),
          holdReleaseSealedAtMs: oldest.mobileBatchHold?.sealedAtMs,
          holdReleasedAtMs: holdRelease?.releasedAtMs,
          overlapAtMs: holdRelease?.overlapAtMs,
          sealedAtMs: pairedSeal ? oldest.sealedAtMs : null,
          recovered: oldest.recoveredMobileBatchHold,
          journalRecovery: journalRecovery,
          provenance: _uploadProvenance(batchWals),
          returned: batchWals.where((wal) => wal.recoveredOrphan).length,
        );
        clearEndTagForUncommittedPrefix(batchWals.first, _wals);
        final uploadAbort = Completer<void>();
        _activeUploadAbortSignals.add(uploadAbort);
        late final UploadFilesResult result;
        try {
          result = await withNativeBatchFileLocks(
            files,
            () => _uploadGate.upload(
              files,
              sessionCurrent: () => current() && batchWals.every(_walAdmittedAtLoad),
              onDispatch: () => _observePendantWals(batchWals),
              conversationId: batchWals.first.conversationId,
              captureEvidence: captureEvidenceUploadHeader(batchWals, files),
              recordingSessionId: batchWals.first.recordingSessionId,
              recordingGroup: recordingWaitGroupKey(batchWals.first),
              audioStartSeconds: audioBounds.start,
              audioEndSeconds: audioBounds.end,
              claimLiveCapture: claimLiveCapture,
              geolocation: batchWals.first.geolocation,
              telemetrySource: _uploadTelemetrySource(batchWals),
              heldForUser: batchWals.any((wal) => wal.holdForUser),
              abortTrigger: uploadAbort.future,
            ),
          );
        } finally {
          _activeUploadAbortSignals.remove(uploadAbort);
        }

        for (final wal in batchWals) {
          wal.clearRecordWait();
        }
        _observeNativeUpload(batchWals);
        UploadTrace.instance.accepted(oldest.id);
        UploadHealth.instance.recordAccepted();
        if (result.keptOnDevice) {
          // Phone-first: over this month's cloud minutes. The server kept nothing; the phone does.
          await keepOnPhoneForAllowance(batchWals, generation);
        } else if (result.completed != null) {
          // 200 fast-path: server processed synchronously and returned a result.
          final r = result.completed!;
          final nowSeconds = _now().millisecondsSinceEpoch ~/ 1000;
          resp.newConversationIds.addAll(
            r.newConversationIds.where(
              (id) => !resp.newConversationIds.contains(id),
            ),
          );
          resp.updatedConversationIds.addAll(
            r.updatedConversationIds.where(
              (id) => !resp.updatedConversationIds.contains(id) && !resp.newConversationIds.contains(id),
            ),
          );
          for (final wal in batchWals) {
            if (r.speechDetectedNoText && !r.hasPartialFailure) wal.markSpeechDetectedNoText();
            wal.status = WalStatus.synced;
            wal.isSyncing = false;
            wal.syncStartedAt = null;
            wal.syncEtaSeconds = null;
            if (wal.syncedAt == 0) wal.syncedAt = nowSeconds;
            if (_isCurrent(generation)) listener.onWalSynced(wal);
          }
        } else {
          // 202: audio safely received; processing in the background. Stamp the
          // shared job_id and mark uploaded. The reconciler resolves this to
          // synced / miss(retry) / corrupted out of the critical path. The
          // local file is retained until confirmed synced.
          final now = _now().millisecondsSinceEpoch ~/ 1000;
          _jobPoller.defer(result.jobId!, result.pollAfterMs);
          for (final wal in batchWals) {
            wal.status = WalStatus.uploaded;
            wal.audioEvidence = null;
            wal.jobId = result.jobId;
            wal.custodyDigest = result.sentDigests[wal.fileBasename];
            wal.uploadedAt = now;
            wal.isSyncing = false;
            wal.syncStartedAt = null;
            wal.syncEtaSeconds = null;
          }
          _notifyUpdated(generation);
        }

        if (!result.keptOnDevice) _observePendantWals(batchWals, accepted: true);
        _clearRecoveryMarkers(batchWals, generation);
        onRecordingUploadAccepted?.call(batchWals.first.recordingSessionId);
        batchesCompleted++;
        serverUnavailableStreak = 0;
        reportUploadProgress();
      } on SyncRateLimitedException {
        UploadTrace.instance.noteGate('rate_limited');
        // The cooldown is account-global, so every remaining batch would hit it too.
        DebugLogManager.logEvent('local_upload_rate_limited', {
          'until': '${SyncRateLimiter.instance.until}',
        });
        for (final wal in batchWals) {
          wal.isSyncing = false;
          wal.syncStartedAt = null;
          wal.syncEtaSeconds = null;
        }
        await _saveWalsToFile(generation);
        _notifyUpdated(generation);
        break;
      } on SyncOfflineQueueQuarantinedException {
        // Cutover fence: leave WALs retryable and skip quietly until control allows drain.
        DebugLogManager.logEvent('local_upload_cutover_quarantined', {
          'batchWalIds': batchWals.map((w) => w.id).toList(),
        });
        for (final wal in batchWals) {
          wal.isSyncing = false;
          wal.syncStartedAt = null;
          wal.syncEtaSeconds = null;
        }
        await _saveWalsToFile(generation);
        _notifyUpdated(generation);
        break;
      } on SyncRecoveryWindowExceededException {
        // Clear the in-flight flag on the whole batch first: the members the
        // rejection does NOT prove too old stay `miss` and must not be left
        // rendering as an upload that never finishes.
        for (final wal in batchWals) {
          wal.isSyncing = false;
          wal.syncStartedAt = null;
          wal.syncEtaSeconds = null;
        }
        if (await refuseUnknownCaptureTime(batchWals, generation,
            isolateAfterRefusal: isolateAfterRefusal, attemptedWalIds: attemptedWalIds, walAttemptKey: walAttemptKey)) {
          continue;
        }
        final retired = _retireOutsideRecoveryWindow(batchWals);
        DebugLogManager.logEvent('local_upload_outside_recovery_window', {
          'batchWalIds': batchWals.map((w) => w.id).toList(),
          'retiredWalIds': retired.map((w) => w.id).toList(),
        });
        await _saveWalsToFile(generation);
        _notifyUpdated(generation);
        continue;
      } on SyncInvalidCaptureTimeException catch (e) {
        if (!_isCurrent(generation)) return resp;
        await handleBatchInvalidCaptureTime(
          batchWals,
          generation,
          e,
          isolateAfterRefusal: isolateAfterRefusal,
          attemptedWalIds: attemptedWalIds,
          walAttemptKey: walAttemptKey,
        );
        continue;
      } on SyncUploadHttpException catch (e) {
        if (!_isCurrent(generation)) return resp;
        final definitive = isDefinitiveUploadRefusal(e);
        // A request-level 400/413 proves nothing about every member. Try each
        // retained file once through the same gate before retiring that file.
        if (definitive && batchWals.length > 1) {
          await isolateBatchAfterRefusal(
            batchWals,
            generation,
            isolateAfterRefusal: isolateAfterRefusal,
            attemptedWalIds: attemptedWalIds,
            walAttemptKey: walAttemptKey,
            statusCode: e.statusCode,
          );
          continue;
        }
        final scopedWait = isRecordingScopedSyncWaitReasonCode(e.reasonCode);
        if (e is SyncRecordingWaitException) clockRecoveryAttempted = false;
        _noteUploadAnswer(batchWals, e);
        if (!definitive && !scopedWait) batchesFailed++;
        final authenticationFailed = e.statusCode == 401 || e.statusCode == 403;
        _observeUploadHealth(e, definitive: definitive, scopedWait: scopedWait);
        if (definitive) {
          await applyUploadRefusals(batchWals, generation, e);
        } else {
          for (final wal in batchWals) {
            if (authenticationFailed) {
              // Do not repeat the same denied credentials. A deliberate retry
              // or connectivity recovery can supply fresh authentication.
              wal.retryCount = walMaxAutoRetries;
              wal.lastRetryAt = _now().millisecondsSinceEpoch ~/ 1000;
            }
            wal.isSyncing = false;
            wal.syncStartedAt = null;
            wal.syncEtaSeconds = null;
          }
        }
        DebugLogManager.logError(
          e,
          null,
          'Local upload HTTP failure: ${e.toString()}',
          {
            'batchIndex': batchesCompleted + batchesFailed,
            'filesInBatch': files.length,
            'statusCode': e.statusCode,
            'terminal': definitive,
            // Server-supplied tokens only; an absent reasonCode marks a platform 5xx.
            if (e.reasonCode != null) 'reasonCode': e.reasonCode,
            if (e.retryAfterSeconds != null) 'retryAfterSeconds': e.retryAfterSeconds,
            if (e.recordingWaitSeconds != null) 'recordingWaitSeconds': e.recordingWaitSeconds,
          },
        );
        if (e.statusCode >= 500 && !scopedWait && (e.retryAfterSeconds ?? 0) <= 0) {
          // Unscoped 5xx (e.g. platform shedding under load): the server gave
          // no pacing, so the drain pauses briefly and grows the pause with
          // each consecutive refusal instead of immediately re-uploading the
          // next full batch into the same condition.
          serverUnavailableStreak++;
          final pause = syncServerUnavailablePauseSeconds(
            serverUnavailableStreak,
          );
          DebugLogManager.logEvent('local_upload_server_unavailable_pause', {
            'statusCode': e.statusCode,
            'streak': serverUnavailableStreak,
            'pauseSeconds': pause,
          });
          if (!_isCancelled && _isCurrent(generation)) await _sleep(Duration(seconds: pause));
        }
        if (authenticationFailed) {
          await _saveWalsToFile(generation);
          _notifyUpdated(generation);
          break;
        }
      } catch (e) {
        if (passCancelled()) {
          for (final wal in batchWals) {
            wal.isSyncing = false;
            wal.syncStartedAt = null;
            wal.syncEtaSeconds = null;
          }
          break;
        }
        Logger.debug(
          'Local WAL upload batch failed: $e, continuing with remaining files',
        );
        batchesFailed++;
        UploadHealth.instance.recordFailure(
          isTransientNetworkError(e) ? UploadFailureKind.network : UploadFailureKind.server,
        );
        if (!isTransientNetworkError(e)) {
          resp.localUploadPermanentFailures++;
          resp.localUploadPermanentError = e.toString();
        }
        DebugLogManager.logError(
          e,
          null,
          'Local upload batch failed: ${e.toString()}',
          {
            'batchIndex': batchesCompleted + batchesFailed,
            'filesInBatch': files.length,
            'transient': isTransientNetworkError(e),
          },
        );
        // A name rejection happens before dispatch. Retain the bad file and
        // leave valid siblings eligible without spending their retry budgets.
        for (final wal in batchWals) {
          if (e is InvalidWalContainer && !wal.isRingMarker && !isFramedWalSyncFileName(wal.filePath ?? '')) {
            wal.markUnsupportedAudio();
          }
          wal.isSyncing = false;
          wal.syncStartedAt = null;
          wal.syncEtaSeconds = null;
        }
      } finally {
        // Spend the turn only after entering the gate, including refusals.
        // A crash before that call leaves the durable earned turn intact.
        if (clockRecoveryAttempted) await completeClockRecoveryTurn(generation);
      }

      await _saveWalsToFile(generation);
      await _refreshWatchCoverageFor(batchWals);
      _notifyUpdated(generation);
    }

    // After the uploads, so new audio never waits for these checks. Files they reopen join the next pass.
    if (!liveCaptureOnly && burstBudget == null && _uploadGate.hasActiveRecordingWaits) {
      await _uploadGate.recheckParkedRecordings(
        () => _parkedRecheckCandidates(wals),
        current: () => current() && !passCancelled() && !SyncRateLimiter.instance.isLimited,
      );
    }

    DebugLogManager.logEvent('local_upload_finished', {
      'batchesUploaded': batchesCompleted,
      'batchesFailed': batchesFailed,
      'permanentFailures': resp.localUploadPermanentFailures,
      'corrupted': corruptedCount,
      'newConversations': resp.newConversationIds.length,
      'updatedConversations': resp.updatedConversationIds.length,
    });

    resp.localUploadFailures = batchesFailed;
    if (_isCurrent(generation)) progress?.onWalSyncedProgress(1.0);

    // Uploads just confirmed; sweep expired synced copies now so auto-removal
    // keeps pace with syncing instead of waiting for the next app start.
    try {
      await _removeExpiredSyncedCopies();
    } catch (e) {
      Logger.debug('synced-copy auto-remove sweep failed: $e');
    }
    return resp;
  }

  @override
  Future<SyncLocalFilesResponse?> syncWal({
    required Wal wal,
    IWalSyncProgressListener? progress,
  }) async {
    if (wal.isRingMarker || wal.isSyncing || wal.status == WalStatus.uploaded || wal.status == WalStatus.synced) {
      return null;
    }
    final held = wal.holdForUser;
    final generation = _sessionGeneration;
    final session = SharedPreferencesUtil().accountSession;
    if (held) {
      wal.isSyncing = true;
      heldRevision.value++;
    }
    var reserved = held;
    try {
      await _enqueueBuffer(() => _flush(generation));
      if (!_isCurrent(generation) ||
          session != SharedPreferencesUtil().accountSession ||
          wal.status == WalStatus.synced ||
          wal.status == WalStatus.uploaded) {
        return null;
      }
      if (!held) {
        if (wal.isSyncing) return null;
        wal.isSyncing = true;
        reserved = true;
      }
      return await _syncWal(wal: wal, progress: progress, session: session);
    } finally {
      if (reserved) wal.isSyncing = false;
      if (held && _isCurrent(generation)) heldRevision.value++;
    }
  }

  Future<SyncLocalFilesResponse?> _syncWal({
    required Wal wal,
    required int session,
    IWalSyncProgressListener? progress,
  }) async {
    if (wal.onDeviceOnly) return null;
    // Home's Process now may retry a held refusal after a server fix. It never
    // releases the hold or the automatic drain's consent fence. Deterministic
    // byte/part limits keep their existing no-retry guard.
    if (wal.status == WalStatus.uploadRejected &&
        (!wal.holdForUser ||
            wal.uploadRejectionReason == WalUploadRejection.tooLarge ||
            wal.uploadRejectionReason == WalUploadRejection.tooManyParts ||
            wal.uploadRejectionReason == WalUploadRejection.audioDecodeFailed)) {
      return null;
    }
    final generation = _sessionGeneration;

    final matches = _wals.where((w) => w == wal).toList();
    if (matches.isEmpty) {
      DebugLogManager.logInfo(
        'Single WAL upload skipped — WAL no longer tracked',
        {'walId': wal.id},
      );
      return null;
    }
    final walToSync = matches.first;
    await syncWalCoverageReady();
    if (!_isCurrent(generation)) return null;
    if (!SyncRateLimiter.instance.isLimited && _isRecordingWaiting(walToSync)) throw const SyncRecordingWaitException();
    // A deliberate single-recording retry is a fresh start, so it restores the
    // auto-upload budget a previous failure spent. It costs at most one extra
    // upload for a permanently refused recording: the reconciler spends the
    // whole budget again on the same verdict.
    walToSync.prepareManualRetry();

    var resp = SyncLocalFilesResponse(
      newConversationIds: [],
      updatedConversationIds: [],
    );

    DebugLogManager.logInfo('Single WAL upload started', {
      'walId': wal.id,
      'seconds': wal.seconds,
      'codec': wal.codec.toString(),
    });

    File? walFile;
    if (wal.filePath == null) {
      Logger.debug("file path is not found. wal id ${wal.id}");
      wal.markCorrupted();
      DebugLogManager.logWarning('Single WAL corrupted: file path missing', {
        'walId': wal.id,
      });
    } else {
      try {
        final fullPath = await Wal.getFilePath(wal.filePath);
        if (fullPath == null) {
          Logger.debug("could not construct file path for wal id ${wal.id}");
          wal.markCorrupted();
          DebugLogManager.logWarning(
            'Single WAL corrupted: cannot construct path',
            {'walId': wal.id},
          );
        } else {
          File file = File(fullPath);
          if (!file.existsSync()) {
            Logger.debug("file $fullPath does not exist");
            wal.markCorrupted();
            DebugLogManager.logWarning('Single WAL corrupted: file not found', {
              'walId': wal.id,
            });
          } else {
            walFile = file;
            wal.isSyncing = true;
          }
        }
      } catch (e) {
        wal.markCorrupted();
        Logger.debug(e.toString());
        DebugLogManager.logError(
          e,
          null,
          'Single WAL corrupted: unexpected error - ${e.toString()}',
          {'walId': wal.id},
        );
      }
    }

    _notifyUpdated(generation);

    // File unusable — nothing to upload (avoids a LateInit crash on walFile).
    if (walFile == null) {
      await _saveWalsToFile(generation);
      _notifyUpdated(generation);
      return resp;
    }
    if (await keepIfKnownOutOfMinutes([walToSync], generation)) return resp;
    final uploadFile = walFile;

    try {
      // Upload only — no poll-to-terminal. Reconciler resolves the job later.
      final claimLiveCapture = canClaimLiveCapture(
        [walToSync],
        _wals
            .where(
              (candidate) => candidate.status == WalStatus.miss && candidate.conversationId == walToSync.conversationId,
            )
            .toList(),
        _now().millisecondsSinceEpoch ~/ 1000,
      );
      final audioBounds = syncUploadAudioBounds([walToSync]);
      final mobileBatch = isMobileStandardBatchWal(walToSync);
      final holdRelease = mobileBatchUploadHold?.releaseFor(walToSync);
      UploadTrace.instance.prepare(
        firstFilePath: uploadFile.path,
        oldestId: walToSync.id,
        sealedAtSeconds: walToSync.timerStart + walToSync.seconds,
        holdState: mobileBatch
            ? mobileBatchUploadHold?.label(walToSync) ?? MobileBatchUploadHold.indexedLabel(walToSync)
            : null,
        holdSealedAtMs: walToSync.mobileBatchHold?.sealedAtMs,
        holdReleaseSealedAtMs: walToSync.mobileBatchHold?.sealedAtMs,
        holdReleasedAtMs: holdRelease?.releasedAtMs,
        overlapAtMs: holdRelease?.overlapAtMs,
        sealedAtMs: mobileBatch ? walToSync.sealedAtMs : null,
        recovered: walToSync.recoveredMobileBatchHold,
        journalRecovery: mobileBatch ? _journalRecoveryForUpload([walToSync]) : null,
        provenance: _uploadProvenance([walToSync]),
        returned: walToSync.recoveredOrphan ? 1 : 0,
      );
      clearEndTagForUncommittedPrefix(walToSync, _wals);
      final result = await withNativeBatchFileLocks(
        [uploadFile],
        () => _uploadGate.upload(
          [uploadFile],
          sessionCurrent: () =>
              _isCurrent(generation) &&
              session == SharedPreferencesUtil().accountSession &&
              _walAdmittedAtLoad(walToSync),
          onDispatch: () => _observePendantWals([walToSync]),
          conversationId: walToSync.conversationId,
          captureEvidence: captureEvidenceUploadHeader([walToSync], [uploadFile]),
          recordingSessionId: walToSync.recordingSessionId,
          recordingGroup: recordingWaitGroupKey(walToSync),
          audioStartSeconds: audioBounds.start,
          audioEndSeconds: audioBounds.end,
          claimLiveCapture: claimLiveCapture,
          geolocation: walToSync.geolocation,
          telemetrySource: _uploadTelemetrySource([walToSync]),
          heldForUser: walToSync.holdForUser,
        ),
      );
      walToSync.clearRecordWait();
      // The server took it: a later retry of this file starts a fresh trace.
      UploadTrace.instance.accepted(walToSync.id);
      UploadHealth.instance.recordAccepted();
      mobileBatchUploadHold?.forget(walToSync);

      _observeNativeUpload([walToSync]);
      if (result.keptOnDevice) {
        walToSync.holdForUser = false;
        await keepOnPhoneForAllowance([walToSync], generation);
      } else if (result.completed != null) {
        walToSync.holdForUser = false;
        final r = result.completed!;
        resp.newConversationIds.addAll(
          r.newConversationIds.where(
            (id) => !resp.newConversationIds.contains(id),
          ),
        );
        resp.updatedConversationIds.addAll(
          r.updatedConversationIds.where(
            (id) => !resp.updatedConversationIds.contains(id) && !resp.newConversationIds.contains(id),
          ),
        );
        if (r.speechDetectedNoText && !r.hasPartialFailure) walToSync.markSpeechDetectedNoText();
        walToSync.status = WalStatus.synced;
        walToSync.isSyncing = false;
        walToSync.syncStartedAt = null;
        walToSync.syncEtaSeconds = null;
        if (walToSync.syncedAt == 0) {
          walToSync.syncedAt = _now().millisecondsSinceEpoch ~/ 1000;
        }
        DebugLogManager.logInfo('Single WAL upload succeeded (fast-path)', {
          'walId': wal.id,
        });
        if (_isCurrent(generation)) listener.onWalSynced(wal);
      } else {
        final now = _now().millisecondsSinceEpoch ~/ 1000;
        walToSync.status = WalStatus.uploaded;
        walToSync.audioEvidence = null;
        walToSync.jobId = result.jobId;
        walToSync.custodyDigest = result.sentDigests[walToSync.fileBasename];
        _jobPoller.defer(result.jobId!, result.pollAfterMs);
        walToSync.uploadedAt = now;
        walToSync.isSyncing = false;
        walToSync.syncStartedAt = null;
        walToSync.syncEtaSeconds = null;
        DebugLogManager.logInfo('Single WAL uploaded; reconciler will finish', {
          'walId': wal.id,
        });
        _notifyUpdated(generation);
      }
      if (!result.keptOnDevice) _observePendantWals([walToSync], accepted: true);
      onRecordingUploadAccepted?.call(walToSync.recordingSessionId);
    } on SyncRateLimitedException {
      UploadTrace.instance.noteGate('rate_limited');
      // Account-level rate limit — leave the WAL pending without consuming its
      // retry budget. The global upload gate owns the cooldown.
      DebugLogManager.logEvent('single_wal_rate_limited', {'walId': wal.id});
      walToSync.isSyncing = false;
      walToSync.syncStartedAt = null;
      walToSync.syncEtaSeconds = null;
      await _saveWalsToFile(generation);
      _notifyUpdated(generation);
      if (walToSync.holdForUser) rethrow;
      return resp;
    } on SyncOfflineQueueQuarantinedException {
      DebugLogManager.logEvent('single_wal_cutover_quarantined', {
        'walId': wal.id,
      });
      walToSync.isSyncing = false;
      walToSync.syncStartedAt = null;
      walToSync.syncEtaSeconds = null;
      await _saveWalsToFile(generation);
      _notifyUpdated(generation);
      if (walToSync.holdForUser) rethrow;
      return resp;
    } on SyncRecoveryWindowExceededException {
      // Terminal: older than the server's automatic-recovery window. A manual
      // retry cannot succeed either, so stop presenting it as retryable work.
      walToSync.isSyncing = false;
      walToSync.syncStartedAt = null;
      walToSync.syncEtaSeconds = null;
      if (await refuseUnknownCaptureTime([walToSync], generation)) return resp;
      if (!syncWalHasUnresolvedCoverage(walToSync.filePath)) walToSync.markOutsideRecoveryWindow();
      final retired = _retireOutsideRecoveryWindow([walToSync]);
      DebugLogManager.logEvent('single_wal_outside_recovery_window', {
        'walId': wal.id,
        'retiredWalIds': retired.map((w) => w.id).toList(),
      });
      await _saveWalsToFile(generation);
      _notifyUpdated(generation);
      return resp;
    } on SyncInvalidCaptureTimeException catch (e) {
      await handleSingleInvalidCaptureTime(walToSync, generation, e);
      return resp;
    } on SyncUploadHttpException catch (e) {
      if (isDefinitiveUploadRefusal(e)) {
        final reason = uploadRejectionReasonForHttpException(e);
        await applyUploadRefusal(
          walToSync,
          generation,
          reason: reason,
          statusCode: e.statusCode,
        );
        DebugLogManager.logEvent('single_wal_terminal_http_refusal', {
          'walId': wal.id,
          'statusCode': e.statusCode,
        });
        await _saveWalsToFile(generation);
        _notifyUpdated(generation);
        return resp;
      }
      _observeUploadHealth(
        e,
        definitive: false,
        scopedWait: isRecordingScopedSyncWaitReasonCode(e.reasonCode),
      );
      _noteUploadAnswer([walToSync], e);
      if (e.statusCode == 401 || e.statusCode == 403) {
        walToSync.retryCount = walMaxAutoRetries;
        walToSync.lastRetryAt = _now().millisecondsSinceEpoch ~/ 1000;
      }
      walToSync.isSyncing = false;
      walToSync.syncStartedAt = null;
      walToSync.syncEtaSeconds = null;
      await _saveWalsToFile(generation);
      rethrow;
    } catch (e) {
      UploadHealth.instance.recordFailure(
        isTransientNetworkError(e) ? UploadFailureKind.network : UploadFailureKind.server,
      );
      if (e is InvalidWalContainer) {
        walToSync.markUnsupportedAudio();
      } else {
        walToSync.retryCount++;
      }
      Logger.debug('Single WAL upload failed: $e');
      DebugLogManager.logError(
        e,
        null,
        'Single WAL upload failed: ${e.toString()}',
        {'walId': wal.id},
      );
      walToSync.isSyncing = false;
      walToSync.syncStartedAt = null;
      walToSync.syncEtaSeconds = null;
      await _saveWalsToFile(generation);
      _notifyUpdated(generation);
      rethrow;
    }

    _clearRecoveryMarkers([walToSync], generation);
    await _saveWalsToFile(generation);
    await _refreshWatchCoverageFor([walToSync]);
    _notifyUpdated(generation);

    if (_isCurrent(generation)) progress?.onWalSyncedProgress(1.0);
    return resp;
  }

  /// Retires the recordings a `backfill_lookback_exceeded` rejection proves the
  /// server will never accept, and only those.
  ///
  /// The backend decides the lookback from the OLDEST capture in the upload
  /// (`classify_sync_lane` measures `now - oldest_capture_at`), so a rejection
  /// only proves that one recording is outside the window — a batch mixes ages,
  /// and retiring all of it would strand recordings the server would still take.
  /// Everything captured no later than the proven-too-old one is necessarily
  /// outside the window as well, so the whole tail retires in one pass instead
  /// of costing another doomed upload per recording. The rest of the batch stays
  /// `miss` and re-forms into a batch without the poison on the next drain.
  List<Wal> _retireOutsideRecoveryWindow(List<Wal> rejectedBatch) {
    if (rejectedBatch.isEmpty) return const [];
    final provenTooOld = rejectedBatch.map((w) => w.timerStart).reduce(min);
    final retired = _wals
        .where(
          (w) =>
              !w.holdForUser &&
              w.status == WalStatus.miss &&
              w.storage == WalStorage.disk &&
              w.timerStart <= provenTooOld &&
              walCaptureTimeKnown(w) &&
              !syncWalHasUnresolvedCoverage(w.filePath),
        )
        .toList();
    for (final wal in retired) {
      wal.markOutsideRecoveryWindow();
    }
    return retired;
  }

  Future<bool> _localFileExists(Wal wal) async {
    if (wal.filePath == null) return false;
    final p = await Wal.getFilePath(wal.filePath);
    if (p == null) return false;
    return File(p).exists(); // Off the UI isolate's thread: publish runs on it.
  }

  /// Resolve WALs sitting in [WalStatus.uploaded] by polling their server job
  /// — out of the upload critical path. Returns the new/updated conversation
  /// ids from jobs that reached a terminal state this pass so the caller can
  /// surface them to the UI.
  ///
  /// Idempotent and safe to run repeatedly and concurrently with an upload:
  /// it only touches `uploaded` WALs, and the upload loop only ever touches
  /// `miss` WALs, so the two never contend for the same recording. WALs are
  /// grouped by their shared `jobId` (batched upload → one job : N WALs).
  Future<SyncLocalFilesResponse> reconcileUploadedWals({bool Function()? dispatchHeld}) {
    final active = _reconcileInFlight;
    if (active != null) return active;
    if ((_nextReconcilePassAt != null && _now().isBefore(_nextReconcilePassAt!)) || !_jobPoller.beginPass()) {
      return Future.value(
        SyncLocalFilesResponse(
          newConversationIds: [],
          updatedConversationIds: [],
        ),
      );
    }
    final pass = _reconcileUploadedWals(dispatchHeld: dispatchHeld);
    _reconcileInFlight = pass;
    return pass.whenComplete(() {
      if (identical(_reconcileInFlight, pass)) _reconcileInFlight = null;
      _nextReconcilePassAt = _now().add(reconcilePassInterval);
      _jobPoller.endPass();
    });
  }

  /// A row read before an await may have changed by the time the pass writes
  /// it: an upload may have claimed it under a new job, retention may have
  /// released it, or another path may have finished it. Only a row this sync
  /// still owns, still `uploaded` under the same job handle (blank = none),
  /// may be moved.
  bool _stillUploadedUnder(Wal wal, String? jobId) =>
      wal.status == WalStatus.uploaded &&
      (wal.jobId?.trim() ?? '') == (jobId?.trim() ?? '') &&
      _activeWals.containsIdentity(wal);
}

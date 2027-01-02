// Sync orchestration provider: wires the WAL service into the widget tree,
// owns connectivity-aware retry/cooldown, and routes sync intents through the
// shared RecordingTransferCoordinator recovery owner.
//
// It configures that coordinator instead of replacing it -- startup, retry,
// cooldown and UI intents must all reach the same request owner or concurrent
// passes double-upload (app/lib/services/capture/OWNERSHIP.md,
// app/lib/services/wals/CUSTODY.md).
import 'package:omi/utils/wal_sync_upload.dart';
import 'package:provider/provider.dart' show ReadContext;
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/wals/audio_backlog.dart';
import 'package:omi/services/wals/custody_legacy_projection.dart';
import 'package:omi/services/wals/custody_state_machine.dart';
import 'package:omi/utils/features/custody_stage2.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';
import 'package:omi/utils/analytics/lag_work_registry.dart';
import 'dart:async';
import 'dart:collection';
import 'package:omi/services/wals/wal_derived_views.dart';
import 'package:omi/providers/synced_history_pager.dart';
import 'package:omi/services/wals/wal_cold_history.dart';

import 'package:omi/services/wals/periodic_recording_sync.dart';
import 'package:omi/services/wals/ring_storage_sync.dart';
import 'package:omi/services/wals/backlog_pacing.dart';

import 'package:flutter/foundation.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/http/api/sync_job_cancel.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/capture/capture_stall_detector.dart';
import 'package:omi/services/connectivity_service.dart';
import 'package:omi/services/experiments/pendant_ring_drain_gate.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/phone_first/phone_first.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/sync_health_watchdog.dart';
import 'package:omi/services/wals.dart';
import 'package:omi/pages/conversations/recording_blocks.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/other/time_utils.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/utils/audio_player_utils.dart';
import 'package:omi/utils/conversation_sync_utils.dart';
import 'package:omi/utils/sync/offline_processing_display.dart';
import 'package:omi/utils/sync/audio_pipeline_status.dart';
import 'package:omi/utils/sync/auto_upload_gate.dart';
import 'package:omi/services/wals/upload_health.dart';
import 'package:omi/utils/waveform_utils.dart';

part 'sync_recording_actions.dart';
part 'recording_transfer_drain.dart';

enum WalStatusFilter { pending, synced, corrupted }

enum WalDisplayFilter { all, pending, synced }

List<SyncedConversationPointer> sortSyncedConversationPointers(Iterable<SyncedConversationPointer> pointers) {
  final sorted = List<SyncedConversationPointer>.from(pointers);
  sorted.sort((a, b) {
    final aDate = a.conversation.startedAt ?? a.conversation.createdAt;
    final bDate = b.conversation.startedAt ?? b.conversation.createdAt;
    return bDate.compareTo(aDate);
  });
  return sorted;
}

/// Offline Sync's older history per provider. Held outside the class so stand-ins
/// that implement [SyncProvider] need no new members: they simply have none.
final _syncedHistory = Expando<SyncedHistoryPager>('syncedHistory');

extension SyncedHistoryAccess on SyncProvider {
  /// Pages of history that live only in wal_index.sqlite; null for stand-ins.
  SyncedHistoryPager? get syncedHistory => _syncedHistory[this];

  /// Lets a stand-in provider show cold history in widget and render tests.
  @visibleForTesting
  set syncedHistory(SyncedHistoryPager? pager) => _syncedHistory[this] = pager;
}

class SyncProvider extends ChangeNotifier implements IWalServiceListener, IWalSyncProgressListener {
  /// Machine-readable error state consumed by sync surfaces, which own the
  /// localized copy. Providers must not embed user-facing English in state.
  static const invalidSyncFileCode = InvalidWalContainer.code;
  static const pendingUploadErrorCode = 'sync_pending_upload';

  static bool isPendingUploadError(String? message) => message == pendingUploadErrorCode;

  // Services
  final AudioPlayerUtils _audioPlayerUtils = AudioPlayerUtils.instance;
  final IWalService? _walServiceOverride;
  final SyncUploadGate _uploadGate;
  int _syncWorkToken = 0;
  int _phaseWorkToken = 0;
  int _phaseWorkGeneration = -1;
  SyncPhase? _workPhase;

  void _endPhaseWork() {
    lagWork.end(_phaseWorkToken);
    _phaseWorkToken = 0;
    _phaseWorkGeneration = -1;
    _workPhase = null;
  }

  final bool _startBackgroundSync;
  final Future<void> Function(LocalWalSyncImpl phone) _waitForWalReady;
  final Future<void> Function() _startRecovery;
  final Future<void> Function(WakeTrigger trigger) _wakeTransfer;
  final SyncTransferKeepAlive _keepAlive;
  PeriodicRecordingSync? _periodicSync;
  final CaptureWedgeMonitor _captureWedgeMonitor;

  /// Completes after WAL loading and startup fair-use reconciliation finish.
  @visibleForTesting
  late final Future<void> initialized;

  // WAL management
  List<Wal> _allWals = [];
  List<Wal> get allWals => _allWals;
  bool _disposedForHistory = false;
  WalDerivedViews? _derived;
  List<Wal>? _derivedSource;
  int _derivedLength = -1;
  bool _loadedInventory = false;

  BacklogInputs _backlogInputs() {
    final syncs = _deviceSyncs;
    final observation = syncs?.ring.backlogObservation;
    var device = syncs?.fleetRingDeviceId ?? observation?.device;
    final paired = globalNavigatorKey.currentContext?.read<DeviceProvider?>();
    final current = paired?.connectedDevice;
    if (current != null && WalSyncs.isRingBufferFirmware(current.firmwareRevision)) {
      device ??= current.id;
    }
    if (device == null && syncs != null && syncs.attachedDeviceId == null) {
      final saved = SharedPreferencesUtil().accountSavedDevice;
      if (saved.id.isNotEmpty && WalSyncs.isRingBufferFirmware(saved.firmwareRevision)) device = saved.id;
    }
    final bytes = current != null && current.id == device ? paired?.ringStatus?.usedBytes : null;
    return (loading: !_loadedInventory || _isLoadingWals, device: device, ring: observation, usedBytes: bytes);
  }

  WalDerivedViews get derivedWals {
    final source = allWals;
    if (_derived == null) {
      _derived = WalDerivedViews(source, backlogInputs: _backlogInputs, onPendingWorkExpired: () {
        if (!_isDisposed) notifyListeners();
      });
    } else if (!identical(source, _derivedSource) || source.length != _derivedLength) {
      // A new inventory snapshot usually differs by a row or two; adopt it
      // incrementally instead of re-deriving the whole synced history.
      _derived!.sync(source);
    }
    _derivedSource = source;
    _derivedLength = source.length;
    _derived!.nativeLosses = _deviceSyncs?.phone.nativeLosses ?? const {};
    _derived!.refresh();
    return _derived!;
  }

  // IWalService.getSyncs is dynamic. Resolve the concrete ledger once at
  // this boundary so Dart can statically dispatch its custody extensions.
  LocalWalSyncImpl get _phoneLedger => _walService.getSyncs().phone as LocalWalSyncImpl;

  int get phoneOnlyPendingSeconds => derivedWals.phoneOnlyPendingSeconds;
  bool get hasPhoneOnlyPending => derivedWals.hasPhoneOnlyPending;
  bool get canReviewPhoneRecordings => derivedWals.hasReviewCandidates && _phoneLedger.canReviewPhoneRecordings;

  /// Recordings the user may pick, one by one, for cloud transcription. Nothing is selected for them.
  List<Wal> get phoneReviewCandidates => canReviewPhoneRecordings ? _phoneLedger.phoneReviewCandidates : const [];

  Wal? phoneReviewCandidate(String id) => canReviewPhoneRecordings ? _phoneLedger.phoneReviewCandidate(id) : null;

  PhoneRecordingReview? reviewPhoneRecordings(Iterable<Wal> selected) =>
      canReviewPhoneRecordings ? _phoneLedger.reviewPhoneRecordings(selected) : null;

  Future<bool> confirmPhoneRecordings(PhoneRecordingReview review) async {
    final generation = _sessionGeneration;
    if (_deviceSyncs?.transfersHeldForClear == true || !await _phoneLedger.confirmPhoneRecordings(review)) return false;
    if (!_isCurrent(generation)) return false;
    // A historical upload needs a backlog pass. A live-tail wake only sends
    // recent recordings. A full manual retry would also start a pendant read.
    await syncWals(trigger: WakeTrigger.phoneBacklogReady);
    return true;
  }

  List<Wal> get pendingSyncWals => derivedWals.syncing;
  List<Wal> get attentionWals => derivedWals.attention;
  List<Wal> get refusedWals => derivedWals.refused;
  List<Wal> get pendingWorkWals => derivedWals.pendingWork;

  bool _isLoadingWals = false;
  bool get isLoadingWals => _isLoadingWals;

  // Memoization cache for displaySortedWals — see getter below.
  int _sortedViewRevision = -1;
  List<Wal>? _sortedCache;
  List<Wal>? _sortedSource;
  List<(Wal, int)>? _sortedInput;
  var _backlog = _BacklogBlocks();
  @visibleForTesting
  int get backlogChangesForTesting => _backlog.changes;
  @visibleForTesting
  CaptureStallSnapshotBuilder<Wal> get stallBuilderForTesting => _stallSnapshotBuilder;
  final _stallSnapshotBuilder = CaptureStallSnapshotBuilder<Wal>(
    idOf: (w) => w.id,
    statusOf: (w) => w.status,
    statusNameOf: (w) => w.status.name,
    retryCountOf: (w) => w.retryCount,
    isOnConnectedDevice: (w, id) =>
        (w.storage == WalStorage.sdcard || w.storage == WalStorage.flashPage) && w.device == id,
    secondsOf: (w) => w.seconds,
    deviceSlotOf: captureStallDeviceSlot,
    storageOffsetOf: (w) => w.storageOffset,
    downloadFractionOf: (w) => w.deviceDownloadFraction,
  );

  // Transfer callbacks can arrive once per flash page/chunk. Keep the state
  // current, but bound background inventory reads and scalar UI publications.
  static const _uiPublishInterval = Duration(milliseconds: 100);

  Timer? _walUpdateTimer;
  Future<void>? _walUpdateRefresh;
  bool _walUpdatePending = false;
  Timer? _progressNotifyTimer;

  /// The app's foreground state ([RecordingTransferCoordinator.foregroundState] in production).
  final ValueListenable<bool> _foregroundState;
  bool get _foreground => _foregroundState.value;
  final BacklogPacing _backlogPacing;

  /// When the app last left the foreground, or this process began when it was never in front (a
  /// background relaunch): the start of the stretch a paced drain still uploads.
  DateTime _backgroundedAt = DateTime.now();

  /// A publication withheld in the background, delivered once on return to the foreground.
  bool _notifyDeferred = false;
  bool _walViewsDeferred = false; // A locked refresh skipped the views; resume rebuilds them once.

  @visibleForTesting
  bool get hasDeferredNotification => _notifyDeferred;

  @override
  void notifyListeners() {
    // Any publication already delivers the latest progress; a queued progress
    // callback would only publish the same state again.
    _progressNotifyTimer?.cancel();
    _progressNotifyTimer = null;
    if (!_foreground) {
      // State stays current; only the widget rebuilds wait for someone to look.
      _notifyDeferred = true;
      return;
    }
    _notifyDeferred = false;
    super.notifyListeners();
  }

  void _onForegroundChanged() {
    if (_isDisposed) return;
    if (!_foreground) {
      _backgroundedAt = DateTime.now();
      return;
    }
    _backlogPacing.end();
    if (_walViewsDeferred) _walUpdatePending = true;
    _scheduleWalUpdate();
    if (_notifyDeferred) notifyListeners();
  }

  // Storage filter
  WalStorage? _storageFilter;
  WalStorage? get storageFilter => _storageFilter;

  // Status filter (used by SyncPage)
  WalStatusFilter _statusFilter = WalStatusFilter.pending;
  WalStatusFilter get statusFilter => _statusFilter;

  void setStatusFilter(WalStatusFilter filter) {
    _statusFilter = filter;
    notifyListeners();
  }

  List<Wal> get pendingWals => derivedWals.legacyPending;
  List<Wal> get syncedWals => derivedWals.synced;
  List<Wal> get corruptedWals => derivedWals.corrupted;
  List<Wal> get uploadedWals => derivedWals.uploaded;
  List<Wal> get pendingDeletableWals => derivedWals.deletable;
  int get pendingStatusCount => derivedWals.legacyPendingCount;
  int get syncedStatusCount => derivedWals.syncedCount;
  int get corruptedStatusCount => derivedWals.corruptedCount;

  bool get isRateLimited => SyncRateLimiter.instance.isLimited;
  DateTime? get rateLimitedUntil => SyncRateLimiter.instance.until;
  RateLimitReason? get rateLimitReason => SyncRateLimiter.instance.reason;

  List<Wal> get filteredByStatusWals {
    switch (_statusFilter) {
      case WalStatusFilter.pending:
        return pendingWals;
      case WalStatusFilter.synced:
        return syncedWals;
      case WalStatusFilter.corrupted:
        return corruptedWals;
    }
  }

  // ─────────────────────────────────────────
  // Redesigned auto-sync page: unified self-describing list
  // (additive — does not touch the legacy SyncPage API above)
  // ─────────────────────────────────────────

  /// All recordings, newest first. The redesigned list shows synced and
  /// unsynced recordings together so backed-up work is never hidden behind a
  /// tab the user has to discover.
  ///
  /// A refresh returns a new list even when only mutable progress/status fields
  /// changed. Validate membership and captured sort keys once per new inventory
  /// instead of re-sorting history on every chunk. Capturing timerStart also
  /// detects the device replacing an estimated timestamp in place.
  List<Wal> get displaySortedWals {
    final sortRevision = derivedWals.sortRevision;
    final cached = _sortedCache;
    final previous = _sortedInput;
    if (cached != null && previous != null && previous.length == _allWals.length) {
      if (identical(_sortedSource, _allWals) && _sortedViewRevision == sortRevision) return cached;
      var unchanged = true;
      for (var i = 0; i < _allWals.length; i++) {
        final wal = _allWals[i];
        if (!identical(previous[i].$1, wal) || previous[i].$2 != wal.timerStart) {
          unchanged = false;
          break;
        }
      }
      if (unchanged) {
        _sortedSource = _allWals;
        _sortedViewRevision = sortRevision;
        return cached;
      }
    }
    _sortedSource = _allWals;
    _sortedViewRevision = sortRevision;
    _sortedInput = [for (final wal in _allWals) (wal, wal.timerStart)];
    final list = _allWals.where((wal) => !wal.isRingMarker).toList();
    list.sort((a, b) => b.timerStart.compareTo(a.timerStart));
    _sortedCache = list;
    return list;
  }

  int _countWhere(bool Function(WalSyncDisplayState) test) =>
      derivedWals.displayCounts.entries.where((entry) => test(entry.key)).fold(0, (sum, entry) => sum + entry.value);

  int get syncingWalsCount => _countWhere((s) => s == WalSyncDisplayState.syncing);
  int get syncedWalsCount => _countWhere((s) => s == WalSyncDisplayState.synced);
  int get waitingWalsCount => _countWhere((s) => s == WalSyncDisplayState.waiting || s == WalSyncDisplayState.syncing);

  /// Recordings that need the user's attention: a sync failed (auto-retries
  /// exhausted), the file is unreadable, or the server permanently refused it
  /// for being too old. Surfaced explicitly so a failure is never mistaken for
  /// a recording that simply hasn't synced yet.
  int get needsAttentionWalsCount => _countWhere(
        (s) =>
            s == WalSyncDisplayState.failed ||
            s == WalSyncDisplayState.corrupted ||
            s == WalSyncDisplayState.outsideRecoveryWindow ||
            s == WalSyncDisplayState.unsupportedAudio,
      );

  /// Explicit Retry restores transient budgets; deterministic refusals are
  /// owned by the persisted daily recovery schedule.
  List<Wal> get retryableAttentionWals => derivedWals.retryable;

  /// Retry every recording in [retryableAttentionWals]. The automatic drain
  /// skips a recording once its budget is spent, so a plain [syncWals] from
  /// the Needs Attention card left every one of them where it was; grant the
  /// fresh budget a per-recording Retry gives ([syncWal]) before draining.
  Future<void> retryNeedsAttentionWals() async {
    for (final wal in retryableAttentionWals) {
      wal.prepareManualRetry();
    }
    await syncWals();
  }

  /// Durable HTTP refusals that automatic connectivity wakes must never retry.
  /// Count-only operator feedback for the UI lane; no per-row repair gesture.
  WalRefusalSummary get refusalSummary => derivedWals.refusalSummary();

  int get terminallyFailedWalsCount => derivedWals.statusCounts[WalStatus.uploadRejected] ?? 0;

  int get retryingWalsCount => _countWhere((s) => s == WalSyncDisplayState.retrying);

  /// Filtered + sorted list for the redesigned page's segmented filter.
  List<Wal> walsForDisplayFilter(WalDisplayFilter filter) {
    bool keep(Wal w) {
      switch (filter) {
        case WalDisplayFilter.all:
          return true;
        case WalDisplayFilter.pending:
          return w.status != WalStatus.corrupted &&
              w.status != WalStatus.outsideRecoveryWindow &&
              w.status != WalStatus.unsupportedAudio &&
              w.status != WalStatus.uploadRejected &&
              w.syncDisplayState != WalSyncDisplayState.synced;
        case WalDisplayFilter.synced:
          return w.syncDisplayState == WalSyncDisplayState.synced;
      }
    }

    return displaySortedWals.where(keep).toList();
  }

  List<Wal> get filteredWals {
    if (_storageFilter == null) {
      return _allWals;
    }

    // SD Card filter: show WALs on SD card OR transferred from SD card
    if (_storageFilter == WalStorage.sdcard) {
      return _allWals
          .where((wal) => wal.storage == WalStorage.sdcard || wal.originalStorage == WalStorage.sdcard)
          .toList();
    }

    // Flash Page filter: show WALs on flash page OR transferred from flash page
    if (_storageFilter == WalStorage.flashPage) {
      return _allWals
          .where((wal) => wal.storage == WalStorage.flashPage || wal.originalStorage == WalStorage.flashPage)
          .toList();
    }

    // Phone filter: show WALs on phone that are NOT originally from SD card or flash page
    if (_storageFilter == WalStorage.disk || _storageFilter == WalStorage.mem) {
      return _allWals
          .where(
            (wal) =>
                (wal.storage == WalStorage.disk || wal.storage == WalStorage.mem) &&
                wal.originalStorage != WalStorage.sdcard &&
                wal.originalStorage != WalStorage.flashPage,
          )
          .toList();
    }

    // Other filters
    return _allWals.where((wal) => wal.storage == _storageFilter).toList();
  }

  // Sync state
  SyncState _syncState = const SyncState();
  SyncState get syncState => _syncState;

  // Track WAL processing progress
  int _totalWalsToProcess = 0;
  int _walsProcessedCount = 0;
  Set<String> _uploadedWalIdsAtSyncStart = const {};
  final Set<String> _trackedServerJobWalIds = {};
  bool _isDisposed = false;
  late bool _rateLimitWasActive;

  /// Bumped on [clearUserData]. Capture at admission; never re-read after an
  /// await. Adopting the live counter would publish stale work into the session
  /// that replaced it.
  int _sessionGeneration = 0;

  /// Generation of in-flight sync/drain/reconcile. Coordinator callbacks must
  /// use this token, not `_sessionGeneration` at callback time. -1 means no
  /// admitted work. Cleared only by [clearUserData] / dispose, not by adopting
  /// a newer session.
  int _admittedWorkGeneration = -1;

  // Computed properties for backward compatibility
  List<Wal> get missingWals => derivedWals.missing;

  /// Offline Sync chip seconds; copies of saved conversations ([walIsConversationCopy]) are being checked.
  int get missingWalsInSeconds {
    return custodyOwnerEnabled ? audioBacklog.knownSeconds : derivedWals.pendingNonConversationSeconds;
  }

  /// Missing WALs that are still on device storage (SD card or Limitless flash page)
  /// These are files that need to be downloaded from the hardware device
  List<Wal> get missingWalsOnDevice =>
      missingWals.where((w) => w.storage == WalStorage.sdcard || w.storage == WalStorage.flashPage).toList();

  /// Phone-local recordings still waiting to be uploaded for transcription —
  /// the backlog a transcription outage or offline capture leaves behind.
  /// Uploads that already reached the server (`uploaded`, processing there)
  /// count too: their transcripts are still pending. Device-side files are
  /// [missingWalsOnDevice], a different drain.
  List<Wal> get pendingLocalTranscriptionWals => pendingWals.where((w) => w.storage == WalStorage.disk).toList();

  // Backward compatibility getters
  bool get isSyncing => _syncState.isSyncing;
  bool get syncCompleted => _syncState.isCompleted;
  bool get isFetchingConversations => _syncState.isFetchingConversations;
  double get walsSyncedProgress => _syncState.progress;
  double? get syncSpeedKBps => _syncState.speedKBps;
  List<SyncedConversationPointer> get syncedConversationsPointers {
    return sortSyncedConversationPointers(_syncState.syncedConversations);
  }

  String? get syncError => _syncState.errorMessage;
  Wal? get failedWal => _syncState.failedWal;
  SyncMethod? get currentSyncMethod => _syncState.syncMethod;

  // Flash page (Limitless) sync state
  bool get isFlashPageSyncing => _walService.getSyncs().isFlashPageSyncing;

  /// Applies the auto-remove synced-copies retention preference immediately
  /// (called when the user enables the toggle). Best-effort; failures are
  /// swallowed — the sweep re-runs on the next sync pass regardless.
  Future<void> applySyncedCopyRetention() async {
    try {
      await _walService.getSyncs().phone.applySyncedCopyRetention();
    } catch (_) {}
  }

  /// Get a WAL by ID from the current list
  Wal? getWalById(String walId) {
    try {
      return _allWals.firstWhere((w) => w.id == walId);
    } catch (e) {
      return null;
    }
  }

  // Audio playback delegates
  bool get isProcessingAudio => _audioPlayerUtils.isProcessingAudio;
  Duration get currentPosition => _audioPlayerUtils.currentPosition;
  Duration get totalDuration => _audioPlayerUtils.totalDuration;
  double get playbackProgress => _audioPlayerUtils.playbackProgress;

  IWalService get _walService => _walServiceOverride ?? ServiceManager.instance().wal;

  SyncProvider({
    IWalService? walService,
    SyncUploadGate? uploadGate,
    @visibleForTesting bool startBackgroundSync = true,
    @visibleForTesting Future<void> Function(LocalWalSyncImpl phone)? waitForWalReady,
    @visibleForTesting Future<void> Function()? startRecovery,
    @visibleForTesting Future<void> Function(WakeTrigger trigger)? wakeTransfer,
    @visibleForTesting SyncTransferKeepAlive? keepAlive,
    @visibleForTesting CaptureWedgeMonitor? captureWedgeMonitor,
    @visibleForTesting ValueListenable<bool>? foregroundState,
    @visibleForTesting BacklogPacing? backlogPacing,
  })  : _walServiceOverride = walService,
        _uploadGate = uploadGate ?? SyncUploadGate.instance,
        _startBackgroundSync = startBackgroundSync,
        _waitForWalReady = waitForWalReady ?? ((phone) => phone.walReady),
        _startRecovery = startRecovery ?? (() => RecordingTransferCoordinator.instance.wake(WakeTrigger.startup)),
        _wakeTransfer = wakeTransfer ?? ((trigger) => RecordingTransferCoordinator.instance.wake(trigger)),
        _keepAlive = keepAlive ?? SyncTransferKeepAlive.instance,
        _captureWedgeMonitor = captureWedgeMonitor ?? CaptureWedgeMonitor.instance,
        _foregroundState = foregroundState ?? RecordingTransferCoordinator.instance.foregroundState,
        _backlogPacing = backlogPacing ?? BacklogPacing.instance {
    _foregroundState.addListener(_onForegroundChanged);
    _backlogPacing.onChargingStarted = _onChargingStarted;
    _walService.subscribe(this, this);
    _audioPlayerUtils.addListener(_onAudioPlayerStateChanged);
    _rateLimitWasActive = SyncRateLimiter.instance.isLimited;
    SyncRateLimiter.instance.addListener(_onRateLimiterChanged);
    UploadHealth.instance.addListener(_onUploadHealthChanged);
    initialized = _initializeProvider();
  }

  bool _isCurrent(int generation) => !_isDisposed && generation >= 0 && generation == _sessionGeneration;

  /// Seal the last accepted audio before invalidating its sync generation.
  Future<bool> clearUserDataAfterCapture(Future<bool> capture, {required String ownerUid}) async {
    final generation = _sessionGeneration;
    try {
      return await capture;
    } finally {
      if (_isCurrent(generation)) clearUserData(ownerUid: ownerUid);
    }
  }

  /// Wipes published sync state and invalidates in-flight work. Durable WAL
  /// writes already issued stay bound to the account that admitted them; their
  /// completion must not publish into the next session.
  void clearUserData({String? ownerUid}) {
    _endPhaseWork();
    _cancelQueuedWalUpdates();
    _walUpdateRefresh = null;
    _sessionGeneration++;
    _admittedWorkGeneration = -1;
    if (_startBackgroundSync) RecordingTransferCoordinator.instance.cancelManualRingSync();
    _walService.getSyncs().clearUserData(ownerUid: ownerUid);
    final syncs = _deviceSyncs;
    if (_startBackgroundSync && syncs != null) {
      // A holdout decision belongs to the launch's signed-in account.
      _configureRingDrain(syncs, independentDrainAllowed: true);
    }
    // The capture monitor singleton outlives the provider: without this, the
    // previous account's unseen flag and storage/upload counts light the bell
    // for the next login.
    _captureWedgeMonitor.reset();
    _backlogPacing.end();
    _allWals = [];
    _loadedInventory = false;
    _derived?.dispose();
    _derived = null;
    _isLoadingWals = false;
    _syncState = const SyncState();
    _trackedServerJobWalIds.clear();
    _uploadedWalIdsAtSyncStart = {};
    _sortedCache = null;
    _sortedSource = null;
    _sortedInput = null;
    _backlog = _BacklogBlocks();
    _stallSnapshotBuilder.clear();
    _totalWalsToProcess = 0;
    _walsProcessedCount = 0;
    // The signed-out account's history pages: gone now, and a page still loading is dropped.
    syncedHistory?.observe(null);
    notifyListeners();
  }

  WalSyncs? get _deviceSyncs {
    final syncs = _walService.getSyncs();
    return syncs is WalSyncs ? syncs : null;
  }

  void _cancelUploadPass() {
    final syncs = _deviceSyncs;
    if (syncs != null) {
      syncs.cancelUploadPass();
    } else {
      _walService.getSyncs().cancelSync();
    }
  }

  Future<void> _initializeProvider() async {
    final generation = _sessionGeneration;
    try {
      await _refreshWals(generation);
      if (!_isCurrent(generation)) return;
      final syncs = _deviceSyncs;
      if (_startBackgroundSync && syncs != null) {
        // Pin the lane before either reader starts. A launch never mixes cohorts
        // or changes custody ownership while a read is settling.
        final allowIndependentDrain = await PendantRingDrainGate.independentDrainAllowed();
        if (!_isCurrent(generation)) return;
        _configureRingDrain(syncs, independentDrainAllowed: allowIndependentDrain);
      }
      await _uploadGate.reconcileFairUseStatus();
      if (!_isCurrent(generation)) return;
      if (_startBackgroundSync) {
        await _attachTransferCoordinator(generation);
      }
    } catch (error, stackTrace) {
      Logger.error('SyncProvider: initialization failed: $error\n$stackTrace');
    }
  }

  void _configureRingDrain(WalSyncs syncs, {required bool independentDrainAllowed}) {
    final coordinator = RecordingTransferCoordinator.instance;
    coordinator
      ..onRingWake = independentDrainAllowed ? syncs.wakeRingDrain : null
      ..onManualRingWake = independentDrainAllowed ? syncs.wakeManualRingDrain : null;
    syncs.configureRingDrain(
      // On-device STT drains too: its chunks are stamped phone-only at persist time and go to
      // the on-device runner, never to upload (autoUploadEnabled below stays off for custom STT).
      () =>
          !_isDisposed &&
          SharedPreferencesUtil().autoSyncOfflineRecordings &&
          (!SharedPreferencesUtil().useCustomStt || SharedPreferencesUtil().onDeviceSttSelected),
      independentDrainAllowed: independentDrainAllowed,
      foregroundState: _foregroundState,
      onDurableChunk: coordinator.wakeForRingChunk,
    );
  }

  void _onUploadHealthChanged() {
    if (!_isDisposed) notifyListeners();
  }

  /// Uploads keep failing with a server or account error ([UploadHealth]); display only.
  bool get uploadsFailing => UploadHealth.instance.failing();

  /// Audio is moving from the pendant to this phone right now: the only time the app says
  /// "Catching up" (ruling David 2026-11-29).
  bool get isPendantTransferActive =>
      _syncState.phase == SyncPhase.downloadingFromDevice || isRingDownloading || isSdCardSyncing || isFlashPageSyncing;

  void _onRateLimiterChanged() {
    if (_isDisposed) return;
    final active = SyncRateLimiter.instance.isLimited;
    final cooldownEnded = _rateLimitWasActive && !active;
    _rateLimitWasActive = active;
    notifyListeners();
    if (cooldownEnded && _startBackgroundSync) {
      unawaited(_wakeTransfer(WakeTrigger.cooldownElapsed));
    }
  }

  /// Wait for persisted WALs before attaching the single recovery owner, so
  /// its sole startup wake cannot race an empty in-memory inventory.
  Future<void> _attachTransferCoordinator(int generation) async {
    try {
      final phone = _walService.getSyncs().phone;
      await _waitForWalReady(phone);
      if (!_isCurrent(generation)) return;
      // A cold start is as good a moment as a connectivity restore to re-arm
      // recordings that spent their transient retry budget: without this they
      // strand on disk until the next network flap. Refused (4xx) WALs keep
      // their persisted refusal clock and are untouched by the reset.
      await phone.resetExhaustedAutoRetries();
      final coordinator = RecordingTransferCoordinator.instance;
      _backlogPacing.listen();
      coordinator.charging = () => _backlogPacing.charging;
      coordinator.configure(
        reconcile: _reconcileAdmittedWals,
        discover: _discoverPendingWals,
        refreshPending: () => _refreshWals(_admittedWorkGeneration),
        drain: _drainEligibleWals,
        drainLiveCapture: _drainLiveCaptureWals,
        drainParkedBurst: _drainParkedBurstWals,
        autoUploadEnabled: () => autoUploadOff() == null,
        connectivityChanges: ConnectivityService().onConnectionChange,
        initiallyConnected: ConnectivityService().isConnected,
        onTransferAdmitted: () => _admittedWorkGeneration = _isDisposed ? -1 : _sessionGeneration,
        acquireTransferLease: () {
          final admitted = _admittedWorkGeneration;
          return _acquireUploadLease(admitted, () {
            coordinator.cancelUnprotectedPass();
            if (_admittedWorkGeneration == admitted) _admittedWorkGeneration = -1;
          });
        },
        onConnectivityRestored: () async {
          _captureWedgeMonitor.noteConnectivityRestored();
          if (_isCurrent(_admittedWorkGeneration)) await phone.resetExhaustedAutoRetries();
        },
        networkChanges: ConnectivityService().onNetworkChange,
        hasAcceptedJobs: () => _isCurrent(generation) && phone.hasUploadedWals,
        hasPendingWork: () =>
            pendingWals.any((wal) => !wal.holdForUser && wal.movingToCloud) ||
            uploadedWals.isNotEmpty ||
            refusedWals.any(isAutoUploadEligible),
        onPassTimedOut: _onTransferPassTimedOut,
        backlogPaced: _backlogPaced,
      );
      _periodicSync?.dispose();
      _periodicSync = PeriodicRecordingSync(
        coordinator: RecordingTransferCoordinator.instance,
        cancel: _cancelUploadPass,
      );
      unawaited(_periodicSync!.start());
      unawaited(_startRecovery());
    } catch (e) {
      Logger.debug('SyncProvider: attach recording transfer coordinator failed: $e');
    }
  }

  /// The abandoned pass may still hold a BLE storage read or an upload; cancel
  /// it so the next pass does not contend with it.
  void _onTransferPassTimedOut(WakeTrigger trigger, Duration limit) {
    if (!_isCurrent(_admittedWorkGeneration)) return;
    _cancelUploadPass();
    if (_syncState.isProcessing) _updateSyncState(_syncState.toIdle(), _admittedWorkGeneration);
    unawaited(DebugLogManager.logWarning('transfer_pass_stuck', {'trigger': trigger.name, 'limit_s': limit.inSeconds}));
    const TypedEvents().emit(CaptureRecoveryObserved(
      kind: CaptureRecoveryObservedKind.transferPassTimedOut,
      trigger: trigger == WakeTrigger.periodic
          ? CaptureRecoveryObservedTrigger.periodic
          : CaptureRecoveryObservedTrigger.other,
    ));
  }

  Future<Future<void> Function()> _acquireUploadLease(int generation, VoidCallback onLost) =>
      _keepAlive.acquireForTransfer(
        foreground: _foregroundState,
        onBackgroundLeaseLost: () {
          if (!_isCurrent(generation)) return;
          onLost();
          _cancelUploadPass();
          if (_syncState.isProcessing) _updateSyncState(_syncState.toIdle(), generation);
        },
      );

  Future<void> _reconcileAdmittedWals() async {
    final generation = _admittedWorkGeneration;
    if (!_isCurrent(generation)) return;
    SyncReconciler.instance.attach(
      _walService.getSyncs().phone,
      (result) => _onReconciledConversations(result, generation),
    );
    final work = lagWork.begin(LagWork.reconcilePoll);
    try {
      await SyncReconciler.instance.poke();
    } finally {
      lagWork.end(work);
    }
  }

  /// Called by the reconciler when a background job finished and produced
  /// conversations. Surfaces them without disturbing an active sync.
  Future<void> _onReconciledConversations(SyncLocalFilesResponse result, int generation) async {
    if (!_isCurrent(generation)) return;
    final refreshedIds = <String>{};
    final conversations = await ConversationSyncUtils.processConversationIds(
      newConversationIds: result.newConversationIds,
      updatedConversationIds: {
        ...result.updatedConversationIds,
        ..._syncState.syncedConversations.map((p) => p.conversation.id),
      }.toList(),
      onConversation: (id, _) {
        if (_isCurrent(generation)) refreshedIds.add(id);
      },
    );
    if (!_isCurrent(generation)) return;
    // Refresh WALs *before* updating the "synced" conversation UI so we don't
    // label recordings as synced while the reconciler is still leaving some
    // WALs in an uploaded/pending state (issue #7240).
    await _refreshWals(generation);
    if (!_isCurrent(generation)) return;
    if ((conversations.isNotEmpty || refreshedIds.isNotEmpty) && !_syncState.isProcessing) {
      // Append to whatever is already shown — jobs reconcile incrementally.
      final merged = [
        ..._syncState.syncedConversations.where((p) => !refreshedIds.contains(p.conversation.id)),
        ...conversations,
      ];
      final filtered = filterFullySyncedConversations(conversations: merged, wals: _allWals);
      _updateSyncState(_syncState.toCompleted(conversations: filtered), generation);
    }
  }

  Future<void> _discoverPendingWals() async {
    final generation = _admittedWorkGeneration;
    if (!_isCurrent(generation)) return;
    // The clear lists the pendant itself after the stop; a pass's discovery
    // would send STOP/INFO on the same characteristic mid-clear.
    if (_deviceSyncs?.transfersHeldForClear == true) return;
    final syncs = _walService.getSyncs();
    if (_deviceSyncs?.usesIndependentRingDrain != true) await syncs.refreshWalsFromDevice();
  }

  /// Time budget per parked-uplink burst pass so large historical backlogs yield back to
  /// radio sleep instead of streaming across multiple 150 s park intervals.
  static const parkedUplinkBurstBudget = Duration(seconds: 20);

  Future<RecordingTransferDrainResult> _drainEligibleWals() async {
    return _drainWals(liveCaptureOnly: false);
  }

  Future<RecordingTransferDrainResult> _drainParkedBurstWals() async {
    return _drainWals(liveCaptureOnly: false, burstBudget: parkedUplinkBurstBudget);
  }

  @visibleForTesting
  Future<RecordingTransferDrainResult> drainForTesting() {
    // The coordinator's admission callback captures this generation in the app.
    _admittedWorkGeneration = _isDisposed ? -1 : _sessionGeneration;
    return _drainWals(liveCaptureOnly: false);
  }

  /// The phone was plugged in. A locked phone can now afford the backlog that pacing and the parked
  /// uplink hold back; in the foreground nothing is held.
  void _onChargingStarted() {
    if (_isDisposed || _foreground) return;
    unawaited(_wakeTransfer(WakeTrigger.chargingStarted));
  }

  /// Thermal / unplugged backlog pacing for a background pass (backlog_pacing.dart).
  Future<bool> _backlogPaced() {
    final syncs = _walService.getSyncs();
    // The count cap is only a warning and stays on for as long as the backlog is large.
    final refusesAudio = syncs is WalSyncs && syncs.phone.retentionRisk?.refusesAudio == true;
    return _backlogPacing.shouldPace(foreground: _foreground, retentionRisk: refusesAudio);
  }

  /// Audio captured in this background stretch, or shortly before it, uploads while paced.
  Duration get _pacedCaptureAge {
    final stretch = DateTime.now().difference(_backgroundedAt);
    return (stretch.isNegative ? Duration.zero : stretch) + BacklogPacing.pacedCaptureAge;
  }

  @visibleForTesting
  Future<RecordingTransferDrainResult> drainLiveCaptureForTesting() {
    _admittedWorkGeneration = _isDisposed ? -1 : _sessionGeneration;
    return _drainLiveCaptureWals();
  }

  Future<RecordingTransferDrainResult> _drainLiveCaptureWals() async {
    final paced = await _backlogPaced();
    return _drainWals(liveCaptureOnly: true, maxCaptureAge: paced ? _pacedCaptureAge : null);
  }

  void _onAudioPlayerStateChanged() {
    notifyListeners();
  }

  void _updateSyncState(SyncState newState, [int? generation]) {
    if (generation != null && !_isCurrent(generation)) return;
    _syncState = newState;
    notifyListeners();
  }

  ({int seconds, int bytes})? get freshRingBacklog => _deviceSyncs?.ring.freshBacklog;
  int get readyRingSeconds {
    final seconds = freshRingBacklog?.seconds ?? 0;
    return seconds >= RingStorageSyncImpl.minimumDownloadSeconds ? seconds : 0;
  }

  bool get isRingDownloading {
    final syncs = _deviceSyncs;
    return syncs != null && syncs.usesIndependentRingDrain && syncs.ring.isSyncing;
  }

  double? get ringDownloadSpeedKBps => _deviceSyncs?.ring.currentSpeedKBps;

  Future<void> refreshWals() => _refreshWals(_sessionGeneration);

  /// A phone recording can stall only when its next step is an upload.
  static bool _isUploadStallCandidate(Wal wal) => wal.processing == WalProcessing.cloud && wal.movingToCloud;

  /// A stable key for an on-device WAL's storage slot: the ring's virtual WAL is rebuilt with a
  /// new timerStart (and so a new id) on every probe.
  @visibleForTesting
  static String captureStallDeviceSlot(Wal wal) => '${wal.storage.name}:${wal.fileNum}';

  /// SCA-6567: the in-memory slice the capture-stall detector judges, built from the inventory this
  /// refresh already loaded. No BLE read, no request: device state is what the drains last listed.
  /// Rows of the missing set visited by refreshes: changed rows only, unless a full rescan is due.
  @visibleForTesting
  int refreshRowsVisitedForTesting = 0;

  /// Upload-stall candidates in [missingMembers] order: the full rescan, needed only when
  /// [WalDerivedViews.takeMissingChanges] gives no change set.
  List<Wal> _uploadEligible(WalDerivedViews views) {
    refreshRowsVisitedForTesting += views.missingCount;
    return [
      for (final wal in views.missingMembers)
        if (_isUploadStallCandidate(wal)) wal
    ];
  }

  /// SCA-6567: the in-memory slice the capture-stall detector judges, built from the inventory this
  /// refresh already loaded. No BLE read, no request: device state is what the drains last listed.
  CaptureStallSnapshot _captureStallSnapshot(WalDerivedViews views, Set<Wal>? changes, List<Wal>? eligible) {
    bool isEligible(Wal w) => views.isMissing(w) && _isUploadStallCandidate(w);
    final delta = eligible == null && _stallSnapshotBuilder.applyPhoneDelta(changes!, isEligible);
    return _stallSnapshotBuilder.build(
      phoneItems: delta ? null : eligible ?? _uploadEligible(views),
      phonePendingSeconds: _backlog.transportSeconds,
      hasNetwork: ConnectivityService().isConnected,
      connectedDeviceId: _deviceSyncs?.attachedDeviceId,
      missingItems: views.missingOnDeviceMembers,
    );
  }

  Future<void> _refreshWals(int generation) async {
    if (!_isCurrent(generation)) return;
    final work = lagWork.begin(LagWork.walLoad);
    try {
      // Explicit refreshes and terminal callbacks take a fresh snapshot now and
      // supersede any queued background read.
      _cancelQueuedWalUpdates();
      // In the background nothing shows the spinner; the completion below publishes (deferred) once.
      if (_foreground && _allWals.isEmpty) {
        _isLoadingWals = true;
        notifyListeners();
      }

      final wals = await _walService.getSyncs().getAllWals();
      if (!_isCurrent(generation)) return;
      _allWals = wals;
      _loadedInventory = true;
      _observeColdHistory();
      if (_isLegacySdReadError && _deviceSyncs?.hasLegacySdReadRejection == false) _syncState = _syncState.toIdle();
      // Locked: skip the display and stall views (the drain reads [_allWals]); resume rebuilds them (SCA-9445).
      if (!_foreground) {
        _walViewsDeferred = true;
        _isLoadingWals = false;
        _publishSyncedCompletions(generation);
        notifyListeners();
        return;
      }
      _walViewsDeferred = false;
      final views = derivedWals;
      Logger.debug('SyncProvider: Loaded ${_allWals.length} WALs (${views.missingCount} missing)');
      // Count recordings, but sum the kept seconds of every eligible fragment. A 1 s upload tick
      // changes a row or two of a backlog that can hold thousands: update only those.
      final changes = views.takeMissingChanges();
      final eligible = changes == null ? _uploadEligible(views) : null;
      final observedAt = _captureWedgeMonitor.backlogObservationTime;
      if (eligible != null) {
        _backlog.update(eligible, observedAt);
      } else {
        refreshRowsVisitedForTesting += changes!.length;
        _backlog.applyDelta(changes, (w) => views.isMissing(w) && _isUploadStallCandidate(w), observedAt);
      }
      _captureWedgeMonitor.observeWalBacklog(
        pendingCount: _backlog.count,
        oldestPendingAt: _backlog.oldest,
        pendingSeconds: _backlog.seconds,
      );
      unawaited(_captureWedgeMonitor.observeCaptureStall(_captureStallSnapshot(views, changes, eligible)));
      try {
        final phone = _walService.getSyncs().phone;
        final risk = phone.retentionRisk as WalRetentionRisk?;
        final lowSince = phone is LocalWalSyncImpl ? phone.lowPhoneStorageSince : null;
        if (lowSince != null && risk?.refusesAudio != true) {
          _captureWedgeMonitor.observeLowPhoneStorage(lowSince);
        } else if (risk != null) {
          _captureWedgeMonitor.observeStorageAtRisk(
            engagedAt: risk.engagedAt,
            blockedCount: risk.blockedCount,
            retainedCount: risk.retainedCount,
            reason: risk.reason,
          );
        } else {
          // No retention risk reading: the disk admitted a write (or the older
          // alternate implementations expose no diagnostic), so the storage row
          // ends with its own condition instead of lingering forever.
          _captureWedgeMonitor.clearStorageAtRisk();
        }
      } catch (_) {
        // Test doubles and older alternate WAL implementations need not expose
        // the phone-local retention diagnostic.
      }

      _isLoadingWals = false;
      _publishSyncedCompletions(generation);
      notifyListeners();
    } finally {
      lagWork.end(work);
    }
  }

  /// Post-refresh publication for sync completions, once per coalesced refresh
  /// instead of once per finished WAL. Every producer of [onWalSynced] follows
  /// it with [onWalUpdated] in the same operation, so the trailing refresh
  /// always sees the burst's final state.
  void _publishSyncedCompletions(int generation) {
    if (!_isCurrent(generation)) return;
    // Keep finished recordings in the batch until all of it is done. Removing
    // each one as it finished shrank the total while "processed" stayed at
    // zero, so the card read "Processing 0/5914 · 0%" for the whole drain.
    if (_trackedServerJobWalIds.isNotEmpty && !uploadedWals.any((w) => _trackedServerJobWalIds.contains(w.id))) {
      _trackedServerJobWalIds.clear();
    }
    if (_totalWalsToProcess > 0) {
      // If device download created new WALs, total grows dynamically
      final currentMissing = derivedWals.statusCounts[WalStatus.miss] ?? 0;
      final newTotal = _walsProcessedCount + currentMissing;
      if (newTotal > _totalWalsToProcess) {
        _totalWalsToProcess = newTotal;
      }
    }
    if (_syncState.isSyncing) {
      _updateSyncState(_syncState.toSyncing(progress: walBasedProgress), generation);
    } else if (_totalWalsToProcess > 0 && uploadedWals.isNotEmpty) {
      notifyListeners();
    }
  }

  /// Enumerate offline recordings directly from the device, then refresh the
  /// list. Lets the Auto Sync page show device recordings (with a manual Sync
  /// option) even when auto-sync is turned off — device discovery otherwise only
  /// happens as the first step of a full sync. Best-effort: swallows BLE errors.
  Future<void> discoverDeviceWals({String? firmwareVersion}) async {
    final generation = _sessionGeneration;
    try {
      await _walService.getSyncs().refreshWalsFromDevice(firmwareVersion: firmwareVersion);
    } catch (e) {
      Logger.debug('SyncProvider: device WAL discovery failed: $e');
    }
    await _refreshWals(generation);
  }

  Future<WalStats> getWalStats() async => _walService.getSyncs().getWalStats();

  /// Deletes [wal]. For an uploaded recording the result is the server's answer to cancelling its
  /// job; [SyncJobCancelOutcome.alreadyProcessed] means its conversation must be deleted instead.
  Future<SyncJobCancelResult?> deleteWal(Wal wal) async {
    final generation = _sessionGeneration;
    try {
      final result = await _walService.getSyncs().deleteWal(wal);
      return result is SyncJobCancelResult ? result : null;
    } finally {
      await _refreshWals(generation);
    }
  }

  /// Hours of audio per Manage Storage row, from the rows [clearStorage] targets,
  /// cold history included (it is cleared too).
  StorageAmounts get storageAmounts {
    final warm = StorageAmounts.of(_allWals,
        backlog: custodyOwnerEnabled ? audioBacklog : null, freshDeviceSeconds: readyRingSeconds);
    final cold = syncedHistory?.summary?.amounts;
    return cold == null ? warm : warm.plus(cold);
  }

  /// The phone ledger's cold history, when it has one (SCA-6336).
  LocalWalSyncImpl? get _coldLedger {
    try {
      final phone = _walService.getSyncs().phone;
      return phone is LocalWalSyncImpl ? phone : null;
    } catch (_) {
      return null;
    }
  }

  void _observeColdHistory() {
    final ledger = _coldLedger;
    final pager = _syncedHistory[this] ??= SyncedHistoryPager(() {
      if (!_disposedForHistory) notifyListeners();
    });
    pager.observe(ledger is WalColdHistory ? ledger : null);
  }

  bool _clearRunning = false;

  /// One Manage Storage clear, start to finish, with a verified result.
  ///
  /// Removing audio that has not been uploaded stops every transfer first and
  /// keeps new ones from starting until it is done: a pendant read refuses a
  /// ring clear, and an upload may hold a phone file open. The user has no
  /// reliable way to stop a background drain themselves, so the clear owns it.
  /// [StorageClearScope.uploaded] only removes phone copies of audio already
  /// turned into conversations and never stops a transfer.
  ///
  /// The result is read back from the stores after the clear (and from the
  /// pendant when it was a target), never assumed.
  Future<StorageClearOutcome> clearStorage(
    StorageClearScope scope, {
    String? firmwareVersion,
    void Function(StorageClearProgress progress)? onProgress,
    Duration settleTimeout = const Duration(seconds: 20),
  }) async {
    final generation = _sessionGeneration;
    final started = DateTime.now();
    if (_clearRunning) {
      return verifyStorageClear(targets: const [], current: const [], elapsed: Duration.zero, failed: true);
    }
    _clearRunning = true;
    final syncs = _deviceSyncs;
    final holdTransfers = scope != StorageClearScope.uploaded;
    void Function()? releaseHold;
    var failed = false;
    var targets = <Wal>[];
    final coldLedger = _coldLedger;
    try {
      // Cold history the clear targets joins the ledger for its targets, deletes and read-back.
      await coldLedger?.prepareStorageClear(scope);
      if (holdTransfers) {
        onProgress?.call(const StorageClearProgress(StorageClearPhase.stopping));
        if (syncs != null) {
          // The hold cancels the ring drain and the upload pass. Unlike the
          // user's Cancel, this neither releases keep-alive leases nor wakes
          // the coordinator: a wake now would only restart what is stopping.
          releaseHold = syncs.holdTransfersForClear();
          if (_startBackgroundSync) RecordingTransferCoordinator.instance.cancelManualRingSync();
          _endPhaseWork();
          // isSyncing is left alone: it is each store's reservation on a row
          // being uploaded, and settling waits for those to clear themselves.
          for (final wal in _allWals) {
            wal.syncStartedAt = null;
            wal.syncEtaSeconds = null;
          }
          _updateSyncState(_syncState.toIdle(), generation);
          final settled = await syncs.settleTransfersForClear(
            timeout: settleTimeout,
            uploadPass: _startBackgroundSync ? RecordingTransferCoordinator.instance.activePass : null,
          );
          if (!settled) {
            // Deleting around a read that is still flushing could remove audio
            // whose only copy is in flight. Report it; the user can retry.
            DebugLogManager.logWarning('Storage clear: a transfer did not stop in time', {'scope': scope.name});
            if (!_isCurrent(generation)) return _abandonedClear(started);
            await _refreshWals(generation);
            final pending = storageClearTargets(_allWals, scope);
            return verifyStorageClear(
              targets: pending,
              current: _allWals,
              elapsed: DateTime.now().difference(started),
              failed: true,
            );
          }
        }
        if (!_isCurrent(generation)) return _abandonedClear(started);
        // A cancelled read leaves its partial audio on the phone; list the
        // pendant again so the clear sees what is really there now.
        await discoverDeviceWals(firmwareVersion: firmwareVersion);
      } else {
        await _refreshWals(generation);
      }
      if (!_isCurrent(generation)) return _abandonedClear(started);
      targets = storageClearTargets(_allWals, scope);
      final total = targets.length;
      onProgress?.call(StorageClearProgress(StorageClearPhase.deleting, total: total));
      var base = 0;
      WalDeleteProgress progressFrom(int offset) => (done, _) {
            final reported = offset + done;
            onProgress?.call(StorageClearProgress(StorageClearPhase.deleting,
                done: reported > total ? total : reported, total: total));
          };
      Future<void> step(Future<void> Function(WalDeleteProgress? progress) delete, int count) async {
        if (!_isCurrent(generation)) return;
        try {
          await delete(progressFrom(base));
        } catch (error) {
          failed = true;
          Logger.debug('Storage clear (${scope.name}) failed: ${error.runtimeType}');
        }
        base += count;
      }

      final dynamic stores = _walService.getSyncs();
      final uploadedCount = targets.where((w) => storageClearScopeOf(w) == StorageClearScope.uploaded).length;
      final pendingCount = targets.where((w) => storageClearScopeOf(w)?.isPending ?? false).length;
      Future<void> run(String kind, WalDeleteProgress? progress) {
        if (syncs != null) {
          return switch (kind) {
            // Free up space removes phone copies only. The store-wide synced
            // delete also reaches device stores, which this scope never touches.
            'synced' => scope == StorageClearScope.uploaded
                ? syncs.phone.deleteAllSyncedWals(onProgress: progress)
                : syncs.deleteAllSyncedWals(onProgress: progress, includeUnconfirmed: true),
            'pending' => syncs.deleteAllPendingWals(
                onProgress: progress,
                includeAccepted: false,
                phone: scope != StorageClearScope.notUploadedOmi,
                device: scope == StorageClearScope.notUploadedOmi || scope == StorageClearScope.all,
                phoneWhere: scope.phonePendingFilter,
              ),
            _ => syncs.deleteAllCorruptedWals(onProgress: progress),
          };
        }
        return switch (kind) {
          'synced' => stores.deleteAllSyncedWals() as Future<void>,
          'pending' => scope == StorageClearScope.savedBackups
              ? Future<void>.error(UnsupportedError('scoped pending delete needs WalSyncs'))
              : stores.deleteAllPendingWals() as Future<void>,
          _ => stores.deleteAllCorruptedWals() as Future<void>,
        };
      }

      if (scope.deletesUploaded) await step((p) => run('synced', p), uploadedCount);
      if (scope.deletesPending) await step((p) => run('pending', p), pendingCount);
      if (scope == StorageClearScope.all) await step((p) => run('corrupted', p), total - base);

      onProgress?.call(StorageClearProgress(StorageClearPhase.verifying, done: total, total: total));
      if (!_isCurrent(generation)) return _abandonedClear(started);
      if (targets.any(isDeviceStoredWal)) {
        await discoverDeviceWals(firmwareVersion: firmwareVersion);
      } else {
        await _refreshWals(generation);
      }
      if (!_isCurrent(generation)) return _abandonedClear(started);
      return verifyStorageClear(
        targets: targets,
        current: _allWals,
        elapsed: DateTime.now().difference(started),
        failed: failed,
      );
    } catch (error) {
      Logger.debug('Storage clear (${scope.name}) failed: ${error.runtimeType}');
      if (_isCurrent(generation)) await _refreshWals(generation);
      return verifyStorageClear(
        targets: targets,
        current: _isCurrent(generation) ? _allWals : targets,
        elapsed: DateTime.now().difference(started),
        failed: true,
      );
    } finally {
      _clearRunning = false;
      // What the clear read in and kept goes back to SQLite only.
      if (_isCurrent(generation)) coldLedger?.evictColdHistory();
      releaseHold?.call();
      if (holdTransfers && _isCurrent(generation)) {
        // Resume exactly what the user's settings allow; a non-BLE wake also
        // lifts the pendant pause that the cancel set.
        if (syncs != null) unawaited(syncs.wakeRingDrain());
        if (_startBackgroundSync) unawaited(_wakeTransfer(WakeTrigger.cooldownElapsed));
      }
    }
  }

  StorageClearOutcome _abandonedClear(DateTime started) => verifyStorageClear(
      targets: const [], current: const [], elapsed: DateTime.now().difference(started), failed: true);

  /// A manual Sync the user confirmed (after every warning): drained pendant audio waiting for
  /// on-device transcription, and audio this Sync drains, go to the cloud. A failed release
  /// never blocks the Sync.
  Future<void> syncWalsAfterConfirmation() async {
    DrainedAudioCustody.confirmCloudSync();
    // A failed release is logged, not shown: the Sync below still runs and reports its own errors.
    await _walService
        .getSyncs()
        .phone
        .releaseDrainedDeviceAudioForUpload()
        .then<void>((_) {}, onError: (Object e) => Logger.debug('SyncProvider: drained audio release failed: $e'));
    await syncWals();
  }

  /// "Use this month's minutes" (phone-first free tier, SCA-6157 C): recordings the server kept on
  /// this phone go back to the ordinary cloud upload path and a sync starts. Returns how many moved.
  Future<int> uploadPhoneKeptAudio() async {
    final released = await _phoneLedger.releaseKeptAudioForUpload();
    if (released > 0) await syncWals();
    return released;
  }

  /// A paid plan can take the linked recordings the free allowance kept on this phone.
  Future<void> uploadLinkedAudioAfterUpgrade(int? maxSeconds) async {
    final generation = _sessionGeneration;
    try {
      await initialized;
      if (!_isCurrent(generation) || _deviceSyncs?.transfersHeldForClear == true) return;
      final released = await _phoneLedger.releaseLinkedAudioForUpgrade(
          maxSeconds: maxSeconds, includeUnlinked: PhoneFirst.active && !PhoneFirst.capable);
      if (released > 0 && _isCurrent(generation)) await syncWals(trigger: WakeTrigger.phoneBacklogReady);
    } catch (_) {} // omi-ux-allow: silent-catch -- nobody asked for it; the audio stays on the phone
  }

  Future<void> syncWals({WakeTrigger trigger = WakeTrigger.userRetry}) async {
    if (_deviceSyncs?.transfersHeldForClear == true) return;
    if (trigger == WakeTrigger.userRetry) _deviceSyncs?.prepareManualRetry();
    final generation = _sessionGeneration;
    if (_startBackgroundSync) {
      await _wakeTransfer(trigger);
      return;
    }
    await _syncWalsDirect(generation);
  }

  Future<void> _syncWalsDirect(int generation) async {
    await _uploadGate.prepareToUpload();
    if (!_isCurrent(generation)) return;
    _admittedWorkGeneration = generation;
    _updateSyncState(_syncState.toIdle(), generation);
    _totalWalsToProcess = missingWals.length;
    _walsProcessedCount = 0;
    await _performSync(
      operation: () => _walService.getSyncs().syncAll(progress: this),
      context: 'sync all WALs',
      checkFlashStall: true,
      generation: generation,
    );
  }

  /// Revisit an accepted job through its poller. Never re-post accepted audio.
  /// A tap targets one disk file, never a same-second sibling or a device twin.
  Future<void> retryRecording(String walId) async {
    final matches = derivedWals.rowsForIds({walId}).where((w) => w.storage == WalStorage.disk && !w.playbackCopy);
    final wal = matches.singleOrNull;
    if (wal == null) throw StateError('Recording is missing or ambiguous');
    if (!custodyOwnerEnabled) return syncWal(wal);
    if (wal.isSyncing || _deviceSyncs?.transfersHeldForClear == true || _isTransferSeamBusy()) {
      throw StateError('Recording transfer is busy');
    }
    if (wal.status == WalStatus.uploaded) {
      await syncWals(trigger: WakeTrigger.userRetry);
      return;
    }
    if (wal.holdForUser ||
        wal.onDeviceOnly ||
        wal.serverHeld ||
        wal.onDeviceConversation != null ||
        wal.onDevicePreparedUpload != null ||
        !const {WalStatus.miss, WalStatus.uploadRejected, WalStatus.unsupportedAudio}.contains(wal.status)) {
      throw StateError('Recording is not eligible for upload');
    }
    await SyncUploadGate.retryOne(wal, () => syncWal(wal));
  }

  Future<void> syncWal(Wal wal) async {
    if (_deviceSyncs?.transfersHeldForClear == true) return;
    if (_deviceSyncs?.usesIndependentRingDrain == true && wal.storage == WalStorage.sdcard && wal.fileNum == -1) {
      final generation = _sessionGeneration;
      try {
        await transferWalToPhone(wal);
      } catch (error) {
        if (_isCurrent(generation) && !_syncState.isProcessing) {
          _updateSyncState(_syncState.toError(message: _formatSyncError(error, wal), failedWal: wal), generation);
        }
      }
      return;
    }
    if (wal.status == WalStatus.uploadRejected && !SyncUploadGate.retryRequested(wal)) return;
    final generation = _sessionGeneration;
    wal.prepareManualRetry();
    // UI Sync/Auto Sync still call syncWal for a single row, but must not
    // race a coordinator drain (or device download) on the same WAL stack.
    if (_startBackgroundSync && _isTransferSeamBusy()) {
      // Coalescing this tap into the running drain must not silently drop it:
      // the drain skips recordings whose auto-upload budget is spent, so grant
      // the same fresh budget the direct path gives.
      await syncWals();
      return;
    }
    await _uploadGate.prepareToUpload();
    if (!_isCurrent(generation)) return;
    _admittedWorkGeneration = generation;
    _updateSyncState(_syncState.toIdle(), generation);
    _totalWalsToProcess = 1;
    _walsProcessedCount = 0;
    final result = await _performSync(
      operation: () => _walService.getSyncs().syncWal(wal: wal, progress: this),
      context: 'sync WAL ${wal.id}',
      failedWal: wal,
      checkFlashStall: wal.storage == WalStorage.flashPage,
      generation: generation,
    );
    if (!_isCurrent(generation)) return;
    // A 202 leaves the WAL `uploaded` — wake the single owner so reconcile
    // is scheduled (do not poke SyncReconciler here). Soft-retry failures wake
    // from _performSync itself; do not double-wake here.
    if (result != null &&
        result.localUploadFailures == 0 &&
        result.localUploadPermanentFailures == 0 &&
        _startBackgroundSync) {
      unawaited(_wakeTransfer(WakeTrigger.cooldownElapsed));
    }
  }

  bool _isTransferSeamBusy() {
    if (_syncState.isProcessing) return true;
    final syncs = _walService.getSyncs();
    return (_deviceSyncs?.isLegacyStorageSyncing ?? (syncs.isStorageSyncing == true)) || syncs.isSdCardSyncing == true;
  }

  Future<SyncLocalFilesResponse?> _performSync({
    required Future<SyncLocalFilesResponse?> Function() operation,
    required String context,
    required int generation,
    Wal? failedWal,
    bool rethrowOnError = false,
    bool checkFlashStall = false,
    bool Function()? cancelled,
  }) async {
    if (!_isCurrent(generation)) return null;
    _admittedWorkGeneration = generation;
    _uploadedWalIdsAtSyncStart = uploadedWals.map((w) => w.id).toSet();
    Future<void> Function()? release;
    var leaseLost = false;
    final work = _syncWorkToken = lagWork.begin(LagWork.sync);
    try {
      release = await _acquireUploadLease(generation, () => leaseLost = true);
      if (!_isCurrent(generation) || leaseLost || cancelled?.call() == true) return null;
      _updateSyncState(_syncState.toSyncing(), generation);

      // Check for SD card WALs - if present, log two-phase sync
      final sdCardWals = missingWals.where((w) => w.storage == WalStorage.sdcard).toList();
      if (sdCardWals.isNotEmpty) {
        Logger.debug('SyncProvider: Two-phase sync - ${sdCardWals.length} SD card files will be downloaded first');
      }

      DebugLogManager.logInfo('SyncProvider: starting $context', {
        'totalMissing': missingWals.length,
        'sdCardWals': sdCardWals.length,
        'deviceWals': missingWalsOnDevice.length,
      });

      final result = await operation();
      if (leaseLost) return null;
      if (!_isCurrent(generation)) return result;

      // If sync was cancelled while awaiting, don't override the cancel state.
      // cancelSync() already processed any partial conversation results.
      if (!_syncState.isSyncing && _syncState.status != SyncStatus.fetchingConversations) {
        return result;
      }

      // Process successful conversation IDs even when other batches failed —
      // localUploadFailures must not discard completed results.
      if (result != null && _hasConversationResults(result)) {
        Logger.debug(
          'SyncProvider: $context returned ${result.newConversationIds.length} new, ${result.updatedConversationIds.length} updated conversations',
        );
        DebugLogManager.logInfo('SyncProvider: $context succeeded', {
          'newConversations': result.newConversationIds.length,
          'updatedConversations': result.updatedConversationIds.length,
        });
        await _processConversationResults(result, generation);
      } else if (checkFlashStall &&
          _walService.getSyncs().flashStallReason == FlashSyncStallReason.recordingSuspected) {
        // The pendant drain starved while the device kept minting new flash
        // pages: it is recording, and the protocol cannot serve stored pages
        // during an open recording session. Without this branch the state
        // falls through to `toCompleted` and the user is never told why
        // nothing synced.
        DebugLogManager.logWarning('SyncProvider: $context stalled — pendant appears to be recording');
        _updateSyncState(_syncState.toError(message: _pendantRecordingMessage()), generation);
      } else if (checkFlashStall && _walService.getSyncs().flashStallReason == FlashSyncStallReason.deviceFull) {
        // The pendant's flash is full: it halts recording (red LED flash) but
        // stays armed in recording mode and serves no pages in that state, so
        // the drain starves with the newest-page pointer frozen. Stopping
        // recording via the hardware button is what unfreezes the firmware.
        DebugLogManager.logWarning('SyncProvider: $context stalled — pendant storage is full');
        _updateSyncState(_syncState.toError(message: _pendantFullMessage()), generation);
      } else if (result?.localUploadHeldOnly == true) {
        _updateSyncState(_syncState.toIdle(), generation);
      } else if ((result?.localUploadFailures ?? 0) == 0) {
        DebugLogManager.logInfo('SyncProvider: $context completed with no new conversations');
        _updateSyncState(_syncState.toCompleted(conversations: []), generation);
      }

      if (!_isCurrent(generation)) return result;

      // Client-side upload aborts (leave/background mid-multipart, #4587) leave
      // WALs as `miss`. Soft-retry only when failures are transient; permanent
      // server refusals (400/413) still surface SyncStatus.error.
      final permanentFailures = result?.localUploadPermanentFailures ?? 0;
      final localFailures = result?.localUploadFailures ?? 0;
      if (permanentFailures > 0) {
        final hint = result?.localUploadPermanentError;
        final errorMessage = _formatSyncError(
          hint != null ? Exception(hint) : Exception('Upload failed unexpectedly'),
          failedWal,
        );
        DebugLogManager.logWarning('SyncProvider: $context had $permanentFailures permanent local upload failure(s)');
        _updateSyncState(_syncState.toError(message: errorMessage, failedWal: failedWal), generation);
      } else if (localFailures > 0) {
        DebugLogManager.logWarning(
          'SyncProvider: $context had $localFailures transient local upload failure(s); re-arming recovery',
        );
        _updateSyncState(_syncState.toIdle(), generation);
        // Coordinator drains use rethrowOnError and schedule their own cooldown
        // via RecordingTransferCoordinator._runPass — do not double-wake here.
        if (_startBackgroundSync && !rethrowOnError) {
          unawaited(_wakeTransfer(WakeTrigger.cooldownElapsed));
        }
      }
      return result;
    } catch (e) {
      if (!_isCurrent(generation) || leaseLost || cancelled?.call() == true) {
        if (rethrowOnError) rethrow;
        return null;
      }
      if (isTransientNetworkError(e)) {
        DebugLogManager.logWarning('SyncProvider: $context hit transient network error; re-arming recovery: $e');
        _updateSyncState(_syncState.toIdle(), generation);
        // Wake only for direct/manual calls; coordinator owns retry scheduling.
        if (_startBackgroundSync && !rethrowOnError) {
          unawaited(_wakeTransfer(WakeTrigger.cooldownElapsed));
        }
        if (rethrowOnError) rethrow;
        return null;
      }
      final errorMessage = _formatSyncError(e, failedWal);
      Logger.debug('SyncProvider: Error in $context: $errorMessage');
      DebugLogManager.logError(e, null, 'SyncProvider: $context failed: $errorMessage', {
        if (failedWal != null) 'walId': failedWal.id,
        if (failedWal != null) 'walStorage': failedWal.storage.toString(),
      });
      _updateSyncState(_syncState.toError(message: errorMessage, failedWal: failedWal), generation);
      if (rethrowOnError) rethrow;
      return null;
    } finally {
      lagWork.end(work);
      if (_syncWorkToken == work) _syncWorkToken = 0;
      if (_phaseWorkGeneration == generation) _endPhaseWork();
      await release?.call();
      // Use the admitted token, never a fresh `_sessionGeneration` read: a
      // finally refresh that recaptured would load this session's WAL list
      // into the account that replaced it, and `_recordNewlyAcceptedUploads`
      // would let those ids suppress the next session's progress.
      if (_isCurrent(generation)) {
        await _refreshWals(generation);
        if (_isCurrent(generation)) {
          _recordNewlyAcceptedUploads();
        }
      }
    }
  }

  void _recordNewlyAcceptedUploads() {
    final after = uploadedWals.map((w) => w.id).toSet();
    _trackedServerJobWalIds.addAll(after.difference(_uploadedWalIdsAtSyncStart));
  }

  bool _hasConversationResults(SyncLocalFilesResponse result) {
    return result.newConversationIds.isNotEmpty || result.updatedConversationIds.isNotEmpty;
  }

  String _pendantRecordingMessage() {
    // Providers have no BuildContext; use the global navigator's context for
    // l10n (same pattern as ai_app_generator_provider) with an English
    // fallback for headless/test runs where no widget tree exists.
    final l10n = globalNavigatorKey.currentContext?.l10n;
    return l10n?.pendantRecordingSyncBlocked ??
        'Your Pendant is still recording, so its stored audio can\'t be transferred. '
            'Press the Pendant\'s button to stop recording, then sync again.';
  }

  String _pendantFullMessage() {
    final l10n = globalNavigatorKey.currentContext?.l10n;
    return l10n?.pendantFullSyncBlocked ??
        'Your Pendant\'s storage is full and it\'s still in recording mode, so its stored audio '
            'can\'t be transferred. Press the Pendant\'s button to stop recording, then sync again.';
  }

  String _formatSyncError(dynamic error, Wal? wal) {
    var baseMessage = error is StateError ? error.message : error.toString().replaceAll('Exception: ', '');

    if (baseMessage == invalidSyncFileCode) return invalidSyncFileCode;
    if (baseMessage.toLowerCase().contains('timeout')) {
      baseMessage = 'Device did not respond';
    } else if (baseMessage.toLowerCase().contains('could not be processed')) {
      baseMessage = 'Audio file could not be processed';
    } else if (baseMessage.toLowerCase().contains('too large')) {
      baseMessage = 'Recording is too large to upload';
    } else if (baseMessage.toLowerCase().contains('temporarily unavailable')) {
      baseMessage = 'Server is temporarily unavailable. Try again later';
    } else if (baseMessage.startsWith(SDCardWalSyncImpl.readRejectionMessagePrefix)) {
      // Preserve only the device status for the disconnect/reset check.
      const prefix = SDCardWalSyncImpl.readRejectionMessagePrefix;
      return prefix + (RegExp(r'^[0-9a-fA-F]{2}').stringMatch(baseMessage.substring(prefix.length)) ?? '');
    } else {
      // Keep state locale-neutral; the sync pages resolve this code through
      // AppLocalizations at render time.
      return pendingUploadErrorCode;
    }

    if (wal != null) {
      final walInfo = '${secondsToHumanReadable(wal.seconds)} (${wal.codec.toFormattedString()})';
      final source = wal.storage == WalStorage.sdcard ? 'SD card' : 'phone';
      return 'Failed to process $source audio file $walInfo: $baseMessage';
    }

    return baseMessage;
  }

  bool get _isLegacySdReadError =>
      _syncState.errorMessage?.contains(SDCardWalSyncImpl.readRejectionMessagePrefix) ?? false;

  Future<void> retrySync() async {
    final failedWal = _syncState.failedWal;
    // A deterministic too_large refusal is the one failed upload a retry can
    // never fix — the same bytes are the same size — so the error card's
    // Retry falls through to work that can still move (the row's own Delete
    // owns the too-large recording).
    if (failedWal != null &&
        failedWal.status == WalStatus.miss &&
        failedWal.uploadRejectionReason != WalUploadRejection.tooLarge) {
      await syncWal(failedWal);
      return;
    }
    if (retryableAttentionWals.isNotEmpty) {
      await retryNeedsAttentionWals();
      return;
    }
    await syncWals();
  }

  void clearSyncResult() {
    _updateSyncState(_syncState.toIdle());
  }

  void setStorageFilter(WalStorage? filter) {
    _storageFilter = filter;
    notifyListeners();
  }

  void clearStorageFilter() {
    _storageFilter = null;
    notifyListeners();
  }

  Future<void> _processConversationResults(SyncLocalFilesResponse result, int generation) async {
    if (!_isCurrent(generation)) return;
    _updateSyncState(_syncState.toFetchingConversations(), generation);
    final conversations = await ConversationSyncUtils.processConversationIds(
      newConversationIds: result.newConversationIds,
      updatedConversationIds: result.updatedConversationIds,
    );
    if (!_isCurrent(generation)) return;
    // Refresh WAL list so we can filter "synced" conversations to only those
    // whose WALs have been reconciled to WalStatus.synced.
    await _refreshWals(generation);
    if (!_isCurrent(generation)) return;
    final filtered = filterFullySyncedConversations(conversations: conversations, wals: _allWals);
    _updateSyncState(_syncState.toCompleted(conversations: filtered), generation);
  }

  /// Filters "synced" conversation pointers down to only those conversations
  /// whose associated WALs have been fully reconciled (`WalStatus.synced`).
  ///
  /// This prevents UI states like "synced OK" from showing up while some
  /// recordings are still left in an uploaded/pending state (issue #7240).
  @visibleForTesting
  static List<SyncedConversationPointer> filterFullySyncedConversations({
    required List<SyncedConversationPointer> conversations,
    required List<Wal> wals,
  }) {
    final byConversationId = <String, List<Wal>>{};
    for (final wal in wals) {
      final id = wal.conversationId;
      if (id == null) continue;
      (byConversationId[id] ??= <Wal>[]).add(wal);
    }

    bool isFullySynced(SyncedConversationPointer pointer) {
      if (pointer.conversation.isHiddenFromDefaultList) return false;
      final walsForConversation = byConversationId[pointer.conversation.id] ?? const <Wal>[];
      if (walsForConversation.isEmpty) return true; // No local WALs → nothing pending.
      return walsForConversation.every((w) => w.status == WalStatus.synced);
    }

    final latestById = {for (final pointer in conversations) pointer.conversation.id: pointer};
    return latestById.values.where(isFullySynced).toList();
  }

  // Audio playback delegate methods
  bool isWalPlaying(Wal wal) => _audioPlayerUtils.isPlaying(wal);
  bool canPlayOrShareWal(Wal wal) => _audioPlayerUtils.canPlayOrShare(wal);

  Future<void> toggleWalPlayback(Wal wal) async {
    await _audioPlayerUtils.togglePlayback(wal);
  }

  Future<void> shareWalAsWav(Wal wal) => _audioPlayerUtils.shareAsAudio(wal);

  Future<void> shareRecordingAsWav(List<Wal> wals, {bool requireAllParts = false}) =>
      _audioPlayerUtils.shareRecordingAsAudio(wals, requireAllParts: requireAllParts);

  Future<void> seekToPosition(Duration position) async {
    await _audioPlayerUtils.seekToPosition(position);
  }

  Future<void> skipForward({Duration duration = const Duration(seconds: 10)}) async {
    await _audioPlayerUtils.skipForward(duration: duration);
  }

  Future<void> skipBackward({Duration duration = const Duration(seconds: 10)}) async {
    await _audioPlayerUtils.skipBackward(duration: duration);
  }

  Future<List<double>?> getWaveformForWal(Wal selected) async {
    final key = walRowKey(selected);
    final wal = _allWals.firstWhere((w) => w.filePath == selected.filePath && walRowKey(w) == key,
        orElse: () => throw Exception('WAL not found'));
    return _audioPlayerUtils.getWaveform(wal);
  }

  @override
  void onWalUpdated() {
    if (_isDisposed) return;
    _walUpdatePending = true;
    _scheduleWalUpdate();
  }

  void _cancelQueuedWalUpdates() {
    _walUpdateTimer?.cancel();
    _walUpdateTimer = null;
    _walUpdatePending = false;
  }

  void _scheduleWalUpdate() {
    // Nobody sees the inventory in the background: the pending update waits for the return, and every
    // coordinator pass refreshes for its own drain.
    if (_isDisposed || !_foreground || !_walUpdatePending) return;
    if (_walUpdateTimer != null || _walUpdateRefresh != null) return;
    final generation = _sessionGeneration;
    _walUpdateTimer = Timer(_uiPublishInterval, () {
      _walUpdateTimer = null;
      if (!_isCurrent(generation) || _walUpdateRefresh != null) return;
      final refresh = _refreshWals(generation);
      _walUpdateRefresh = refresh;
      unawaited(refresh.whenComplete(() {
        if (!identical(_walUpdateRefresh, refresh)) return;
        _walUpdateRefresh = null;
        // Events during a slow read still get a trailing snapshot. Never
        // overlap background reads of the complete inventory.
        _scheduleWalUpdate();
      }));
    });
  }

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {
    final generation = _admittedWorkGeneration;
    if (!_isCurrent(generation)) return;
    // Completions arrive once per recording fragment — a reconcile pass over a
    // large backlog delivers dozens within a second. The per-event work here is
    // O(1); the inventory refresh and its publications ride the same coalesced
    // window as [onWalUpdated] (see [_publishSyncedCompletions]), so a burst
    // costs one refresh and still publishes the final state.
    if (wal.status == WalStatus.uploaded || wal.status == WalStatus.synced) {
      _captureWedgeMonitor.onUploadCompleted();
      // The server accepted a recording — the strongest sync-activity signal
      // for the stall watchdog. A burst costs one persist (in-memory throttle).
      SyncHealthWatchdog.instance.recordSyncActivity(source: 'wal_synced');
    }
    if (_totalWalsToProcess > 0) _walsProcessedCount++;
    _walUpdatePending = true;
    _scheduleWalUpdate();
  }

  @override
  void onStatusChanged(WalServiceStatus status) {
    Logger.debug('SyncProvider: WAL service status changed to $status');
  }

  @override
  void onWalSyncedProgress(
    double percentage, {
    double? speedKBps,
    SyncPhase? phase,
    int? currentFile,
    int? totalFiles,
    int? uploadedBytes,
    int? totalBytesToUpload,
  }) {
    if (!_isCurrent(_admittedWorkGeneration) || !_syncState.isSyncing) {
      return;
    }

    final incomingPhase = phase ?? _syncState.phase;
    // Phase tags belong to an admitted _performSync; a direct transfer's
    // progress must not open a span nothing would end.
    if (_syncWorkToken != 0 && incomingPhase != _workPhase) {
      _endPhaseWork();
      _workPhase = incomingPhase;
      _phaseWorkGeneration = _admittedWorkGeneration;
      _phaseWorkToken =
          lagWork.begin(incomingPhase == SyncPhase.downloadingFromDevice ? LagWork.syncDownload : LagWork.syncUpload);
    }
    var nextCurrent = currentFile ?? _syncState.currentFile;
    var nextTotal = totalFiles ?? _syncState.totalFiles;

    // Per-chunk device downloads report 1/1; do not clobber multi-recording upload counts.
    if (incomingPhase == SyncPhase.downloadingFromDevice && totalFiles == 1 && (_syncState.totalFiles ?? 0) > 1) {
      nextCurrent = _syncState.currentFile;
      nextTotal = _syncState.totalFiles;
    }

    final progress = percentage.clamp(0.0, 1.0);
    final previous = _syncState;
    if (previous.progress == progress &&
        previous.phase == incomingPhase &&
        previous.speedKBps == speedKBps &&
        previous.currentFile == nextCurrent &&
        previous.totalFiles == nextTotal &&
        previous.uploadedBytes == uploadedBytes &&
        previous.totalBytesToUpload == totalBytesToUpload) {
      return;
    }

    final next = previous.toSyncing(
      progress: progress,
      speedKBps: speedKBps,
      phase: incomingPhase,
      currentFile: nextCurrent,
      totalFiles: nextTotal,
      uploadedBytes: uploadedBytes,
      totalBytesToUpload: totalBytesToUpload,
    );
    if (previous.phase != incomingPhase ||
        previous.currentFile != nextCurrent ||
        previous.totalFiles != nextTotal ||
        (previous.progress < 1 && progress == 1)) {
      _updateSyncState(next, _admittedWorkGeneration);
      return;
    }
    _syncState = next;
    if (!_foreground) {
      _notifyDeferred = true;
      return;
    }
    final generation = _admittedWorkGeneration;
    _progressNotifyTimer ??= Timer(_uiPublishInterval, () {
      _progressNotifyTimer = null;
      if (_isCurrent(generation) && _syncState.isSyncing) notifyListeners();
    });
  }

  /// Cancel ongoing sync operation.
  /// If batches already completed, immediately shows their conversation results.
  void cancelSync() {
    _endPhaseWork();
    final generation = _sessionGeneration;
    DebugLogManager.logWarning('SyncProvider: user cancelled sync');
    if (_startBackgroundSync) RecordingTransferCoordinator.instance.cancelManualRingSync();
    // Grab accumulated results before cancelling
    final partialResults = _walService.getSyncs().accumulatedResponse;
    _walService.getSyncs().cancelSync();
    // Immediately clear isSyncing on all loaded WALs so UI updates right away
    for (final wal in _allWals) {
      wal.isSyncing = false;
      wal.syncStartedAt = null;
      wal.syncEtaSeconds = null;
    }
    // If batches already completed with conversations, show them immediately
    if (partialResults != null && _hasConversationResults(partialResults)) {
      unawaited(_processConversationResults(partialResults, generation));
    } else {
      _updateSyncState(_syncState.toIdle(), generation);
    }
    // Drop the Android transfer FGS immediately so screen-off keep-alive
    // cannot outlive a user cancel (#5221).
    unawaited(_keepAlive.releaseAll());
    if (!_isCurrent(generation)) return;
    // Cancel only stops further uploads. Recordings already `uploaded` are
    // safe on the server — keep reconciling them through the single owner.
    unawaited(_wakeTransfer(WakeTrigger.cooldownElapsed));
  }

  /// Transfer a single WAL from device storage (SD card or flash page) to phone storage
  Future<void> transferWalToPhone(Wal wal) async {
    final generation = _sessionGeneration;
    if (wal.storage != WalStorage.sdcard && wal.storage != WalStorage.flashPage) {
      throw Exception('This recording is already on phone');
    }
    final syncs = _deviceSyncs;
    if (syncs != null && syncs.usesIndependentRingDrain && wal.storage == WalStorage.sdcard && wal.fileNum == -1) {
      final cancellation = syncs.ringCancellation;
      var leaseLost = false;
      final release = await _keepAlive.acquireForTransfer(
        foreground: _foregroundState,
        onBackgroundLeaseLost: () {
          leaseLost = true;
          if (_isCurrent(generation) && cancellation == syncs.ringCancellation) syncs.ring.cancelSync();
        },
      );
      try {
        if (!_isCurrent(generation) || leaseLost || cancellation != syncs.ringCancellation) {
          throw StateError('Ring transfer cancelled');
        }
        await syncs.syncWal(wal: wal);
        if (leaseLost) throw const SyncTransferLeaseUnavailable(cancelled: true);
      } finally {
        await release();
      }
      return;
    }

    var leaseLost = false;
    final release = await _acquireUploadLease(generation, () => leaseLost = true);
    try {
      if (!_isCurrent(generation)) return;
      if (leaseLost) throw const SyncTransferLeaseUnavailable(cancelled: true);
      _admittedWorkGeneration = generation;
      _updateSyncState(_syncState.toSyncing(), generation);
      await _walService.getSyncs().syncWal(wal: wal, progress: this);
      if (leaseLost) throw const SyncTransferLeaseUnavailable(cancelled: true);
      await _refreshWals(generation);
      _updateSyncState(_syncState.toIdle(), generation);
    } catch (e) {
      await _refreshWals(generation);
      _updateSyncState(_syncState.toIdle(), generation);
      rethrow;
    } finally {
      await release();
    }
  }

  /// Check if SD card sync is in progress
  bool get isSdCardSyncing => _walService.getSyncs().isSdCardSyncing;

  // Calculate progress based on WALs synced
  double get walBasedProgress {
    if (_totalWalsToProcess == 0) return 0.0;
    return (_walsProcessedCount / _totalWalsToProcess).clamp(0.0, 1.0);
  }

  // Get the number of WALs processed
  int get processedWalsCount => _walsProcessedCount;

  // Get the total WALs to process
  int get initialMissingWalsCount => _totalWalsToProcess;

  /// Seconds of audio in the current upload batch, for the status card.
  ({int doneSeconds, int totalSeconds, bool tracked}) get offlineServerProcessingSeconds {
    return OfflineProcessingDisplay.serverJobSeconds(
      trackedUploadedWalIds: _trackedServerJobWalIds,
      wals: _trackedServerJobWalIds.isEmpty ? uploadedWals : derivedWals.rowsForIds(_trackedServerJobWalIds),
    );
  }

  @override
  void dispose() {
    _disposedForHistory = true;
    _foregroundState.removeListener(_onForegroundChanged);
    if (_backlogPacing.onChargingStarted == _onChargingStarted) _backlogPacing.onChargingStarted = null;
    _endPhaseWork();
    _derived?.dispose();
    _cancelQueuedWalUpdates();
    _walUpdateRefresh = null;
    _progressNotifyTimer?.cancel();
    _progressNotifyTimer = null;
    _periodicSync?.dispose();
    final syncs = _deviceSyncs;
    if (_startBackgroundSync && syncs != null) {
      syncs.disableRingDrain();
      RecordingTransferCoordinator.instance
        ..cancelManualRingSync()
        ..onRingWake = null
        ..onManualRingWake = null;
    }
    _isDisposed = true;
    _sessionGeneration++;
    _admittedWorkGeneration = -1;
    unawaited(_keepAlive.releaseAll());
    _audioPlayerUtils.removeListener(_onAudioPlayerStateChanged);
    SyncRateLimiter.instance.removeListener(_onRateLimiterChanged);
    UploadHealth.instance.removeListener(_onUploadHealthChanged);
    WaveformUtils.clearCache();
    _walService.unsubscribe(this);
    super.dispose();
  }
}

/// The one status every sync surface reads ([AudioPipelineStatus]); an extension, so fakes provide only its inputs.
extension SyncPipelineStatusView on SyncProvider {
  bool get custodyOwnerEnabled => CustodyStage2.enabled;
  AudioBacklog get audioBacklog => derivedWals.audioBacklog;
  CustodyRow? custodyStateOf(String walId) {
    final views = derivedWals;
    final loss = views.nativeLosses[walId];
    if (loss != null) return loss.row;
    final rows = views.rowsForIds({walId});
    final disk = rows.where((w) => w.storage == WalStorage.disk);
    final wal = disk.isEmpty ? rows.singleOrNull : disk.singleOrNull;
    return wal == null ? null : custodyOfWal(wal);
  }

  List<Wal> get lostRecordings {
    final views = derivedWals;
    return [
      for (final w in views.corrupted)
        if (custodyOfWal(w).state == CustodyState.lost) w,
      for (final loss in views.nativeLosses.values) loss.wal,
    ];
  }

  /// [rows] lets a caller that already read `derivedWals.pendingWork` in the same pass reuse it.
  AudioPipelineStatus pipelineStatus({required bool online, int? nowSeconds, List<Wal>? rows}) {
    final transfer = isPendantTransferActive;
    return AudioPipelineStatus.of(
      rows ?? derivedWals.pendingWork,
      backlog: custodyOwnerEnabled ? audioBacklog : null,
      transferActive: transfer,
      uploadsFailing: uploadsFailing,
      online: online,
      manualSyncOnly: autoUploadOffShown(syncing: syncState.isSyncing) != null,
      ringSeconds: transfer ? readyRingSeconds : 0,
      nowSeconds: nowSeconds,
    );
  }
}

/// [groupRecordingBlocks] counts a block boundary at each gap between adjacent
/// phone fragments on one device. Inserting or removing a row changes only
/// the two adjacent gaps. Freeze the keys because Wal is mutable.
class _BacklogBlocks {
  final _rows = HashMap<Wal, _Fragment>.identity();
  final _ordered = SplayTreeMap<_Fragment, bool>((a, b) {
    final device = a.device.compareTo(b.device);
    if (device != 0) return device;
    final time = a.start.compareTo(b.start);
    return time != 0 ? time : a.sequence.compareTo(b.sequence);
  });
  // Recording dates can predate this install. Age a wait only while the fragment stays eligible.
  final _waits = SplayTreeMap<DateTime, int>();
  // The capture diagnostic includes transport copies. Activity, like Sync details, excludes them.
  int transportSeconds = 0;
  int _sequence = 0, _revision = 0, _count = 0, _seconds = 0;
  int changes = 0;
  int get count => _count;

  /// Sum of the fragments' positive seconds.
  int get seconds => _seconds;
  DateTime? get oldest => _waits.isEmpty ? null : _waits.firstKey();

  _Fragment _upsert(Wal wal, DateTime observedAt) {
    var row = _rows[wal];
    final waiting = !walIsConversationCopy(wal);
    if (row == null ||
        row.start != wal.timerStart ||
        row.seconds != wal.seconds ||
        row.device != wal.device ||
        (row.waitingSince != null) != waiting) {
      if (row != null) _change(row, false);
      row = _rows[wal] = _Fragment(wal, _sequence++, waiting ? observedAt : null);
      _change(row, true);
    }
    return row;
  }

  /// [update] over the current rows, given only those that may have changed since.
  void applyDelta(Iterable<Wal> changed, bool Function(Wal) included, DateTime observedAt) {
    changes = 0;
    for (final wal in changed) {
      if (included(wal)) {
        _upsert(wal, observedAt);
      } else if (_rows.remove(wal) case final row?) {
        _change(row, false);
      }
    }
  }

  void update(List<Wal> rows, DateTime observedAt) {
    changes = 0;
    _revision++;
    for (final wal in rows) {
      _upsert(wal, observedAt).seen = _revision;
    }
    if (_rows.length != rows.length) {
      _rows.removeWhere((_, row) {
        if (row.seen == _revision) return false;
        _change(row, false);
        return true;
      });
    }
  }

  static int _boundary(_Fragment? older, _Fragment? newer) {
    if (newer == null) return 0;
    return older == null ||
            older.device != newer.device ||
            newer.start - (older.start + older.seconds) > recordingBlockGapSeconds
        ? 1
        : 0;
  }

  void _change(_Fragment row, bool insert) {
    changes++;
    final sign = insert ? 1 : -1;
    if (row.seconds > 0) transportSeconds += sign * row.seconds;
    final waitingSince = row.waitingSince;
    if (waitingSince == null) return;
    final older = _ordered.lastKeyBefore(row);
    final newer = _ordered.firstKeyAfter(row);
    final delta = _boundary(older, row) + _boundary(row, newer) - _boundary(older, newer);
    if (insert) {
      _ordered[row] = true;
    } else {
      _ordered.remove(row);
    }
    _count += sign * delta;
    if (row.seconds > 0) _seconds += sign * row.seconds;
    final waiting = _waits.update(waitingSince, (n) => n + sign, ifAbsent: () => sign);
    if (waiting == 0) _waits.remove(waitingSince);
  }
}

class _Fragment {
  _Fragment(Wal wal, this.sequence, this.waitingSince)
      : device = wal.device,
        start = wal.timerStart,
        seconds = wal.seconds;
  final String device;
  final int start, seconds, sequence;
  final DateTime? waitingSince;
  int seen = 0;
}

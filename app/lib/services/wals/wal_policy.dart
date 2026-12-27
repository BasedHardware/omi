part of 'local_wal_sync.dart';

/// Only server acceptance can discharge the end marker's pending evidence.
/// A transport-only synced copy (syncedAt == 0) is still unproven.
bool captureEndAccepted(Wal wal) =>
    wal.status == WalStatus.uploaded || (wal.status == WalStatus.synced && wal.syncedAt > 0);

String _walBasename(String filePath) {
  final slash = filePath.lastIndexOf('/');
  return slash < 0 ? filePath : filePath.substring(slash + 1);
}

extension CaptureEndAcceptance on LocalWalSyncImpl {
  Map<String, int> captureEndAcceptedFileBytes(String recordingSessionId) => {
        for (final wal in _wals)
          if (wal.recordingSessionId == recordingSessionId &&
              captureEndAccepted(wal) &&
              wal.filePath != null &&
              wal.storageTotalBytes > 0)
            _walBasename(wal.filePath!): wal.storageTotalBytes,
      };
}

/// Error string the backend's stale guard sets when a job sits queued past
/// STALE_THRESHOLD_SECONDS without ever reaching a worker. See backend issue
/// #7469 — if this string changes, update here and keep the structural check
/// below ('failed' with totalSegments==0) as the durable signal.

/// Phone-local safety copies include 10-second pendant chunks. The 720-file
/// threshold spans every account bucket and represents about two hours when
/// every pendant chunk remains unacknowledged. It is a warning only: pending
/// copies are never evicted and new audio is never refused for count — on
/// legacy firmware the pendant has already freed it. Only the free-disk
/// reserve ([minFreeDiskReserveBytes]) refuses admission.
const int maxRetainedCaptureWalCount = 720;

const int minFreeDiskReserveBytes = 512 * 1024 * 1024;
const int lowPhoneStorageWarningBytes = 2 * minFreeDiskReserveBytes;

class _FreeDiskProbe {
  Future<int?>? inFlight;
  String? path;
  int queries = 0;
}

final _freeDiskProbes = Expando<_FreeDiskProbe>();

// Concurrent callers (admission, retention, playback copy) share one answer, checked against the reservations
// accounted at that time. [FreeDiskSpace] keeps an answer only while the space above the cleanup floor cannot
// run out; at or below that floor every call asks the volume.
extension _FreeDiskBytes on LocalWalSyncImpl {
  Future<int?> _freeDiskBytes() {
    final probe = _freeDiskProbes[this] ??= _FreeDiskProbe();
    final generation = _sessionGeneration;
    return probe.inFlight ??= _queryFreeDiskBytes(probe).then((free) {
      if (_isCurrent(generation) && free != null) {
        FullPhoneNotice.instance.onSpaceMeasured(free, low: free < lowPhoneStorageWarningBytes);
      }
      return free;
    }).whenComplete(() => probe.inFlight = null);
  }

  Future<int?> _queryFreeDiskBytes(_FreeDiskProbe probe) async {
    probe.queries++;
    final override = _freeDiskBytesOverride;
    if (override != null) return override();
    try {
      final path = probe.path ??= (await getApplicationDocumentsDirectory()).path;
      return await FreeDiskSpace.instance.bytes(path);
    } catch (e) {
      Logger.debug('LocalWalSync: free disk probe failed: $e');
      return null;
    }
  }
}

/// Alert decisions use measured volume space after cleanup, never transfer reservations.
extension CaptureStorageNotice on LocalWalSyncImpl {
  // The SQLite writer may already be verifying a file when the blocked
  // write ends. Revoke its permission before replacing the recording.
  void _cancelBlockedCleanup() {
    if (_refusedRecordingWrite != null) RetentionPermit.cancel();
  }

  // Only automatic removal of confirmed recordings waits. Playback cache
  // eviction and an explicit request to clear storage are separate operations.
  Future<bool Function(Wal)> _warnBeforeCleanup(List<Wal> copies, int generation) async {
    if (copies.every((wal) => wal.playbackCopy)) return (Wal wal) => wal.playbackCopy;
    final pending = _refusedRecordingWrite;
    final cutoff = AudioCleanupNotice.instance.warnedThrough();
    final unwarned = HashSet<Wal>.identity()
      ..addAll(copies.where((wal) => !wal.playbackCopy && (cutoff == null || wal.syncedAt > cutoff)));
    final allowed = copies.toList();
    await _limitEarlyRemoval(allowed, unwarned.contains, generation);
    final selected = HashSet<Wal>.identity()..addAll(allowed);
    // File verification, watch coverage and batch scheduling can outlast
    // the blocked write. A different recording cannot inherit its exception.
    return (Wal wal) =>
        selected.contains(wal) && (!unwarned.contains(wal) || (_flushingTimer != null && _stillRecording(pending)));
  }

  Future<bool> _belowAfterWrites(int threshold) async {
    final generation = _sessionGeneration;
    await _bufferQueue;
    await _retentionSweepInFlight;
    // An unrelated transfer may hold a reservation for minutes. It is not a recording write.
    if (!_isCurrent(generation)) return false;
    final free = await _freeDiskBytes();
    return _isCurrent(generation) && free != null && free < threshold;
  }

  bool get storageRefusedFrame =>
      !_lastFrameAccepted && !_stopIngressClosed && _retentionRisk?.reason == 'disk_reserve';

  int requiredFrameSpace(int bytes) {
    final failed = _refusedRecordingWrite;
    final row = failed?.row.target;
    final pending = row != null && row.data.isNotEmpty && _isTrackedWal(row);
    return minFreeDiskReserveBytes + (pending ? max(bytes, failed!.bytes) : bytes);
  }

  Future<bool> cannotSaveFrame(int bytes) async {
    // Admission refused the encoded chunk. One frame can fit while that write cannot.
    final failed = _refusedRecordingWrite;
    final row = failed?.row.target;
    final pending = row != null && row.data.isNotEmpty && _isTrackedWal(row);
    return await _belowAfterWrites(requiredFrameSpace(bytes)) &&
        _retentionRisk?.reason == 'disk_reserve' &&
        (!pending || identical(_refusedRecordingWrite?.row.target, row));
  }

  // An interruption can end input before a single live frame is refused.
  // Only the final write for this recording can establish that storage failed.
  void reportUnsavedMicrophone(String owner, String recording) {
    final failed = _refusedRecordingWrite;
    final row = failed?.row.target;
    if (owner.isEmpty ||
        owner != SharedPreferencesUtil().uid ||
        row == null ||
        row.device != 'phone-mic' ||
        row.ownerUid != owner ||
        row.recordingSessionId != recording ||
        row.data.isEmpty ||
        _retentionRisk?.reason != 'disk_reserve') {
      return;
    }
    FullPhoneNotice.instance.onSoundRefused(
      capture: ('phone-mic', recording, sessionGeneration, owner),
      microphone: true,
      requiredFreeBytes: requiredFrameSpace(failed!.bytes),
      stillBlocked: () async =>
          await cannotSaveFrame(failed.bytes) &&
          identical(_refusedRecordingWrite?.row.target, row) &&
          row.data.isNotEmpty &&
          _isTrackedWal(row),
    );
  }

  void _recordingSaved() {
    FullPhoneNotice.instance.onRecordingSaved(
      low: _lowPhoneStorageSince != null,
      stillLow: () => _belowAfterWrites(lowPhoneStorageWarningBytes),
    );
  }
}

extension FreeDiskProbeTesting on LocalWalSyncImpl {
  /// Free-space probes this ledger issued so far; [FreeDiskSpace] may answer one without a volume query.
  @visibleForTesting
  int get freeDiskProbesForTesting => _freeDiskProbes[this]?.queries ?? 0;
  @visibleForTesting
  Future<int?> freeDiskBytesForTesting() => _freeDiskBytes();
}

extension _WalStorageAdmission on LocalWalSyncImpl {
  bool _stillRecording(({WeakReference<Wal> row, int bytes})? pending) {
    final row = pending?.row.target;
    return row != null &&
        pending == _refusedRecordingWrite &&
        !_stopIngressClosed &&
        row.device == _deviceId &&
        row.ownerUid == SharedPreferencesUtil().uid &&
        row.data.isNotEmpty &&
        _isTrackedWal(row);
  }

  int _recordingDeficit(int? free) {
    final pending = _refusedRecordingWrite;
    if (free == null || !_stillRecording(pending)) return 0;
    return minFreeDiskReserveBytes + pending!.bytes - free;
  }

  // A cap, a low-space observation or a transfer reservation alone cannot
  // shorten retention. Count regular expirations before spending any more.
  Future<void> _limitEarlyRemoval(List<Wal> copies, bool Function(Wal) early, int generation) async {
    if (!copies.any(early)) return;
    if (!_stillRecording(_refusedRecordingWrite)) {
      copies.removeWhere(early);
      return;
    }
    final sizes = await _probeCopies(copies, generation);
    var needed = _recordingDeficit(await _freeDiskBytes());
    for (final wal in copies) {
      if (!early(wal)) needed -= sizes[wal] ?? 0;
    }
    copies.removeWhere((wal) {
      if (!early(wal)) return false;
      final size = sizes[wal] ?? 0;
      if (size <= 0 || needed <= 0) return true;
      needed -= size;
      return false;
    });
  }

  Future<bool> _checkStorageAdmissionLocked({
    Wal? recording,
    required int bytes,
    required int admittedGeneration,
    required bool failClosedOnUnknownSpace,
    Object? spoolReservation,
    int? recordingEpoch,
  }) async {
    if (!_isCurrent(admittedGeneration)) return false;
    final retained = _pendingDiskWalCount + _admissionReservations.length;
    String? blockReason;
    var unknownSpaceDiagnostic = false;
    final free = await _freeDiskBytes();
    if (_flushingTimer == null || _stopDrain != null || recordingEpoch != _startEpoch) recording = null;
    if (recording != null && _isCurrent(admittedGeneration)) _cancelBlockedCleanup();
    if (!_isCurrent(admittedGeneration)) return false;
    final blocked = recording != null &&
        recording.device == _deviceId &&
        recording.ownerUid == SharedPreferencesUtil().uid &&
        free != null &&
        free < minFreeDiskReserveBytes + bytes;
    if (blocked) {
      _refusedRecordingWrite = (row: WeakReference(recording), bytes: bytes);
    } else if (recording != null) {
      _refusedRecordingWrite = null;
    }
    _maybeFreeRetainedAudio(free, recordingBlocked: blocked);
    if (free == null) {
      if (failClosedOnUnknownSpace) {
        blockReason = 'disk_space_unknown';
      } else {
        unknownSpaceDiagnostic = true;
      }
    } else {
      final reserved = _spoolReservations.values.fold(
        _admissionReservations.fold<int>(0, (a, b) => a + b),
        (a, b) => a + b,
      );
      final remaining = free - reserved - bytes;
      if (remaining < minFreeDiskReserveBytes) {
        blockReason = 'disk_reserve';
      } else {
        // An advisory never engages backpressure or changes the user's retention policy.
        final low = remaining < lowPhoneStorageWarningBytes;
        final changed = low != (_lowPhoneStorageSince != null) || _retentionRisk?.refusesAudio == true;
        _lowPhoneStorageSince = low ? _lowPhoneStorageSince ?? _now() : null;
        if (_retentionRisk?.refusesAudio == true) _retentionRisk = null;
        if (changed) _notifyUpdated(admittedGeneration);
      }
    }
    if (blockReason == null) {
      if (spoolReservation == null) {
        _admissionReservations.add(bytes);
      } else {
        _spoolReservations[spoolReservation] = bytes;
      }
      if (unknownSpaceDiagnostic) {
        DebugLogManager.logEvent('wal_admission_space_unknown', {
          'policy': 'admission_count_cap',
          'retained_count': retained,
          'reason': 'disk_space_unknown',
          'proposed_bytes': bytes,
        });
      }
      return true;
    }

    _lowPhoneStorageSince = null;
    _admissionBlockedCount++;
    _retentionRisk = WalRetentionRisk(
      engagedAt: _retentionRisk?.reason == blockReason ? _retentionRisk!.engagedAt : _now(),
      retainedCount: retained,
      blockedCount: _admissionBlockedCount,
      reason: blockReason,
    );
    DebugLogManager.logEvent('wal_admission_blocked', {
      'policy': 'admission_count_cap',
      'cap': maxRetainedCaptureWalCount,
      'retained_count': retained,
      'blocked_count': _admissionBlockedCount,
      'reason': blockReason,
      'proposed_bytes': bytes,
    });
    _notifyUpdated(admittedGeneration);
    return false;
  }
}

/// Tracks the live frame buffer while maintaining an O(1) count of 3-byte
/// BLE sync-key frames so 100 Hz pendant ingress never scans [_frames].
class _TrackedFrameList extends ListBase<WalFrame> {
  _TrackedFrameList([Iterable<WalFrame> source = const []]) : _items = List<WalFrame>.of(source) {
    recomputeThreeByteKeyCount();
  }

  final List<WalFrame> _items;
  int _threeByteKeyCount = 0;

  int get threeByteKeyCount => _threeByteKeyCount;

  static bool _hasThreeByteKey(WalFrame frame) => frame.syncKey.bytes.length == 3;

  int recomputeThreeByteKeyCount() {
    var count = 0;
    for (final frame in _items) {
      if (_hasThreeByteKey(frame)) count++;
    }
    return _threeByteKeyCount = count;
  }

  @override
  int get length => _items.length;

  @override
  set length(int value) {
    if (value > _items.length) throw UnsupportedError('Frame list cannot contain null');
    while (_items.length > value) {
      if (_hasThreeByteKey(_items.removeLast())) _threeByteKeyCount--;
    }
  }

  @override
  WalFrame operator [](int index) => _items[index];

  @override
  void operator []=(int index, WalFrame value) {
    final old = _items[index];
    if (_hasThreeByteKey(old)) _threeByteKeyCount--;
    if (_hasThreeByteKey(value)) _threeByteKeyCount++;
    _items[index] = value;
  }

  @override
  void add(WalFrame element) {
    _items.add(element);
    if (_hasThreeByteKey(element)) _threeByteKeyCount++;
  }

  @override
  void addAll(Iterable<WalFrame> iterable) {
    for (final frame in iterable) {
      add(frame);
    }
  }

  @override
  void insert(int index, WalFrame element) {
    _items.insert(index, element);
    if (_hasThreeByteKey(element)) _threeByteKeyCount++;
  }

  @override
  WalFrame removeAt(int index) {
    final removed = _items.removeAt(index);
    if (_hasThreeByteKey(removed)) _threeByteKeyCount--;
    return removed;
  }

  @override
  void removeRange(int start, int end) {
    for (var i = start; i < end; i++) {
      if (_hasThreeByteKey(_items[i])) _threeByteKeyCount--;
    }
    _items.removeRange(start, end);
  }

  @override
  void clear() {
    _items.clear();
    _threeByteKeyCount = 0;
  }

  @override
  List<WalFrame> sublist(int start, [int? end]) => _items.sublist(start, end);
}

final _activeWalSlices = Expando<WalActiveSlices>();

extension _PendantBufferPolicy on LocalWalSyncImpl {
  bool get _hasPendantDeviceId => _deviceId != null && _deviceId!.isNotEmpty && _deviceId != 'phone';

  WalActiveSlices _walSlices() => (_activeWalSlices[this] ??= WalActiveSlices(_indexInventory))..sync(_activeWals);

  // Live views: read them before the next await, and change no row of the ledger while iterating.
  Iterable<Wal> _memWals() => _walSlices().mem;
  Iterable<Wal> _commitCandidateDiskWals() => _walSlices().commitDisk;
  Iterable<Wal> _transcriptReleasedWals() => _walSlices().transcriptReleased;
  Iterable<Wal> _autoUploadCandidateWals() => _walSlices().autoUpload;

  int _countPendantBuffered() =>
      _hasPendantDeviceId ? _trackedFrames.threeByteKeyCount + _walSlices().memFrames(_deviceId!) : 0;
}

extension PendantBufferPolicyTesting on LocalWalSyncImpl {
  @visibleForTesting
  int get testPendantBufferedFrames => _countPendantBuffered();
}

class WalRetentionRisk {
  const WalRetentionRisk({
    required this.engagedAt,
    required this.retainedCount,
    required this.blockedCount,
    required this.reason,
  });

  final DateTime engagedAt;
  final int retainedCount;

  final int blockedCount;

  final String reason;

  /// The reason [maxRetainedCaptureWalCount] raises. It is a warning only: no frame is refused for it.
  static const countCapReason = 'count_cap';

  /// True when this risk can refuse new audio (disk reserve, unknown free space), so the disk must be
  /// freed now. The count cap never refuses a frame: under it audio stays durably admitted and a
  /// parked uplink (locked_uplink_park) keeps uploading only in its bursts.
  bool get refusesAudio => reason != countCapReason;
}

extension _DrainWaits on LocalWalSyncImpl {
  /// When a refused row's next daily or weekly retry comes due, for a row the drain may not send yet.
  int _refusalRetryAt(Wal wal, int nowSeconds) {
    if (wal.status != WalStatus.uploadRejected || wal.uploadRefusalLastAttemptAt == 0) {
      return SyncUploadDrain.untilChanged;
    }
    for (final interval in const [86400, 7 * 86400]) {
      final at = wal.uploadRefusalLastAttemptAt + interval;
      if (at > nowSeconds && wal.refusalRetryDue(at)) return at * 1000;
    }
    return SyncUploadDrain.untilChanged;
  }

  /// The earliest time a wait that holds [wal] now can end by itself. Early is safe (the drain only asks
  /// again); late would leave sendable audio for a later pass.
  int _waitEndsAt(Wal wal, WalCoverageTurn coverage, int nowSeconds) {
    final group = recordingWaitGroupKey(wal);
    final ends = [
      coverage.nextChangeAt(LocalWalSyncImpl._coverageName(wal)),
      _uploadGate.recordingWaitEndsAt(filePath: wal.filePath),
      if (group != null) _uploadGate.recordingWaitEndsAt(recordingGroup: group),
      if (wal.recordWaitHolds(nowSeconds)) wal.recordWaitUntil * 1000,
    ].whereType<int>();
    return ends.isEmpty ? SyncUploadDrain.untilChanged : max(ends.reduce(min), SyncUploadDrain.unbounded + 1);
  }
}

/// The capture manifest is immutable per conversation, so claiming one for a
/// partial batch strands the siblings that did not fit.
@visibleForTesting
bool canClaimLiveCapture(List<Wal> batch, List<Wal> pendingForConversation, int nowSeconds) =>
    batch.isNotEmpty &&
    batch.first.conversationId != null &&
    isLiveCaptureWal(batch.first, nowSeconds) &&
    pendingForConversation.length <= batch.length;

/// A recording the automatic drain may still upload.
///
/// Spending [walMaxAutoRetries] takes it out of the current auto loop. A later
/// connectivity restoration re-arms transient disk WALs, while an unclassified
/// failure still stops within one connectivity epoch rather than re-uploading
/// the same bytes forever. The per-recording manual Retry
/// ([LocalWalSyncImpl.syncWal]) deliberately ignores this budget.
bool isAutoUploadEligible(Wal wal, {int? nowSeconds}) =>
    // A manual refusal never releases user-held audio into a later auto drain.
    wal.canAttemptCloudUpload &&
    ((wal.status == WalStatus.uploadRejected &&
            wal.refusalRetryDue(nowSeconds ?? DateTime.now().millisecondsSinceEpoch ~/ 1000)) ||
        (wal.status == WalStatus.miss && wal.retryCount < walMaxAutoRetries));

/// Pause tolerance for saved utterance gaps and WAL edges. Coverage suppresses the automatic repair
/// upload and starts synced retention, so speech lost inside a gap this short is never repaired on its
/// own: the released copy is marked [WalAudioEvidence.transcriptOnly] and retention preserves the file.
const walTranscriptPauseToleranceSeconds = 30;

/// Whether the saved transcript covers [wal]: [transcriptSpans] share its absolute epoch clock,
/// must reach both edges within [walTranscriptPauseToleranceSeconds], have no longer interior
/// hole, and include at least one actually overlapping span.
@visibleForTesting
bool walCoveredByTranscript(Wal wal, List<(int, int)> transcriptSpans, int conversationStartSeconds) {
  final framesPerSecond = wal.codec.getFramesPerSecond();
  if (wal.seconds <= 0 ||
      (wal.totalFrames > 0 &&
          (framesPerSecond <= 0 ||
              wal.totalFrames % framesPerSecond != 0 ||
              wal.totalFrames ~/ framesPerSecond != wal.seconds))) {
    return false;
  }
  final start = wal.timerStart, end = wal.timerStart + wal.seconds;
  final spans = transcriptSpans.where((span) => span.$2 > span.$1).toList()..sort((a, b) => a.$1.compareTo(b.$1));
  final first = spans.indexWhere((span) => span.$2 > start); // first span that can touch the WAL
  if (first < 0 || spans[first].$1 >= end) return false; // nothing actually overlaps it
  var unionStart = spans[first].$1, unionEnd = spans[first].$2;
  for (final span in spans.skip(first + 1)) {
    if (unionEnd >= end || span.$1 >= end) break; // coverage finished, or no later span can touch the WAL
    if (span.$1 > unionEnd + walTranscriptPauseToleranceSeconds) return false; // an interior hole longer than a pause
    unionEnd = max(unionEnd, span.$2);
  }
  return unionStart <= start + walTranscriptPauseToleranceSeconds &&
      unionEnd >= end - walTranscriptPauseToleranceSeconds;
}

/// Strict zero-tolerance coverage check for sole-copy live `onDeviceOnly` WALs (SCA-7508).
/// Uses unrounded double-precision [exactTranscriptSpans] anchored on the phone clock so
/// outward integer rounding (`floor`/`ceil`) can never hide sub-second or multi-second gaps.
@visibleForTesting
bool walStrictlyCoveredByTranscript(Wal wal, List<(double, double)> exactTranscriptSpans) {
  final framesPerSecond = wal.codec.getFramesPerSecond();
  if (wal.seconds <= 0 ||
      (wal.totalFrames > 0 &&
          (framesPerSecond <= 0 ||
              wal.totalFrames % framesPerSecond != 0 ||
              wal.totalFrames ~/ framesPerSecond != wal.seconds))) {
    return false;
  }
  final start = wal.timerStart.toDouble(), end = (wal.timerStart + wal.seconds).toDouble();
  final spans = [
    for (final span in exactTranscriptSpans)
      if (span.$1.isFinite && span.$2.isFinite && span.$2 > span.$1) span,
  ]..sort((a, b) => a.$1.compareTo(b.$1));
  final first = spans.indexWhere((span) => span.$2 > start);
  if (first < 0 || spans[first].$1 > start) return false;
  var unionEnd = spans[first].$2;
  for (final span in spans.skip(first + 1)) {
    if (unionEnd >= end) break;
    if (span.$1 > unionEnd) return false;
    if (span.$2 > unionEnd) unionEnd = span.$2;
  }
  return unionEnd >= end;
}

/// Where a saved transcript starts on the phone's clock, from when its live segments last arrived:
/// each arrives a moment after the segment's end, so arrival minus end is that start plus the
/// transcription delay. The median ignores stray matches; non-finite ends and non-positive arrivals
/// are skipped, and null means no usable live arrival.
int? transcriptStartOnDevice(Iterable<(String, double)> segmentEnds, Map<String, int> lastArrivals) {
  final estimates = [
    for (final (id, end) in segmentEnds)
      if (end.isFinite)
        if (lastArrivals[id] case final arrived? when arrived > 0) arrived - end.ceil(),
  ]..sort();
  return estimates.isEmpty ? null : estimates[estimates.length ~/ 2];
}

const _kDefinitiveUploadRefusalStatusCodes = {400, 413};

/// Pause before the next batch after [streak] consecutive unscoped 5xx
/// refusals. Exponential from 2s, capped at 30s: long enough that a shedding
/// or restarting backend gets breathing room within a drain, short enough that
/// a healthy drain's total added latency stays bounded (~1min worst case).
@visibleForTesting
int syncServerUnavailablePauseSeconds(int streak) {
  if (streak <= 0) return 0;
  return min(30, 2 * (1 << min(streak - 1, 4)));
}

@visibleForTesting
bool isDefinitiveUploadRefusal(Object error) =>
    error is SyncUploadHttpException && _kDefinitiveUploadRefusalStatusCodes.contains(error.statusCode);

typedef WalCoverageTelemetryEmitter = void Function(Map<String, Object?> fields);

/// The bounded refusal token for a terminal upload HTTP status.
String uploadRejectionTokenForStatus(int statusCode) =>
    statusCode == 413 ? WalUploadRejection.tooLarge : WalUploadRejection.serverRefused;

/// Maps a single-file definitive HTTP refusal to its persisted WAL token.
/// Only HTTP 400 with exact server code `audio_decode_failed` stops automatic
/// resends permanently; all other 400s keep their existing bounded tokens.
String uploadRejectionReasonForHttpException(SyncUploadHttpException error) {
  if (error.statusCode == 400 &&
      (error.serverCode == WalUploadRejection.audioDecodeFailed ||
          error.reasonCode == WalUploadRejection.audioDecodeFailed)) {
    return WalUploadRejection.audioDecodeFailed;
  }
  final token = WalUploadRejection.bounded(error.reasonCode ?? uploadRejectionTokenForStatus(error.statusCode));
  return token == WalUploadRejection.audioDecodeFailed ? WalUploadRejection.serverRefused : token;
}

/// Whether [Wal.timerStart] can be a real date. The server refuses 0 as
/// `invalid_capture_time` (400) and reads any other time before 2024 as "now"
/// (`is_early_capture_time`), so it never means such a file by "too old".
bool walCaptureTimeKnown(Wal wal) => wal.timerStart >= walMinPlausibleTimerStartSeconds;

/// Capture-time refusals keep their original bytes and clocks for a later
/// server correction. Recovery needs no install migration or receipt.
extension InvalidCaptureTimeRepair on LocalWalSyncImpl {
  /// A request-level refusal proves nothing about every member: isolate the
  /// batch so the next attempt names the actual file, exactly like a
  /// definitive 400/413. A single-file refusal gets that file's verdict.
  Future<void> handleBatchInvalidCaptureTime(
    List<Wal> batchWals,
    int generation,
    SyncInvalidCaptureTimeException e, {
    required Set<String> isolateAfterRefusal,
    required Set<String> attemptedWalIds,
    required String Function(Wal wal) walAttemptKey,
  }) async {
    if (batchWals.length > 1) {
      await isolateBatchAfterRefusal(
        batchWals,
        generation,
        isolateAfterRefusal: isolateAfterRefusal,
        attemptedWalIds: attemptedWalIds,
        walAttemptKey: walAttemptKey,
        reason: 'invalid_capture_time',
      );
      return;
    }
    await applyInvalidCaptureTimeRefusal(batchWals, generation, e);
    await _saveWalsToFile(generation);
    _notifyUpdated(generation);
  }

  /// A too-old answer to a request with a file of unknown capture time (VP-04).
  /// Such a file only looks old, so the server refused its clock: it goes on the
  /// daily retry of refused clocks, which sorts behind all dated audio. A batch is
  /// sent again file by file first. Returns false when every file is dated, or when the
  /// one file still waits for a coverage answer and stays pending.
  Future<bool> refuseUnknownCaptureTime(
    List<Wal> batchWals,
    int generation, {
    Set<String>? isolateAfterRefusal,
    Set<String>? attemptedWalIds,
    String Function(Wal wal)? walAttemptKey,
  }) async {
    if (!_isCurrent(generation) || batchWals.every(walCaptureTimeKnown)) return false;
    if (batchWals.length == 1 && syncWalHasUnresolvedCoverage(batchWals.single.filePath)) return false;
    await handleBatchInvalidCaptureTime(
      batchWals,
      generation,
      const SyncInvalidCaptureTimeException(serverReason: 'backfill_lookback_exceeded'),
      isolateAfterRefusal: isolateAfterRefusal ?? {},
      attemptedWalIds: attemptedWalIds ?? {},
      walAttemptKey: walAttemptKey ?? (wal) => wal.id,
    );
    return true;
  }

  /// The single-recording retry path's share of the same verdict.
  Future<void> handleSingleInvalidCaptureTime(
    Wal wal,
    int generation,
    SyncInvalidCaptureTimeException e,
  ) async {
    wal.isSyncing = false;
    wal.syncStartedAt = null;
    wal.syncEtaSeconds = null;
    await applyInvalidCaptureTimeRefusal([wal], generation, e);
    await _saveWalsToFile(generation);
    _notifyUpdated(generation);
  }

  /// Re-queues every member of a refused batch for its own single-file
  /// attempt: clears the in-flight flags, pulls the batch's attempt keys, and
  /// records the isolation. Shared by the definitive 400/413 handler and the
  /// invalid-capture-time handler, whose refusals are equally unattributed at
  /// the request level.
  Future<void> isolateBatchAfterRefusal(
    List<Wal> batchWals,
    int generation, {
    required Set<String> isolateAfterRefusal,
    required Set<String> attemptedWalIds,
    required String Function(Wal wal) walAttemptKey,
    int statusCode = 400,
    String reason = '',
  }) async {
    for (final wal in batchWals) {
      final key = walAttemptKey(wal);
      isolateAfterRefusal.add(key);
      attemptedWalIds.remove(key);
      wal.isSyncing = false;
      wal.syncStartedAt = null;
      wal.syncEtaSeconds = null;
    }
    DebugLogManager.logEvent('local_upload_batch_isolated', {
      'statusCode': statusCode,
      'walCount': batchWals.length,
      if (reason.isNotEmpty) 'reason': reason,
    });
    await _saveWalsToFile(generation);
    _notifyUpdated(generation);
  }

  Future<bool> reserveClockRecoveryBudget(List<Wal> batch, int generation, int nowSeconds) async {
    if (walCaptureTimeClass(batch.first, nowSeconds) == WalCaptureTimeClass.unknown) return _isCurrent(generation);
    // Only rows still waiting to upload can be unknown-clock candidates. The cached slice changes only when a
    // tracked row changes, so a valid batch no longer visits the whole retained history (M5: 2.9% of locked CPU).
    // The clock class depends on now, so it is evaluated here, over the slice.
    final waiting = _walSlices()
        .clockRetry
        .where((wal) => walCaptureTimeClass(wal, nowSeconds) == WalCaptureTimeClass.unknown)
        .toList();
    if (waiting.isEmpty) return _isCurrent(generation);
    final spent = waiting.fold<int>(0, (count, wal) => max(count, wal.clockRecoveryValidBatches));
    final next = min(spent + 1, maxValidBatchesBeforeClockRecovery);
    for (final wal in waiting) {
      wal.clockRecoveryValidBatches = next;
    }
    // The budget lives in the owner-fenced audio index, not process memory or
    // a separate receipt. Persist before the gate and recheck cancellation there.
    return await _saveWalsToFile(generation) && _isCurrent(generation);
  }

  Future<void> completeClockRecoveryTurn(int generation) async {
    if (!_isCurrent(generation)) return;
    // One clock-class turn serves one batch, not every row that earned it:
    // reset the shared budget so a large unknown backlog cannot starve valid audio.
    for (final wal in _wals) {
      wal.clockRecoveryValidBatches = 0;
    }
    await _saveWalsToFile(generation);
  }

  Future<bool> reserveRefusalRetries(List<Wal> wals, int generation, int nowSeconds) async {
    var changed = false;
    for (final wal in wals) {
      if (wal.status != WalStatus.uploadRejected) continue;
      if (wal.uploadRejectedAt == 0) wal.uploadRejectedAt = nowSeconds;
      wal.uploadRefusalLastAttemptAt = nowSeconds;
      changed = true;
    }
    if (changed && !await _saveWalsToFile(generation)) return false;
    return _isCurrent(generation);
  }

  Future<void> applyUploadRefusals(List<Wal> wals, int generation, SyncUploadHttpException error) async {
    final reason = wals.length == 1
        ? uploadRejectionReasonForHttpException(error)
        : WalUploadRejection.bounded(error.reasonCode ?? uploadRejectionTokenForStatus(error.statusCode));
    for (final wal in wals) {
      await applyUploadRefusal(wal, generation, reason: reason, statusCode: error.statusCode);
    }
    await _refreshWatchCoverageFor(wals);
    DebugLogManager.logEvent('local_upload_terminal_http_refusal', {
      'statusCode': error.statusCode,
      'walCount': wals.length,
    });
  }

  Future<void> applyUploadRefusal(Wal wal, int generation, {required String reason, required int statusCode}) async {
    final path = await Wal.getFilePath(wal.filePath);
    if (!_isCurrent(generation)) return;
    var empty = false;
    String? fileDigest;
    if (path != null) {
      try {
        final file = File(path);
        empty = await file.length() <= 4;
        if (!empty && reason == WalUploadRejection.audioDecodeFailed && wal.fileSha256 == null) {
          fileDigest = (await sha256.bind(file.openRead()).first).toString();
        }
      } catch (_) {/* Keep unreadable audio. */}
    }
    if (!_isCurrent(generation)) return;
    final now = _now().millisecondsSinceEpoch ~/ 1000;
    if (!empty && reason == WalUploadRejection.audioDecodeFailed) {
      if (fileDigest != null) wal.fileSha256 ??= fileDigest;
      wal.ownerUid ??= _currentWalOwnerUid();
    }
    wal.markUploadRejected(reasonCode: empty ? 'empty_clip' : reason, statusCode: statusCode, nowSeconds: now);
    _backlogTelemetry.uploadRefused(reason: empty ? 'empty_clip' : reason, statusCode: statusCode);
    if (empty) {
      // A four-byte length prefix without payload contains no audio frames.
      // This is a local no-op receipt; short encoded speech never takes it.
      wal.status = WalStatus.synced;
      wal.syncedAt = now;
      wal.holdForUser = false;
    }
  }

  Future<void> applyInvalidCaptureTimeRefusal(
    List<Wal> wals,
    int generation,
    SyncInvalidCaptureTimeException e,
  ) async {
    for (final wal in wals) {
      wal.isSyncing = false;
      wal.syncStartedAt = null;
      wal.syncEtaSeconds = null;
      await applyUploadRefusal(wal, generation, reason: WalUploadRejection.invalidCaptureTime, statusCode: 400);
      DebugLogManager.logEvent('invalid_capture_time_terminal', {
        'walId': wal.id,
        'reason': WalUploadRejection.invalidCaptureTime,
      });
    }
    await _refreshWatchCoverageFor(wals);
  }
}

// Per ledger: its rows by file path, and the list revisions that index was built for.
final _walsByFilePath = Expando<({(WalTrackedList, int, int, int, int) key, Map<String, Wal> byPath})>();

/// Lookup/proof helpers shared by native custody producers.
extension UnacknowledgedDiskWals on LocalWalSyncImpl {
  /// Phone batch audio on disk the server has not acknowledged: the batch buffer's published usage. Unsent
  /// and refused rows both count (a refusal may be retried), whatever their start time, so a clock rollback
  /// or a refusal never frees budget. Kept as rows change: a buffer at budget asks for it all night (SCA-9445).
  ({int files, int bytes}) get unacknowledgedBatchUsage => _walSlices().unacknowledgedBatch;
}

extension NativeCustodyInventory on LocalWalSyncImpl {
  /// The first row whose file path, or its basename (a row may keep an old container's absolute
  /// path), is [name], looking at active, then foreign, then retired rows. Native
  /// intake asks once per audio file on disk, so the rows are indexed by path once and the index is reused
  /// until a row joins or leaves any of the three lists or any row's persisted field changes.
  Wal? nativeWalForFileName(String name) {
    final key = (
      _activeWals,
      _activeWals.revision,
      _foreignWals.revision,
      _retiredWals.revision,
      _indexInventory.changes,
    );
    var cached = _walsByFilePath[this];
    if (cached == null || cached.key != key) {
      final byPath = <String, Wal>{};
      for (final list in [_wals, _foreignWals, _retiredWals]) {
        for (final wal in list) {
          if (wal.filePath != null) byPath.putIfAbsent(wal.fileBasename, () => wal);
        }
      }
      _walsByFilePath[this] = cached = (key: key, byPath: byPath);
    }
    return cached.byPath[name];
  }

  /// Reads every cold row naming one of [names], any owner, into the ledger, so
  /// [nativeWalForFileName] answers for history as it does for the working set.
  Future<void> readNativeFilesFromHistory(Iterable<String> names) async {
    if (_coldBefore == null) return;
    final paths = names.toSet().toList();
    // Bound each IN list well under SQLite's variable limit.
    for (var i = 0; i < paths.length; i += 500) {
      await _hydrateCold(WalColdQuery(filePaths: paths.sublist(i, min(i + 500, paths.length))));
    }
  }

  Future<bool> nativeWalIsDurable(Wal wal, int generation) async =>
      _isCurrent(generation) && _confirmedDurableWalKeys.contains(_durableKey(wal));
}

/// The owner stamp for records created in this session: the signed-in uid,
/// or a fixed marker when there is none (anonymous/pre-auth capture).
String _currentWalOwnerUid() {
  final uid = SharedPreferencesUtil().uid;
  return uid.isEmpty ? 'legacy' : uid;
}

/// Only acknowledged jobs publish Home updates, after the ledger save succeeds.
extension _WalConversationCompletion on LocalWalSyncImpl {
  void _publishConversationCompletions(List<SyncLocalFilesResponse> completed, int generation) {
    if (!_isCurrent(generation) || completed.isEmpty) return;
    final newIds = {for (final result in completed) ...result.newConversationIds};
    final updatedIds = {for (final result in completed) ...result.updatedConversationIds}..removeAll(newIds);
    if (newIds.isEmpty && updatedIds.isEmpty) return;
    conversationCompletions.value =
        SyncLocalFilesResponse(newConversationIds: newIds.toList(), updatedConversationIds: updatedIds.toList());
  }
}

/// An old or refused recording cannot prove that the server holds the sound.
bool watchWalConfirmedForDedupe(Wal wal) =>
    !wal.playbackCopy &&
    wal.onDeviceConversation == null &&
    wal.status == WalStatus.synced &&
    !wal.needsAudioProofForCleanup;

double _watchWalEndSeconds(Wal wal) {
  if (wal.timerStart <= 0) return wal.timerStart.toDouble();
  return wal.totalFrames > 0 && wal.frameSize > 0 && wal.sampleRate > 0
      ? wal.timerStart + wal.totalFrames * wal.frameSize / wal.sampleRate
      : wal.timerStart + max(0, wal.seconds).toDouble();
}

extension WatchCustodyJournal on LocalWalSyncImpl {
  int get currentEpochSeconds => _now().millisecondsSinceEpoch ~/ 1000;

  Future<void> _refreshWatchCoverageFor(Iterable<Wal> wals) async {
    if (!wals.any((w) => w.deviceType == DeviceType.appleWatch)) return;
    try {
      await refreshWatchCoverage(watchCoverage);
    } catch (e) {
      Logger.debug('Watch coverage refresh deferred: $e');
    }
  }

  Future<void> refreshWatchCoverage(WatchLiveCoverage coverage) async {
    final generation = _sessionGeneration;
    final records = <(String, double, double, bool)>[];
    final pruneDurable = <(String, double, double)>[];
    for (final wal in List<Wal>.of(_wals)) {
      if (wal.deviceType != DeviceType.appleWatch || wal.ownerUid == null || wal.timerStart <= 0) {
        continue;
      }
      final confirmed = watchWalConfirmedForDedupe(wal);
      // Terminal refusals/corruption can never confirm live coverage; stop deferring recovery copies.
      final canStillConfirm = confirmed ||
          (!wal.holdForUser &&
              !wal.onDeviceOnly &&
              wal.onDeviceConversation == null &&
              (wal.status == WalStatus.miss || wal.status == WalStatus.uploaded || wal.status == WalStatus.synced));
      final end = _watchWalEndSeconds(wal);
      if (!canStillConfirm) {
        if (wal.storage == WalStorage.disk && end > wal.timerStart) {
          pruneDurable.add((wal.ownerUid!, wal.timerStart.toDouble(), end));
        }
        continue;
      }
      if (!await nativeWalIsDurable(wal, generation)) continue;
      records.add((wal.ownerUid!, wal.timerStart.toDouble(), end, confirmed));
    }
    if (_isCurrent(generation)) await coverage.recordMany(records, pruneDurable: pruneDurable);
  }

  /// Whether durable Apple Watch live WALs cover all of `[start, end]`
  /// and are already past the 60-day server cutoff (`serverSyncLookbackSeconds`),
  /// beyond `WatchLiveCoverage`'s 7-day journal TTL.
  Future<bool> watchLiveCoversPastLookback(String owner, double start, double end) async {
    final generation = _sessionGeneration;
    final nowSeconds = currentEpochSeconds;
    if (owner.isEmpty ||
        start <= 0 ||
        end <= start ||
        nowSeconds <= serverSyncLookbackSeconds ||
        end > nowSeconds - serverSyncLookbackSeconds) {
      return false;
    }
    final ranges = <(double, double)>[];
    for (final wal in List<Wal>.of(_wals)) {
      if (wal.deviceType != DeviceType.appleWatch ||
          wal.ownerUid != owner ||
          !watchWalConfirmedForDedupe(wal) ||
          !await nativeWalIsDurable(wal, generation)) {
        continue;
      }
      ranges.add((wal.timerStart.toDouble(), _watchWalEndSeconds(wal)));
    }
    if (!_isCurrent(generation)) return false;
    return WatchLiveCoverage.intervalCovered(ranges, start, end);
  }

  void _observeNativeUpload(Iterable<Wal> wals) {
    for (final wal in wals) {
      if (wal.device.startsWith('omibatchwatch')) nativeCustodyObserved(NativeCustodyObservedOutcome.watchUploaded);
    }
  }
}

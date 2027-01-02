// Ledger-owned, bounded foreground orphan adoption. Census stays off the capture
// queue; uncertainty retains bytes and no recovery path deletes audio.
part of 'local_wal_sync.dart';

const orphanRecoveryPassCap = 200;
const orphanRecoveryDailyCap = 400;

/// Budget entries that count against every account on this phone.
const _anyAccountBudgetKey = '*';
const _orphanPressureStatuses = {WalStatus.inProgress, WalStatus.miss, WalStatus.uploadRejected};

// Validate the current serialized CustomSttConfig shape, without coercing or
// repairing any value. Future keys/types cannot silently become cloud consent.
bool _orphanCloudConfigKnown(Object? value) {
  const text = {'api_key', 'language', 'model', 'url', 'host', 'request_type', 'audio_field_name'};
  const fields = {'provider', 'send_raw_audio_to_omi', 'port', 'headers', 'params', 'schema', ...text};
  if (value is! Map || value.keys.any((key) => !fields.contains(key)) || value['provider'] != 'omi') return false;
  if (value['send_raw_audio_to_omi'] != null && value['send_raw_audio_to_omi'] != true) return false;
  if (text.any((key) => value[key] != null && value[key] is! String)) return false;
  final port = value['port'];
  if (port != null && (port is! int || port < 1 || port > 65535)) return false;
  final request = value['request_type'];
  if (request != null && !const {'multipart_form', 'raw_binary', 'json_base64', 'streaming'}.contains(request)) {
    return false;
  }
  for (final key in ['headers', 'params']) {
    final entries = value[key];
    if (entries != null &&
        (entries is! Map ||
            entries.entries.any((e) => e.key is! String || (e.key as String).isEmpty || e.value is! String))) {
      return false;
    }
  }
  final schema = value['schema'];
  if (schema != null) {
    const paths = {
      'segments_path',
      'segments_text_field',
      'segments_start_field',
      'segments_end_field',
      'segments_speaker_field',
      'segments_speaker_id_field',
      'segments_is_user_field',
      'segments_person_id_field',
      'segments_translations_field',
      'text_path'
    };
    if (schema is! Map ||
        schema.keys.any((key) => !paths.contains(key) && key != 'default_segment_duration') ||
        paths.any((key) => schema[key] != null && schema[key] is! String)) {
      return false;
    }
    final duration = schema['default_segment_duration'];
    if (duration != null && (duration is! num || !duration.isFinite || duration <= 0)) return false;
  }
  return true;
}

/// How often the orphan census may run while live audio streams (15 minutes otherwise).
const orphanRecoveryStreamingInterval = Duration(hours: 2);
const _orphanRecoveryWakePrefKey = 'lastOrphanRecoveryWakeMs';

/// How long a short pass may open files. Listing names and reading the index come on top.
/// A pass that was cut short goes on [orphanShortPassRepeat] later, also beside a live recording.
const orphanShortPassReading = Duration(seconds: 4);
const orphanShortPassRepeat = Duration(minutes: 15);
const _orphanStopPrefKey = 'orphanRecoveryStop';

/// A census neither starts nor advances while the user touched the screen this recently.
const orphanCensusTouchQuiet = Duration(seconds: 2);

/// A census does not start until the user has left the screen alone this long.
const orphanCensusStartQuiet = Duration(seconds: 10);

bool _liveCaptureStreaming(DateTime now, DateTime? lastLiveFrame) =>
    lastLiveFrame != null && now.difference(lastLiveFrame) < const Duration(minutes: 1);

/// The census touches every file. While capture is active, keep the existing
/// two-hour interval even when a worker paces directory and framing reads.
/// A live capture that has never been scanned is not due: the sync persists
/// [lastRun] on that wake so process restarts never reset the two-hour clock.
@visibleForTesting
bool orphanRecoveryDue({required DateTime now, DateTime? lastRun, DateTime? lastLiveFrame}) {
  final streaming = _liveCaptureStreaming(now, lastLiveFrame);
  if (lastRun == null) return !streaming;
  return now.difference(lastRun) >= (streaming ? orphanRecoveryStreamingInterval : const Duration(minutes: 15));
}

/// What the last 24 hours took from the daily limit, for this account and for the whole phone.
class _OrphanBudget {
  _OrphanBudget._(this.entries, this.key);
  final Map<String, dynamic> entries;
  final String key;
  final own = <Map<String, int>>[];
  var _spent = 0;

  /// The clock went back. Rewriting such an entry with today's date would free the limit too early
  /// once the clock is right again.
  var aheadOfClock = false;
  int get room => aheadOfClock ? 0 : max(0, orphanRecoveryDailyCap - _spent);

  static String accountKey(String uid) => sha256.convert(utf8.encode(uid)).toString();

  /// Null when the file is damaged.
  static _OrphanBudget? read(List<int> raw, String uid, DateTime at) {
    final now = at.millisecondsSinceEpoch ~/ 1000;
    try {
      final budget = _OrphanBudget._(Map<String, dynamic>.from(jsonDecode(utf8.decode(raw)) as Map), accountKey(uid));
      for (final key in [_anyAccountBudgetKey, budget.key]) {
        for (final entry in (budget.entries[key] ?? const []) as List) {
          final at = entry['at'] as int, count = entry['count'] as int;
          if (at < 0 || count <= 0 || count > orphanRecoveryDailyCap) throw const FormatException();
          if (at > now) return budget..aheadOfClock = true;
          if (now - at >= 86400) continue;
          budget._spent += count;
          if (key == budget.key) budget.own.add({'at': at, 'count': count});
        }
      }
      return budget;
    } catch (_) {
      return null;
    }
  }
}

extension LocalOrphanRecovery on LocalWalSyncImpl {
  /// Opaque, read-only derived framing for diagnostics; never export the cache.
  OrphanAudioFrameCache get orphanFrameCache => _orphanFrameCache;

  DateTime? _effectiveOrphanRecoveryWake() {
    if (_lastOrphanRecoveryWake != null) return _lastOrphanRecoveryWake;
    final storedMs = SharedPreferencesUtil().getInt(_orphanRecoveryWakePrefKey, defaultValue: 0);
    if (storedMs <= 0) return null;
    final stored = DateTime.fromMillisecondsSinceEpoch(storedMs);
    if (stored.isAfter(_now())) return null;
    return _lastOrphanRecoveryWake = stored;
  }

  void _recordOrphanRecoveryWake(DateTime at) {
    _lastOrphanRecoveryWake = at;
    unawaited(SharedPreferencesUtil().saveInt(_orphanRecoveryWakePrefKey, at.millisecondsSinceEpoch));
  }

  void _restoreOrphanRecoveryWake(DateTime? previous) {
    _lastOrphanRecoveryWake = previous;
    unawaited(SharedPreferencesUtil().saveInt(
      _orphanRecoveryWakePrefKey,
      previous?.millisecondsSinceEpoch ?? 0,
    ));
  }

  RecordingCensusCancellation _beginOrphanCensus() {
    final cancellation = RecordingCensusCancellation();
    if (_lastUserTouchAt case final touched?) cancellation.holdUntil(touched.add(orphanCensusTouchQuiet));
    _orphanCensusCancellations.add(cancellation);
    return cancellation;
  }

  /// Call only after the census future has settled.
  void _endOrphanCensus(RecordingCensusCancellation cancellation) {
    _orphanCensusCancellations.remove(cancellation);
    cancellation.dispose();
  }

  void _cancelOrphanCensuses() {
    for (final cancellation in _orphanCensusCancellations) {
      cancellation.cancel();
    }
  }

  /// A pointer down or move: hold every census in flight until the user has
  /// left the screen alone for [orphanCensusTouchQuiet]. The census stats every
  /// recording file; beside a scroll it competes for the disk, CPU and GC.
  void _noteUserTouch(PointerEvent event) {
    if (event is! PointerDownEvent && event is! PointerMoveEvent) return;
    final now = _now();
    _lastUserTouchAt = now;
    for (final cancellation in _orphanCensusCancellations) {
      cancellation.holdUntil(now.add(orphanCensusTouchQuiet));
    }
  }

  @visibleForTesting
  void testNoteUserTouch(PointerEvent event) => _noteUserTouch(event);

  bool _userTouchedRecently(DateTime now) {
    final touched = _lastUserTouchAt;
    return touched != null && now.difference(touched) < orphanCensusStartQuiet;
  }

  bool get _orphanForeground =>
      (_flushingTimer?.isActive ?? false) &&
      (_orphanForegroundOverride?.call() ?? WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed);

  void _maybeRecoverOrphanAudio() {
    if (!_orphanForeground || _headlessIndexLoad || _initialIndexAdmissionPending || !_walReady.isCompleted) return;
    final now = _now();
    if (_orphanReclaimInFlight != null) return;
    // The ten-second pendant tick retries once the user stops scrolling.
    if (_userTouchedRecently(now)) return;
    if (_orphanReclaimDue case final due?) {
      if (!now.isBefore(due) &&
          !_liveCaptureStreaming(now, _lastLiveFrameAt) &&
          _audioExportHolds == 0 &&
          _orphanRecoveryInFlight == null) {
        _orphanReclaimDue = null;
        unawaited(reclaimOrphanAudio());
        return;
      }
    }
    if (_orphanRecoveryInFlight != null) return;
    if (!orphanRecoveryDueNow) {
      final cutAt = _orphanShortPassCutAt;
      if (cutAt != null && now.difference(cutAt) >= orphanShortPassRepeat) {
        unawaited(() async {
          await recoverOrphanAudio(short: true);
          // The app was left: go on as soon as it is back.
          if (_lastOrphanRecoveryCancelled) _orphanShortPassCutAt = cutAt;
        }());
        return;
      }
      // Anchor the two-hour clock durably without a directory walk. Orphans are
      // old unreferenced files; live frames never depend on this census, and
      // persisting the anchor ensures restarts cannot starve adoption/reclaim.
      if (_effectiveOrphanRecoveryWake() == null && _liveCaptureStreaming(now, _lastLiveFrameAt)) {
        _recordOrphanRecoveryWake(now);
      }
      return;
    }
    final previousWake = _effectiveOrphanRecoveryWake();
    _recordOrphanRecoveryWake(now);
    unawaited(() async {
      // The full census rarely fits a short app session. Recordings come back first.
      await recoverOrphanAudio(short: true);
      final census = _lastOrphanRecoveryCancelled
          ? null
          : await recoverOrphanAudio(cap: max(0, orphanRecoveryPassCap - _lastOrphansReturned));
      if (census == null && _lastOrphanRecoveryCancelled) {
        _restoreOrphanRecoveryWake(previousWake);
      } else if (orphanRecoveryDueNow) {
        // The search took longer than the pause between two. Do not start the next one right behind it.
        _recordOrphanRecoveryWake(_now());
      }
      await reclaimOrphanAudio(reuseCensus: census);
    }());
  }

  /// Explicit recovery pass, separate from startup admission/native intake.
  /// Coalesced across resume/timer wakes. No audio mutation and no second uploader.
  /// Register the pass so diagnostics can correlate capture lag with its I/O.
  /// The census is returned only after a completed pass, so the same wake's
  /// reclaim can skip a second walk when it has nothing old enough to delete.
  /// A [short] pass opens only the oldest lost files ([OrphanShortPass]) and proves nothing for reclaim.
  /// Both passes of one wake share its [cap].
  Future<RecordingOrphanCensus?> recoverOrphanAudio({bool short = false, int cap = orphanRecoveryPassCap}) =>
      _orphanRecoveryInFlight ??= () {
        final work = lagWork.begin(LagWork.orphanCensus);
        return _recoverOrphanAudioOnce(short: short, cap: cap).whenComplete(() {
          lagWork.end(work);
          _orphanRecoveryInFlight = null;
        });
      }();

  Future<RecordingOrphanCensus?> _recoverOrphanAudioOnce({required bool short, required int cap}) async {
    final generation = _sessionGeneration, uid = SharedPreferencesUtil().uid, startedAt = _now();
    RecordingOrphanCensus? census;
    RecordingOrphanCensus? reusable;
    Directory? auditDirectory;
    SharedPreferences? auditPrefs;
    final counts = <String, int>{};
    var result = 'completed', published = false;
    // Rows this pass put on disk; null while a save's outcome is unknown.
    int? returned = 0;
    var shortPassWant = 0;
    Future<void> Function(int rows)? settleBudget;
    _lastOrphanRecoveryCancelled = false;
    final cancellation = _beginOrphanCensus();
    String? fence() {
      if (!_isCurrent(generation) || uid.isEmpty || uid != SharedPreferencesUtil().uid) return 'generation_changed';
      if (_headlessIndexLoad) return 'headless';
      if (_initialIndexAdmissionPending || !_walReady.isCompleted) return 'admission_pending';
      if (!_orphanForeground) return 'background';
      return null;
    }

    try {
      result = fence() ?? 'completed';
      if (result != 'completed') return null;
      final off = await (_orphanRecoveryOffOverride ?? OrphanAudioRecoveryPolicy.isOff)();
      result = fence() ?? (off ? 'kill_switch' : 'completed');
      if (result != 'completed') return null;
      final prefs = await SharedPreferences.getInstance();
      result = fence() ?? 'completed';
      if (result != 'completed') return null;
      final documents = await getApplicationDocumentsDirectory();
      result = fence() ?? 'completed';
      if (result != 'completed') return null;
      // Kept outside account preferences, which logout can clear.
      final budgetFile = File('${documents.path}/orphan_audio_recovery_budget.json');
      final budgetExists = await budgetFile.exists();
      result = fence() ?? 'completed';
      if (result != 'completed') return null;
      if (!budgetExists) {
        await _replaceOrphanBudget(budgetFile, const {});
        result = fence() ?? 'completed';
        if (result != 'completed') return null;
      }
      final legacyPreferences = RecordingInventoryPreferences.capture(prefs.getKeys(), prefs.get);
      OrphanShortPass? shortPass;
      if (short) {
        final budget = _OrphanBudget.read(await budgetFile.readAsBytes(), uid, _now());
        result = fence() ?? 'completed';
        if (result != 'completed') return null;
        if (budget == null) {
          result = 'budget_unavailable';
          await _countOrphanDayAsSpent(budgetFile);
          return null;
        }
        // Nothing may return today: do not look at the disk.
        shortPassWant = min(cap, min(budget.room, max(0, maxRetainedCaptureWalCount - _orphanPendingCount())));
        if (shortPassWant == 0) return null;
        shortPass =
            OrphanShortPass(want: shortPassWant, readFor: orphanShortPassReading, from: _orphanStop(prefs, uid));
      }
      if (_orphanCensusOverride != null) {
        census = await _orphanCensusOverride!();
      } else {
        bool? reclaimOff;
        int? freeBytes;
        if (!short &&
            const bool.fromEnvironment('OMI_BOUNDED_RECORDING_CENSUS', defaultValue: true) &&
            await OrphanDryRunReporter.shared.begin(documents, prefs, _now())) {
          auditDirectory = documents;
          auditPrefs = prefs;
          try {
            reclaimOff = await (_orphanReclaimOffOverride ?? OrphanAudioReclaimPolicy.isOff)()
                .timeout(const Duration(seconds: 2), onTimeout: () => true);
            freeBytes = await _freeDiskBytes().timeout(const Duration(seconds: 2), onTimeout: () => null);
          } catch (_) {
            reclaimOff = true; // Same fail-closed default as reclaim.
          }
        }
        // The full stat walk, JSON and frame parsing never hold _bufferQueue.
        census = await captureRecordingCensus(
            documents: documents.path,
            memoryBuckets: recordingInventorySnapshot,
            workerReads: walWorkerEnabled(_workerMutationsOff),
            dryRunObservation: reclaimOff == null ? null : (at: _now(), reclaimOff: reclaimOff),
            cancellation: cancellation,
            shortPass: shortPass,
            freeBytes: freeBytes,
            phoneSeconds: _now().millisecondsSinceEpoch ~/ 1000,
            currentOwner: uid,
            frameCache: _orphanFrameCache,
            additionalDirectories: legacyPreferences.directories,
            legacyFiles: legacyPreferences.files,
            legacyJobs: legacyPreferences.jobs,
            corruptLegacyJobs: legacyPreferences.corruptJobs,
            legacyPreferencesComplete: legacyPreferences.complete);
      }
      result = fence() ?? 'completed';
      if (result != 'completed') return null;
      if (!short) _orphanFrameCache = census.frameCache;
      if (!census.complete || census.owner != uid) {
        result = 'incomplete_census';
        return null;
      }
      reusable = census;
      final snapshot = census;
      final recoverable = snapshot.orphans.where((f) => f.classification == 'recoverable');
      counts['outsideDocuments'] = recoverable.where((f) => !snapshot.isDocumentsFile(f)).length;
      final candidates = recoverable.where(snapshot.isDocumentsFile).toList()
        ..sort((a, b) => a.info!.timerStart.compareTo(b.info!.timerStart));
      await _enqueueBuffer(() async {
        result = fence() ?? 'completed';
        if (result != 'completed') return;
        final off = await (_orphanRecoveryOffOverride ?? OrphanAudioRecoveryPolicy.isOff)();
        result = fence() ?? (off ? 'kill_switch' : 'completed');
        if (result != 'completed') return;
        // Reserve before publishing any row. A crash/save failure spends the
        // reservation conservatively, so restart cannot reset the daily cap.
        // Every other pass is settled to the rows it returned.
        final now = _now().millisecondsSinceEpoch ~/ 1000;
        final budgetRaw = await budgetFile.readAsBytes();
        result = fence() ?? 'completed';
        if (result != 'completed') return;
        final budget = _OrphanBudget.read(budgetRaw, uid, _now());
        if (budget == null) {
          result = 'budget_unavailable';
          await _countOrphanDayAsSpent(budgetFile);
          return;
        }
        if (budget.aheadOfClock) {
          result = 'budget_unavailable';
          return;
        }
        final dailyRoom = budget.room;
        final pressureRoom = max(0, maxRetainedCaptureWalCount - _orphanPendingCount());
        final limit = min(cap, min(dailyRoom, pressureRoom));
        counts['dailyCap'] = max(0, candidates.length - dailyRoom);
        counts['pressureCap'] = max(0, min(candidates.length, dailyRoom) - pressureRoom);
        counts['passCap'] = max(0, min(candidates.length, min(dailyRoom, pressureRoom)) - cap);
        if (limit <= 0 || candidates.isEmpty) return;
        final reserved = min(limit, candidates.length);
        Future<void> spend(int rows) async {
          budget.entries[budget.key] = [
            ...budget.own,
            if (rows > 0) {'at': now, 'count': rows}
          ];
          // Overwrite in place and pad to the old length. Truncating first could
          // leave a torn budget, which costs a day of recovery.
          final file = await budgetFile.open(mode: FileMode.append);
          try {
            final length = await file.length();
            await file.setPosition(0);
            await file.writeString(jsonEncode(budget.entries).padRight(length));
            await file.flush();
          } finally {
            await file.close();
          }
        }

        await spend(reserved);
        settleBudget = (rows) async {
          if (rows < reserved) await spend(rows);
        };
        result = fence() ?? 'completed';
        if (result != 'completed') return;
        // A flag response can settle while the durable budget write awaits.
        final commitOff = await (_orphanRecoveryOffOverride ?? OrphanAudioRecoveryPolicy.isOff)();
        result = fence() ?? (commitOff ? 'kill_switch' : 'completed');
        if (result != 'completed') return;
        if (!legacyPreferences.matches(RecordingInventoryPreferences.capture(prefs.getKeys(), prefs.get)) ||
            // A short pass outlives new audio and index saves. Its files are at least an hour old, and
            // every row they can have got since is in memory, which is checked below.
            (!short && !snapshot.sourcesUnchanged())) {
          result = 'sources_changed';
          return;
        }
        // Native intake can register while the budget write awaits; recheck all in-memory
        // buckets, ownership and pressure at commit. No await from stat to add.
        // Same owner rule as the census: only another account's row blocks (SCA-7373).
        final buckets = recordingInventorySnapshot.values.expand((r) => r).toList();
        if (buckets.any((r) => ownerIsAnotherAccount(r.owner, uid))) {
          result = 'sources_changed';
          return;
        }
        // Case-folded, matching the census reserve and the reclaim unlink fence.
        final refs =
            buckets.where((r) => r.filePath != null).map((r) => path.basename(r.filePath!).toLowerCase()).toSet();
        // No await until publication: consent and memory are stable in this
        // isolate. Decode the settings once for the entire bounded admission.
        final holdForUser = snapshot.hasLocalOnlyHistory ||
            buckets.any((r) => r.onDeviceOnly || r.holdForUser) ||
            _cloudUploadNeedsHold(prefs);
        final admitted = Set<Wal>.identity();
        void rollbackUnpublished() {
          if (_isCurrent(generation) && uid == SharedPreferencesUtil().uid) {
            _wals.removeWhere(admitted.contains);
          }
          counts['adopted'] = 0;
        }

        var room = min(reserved, max(0, maxRetainedCaptureWalCount - _orphanPendingCount()));
        for (final candidate in candidates.take(reserved)) {
          if (room <= 0) break;
          if (refs.contains(path.basename(candidate.filePath).toLowerCase())) {
            counts['referenced'] = (counts['referenced'] ?? 0) + 1;
            continue;
          }
          if (!candidate.unchanged()) {
            counts['changed'] = (counts['changed'] ?? 0) + 1;
            continue;
          }
          final info = candidate.info!;
          final age = _now().millisecondsSinceEpoch ~/ 1000 - info.timerStart;
          if (age < 0 || age > orphanRecoveryWindowSeconds) {
            counts['expiredSinceCensus'] = (counts['expiredSinceCensus'] ?? 0) + 1;
            continue;
          }
          // Same external-file admission as addExternalWal, batched under the
          // ledger queue so one durable index transaction covers the pass.
          final wal = Wal(
              timerStart: info.timerStart,
              clockRun: candidate.clockRun,
              codec: info.codec,
              sampleRate: info.sampleRate,
              seconds: info.secondsFromFrameCount(candidate.frames),
              totalFrames: candidate.frames,
              storage: WalStorage.disk,
              status: WalStatus.miss,
              // David, 2026-11-17: automatic upload requires no local-only
              // history anywhere on this phone AND a cloud-permitting choice.
              // Read preferences and memory again after budget I/O, with no
              // await before publication. Held rows keep explicit user actions.
              holdForUser: holdForUser,
              recoveredOrphan: true,
              filePath: path.basename(candidate.filePath),
              device: info.marker,
              ownerUid: uid,
              storageTotalBytes: candidate.bytes)
            ..frameSize = info.frameSize;
          _wals.add(wal);
          admitted.add(wal);
          refs.add(path.basename(candidate.filePath).toLowerCase());
          counts['adopted'] = (counts['adopted'] ?? 0) + 1;
          room--;
        }
        if ((counts['adopted'] ?? 0) == 0) return;
        returned = null;
        try {
          if (!await _saveWalsToFile(generation)) {
            rollbackUnpublished();
            // A concurrent lifecycle fence must not hide an actual save failure.
            result = 'failed';
            return;
          }
        } catch (_) {
          // Keep the conservative reservation, but let the next census retry
          // rows that never reached publication. No audio bytes are removed.
          rollbackUnpublished();
          rethrow;
        }
        returned = admitted.length;
        if (!_isCurrent(generation) || uid != SharedPreferencesUtil().uid) {
          result = 'generation_changed';
          return;
        }
        // A successful save published these rows even if foreground/admission
        // changed during I/O. Publish the view revision within the same owner.
        published = true;
        heldRevision.value++;
        _notifyUpdated(generation);
      });
      result = published ? 'completed' : fence() ?? result;
    } on RecordingCensusCancelled {
      // The app left the foreground mid-walk; the fence would discard the result.
      _lastOrphanRecoveryCancelled = !published;
      result = fence() ?? 'background';
    } catch (_) {
      result = 'failed';
    } finally {
      _endOrphanCensus(cancellation);
      if (published) result = 'completed';
      _lastOrphansReturned = returned ?? cap;
      if (returned case final rows?) {
        try {
          await settleBudget?.call(rows);
        } catch (_) {/* The larger reservation stays and only slows recovery. */}
      }
      if (short) {
        _lastOrphanRecoveryCancelled = result == 'background';
        final pass = census?.shortPass;
        final cutShort = result == 'background' ||
            result == 'sources_changed' ||
            (result == 'incomplete_census' && census!.sourcesMoved) ||
            (result == 'completed' && pass != null && !pass.ended && pass.files.length < shortPassWant);
        _orphanShortPassCutAt = cutShort ? startedAt : null;
        if (pass != null && census!.complete && fence() != 'generation_changed') {
          try {
            await _saveOrphanStop(uid, counts['adopted'] == pass.files.length ? pass.reached : pass.unusable);
          } catch (_) {/* The next short pass reads the same files again. */}
        }
      } else if (result == 'completed' && _lastOrphansReturned < cap) {
        _orphanShortPassCutAt = null; // This search saw every file.
      }
      // A short pass that had no room did nothing worth a report.
      if (!short || census != null || result != 'completed') _emitOrphanRecovery(census, counts, result, short: short);
      // Publishing into Documents changes its directory stamp. Finish all
      // recovery decisions using the snapshot before writing the report.
      if (auditDirectory != null && auditPrefs != null) {
        try {
          await OrphanDryRunReporter.shared.finish(auditDirectory, auditPrefs, _now(), census?.dryRun,
              interrupted: fence() != null || result == 'failed', interruptionReason: fence());
        } catch (_) {/* Reporting never changes recovery or reclaim eligibility. */}
      }
    }
    // A failed or fenced pass must not let reclaim treat a partial walk as proof.
    return result == 'completed' && !short ? reusable : null;
  }

  OrphanStop? _orphanStop(SharedPreferences prefs, String uid) {
    try {
      final saved = jsonDecode(prefs.getString(_orphanStopPrefKey)!) as Map;
      if (saved['account'] != _OrphanBudget.accountKey(uid)) return null;
      return OrphanStop(saved['at'] as int, saved['name'] as String, saved['passed'] as int, saved['ended_at'] as int?);
    } catch (_) {
      return null; // None yet, or not ours to read: start from the oldest file.
    }
  }

  Future<void> _saveOrphanStop(String uid, OrphanStop? stop) async {
    final prefs = await SharedPreferences.getInstance();
    if (stop == null) {
      await prefs.remove(_orphanStopPrefKey);
      return;
    }
    await prefs.setString(
        _orphanStopPrefKey,
        jsonEncode({
          'account': _OrphanBudget.accountKey(uid),
          'at': stop.at,
          'name': stop.name,
          'passed': stop.passed,
          'ended_at': stop.endedAt,
        }));
  }

  /// Nobody can tell what today already spent. Count it as fully spent for every
  /// account, so recovery resumes in a day instead of never.
  Future<void> _countOrphanDayAsSpent(File budgetFile) => _replaceOrphanBudget(budgetFile, {
        _anyAccountBudgetKey: [
          {'at': _now().millisecondsSinceEpoch ~/ 1000, 'count': orphanRecoveryDailyCap}
        ]
      });

  /// Whole old file or whole new one, even if the app is killed. This changes the
  /// Documents stamp, so a pass that is about to adopt must write in place instead.
  Future<void> _replaceOrphanBudget(File file, Map<String, Object> budget) async {
    final temp = File('${file.path}.tmp');
    await temp.writeAsString(jsonEncode(budget), flush: true);
    await temp.rename(file.path);
  }

  bool _cloudUploadNeedsHold(SharedPreferences prefs) {
    const localKeys = [
      'onDeviceTranscription.keepEverythingOnDevice',
      'onDeviceTranscription.saveLiveHours',
      'onDeviceOverflowActive'
    ];
    final consentKeys = ['customSttConfig', 'autoSyncOfflineRecordings', ...localKeys];
    if (prefs.getKeys().any((k) => consentKeys.any((name) => k.startsWith('$name.corrupt-')))) return true;
    final auto = prefs.get('autoSyncOfflineRecordings');
    if (auto != null && auto != true) return true;
    if (localKeys.any((k) => prefs.get(k) != null && prefs.get(k) != false)) return true;
    final value = prefs.get('customSttConfig');
    if (value != null && value is! String) return true;
    final raw = value as String? ?? '';
    if (raw.isNotEmpty) {
      try {
        // Read raw values: repairing getters discard wrong types and default
        // to cloud. Unknown or quarantined consent cannot authorize upload.
        final config = jsonDecode(raw);
        if (!_orphanCloudConfigKnown(config)) return true;
      } catch (_) {
        return true;
      }
    }
    // The live controller can keep audio local before its preference write lands.
    return LocalSttCustody.keepsPhoneAudio || OnDeviceTranscriptionController.instance.shouldKeepAudioLocal;
  }

  /// Rows this phone may still upload. An `uploaded` row's bytes are already on the
  /// server, which owes only a verdict; corrupted and terminal rows never upload again.
  /// Counting them let a server-side processing backlog stop adoption for weeks.
  /// Phone-only and user-held rows never upload on their own either: thousands of
  /// on-device backups held the count at the cap and starved adoption.
  int _orphanPendingCount() => [..._wals, ..._foreignWals, ..._retiredWals]
      .where((w) => _orphanPressureStatuses.contains(w.status) && !w.onDeviceOnly && !w.holdForUser)
      .length;

  void _emitOrphanRecovery(RecordingOrphanCensus? census, Map<String, int> skips, String result,
      {required bool short}) {
    final summary = census?.summary['orphan_classification'] as Map?;
    int count(String group, String key, String unit) => (summary?[group]?[key]?[unit] as int?) ?? 0;
    final fields = <String, Object?>{
      'classification': summary,
      'native_withheld': NativeWithheldCounts.snapshot,
      'counts': skips,
      'result': result,
      'census_complete': census?.complete ?? false,
      'short_pass': short,
      // Also of a pass that was stopped before it had a result: it opened nothing.
      if (short) ...{'opened': census?.shortPass?.opened ?? 0, 'ended': census?.shortPass?.ended ?? false},
    };
    try {
      if (_orphanTelemetryOverride != null) {
        _orphanTelemetryOverride!(fields);
        return;
      }
      DebugLogManager.logEvent('orphan_audio_recovery', fields);
      const TypedEvents().emit(OrphanAudioRecovery(
        classWorkingCount: count('classes', 'working', 'count'),
        classWorkingBytes: count('classes', 'working', 'bytes'),
        classUnparseableCount: count('classes', 'unparseable', 'count'),
        classUnparseableBytes: count('classes', 'unparseable', 'bytes'),
        classRecoverableCount: count('classes', 'recoverable', 'count'),
        classRecoverableBytes: count('classes', 'recoverable', 'bytes'),
        classExpiredCount: count('classes', 'expired', 'count'),
        classExpiredBytes: count('classes', 'expired', 'bytes'),
        classOwnerUnknownCount: count('classes', 'owner_unknown', 'count'),
        classOwnerUnknownBytes: count('classes', 'owner_unknown', 'bytes'),
        age07Count: count('age_buckets', '0_7', 'count'),
        age07Bytes: count('age_buckets', '0_7', 'bytes'),
        age814Count: count('age_buckets', '8_14', 'count'),
        age814Bytes: count('age_buckets', '8_14', 'bytes'),
        age1528Count: count('age_buckets', '15_28', 'count'),
        age1528Bytes: count('age_buckets', '15_28', 'bytes'),
        age2945Count: count('age_buckets', '29_45', 'count'),
        age2945Bytes: count('age_buckets', '29_45', 'bytes'),
        ageOver45Count: count('age_buckets', 'over_45', 'count'),
        ageOver45Bytes: count('age_buckets', 'over_45', 'bytes'),
        ageUnknownCount: count('age_buckets', 'unknown', 'count'),
        ageUnknownBytes: count('age_buckets', 'unknown', 'bytes'),
        adopted: skips['adopted'] ?? 0,
        changed: skips['changed'] ?? 0,
        expiredSinceCensus: skips['expiredSinceCensus'] ?? 0,
        outsideDocuments: skips['outsideDocuments'] ?? 0,
        referenced: skips['referenced'] ?? 0,
        passCap: skips['passCap'] ?? 0,
        dailyCap: skips['dailyCap'] ?? 0,
        pressureCap: skips['pressureCap'] ?? 0,
        result: OrphanAudioRecoveryResult.values
            .firstWhere((v) => v.wireName == result, orElse: () => OrphanAudioRecoveryResult.failed),
        censusComplete: census?.complete ?? false,
        shortPassOpened: short ? census?.shortPass?.opened ?? 0 : null,
      ));
      if (short) return;
      const TypedEvents().emit(OrphanAudioReceiptless(
        phase: OrphanAudioReceiptlessPhase.recovery,
        receiptlessManagedCount: count('classes', 'receiptless_managed', 'count'),
        receiptlessManagedBytes: count('classes', 'receiptless_managed', 'bytes'),
        managedReceiptMissingSkipCount: count('classes', 'receiptless_managed', 'count'),
        receiptScanTruncated: census?.summary['receipt_scan_truncated'] == true,
        censusComplete: census?.complete ?? false,
      ));
    } catch (_) {/* Diagnostics never affect custody. */}
  }
}

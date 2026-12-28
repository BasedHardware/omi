part of 'local_wal_sync.dart';

/// Deleting an uploaded recording that the server has not transcribed also cancels and erases its
/// server job (`cancelSyncJob`, the owner-cancel endpoint).
///
/// The job id is written to a durable tombstone before the local file goes, so an offline phone, a
/// 409 (the job is being processed right now) or a server error retries from the tombstone on
/// later reconcile passes until the server answers for good. A cancelled recording cannot be
/// re-uploaded: its file and row are gone. Recordings that shared the upload but were not deleted
/// keep waiting on the job while the cancel is unanswered (their job is not polled), and return
/// to local custody to re-upload on their own only once the server confirms nothing will be
/// transcribed. If the job was already processed they are acknowledged by the normal poll.
const walServerCancelTombstonesKey = 'walServerCancelTombstones';
const _serverCancelsPerPass = 5;
const _serverCancelRetryDelays = [Duration(minutes: 5), Duration(minutes: 30), Duration(hours: 6)];

class WalServerCancelTombstone {
  final String jobId;
  final String? ownerUid;
  // Old tombstones only name an id. Even the last row with that id may be an
  // unselected sibling: the original file is removed before the server call.
  final Set<String> targetWalIds;
  final Set<String> targetWalKeys;
  final bool waitingForSelection;
  final int createdAt;
  final int attempts;
  final int nextAttemptAt;

  /// The server confirmed nothing will transcribe; only erasure is unfinished.
  final bool fenced;

  const WalServerCancelTombstone({
    required this.jobId,
    required this.ownerUid,
    required this.createdAt,
    this.targetWalIds = const {},
    this.targetWalKeys = const {},
    this.waitingForSelection = false,
    this.attempts = 0,
    this.nextAttemptAt = 0,
    this.fenced = false,
  });

  WalServerCancelTombstone retried(int nowSecs, {required bool fenced, bool waitingForSelection = false}) {
    final delay = _serverCancelRetryDelays[min(attempts, _serverCancelRetryDelays.length - 1)];
    return WalServerCancelTombstone(
      jobId: jobId,
      ownerUid: ownerUid,
      createdAt: createdAt,
      targetWalIds: targetWalIds,
      targetWalKeys: targetWalKeys,
      waitingForSelection: waitingForSelection,
      attempts: attempts + 1,
      nextAttemptAt: nowSecs + delay.inSeconds,
      fenced: fenced || this.fenced,
    );
  }

  Map<String, Object?> toJson() => {
        'job_id': jobId,
        'owner_uid': ownerUid,
        'created_at': createdAt,
        'target_wal_ids': targetWalIds.toList(),
        'target_wal_keys': targetWalKeys.toList(),
        if (waitingForSelection) 'waiting_for_selection': true,
        'attempts': attempts,
        'next_attempt_at': nextAttemptAt,
        'fenced': fenced,
      };

  static WalServerCancelTombstone? fromJson(Object? value) {
    if (value is! Map) return null;
    final jobId = value['job_id'];
    if (jobId is! String || jobId.isEmpty) return null;
    final owner = value['owner_uid'];
    final targets = value['target_wal_ids'];
    final keys = value['target_wal_keys'];
    int number(Object? v) => v is int ? v : 0;
    return WalServerCancelTombstone(
      jobId: jobId,
      ownerUid: owner is String ? owner : null,
      createdAt: number(value['created_at']),
      targetWalIds: targets is List ? targets.whereType<String>().toSet() : const {},
      targetWalKeys: keys is List ? keys.whereType<String>().toSet() : const {},
      waitingForSelection: value['waiting_for_selection'] == true,
      attempts: number(value['attempts']),
      nextAttemptAt: number(value['next_attempt_at']),
      fenced: value['fenced'] == true,
    );
  }
}

abstract class WalServerCancelStore {
  Future<List<WalServerCancelTombstone>> load();

  /// False when the write did not persist; a delete must then keep its local copy.
  Future<bool> save(List<WalServerCancelTombstone> tombstones);
}

class PreferencesWalServerCancelStore implements WalServerCancelStore {
  @override
  Future<List<WalServerCancelTombstone>> load() async {
    try {
      final rows = (await SharedPreferences.getInstance()).getStringList(walServerCancelTombstonesKey) ?? const [];
      return [
        for (final row in rows)
          if (_decode(row) case final tombstone?) tombstone,
      ];
    } catch (_) {
      return const [];
    }
  }

  static WalServerCancelTombstone? _decode(String row) {
    try {
      return WalServerCancelTombstone.fromJson(jsonDecode(row));
    } catch (_) {
      return null;
    }
  }

  @override
  Future<bool> save(List<WalServerCancelTombstone> tombstones) async {
    try {
      return await (await SharedPreferences.getInstance())
          .setStringList(walServerCancelTombstonesKey, [for (final t in tombstones) jsonEncode(t.toJson())]);
    } catch (_) {
      return false;
    }
  }
}

class _ServerCancelPass {
  final Set<String> pending;
  final Map<String, SyncJobCancelResult> answered;
  const _ServerCancelPass(this.pending, this.answered);
}

extension _WalServerCancel on LocalWalSyncImpl {
  /// One tombstone operation at a time. An idle lock runs [body] directly: chaining onto an already
  /// completed future would schedule on the zone that created it, which a test's fake clock may
  /// never drain.
  Future<T> _serverCancelLocked<T>(Future<T> Function() body) async {
    while (_serverCancelBusy != null) {
      await _serverCancelBusy!.future;
    }
    final busy = _serverCancelBusy = Completer<void>();
    try {
      return await body();
    } finally {
      _serverCancelBusy = null;
      busy.complete();
    }
  }

  // A file-backed SQLite row key encodes both the owner and the complete stored path.
  // Do not choose between duplicate rows, even if one happens to come first.
  Map<String, Wal?> _cancelFiles(String jobId) {
    final files = <String, Wal?>{};
    for (final wal in _wals) {
      if (wal.status != WalStatus.uploaded || wal.jobId != jobId || wal.filePath?.isNotEmpty != true) continue;
      if (!_walAdmittedAtLoad(wal)) continue;
      final key = walRowKey(wal);
      files[key] = files.containsKey(key) ? null : wal;
    }
    return files;
  }

  bool _matchesDeleteTarget(Wal row, Wal wal) =>
      // A row whose audio is gone has no path; its row key then tells it by device and start.
      (wal.filePath?.isNotEmpty == true ||
          (row.audioReclaimed && wal.audioReclaimed && walRowKey(row) == walRowKey(wal))) &&
      row.filePath == wal.filePath &&
      row.ownerUid == wal.ownerUid &&
      row.id == wal.id &&
      row.storage == wal.storage &&
      row.codec == wal.codec &&
      row.recordingSessionId == wal.recordingSessionId;

  /// Keep the drain from sending a new tombstone while its local delete can still fail.
  Future<bool> _deleteWalWithServerCancel(Wal target, String jobId, int generation) =>
      _deleteWalsWithServerCancel([target], jobId, generation);

  /// Records all confirmed targets for [jobId] in one tombstone before any local delete or server
  /// cancel runs, so a fenced reply never restores a selected sibling to `miss` for re-upload.
  Future<bool> _deleteWalsWithServerCancel(List<Wal> targets, String jobId, int generation) =>
      _cancelSelection({for (final wal in targets) wal: walRowKey(wal)}, jobId, generation);

  Future<bool> _cancelSelection(Map<Wal, String> selected, String jobId, int generation) =>
      _serverCancelLocked(() async {
        bool unchanged() {
          if (!_isCurrent(generation)) return false;
          final files = _cancelFiles(jobId);
          return selected.entries.every((e) => !e.key.isSyncing && identical(files[e.value], e.key));
        }

        if (selected.isEmpty || !_isCurrent(generation)) return false;
        final tombstones = await _serverCancelStore.load();
        if (!unchanged()) return false;
        final prior = tombstones.where((t) => t.jobId == jobId).firstOrNull;
        final ownerUid = _currentWalOwnerUid();
        if (prior?.ownerUid != null && prior!.ownerUid != 'legacy' && prior.ownerUid != ownerUid) return false;
        if (!await _serverCancelStore.save([
          ...tombstones.where((t) => t.jobId != jobId),
          WalServerCancelTombstone(
            jobId: jobId,
            ownerUid: ownerUid,
            createdAt: prior?.createdAt ?? _now().millisecondsSinceEpoch ~/ 1000,
            attempts: prior?.attempts ?? 0,
            nextAttemptAt: prior?.nextAttemptAt ?? 0,
            fenced: prior?.fenced ?? false,
            targetWalIds: prior?.targetWalIds ?? const {},
            targetWalKeys: {...?prior?.targetWalKeys, ...selected.values},
          ),
        ])) {
          return false;
        }
        var anyDeleted = false;
        if (unchanged()) {
          for (final target in selected.keys) {
            if (target.jobId != jobId || walRowKey(target) != selected[target]) continue;
            if (await _deleteWal(target, generation: generation)) anyDeleted = true;
          }
        }
        if (!anyDeleted) {
          await _serverCancelStore.save(tombstones);
          return false;
        }
        await _saveWalsToFile(generation);
        return true;
      });

  /// Asks the server about due tombstones. [only] forces one job now (the delete that wrote it).
  Future<_ServerCancelPass> _drainServerCancels(int generation, {String? only}) => _serverCancelLocked(() async {
        final tombstones = await _serverCancelStore.load();
        await ServerCancelPause.instance.load();
        if (tombstones.isEmpty) return const _ServerCancelPass({}, {});
        final owner = _currentWalOwnerUid();
        final nowSecs = _now().millisecondsSinceEpoch ~/ 1000;
        final pending = <String>{};
        final answered = <String, SyncJobCancelResult>{};
        final kept = <WalServerCancelTombstone>[];
        var changed = false, asked = 0;
        for (final tombstone in tombstones) {
          final mine = tombstone.ownerUid == null || tombstone.ownerUid == owner || tombstone.ownerUid == 'legacy';
          final due = only == null ? tombstone.nextAttemptAt <= nowSecs : only == tombstone.jobId;
          if (tombstone.waitingForSelection ||
              !mine ||
              !due ||
              asked >= _serverCancelsPerPass ||
              SyncRateLimiter.instance.isLimited ||
              !_isCurrent(generation)) {
            kept.add(tombstone);
            pending.add(tombstone.jobId);
            continue;
          }
          asked++;
          final result = await (_serverCancelOverride ?? cancelSyncJob)(tombstone.jobId);
          answered[tombstone.jobId] = result;
          if (result.outcome == SyncJobCancelOutcome.paused) {
            await ServerCancelPause.instance.pause();
          } else if (result.serverAnswered) {
            await ServerCancelPause.instance.clear();
          }
          if (result.fenced && !tombstone.fenced) await _returnCancelledSiblings(tombstone, generation);
          final fenced = result.fenced || tombstone.fenced;
          var localDeletePending = false;
          var ambiguous = false;
          if (fenced && _isCurrent(generation)) {
            final files = _cancelFiles(tombstone.jobId);
            var removed = false;
            for (final key in tombstone.targetWalKeys) {
              if (!files.containsKey(key)) continue;
              final target = files[key];
              if (target == null) {
                ambiguous = true;
                continue;
              }
              if (await _deleteWal(target, generation: generation)) {
                removed = true;
              } else {
                localDeletePending = true;
              }
            }
            if (tombstone.targetWalIds.isNotEmpty) {
              ambiguous |= _wals.any((w) => w.jobId == tombstone.jobId && tombstone.targetWalIds.contains(w.id));
            }
            if (removed) {
              await _saveWalsToFile(generation);
              _notifyUpdated(generation);
            }
          }
          if (result.settled && !localDeletePending && !ambiguous && _isCurrent(generation)) {
            changed = true;
            continue;
          }
          // Keep unresolved files local. A fresh, explicit selection can name
          // the file. Neither another server call nor a status poll can resolve it.
          kept.add(tombstone.retried(nowSecs,
              fenced: fenced, waitingForSelection: result.settled && ambiguous && !localDeletePending));
          changed = true;
          if (!fenced || localDeletePending || ambiguous) pending.add(tombstone.jobId);
        }
        if (changed) await _serverCancelStore.save(kept);
        return _ServerCancelPass(pending, answered);
      });

  /// Cancels server `allowance_held` jobs whose reclaimed local WALs all have confirmed on-device
  /// transcripts. Preserves server bytes while any sibling WAL of the same `jobId` is still
  /// untranscribed; never selects local files for deletion.
  Future<void> _enqueueServerCancelAfterLocalConfirm(List<Wal> confirmedMembers, int generation) async {
    if (!_isCurrent(generation)) return;
    final candidateJobIds = <String>{
      for (final member in confirmedMembers)
        if (member.onDeviceConversation != null &&
            member.reclaimedServerJobId != null &&
            member.reclaimedServerJobId!.isNotEmpty)
          member.reclaimedServerJobId!,
    };
    if (candidateJobIds.isEmpty) return;

    final readyJobIds = <String>[];
    for (final jobId in candidateJobIds) {
      final hasPendingSibling = _wals.any(
        (w) =>
            (w.reclaimedServerJobId == jobId && w.onDeviceConversation == null) ||
            (w.status == WalStatus.uploaded && w.jobId == jobId),
      );
      if (!hasPendingSibling) readyJobIds.add(jobId);
    }
    if (readyJobIds.isEmpty) return;

    final enqueued = await _serverCancelLocked(() async {
      if (!_isCurrent(generation)) return <String>[];
      final tombstones = await _serverCancelStore.load();
      final updated = [...tombstones];
      final owner = _currentWalOwnerUid();
      final nowSecs = _now().millisecondsSinceEpoch ~/ 1000;
      final added = <String>[];
      for (final jobId in readyJobIds) {
        final prior = updated.where((t) => t.jobId == jobId).firstOrNull;
        if (prior == null) {
          final sample = _wals.where((w) => w.reclaimedServerJobId == jobId).firstOrNull;
          final rawOwner = sample?.ownerUid;
          final ownerUid = (rawOwner == null || rawOwner == 'legacy') ? (owner.isEmpty ? null : owner) : rawOwner;
          updated.add(
            WalServerCancelTombstone(
              jobId: jobId,
              ownerUid: ownerUid,
              createdAt: nowSecs,
            ),
          );
        }
        added.add(jobId);
      }
      if (!await _serverCancelStore.save(updated)) return <String>[];
      var cleared = false;
      for (final wal in _wals) {
        if (wal.reclaimedServerJobId != null &&
            added.contains(wal.reclaimedServerJobId) &&
            wal.onDeviceConversation != null) {
          wal.reclaimedServerJobId = null;
          cleared = true;
        }
      }
      if (cleared) await _saveWalsToFile(generation);
      return added;
    });

    for (final jobId in enqueued) {
      if (!_isCurrent(generation)) break;
      unawaited(_drainServerCancels(generation, only: jobId));
    }
  }

  /// Recordings that shared the cancelled upload re-upload on their own; the server discarded them.
  Future<void> _returnCancelledSiblings(WalServerCancelTombstone tombstone, int generation) async {
    if (!_isCurrent(generation)) return;
    final jobId = tombstone.jobId;
    final nowSecs = _now().millisecondsSinceEpoch ~/ 1000;
    var changed = false;
    for (final wal in _wals) {
      if (wal.status != WalStatus.uploaded ||
          wal.jobId != jobId ||
          !_walAdmittedAtLoad(wal) ||
          tombstone.targetWalIds.contains(wal.id) ||
          tombstone.targetWalKeys.contains(walRowKey(wal))) {
        continue;
      }
      wal.status = WalStatus.miss;
      wal.jobId = null;
      wal.lastRetryAt = nowSecs;
      changed = true;
      DebugLogManager.logEvent('reconcile_revert', {'walId': wal.id, 'jobId': jobId, 'outcome': 'owner_cancelled'});
    }
    if (changed) {
      await _saveWalsToFile(generation);
      _notifyUpdated(generation);
    }
  }
}

extension WalBatchServerCancel on LocalWalSyncImpl {
  /// Deletes confirmed local WALs that share one server upload job in a single tombstone update,
  /// so a fenced cancellation reply never requeues selected siblings for re-upload.
  Future<SyncJobCancelResult?> deleteUploadedJobWals(List<Wal> wals, String jobId) async {
    final generation = _sessionGeneration;
    final targets = <Wal>[];
    for (final wal in wals) {
      Wal? target;
      for (final candidate in _wals) {
        if (identical(candidate, wal)) {
          target = candidate;
          break;
        }
      }
      target ??= _wals.where((w) => _matchesDeleteTarget(w, wal)).singleOrNull;
      if (target != null &&
          !target.isSyncing &&
          target.status == WalStatus.uploaded &&
          target.jobId == jobId &&
          !targets.any((existing) => identical(existing, target))) {
        targets.add(target);
      }
    }
    if (targets.isEmpty) {
      _notifyUpdated(generation);
      return null;
    }
    final deleted = await _deleteWalsWithServerCancel(targets, jobId, generation);
    _notifyUpdated(generation);
    if (!deleted) return const SyncJobCancelResult(SyncJobCancelOutcome.retryLater);
    final pass = await _drainServerCancels(generation, only: jobId);
    return pass.answered[jobId] ?? const SyncJobCancelResult(SyncJobCancelOutcome.retryLater);
  }
}

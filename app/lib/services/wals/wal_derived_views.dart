import 'dart:async';
import 'dart:math';
import 'dart:collection';

import 'package:flutter/foundation.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart' show walIsConversationCopy, walSeconds;

import 'wal.dart';
import 'audio_backlog.dart';
import 'custody_state_machine.dart';
import 'package:omi/utils/features/custody_stage2.dart';

bool _onDevice(Wal w) => w.storage == WalStorage.sdcard || w.storage == WalStorage.flashPage;
bool _moving(Wal w) => w.movingToCloud;

/// A file the owner kept on this phone for their own upload, before any disk or account check.
/// Backup, playback and conversation copies (record wait included), server holds and running
/// uploads never count (#28564). Display only: it grants no upload consent.
bool walIsUserHeldCandidate(Wal w) =>
    w.holdForUser &&
    w.processing == WalProcessing.userHeld &&
    w.storage == WalStorage.disk &&
    w.status == WalStatus.miss &&
    !w.isSyncing &&
    !w.playbackCopy &&
    !w.serverHeld &&
    !(w.conversationId?.isNotEmpty ?? false) &&
    !w.recordWaitCopy &&
    w.onDeviceConversation == null &&
    (w.filePath?.isNotEmpty ?? false);

/// Shared pure selection used by provider views and standalone fixtures. Synced
/// phone twins suppress device rows even though they are absent from pending.
List<Wal> pendingSyncRows(Iterable<Wal> wals) {
  final hidden = <String>{};
  final pending = <Wal>[];
  for (final w in wals) {
    if (w.isRingMarker) continue;
    if (!_onDevice(w) && (w.status == WalStatus.uploaded || w.status == WalStatus.synced)) hidden.add(w.id);
    if (_moving(w)) pending.add(w);
  }
  return _visibleSyncRows(pending, hidden.contains);
}

/// One display inventory for every pending-work amount. A completed phone
/// twin suppresses its device row even when its server handle has expired.
List<Wal> pendingWorkRows(Iterable<Wal> wals, {int? nowSeconds}) {
  final rows = wals.where((w) => !w.isRingMarker).toList(growable: false);
  final hidden = {
    for (final w in rows)
      if (!_onDevice(w) && (w.status == WalStatus.uploaded || w.status == WalStatus.synced)) w.id,
  };
  return _pendingWorkRows(rows, hidden.contains, nowSeconds);
}

/// A server-held upload ([Wal.serverHeld]) is not waiting on anything the reader can watch: it
/// leaves every pending amount and is not listed as stalled either. It stays `uploaded`.
List<Wal> _pendingWorkRows(Iterable<Wal> rows, bool Function(String) hidden, int? nowSeconds) => _visibleSyncRows(
    rows.where((w) => !w.serverHeld && w.countsAsPendingWork(nowSeconds: nowSeconds)).toList(), hidden);

List<Wal> _visibleSyncRows(List<Wal> pending, bool Function(String) hidden) {
  // Ring snapshots are transport handles, never recording identities.
  // A time window cannot prove two files contain the same audio.
  if (!pending.any(_onDevice)) return pending;
  final visible = pending.where((w) => !_onDevice(w) || w.fileNum == -1 || !hidden(w.id)).toList();
  // Only legacy SD/flash files have real start times. Their downloaded
  // pieces stay under the physical file until the device advances.
  final sources = visible.where((w) => _onDevice(w) && w.fileNum != -1).toList();
  if (sources.isEmpty) return visible;
  return visible.where((w) => !sources.any((src) => isLegacyDownloadPiece(src, w))).toList(growable: false);
}

typedef BacklogInputs = ({bool loading, String? device, RingObservation? ring, int? usedBytes});

/// The facts that must agree to present files as one recording. Use the
/// same value for cache invalidation and grouping, including delete semantics.
Object walRecordingKey(Wal w) => (
      w.ownerUid,
      w.device,
      w.storage,
      w.originalStorage,
      w.status,
      w.syncDisplayState,
      w.conversationId,
      w.recordingSessionId,
      w.clockRun,
      w.recordWaitCopy,
      w.onDeviceOnly,
      w.holdForUser,
      w.serverHeld,
      w.uploadRejectionReason,
      (w.jobId ?? '').isNotEmpty,
    );

/// Mutable rows report dirty identities, so a status/progress refresh updates
/// contributions in O(changed), without reading the synced history. Membership
/// changes install a new inventory revision. Lists materialize lazily and are
/// shared by all selectors; pending selection visits only forward-moving work.
class WalDerivedViews {
  WalDerivedViews(Iterable<Wal> wals, {this.onPendingWorkExpired, this.backlogInputs, DateTime Function()? clock})
      : _clock = clock ?? DateTime.now {
    // A marker shares the device row's id. It must neither hide that row nor appear as a recording.
    var order = 0;
    for (final w in wals) {
      if (w.isRingMarker) continue;
      _order[w] = order++;
      w.addViewChangeListener(_changed);
      _apply(w);
    }
    _source = List<Wal>.of(wals);
  }

  /// A private copy of the last adopted snapshot (pointers only): lets [sync]
  /// recognise the common append-only change by comparison, even if the
  /// caller later edits the list it passed.
  List<Wal>? _source;

  /// Full identity reconciles run by [sync]; the append fast path skips them.
  @visibleForTesting
  int fullReconciles = 0;

  /// Adopts a new inventory snapshot without rebuilding unchanged rows.
  ///
  /// A capture flush adds one row to an index that can hold ~100k synced
  /// recordings; constructing fresh views for it cost seconds of UI-isolate
  /// time per flush. This pass does only identity lookups for retained rows
  /// and the full per-row work for added or removed ones. Every selector
  /// afterwards equals a fresh `WalDerivedViews(wals)` over the same list.
  void sync(Iterable<Wal> wals) {
    final previous = _source;
    final rows = List<Wal>.of(wals);
    _source = rows;
    if (previous != null && rows.length >= previous.length) {
      var same = true;
      for (var i = 0; i < previous.length; i++) {
        if (!identical(previous[i], rows[i])) {
          same = false;
          break;
        }
      }
      if (same) {
        // Append-only: retained rows keep their positions and order.
        for (var i = previous.length; i < rows.length; i++) {
          final w = rows[i];
          if (w.isRingMarker) continue;
          if (_entries.containsKey(w)) {
            _syncAll(rows);
            return;
          }
          _order[w] = i;
          w.addViewChangeListener(_changed);
          _apply(w);
        }
        refresh();
        return;
      }
    }
    _syncAll(rows);
  }

  void _syncAll(List<Wal> wals) {
    fullReconciles++;
    final epoch = ++_syncEpoch;
    var position = 0;
    var lastRetained = -1;
    var reordered = false;
    var distinct = 0;
    for (final w in wals) {
      if (w.isRingMarker) continue;
      final previous = _order[w];
      _order[w] = position++;
      if (_seen[w] == epoch) {
        // Listed twice: the last position wins, as in the constructor.
        reordered = true;
        continue;
      }
      _seen[w] = epoch;
      distinct++;
      if (!_entries.containsKey(w)) {
        w.addViewChangeListener(_changed);
        _apply(w);
      } else if (previous != null) {
        // Retained rows keep their relative order unless a previous position
        // goes backwards; uniform shifts from inserted rows change nothing.
        if (previous < lastRetained) reordered = true;
        lastRetained = previous;
      }
    }
    // Every row seen this pass is in [_entries], so a shortfall means removals.
    if (distinct < _entries.length) {
      final gone = [
        for (final w in _entries.keys)
          if (_seen[w] != epoch) w
      ];
      gone.forEach(_remove);
    }
    refresh();
    if (reordered) {
      sortRevision++;
      for (final bucket in _buckets) {
        bucket.invalidate();
      }
      _legacyPending = null;
      _syncing = null;
      _invalidatePendingViews();
      _refusalSummary = null;
    }
  }

  int _syncEpoch = 0;
  final _seen = HashMap<Wal, int>.identity();

  void _remove(Wal w) {
    w.removeViewChangeListener(_changed);
    _dirty.remove(w);
    _order.remove(w);
    _seen.remove(w);
    final old = _entries.remove(w);
    if (old == null) return;
    _countPhone(old, -1);
    _movingSeconds -= old.movingSeconds;
    if (old.membership[4]) _noteMissing(w, leaves: true);
    if (old.held != null) heldRevision++;
    _heldEpochs.remove(w);
    _unindexId(old.id, w);
    displayCounts[old.display] = displayCounts[old.display]! - 1;
    statusCounts[old.status] = statusCounts[old.status]! - 1;
    if (old.hiddenId != null) {
      final count = _hidden[old.hiddenId]! - 1;
      if (count == 0) {
        _hidden.remove(old.hiddenId);
      } else {
        _hidden[old.hiddenId!] = count;
      }
    }
    for (var i = 0; i < _buckets.length; i++) {
      if (old.membership[i]) _buckets[i].update(w, false, sortChanged: false);
    }
    _recordingChanged(old, null);
    _refusalSummary = null;
  }

  final void Function()? onPendingWorkExpired;
  final DateTime Function() _clock;
  Timer? _pendingWorkTimer;

  int sortRevision = 0;
  // SyncRunTracker also reads completed rows, even when pending membership is unchanged.
  int recordingRevision = 0;

  // Loss markers have no uploadable bytes and never enter the WAL index.
  Map<String, ({Wal wal, CustodyRow row})> _nativeLosses = const {};
  Map<String, ({Wal wal, CustodyRow row})> get nativeLosses => _nativeLosses;
  set nativeLosses(Map<String, ({Wal wal, CustodyRow row})> value) {
    if (identical(_nativeLosses, value)) return;
    _nativeLosses = value;
    recordingRevision++;
  }

  int missingRevision = 0;

  /// Shared by Settings and the Pending chip. Plain phone backlogs use the
  /// incremental total. Upload expiry and device twins need the visible rows.
  int get pendingNonConversationSeconds {
    if (_buckets[3].members.isEmpty && missingOnDeviceMembers.isEmpty) return _movingSeconds;
    final rows = pendingMembers;
    return _visibleSeconds ??= walSeconds(rows.where((w) => !walIsConversationCopy(w)));
  }

  int _movingSeconds = 0;
  int? _visibleSeconds;

  // Missing rows applied or removed since [takeMissingChanges]; unseeded or overflowed means "all".
  // Insertion order preserves missing-member order for tied timestamps in [_BacklogBlocks].
  final _missingDelta = LinkedHashSet<Wal>.identity();
  bool _missingDeltaOverflow = true;
  static const _missingDeltaLimit = 256;

  /// The missing rows (current or former) changed since the last call, or null when the caller
  /// must rescan [missingMembers]: the first call, and after more than 256 changes.
  Set<Wal>? takeMissingChanges() {
    final overflow = _missingDeltaOverflow;
    _missingDeltaOverflow = false;
    final changes = overflow ? null : (LinkedHashSet<Wal>.identity()..addAll(_missingDelta));
    _missingDelta.clear();
    return changes;
  }

  /// Whether [w] is in [missingMembers].
  bool isMissing(Wal w) => _entries[w]?.membership[4] ?? false;

  /// [missingMembers] on device storage (SD card, flash page), in [missingMembers] order.
  Iterable<Wal> get missingOnDeviceMembers =>
      _missingOnDevice ??= LinkedHashSet<Wal>.identity()..addAll(_buckets[4].members.where(_onDevice));
  LinkedHashSet<Wal>? _missingOnDevice;

  void _noteMissing(Wal w, {required bool leaves, bool joins = false}) {
    if (!_missingDeltaOverflow) {
      _missingDelta.add(w);
      if (_missingDelta.length > _missingDeltaLimit) {
        _missingDeltaOverflow = true;
        _missingDelta.clear();
      }
    }
    final onDevice = _missingOnDevice;
    if (onDevice == null) return;
    if (leaves || !_onDevice(w)) {
      onDevice.remove(w);
    } else if (joins) {
      onDevice.add(w);
    } else if (!onDevice.contains(w)) {
      // Moved to device storage while missing: only a rescan keeps [missingMembers] order.
      _missingOnDevice = null;
    }
  }

  final _entries = HashMap<Wal, _ViewEntry>.identity();
  final _order = HashMap<Wal, int>.identity();
  final _dirty = LinkedHashSet<Wal>.identity();
  final _hidden = <String, int>{};
  // id -> the row, or a Set<Wal> on the rare id collision. One row per id is
  // the norm; a set per row cost ~100k allocations on a long-lived phone.
  final _byId = <String, Object>{};

  void _indexId(String id, Wal w) {
    final current = _byId[id];
    if (current == null) {
      _byId[id] = w;
    } else if (current is Wal) {
      if (!identical(current, w)) _byId[id] = HashSet<Wal>.identity()..addAll([current, w]);
    } else {
      (current as Set<Wal>).add(w);
    }
  }

  void _unindexId(String id, Wal w) {
    final current = _byId[id];
    if (current is Wal) {
      if (identical(current, w)) _byId.remove(id);
    } else if (current is Set<Wal>) {
      current.remove(w);
      if (current.length == 1) {
        _byId[id] = current.single;
      } else if (current.isEmpty) {
        _byId.remove(id);
      }
    }
  }

  Iterable<Wal> rowsForIds(Set<String> ids) sync* {
    for (final id in ids) {
      final members = _byId[id];
      if (members == null) continue;
      final ordered = (members is Wal ? [members] : (members as Set<Wal>).toList())
        ..sort((a, b) => _order[a]!.compareTo(_order[b]!));
      yield* ordered;
    }
  }

  // Incremental even for a large local backlog. Zero-duration tails still
  // prevent a claim that everything was synced.
  int _phoneCount = 0, _keptCount = 0, _reviewCount = 0, _backupCount = 0;
  int _phoneSeconds = 0, _keptSeconds = 0, _backupSeconds = 0, _linkedKeptSeconds = 0;
  bool get hasPhoneOnlyPending => _phoneCount > 0;
  bool get hasPhoneKeptWaiting => _keptCount > 0;
  bool get hasReviewCandidates => _reviewCount > 0;
  int get phoneOnlyPendingSeconds => _phoneSeconds;
  int get phoneKeptSeconds => _keptSeconds;

  /// Linked recordings the free allowance kept here ([WalProcessingPolicy.isLinkedAudioKept]). Only
  /// an upgrade can send them; the phone never transcribes them.
  int get linkedKeptSeconds => _linkedKeptSeconds;

  /// Phone-only copies linked to a saved conversation ([WalProcessing.phoneBackup]). They wait
  /// for transcript coverage, not for transcription, so they are backups, never audio waiting.
  /// Display treats them as internal custody (ruling David 2026-12-14): only the Sync details
  /// support export counts them.
  bool get hasPhoneBackups => _backupCount > 0;
  int get phoneBackupSeconds => _backupSeconds;

  void _countPhone(_ViewEntry entry, int delta) {
    if (!entry.processing.isPhonePending) return;
    final seconds = max(0, entry.seconds) * delta;
    if (entry.processing == WalProcessing.phoneAllowance) {
      _keptCount += delta;
      _keptSeconds += seconds;
    } else if (entry.processing == WalProcessing.phoneBackup) {
      _backupCount += delta;
      _backupSeconds += seconds;
      if (entry.linkedKept) _linkedKeptSeconds += seconds;
    } else {
      _phoneCount += delta;
      _phoneSeconds += seconds;
      if (entry.reviewable) _reviewCount += delta;
    }
  }

  final displayCounts = <WalSyncDisplayState, int>{};
  final statusCounts = <WalStatus, int>{};
  final _buckets = List.generate(11, (_) => _ViewBucket());

  /// Moves only when a [walIsUserHeldCandidate] row joins, leaves, or changes its file, owner or
  /// length; byte progress leaves it alone, so held-audio totals are recomputed only then.
  int heldRevision = 0;
  List<Wal> get userHeldCandidates => _list(10, newest: true);

  /// One number per hold, never reused (not even across instances): a release and re-hold, a
  /// replaced WAL at the same path or a changed file, owner or length gets a new one, so an answer
  /// about the earlier hold can never stand for this one.
  int? heldEpochOf(Wal w) => _heldEpochs[w];
  static int _heldEpochSeq = 0;
  final _heldEpochs = HashMap<Wal, int>.identity();

  void _changed(Wal wal) {
    _dirty.add(wal);
    // A release ends the hold at once, even if it is re-held before the next refresh.
    if (_heldEpochs.containsKey(wal) && !walIsUserHeldCandidate(wal)) _heldEpochs.remove(wal);
  }

  void refresh() {
    if (_dirty.isEmpty) return;
    for (final w in _dirty) {
      _apply(w);
    }
    _dirty.clear();
  }

  void dispose() {
    _ringExpiry?.cancel();
    _pendingWorkTimer?.cancel();
    for (final w in _entries.keys) {
      w.removeViewChangeListener(_changed);
    }
  }

  void _apply(Wal w) {
    final old = _entries[w];
    final next = _ViewEntry(w);
    if (old != null) _countPhone(old, -1);
    _countPhone(next, 1);
    _movingSeconds += next.movingSeconds - (old?.movingSeconds ?? 0);
    if (old?.held != next.held || (next.held != null && !_heldEpochs.containsKey(w))) {
      heldRevision++;
      if (next.held != null) {
        _heldEpochs[w] = ++_heldEpochSeq;
      } else {
        _heldEpochs.remove(w);
      }
    }
    if (old != null && old.start != next.start) sortRevision++;
    if (old?.id != next.id) {
      if (old != null) {
        _unindexId(old.id, w);
      }
      _indexId(next.id, w);
    }
    if (old != null) {
      displayCounts[old.display] = displayCounts[old.display]! - 1;
      statusCounts[old.status] = statusCounts[old.status]! - 1;
      if (old.hiddenId != null) {
        final count = _hidden[old.hiddenId]! - 1;
        if (count == 0) {
          _hidden.remove(old.hiddenId);
        } else {
          _hidden[old.hiddenId!] = count;
        }
      }
    }
    displayCounts[next.display] = (displayCounts[next.display] ?? 0) + 1;
    statusCounts[next.status] = (statusCounts[next.status] ?? 0) + 1;
    if (next.hiddenId != null) {
      _hidden.update(next.hiddenId!, (n) => n + 1, ifAbsent: () => 1);
    }
    final startChanged = old != null && old.start != next.start;
    for (var i = 0; i < _buckets.length; i++) {
      // Most rows (synced history) belong to one bucket; skip the hash work
      // for buckets whose membership and sort key did not change.
      final now = next.membership[i];
      if (now != (old?.membership[i] ?? false) || (now && startChanged)) {
        _buckets[i].update(w, now, sortChanged: startChanged);
      }
    }
    _entries[w] = next;
    final wasMissing = old?.membership[4] ?? false;
    if (wasMissing || next.membership[4]) _noteMissing(w, leaves: !next.membership[4], joins: !wasMissing);
    // These lists also key the Offline Sync recording cache. Progress
    // (bytes, speed, ETA) changes neither membership nor recording boundaries.
    final changed = old == null ||
        old.recording != next.recording ||
        old.backlogKey != next.backlogKey ||
        old.seconds != next.seconds ||
        // A held upload reads Waiting to process, not Transcribing, on the cards and headings.
        old.allowanceHeld != next.allowanceHeld ||
        startChanged ||
        old.id != next.id ||
        old.membership[0] != next.membership[0] ||
        old.membership[9] != next.membership[9];
    if (changed && old != null) {
      if (next.membership[1]) _buckets[1].invalidate();
      if (next.membership[2]) _buckets[2].invalidate();
      if (next.membership[6]) _buckets[6].invalidate();
    }
    // Byte progress must not rebuild the status card's pending totals either.
    // A renewed server handle still moves its expiry even if the row looks identical.
    if (changed) {
      _recordingChanged(old, next);
    } else if (old.expires != next.expires) {
      _invalidatePendingViews();
    }
    _refusalSummary = null;
  }

  void _recordingChanged(_ViewEntry? old, _ViewEntry? next) {
    recordingRevision++;
    bool touches(int bucket) => old?.membership[bucket] == true || next?.membership[bucket] == true;
    if (touches(4)) missingRevision++;
    // A synced phone row affects pending lists only if it can mask a device twin.
    final twin = old?.hiddenId != next?.hiddenId &&
        ((old?.hiddenId != null && _byId.containsKey(old!.hiddenId)) ||
            (next?.hiddenId != null && _byId[next!.hiddenId] is Set<Wal>));
    if (touches(0) || twin) _legacyPending = null;
    if (touches(9) || twin) _syncing = null;
    if (touches(3) || touches(9) || twin) {
      _invalidatePendingViews();
    } else if (touches(0) || touches(6) || touches(10)) {
      _stalledUploads = null;
    }
  }

  void _invalidatePendingViews() {
    _pendingMembers = null;
    _pendingWork = null;
    _stalledUploads = null;
    _pendingWorkTimer?.cancel();
    _pendingWorkTimer = null;
  }

  int _byOrder(Wal a, Wal b) => _order[a]!.compareTo(_order[b]!);
  // Ties keep source order, so the result never depends on update history.
  int _newestFirst(Wal a, Wal b) {
    final byStart = b.timerStart.compareTo(a.timerStart);
    return byStart != 0 ? byStart : _byOrder(a, b);
  }

  List<Wal> _list(int bucket, {bool newest = false}) => _buckets[bucket].list(newest ? _newestFirst : _byOrder);
  int get legacyPendingCount => legacyPending.length;
  int get syncedCount => _buckets[1].members.length;
  int get corruptedCount => _buckets[2].members.length;
  int get deletableCount => _buckets[5].members.length;
  List<Wal>? _legacyPending;
  List<Wal> get legacyPending =>
      _legacyPending ??= List.unmodifiable(_visibleSyncRows(_list(0, newest: true), _hidden.containsKey));
  List<Wal> get synced => _list(1, newest: true);
  List<Wal> get corrupted => _list(2, newest: true);
  List<Wal> get uploaded => _list(3, newest: true);
  List<Wal> get missing => _list(4);
  Iterable<Wal> get missingMembers => _buckets[4].members;
  int get missingCount => _buckets[4].members.length;
  @visibleForTesting
  bool get missingMaterializedForTesting => _buckets[4]._cache != null;
  List<Wal> get deletable => _list(5);
  List<Wal> get attention => _list(6, newest: true);
  List<Wal> get retryable => _list(7);
  List<Wal> get refused => _list(8, newest: true);
  bool get hasForwardMoving => _buckets[9].members.isNotEmpty;

  List<Wal>? _syncing;
  List<Wal> get syncing => _syncing ??=
      List.unmodifiable(_visibleSyncRows(_buckets[9].members.toList(), _hidden.containsKey)..sort(_newestFirst));
  List<Wal>? _pendingWork;
  List<Wal> get pendingWork => pendingWorkAt();
  int? _pendingWorkComputedAt;
  int? _pendingWorkDeadline;
  List<Wal> pendingWorkAt({int? nowSeconds}) {
    final rows = _pendingMembersAt(nowSeconds);
    // Only list surfaces need uploads first and newest-first within each group.
    return _pendingWork ??= List.unmodifiable(rows.toList()
      ..sort((a, b) {
        if (a.status != b.status) return a.status == WalStatus.uploaded ? -1 : 1;
        return _newestFirst(a, b);
      }));
  }

  List<Wal>? _pendingMembers;
  List<Wal> get pendingMembers => _pendingMembersAt(null);
  List<Wal> _pendingMembersAt(int? nowSeconds) {
    final now = nowSeconds ?? _clock().millisecondsSinceEpoch ~/ 1000;
    if (_pendingMembers == null ||
        (_pendingWorkDeadline != null && now >= _pendingWorkDeadline!) ||
        (_pendingWorkComputedAt != null && now < _pendingWorkComputedAt!)) {
      _pendingWorkComputedAt = now;
      _visibleSeconds = null;
      _stalledUploads = null;
      _pendingWork = null;
      final candidates = _buckets[3].members.where((w) => !w.serverHeld);
      final rows = [
        ...candidates.where((w) => w.countsAsPendingWork(nowSeconds: now)),
        ..._buckets[9].members.where((w) => !w.serverHeld)
      ];
      _pendingMembers = List.unmodifiable(_visibleSyncRows(rows, _hidden.containsKey));
      final deadlines = candidates.map((w) => w.pendingWorkExpiresAt).whereType<int>().where((t) => t > now);
      _pendingWorkDeadline = deadlines.isEmpty ? null : deadlines.reduce(min);
      _pendingWorkTimer?.cancel();
      if (onPendingWorkExpired != null && _pendingWorkDeadline != null) {
        // Same timebase as the deadline (the caller's `now`), so an injected clock can never
        // produce a past deadline and a zero-delay re-arm loop; at least 1 s between expiries.
        final delay = max(1000, (_pendingWorkDeadline! - now) * 1000);
        _pendingWorkTimer = Timer(Duration(milliseconds: delay), () {
          _pendingWorkTimer = null;
          _pendingMembers = null;
          _pendingWork = null;
          _stalledUploads = null;
          onPendingWorkExpired!();
        });
      }
    }
    return _pendingMembers!;
  }

  /// Retained uploads with no recent server confirmation. Display only: these
  /// rows never enter deletion/retry eligibility or mutate the custody ledger.
  List<Wal>? _stalledUploads;
  List<Wal> stalledUploadsAt({int? nowSeconds}) {
    _pendingMembersAt(nowSeconds);
    return _stalledUploads ??= List.unmodifiable(_visibleSyncRows(
        uploaded.where((w) => !w.serverHeld && !w.countsAsPendingWork(nowSeconds: nowSeconds)).toList(),
        _hidden.containsKey));
  }

  final BacklogInputs Function()? backlogInputs;
  Object? _backlogKey;
  AudioBacklog? _backlog;
  Timer? _ringExpiry;

  AudioBacklog get audioBacklog {
    final inputs = backlogInputs?.call();
    final now = _clock().millisecondsSinceEpoch ~/ 1000;
    final observed = inputs?.ring?.observedAt;
    final fresh = observed != null && now >= observed && now - observed < AudioBacklog.ringFreshSeconds;
    final enabled = CustodyStage2.enabled;
    final key = (recordingRevision, inputs, fresh, enabled, enabled ? null : pendingMembers);
    if (key == _backlogKey) return _backlog!;
    _ringExpiry?.cancel();
    if (fresh && onPendingWorkExpired != null) {
      _ringExpiry = Timer(Duration(seconds: observed + AudioBacklog.ringFreshSeconds - now), onPendingWorkExpired!);
    }
    final value = AudioBacklog.fromWals(
      enabled
          ? [...missingMembers, ..._buckets[3].members, ..._buckets[2].members, ..._buckets[8].members]
          : pendingMembers,
      now: now,
      isLoading: inputs?.loading ?? false,
      ringDevice: enabled ? inputs?.device : null,
      observation: enabled ? inputs?.ring : null,
      pendantUsedBytes: enabled ? inputs?.usedBytes : null,
      hasSettledTwin: _hidden.containsKey,
      legacy: !enabled,
      nativeLossCount: enabled ? nativeLosses.length : 0,
    );
    _backlogKey = key;
    return _backlog = value;
  }

  WalRefusalSummary? _refusalSummary;
  int? _refusalDeadline;
  int? _refusalComputedAt;
  WalRefusalSummary refusalSummary({int? nowSeconds}) {
    final now = nowSeconds ?? _clock().millisecondsSinceEpoch ~/ 1000;
    if (_refusalSummary == null ||
        (_refusalDeadline != null && now >= _refusalDeadline!) ||
        (_refusalComputedAt != null && now < _refusalComputedAt!)) {
      _refusalComputedAt = now;
      _refusalSummary = WalRefusalSummary.from(refused, nowSeconds: now);
      final deadlines = refused
          .where((w) => w.uploadRejectedAt > 0)
          .map((w) => w.uploadRejectedAt + 7 * 86400)
          .where((deadline) => deadline > now);
      _refusalDeadline = deadlines.isEmpty ? null : deadlines.reduce(min);
    }
    return _refusalSummary!;
  }
}

class _ViewBucket {
  final members = LinkedHashSet<Wal>.identity();
  List<Wal>? _cache;
  void update(Wal wal, bool included, {required bool sortChanged}) {
    final changed = included ? members.add(wal) : members.remove(wal);
    if (changed || (included && sortChanged)) _cache = null;
  }

  List<Wal> list(int Function(Wal, Wal) compare) => _cache ??= List.unmodifiable(members.toList()..sort(compare));
  void invalidate() => _cache = null;
}

class _ViewEntry {
  factory _ViewEntry(Wal w) => _ViewEntry._(w, w.syncDisplayState, _moving(w));
  _ViewEntry._(Wal w, this.display, bool moving)
      : processing = w.processing,
        reviewable = w.canReviewPhoneAudio,
        linkedKept = w.isLinkedAudioKept,
        id = w.id,
        status = w.status,
        start = w.timerStart,
        seconds = w.seconds,
        recording = walRecordingKey(w),
        backlogKey = w.status == WalStatus.synced
            ? null
            : (
                w.recordWaitReason,
                w.recordWaitNextAttempt,
                w.jobId,
                w.sendingCustody,
                w.fileNum,
                w.downloadRingId,
                w.downloadSeqStart,
                w.downloadSeqEnd,
                w.filePath,
                w.onDeviceConversation != null,
                w.keptForTranscriptRecovery
              ),
        expires = w.pendingWorkExpiresAt,
        allowanceHeld = w.allowanceHeldByServer,
        hiddenId = !_onDevice(w) && (w.status == WalStatus.uploaded || w.status == WalStatus.synced) ? w.id : null,
        held = walIsUserHeldCandidate(w) ? (w.filePath, w.ownerUid, w.seconds) : null,
        movingSeconds = moving && !w.serverHeld && !walIsConversationCopy(w) ? max(0, w.seconds) : 0,
        membership = [
          // The Pending and Synced lists of the single-file sync page. A server-held upload is listed as synced.
          w.status != WalStatus.synced &&
              w.status != WalStatus.uploadRejected &&
              w.status != WalStatus.corrupted &&
              w.status != WalStatus.outsideRecoveryWindow &&
              w.status != WalStatus.unsupportedAudio &&
              (w.status == WalStatus.miss || (w.status == WalStatus.uploaded && !w.serverHeld) || w.isSyncing),
          w.status == WalStatus.synced || (w.status == WalStatus.uploaded && w.serverHeld && !w.isSyncing),
          w.status == WalStatus.corrupted ||
              w.status == WalStatus.outsideRecoveryWindow ||
              w.status == WalStatus.unsupportedAudio,
          w.status == WalStatus.uploaded,
          w.status == WalStatus.miss,
          w.status == WalStatus.miss && !w.isSyncing,
          isAttentionSyncState(display),
          walRetryCanHelp(w),
          w.status == WalStatus.uploadRejected,
          moving,
          walIsUserHeldCandidate(w),
        ];
  final WalProcessing processing;
  final bool reviewable;
  final bool linkedKept;
  final String id;
  final WalStatus status;
  final WalSyncDisplayState display;
  final int start;
  final int seconds;
  final Object recording;
  final Object? backlogKey;
  final int? expires;
  final bool allowanceHeld;
  final String? hiddenId;
  final (String?, String?, int)? held;
  final int movingSeconds;
  final List<bool> membership;
}

part of 'local_wal_sync.dart';

typedef _CloseKey = (int generation, String owner, String? recording, int start);

// A confirmed card deletion must also fence a retry after a lost upload response.
// The mark on the row outlives the deletion marker, which goes with the conversation cache.
bool _uploadTargetDeleted(Wal wal) {
  if (wal.ofDeletedConversation) return true;
  final card = wal.conversationId ?? '';
  if (card.isEmpty && !_namesNoRecording(wal)) return false;
  final owner = _currentWalOwnerUid();
  if (!_walOwnedBy(wal, owner)) return false;
  final prefs = SharedPreferencesUtil();
  if (card.isNotEmpty) return prefs.isConversationDeleteConfirmed(card);
  final deleted = prefs.deletedConversationTimes(owner).values;
  if (deleted.isEmpty) return false;
  final file = _unnamedTime(wal);
  return deleted.any((time) => _recordedDuring(file, time, deleted));
}

/// Recorded in a park or in the background after the live session. The server places it by its time alone.
bool _namesNoRecording(Wal wal) =>
    wal.parkedWithoutSession ||
    (wal.recordingSessionId == null && (wal.device.startsWith('omibatchpark') || isMobileStandardBatchWal(wal)));

typedef _FileTime = ({double start, double end});

/// The time of a [wal] that names neither a recording nor a card. It is slow to work out: once per file, not per card.
_FileTime? _unnamedTime(Wal wal) =>
    wal.conversationId != null || wal.onDeviceConversation != null || !_namesNoRecording(wal)
        ? null
        : syncUploadAudioBounds([wal]);

/// Any shared time counts: a file starts before the card's first word and records silence after its last.
bool _sharesTime(_FileTime? file, DeletedConversationTime card) =>
    file != null && file.start < card.end && file.end > card.start;

/// Files start on whole seconds, so less than this outside the deleted time can be rounding.
const _keptAudioSeconds = 2;

/// [file] shares time with the deleted [card] and has no audio of a card kept next to it. What lies in another of the
/// [deleted] cards is not audio of the kept one. A kept card around the deleted one, a duplicate of it, has the same
/// audio and lets the file go.
bool _recordedDuring(_FileTime? file, DeletedConversationTime card, Iterable<DeletedConversationTime> deleted) {
  if (file == null || !_sharesTime(file, card)) return false;
  final (:start, :end) = file;
  final back = start < card.after, on = end > card.before;
  if (!back && !on) return true;
  if (card.after >= card.end) return false;
  final kept = (back ? _notDeleted(start, card.start, deleted) : 0) + (on ? _notDeleted(card.end, end, deleted) : 0);
  return kept < _keptAudioSeconds;
}

/// Seconds between [from] and [to] that lie in none of the [deleted] cards.
double _notDeleted(double from, double to, Iterable<DeletedConversationTime> deleted) {
  var seconds = 0.0;
  for (final time in deleted.toList()..sort((a, b) => a.start.compareTo(b.start))) {
    seconds += max(0, min(time.start, to) - from);
    from = max(from, time.end);
  }
  return seconds + max(0, to - from);
}

/// A frame's place in its capture. The epoch grows whenever the source restarts its frame count.
typedef _FramePosition = (int epoch, int frame);

bool _reaches(_FramePosition a, _FramePosition b) => a.$1 > b.$1 || (a.$1 == b.$1 && a.$2 >= b.$2);

/// At least two seconds of audio (the fastest codec has 100 frames a second). A file closer than this to
/// the edge of its card may hold a neighbour's audio.
const _cardEdgeFrames = 200;

/// Across a restarted frame count only the frames since the restart are known to separate the two.
bool _clearOf(_FramePosition before, _FramePosition after) =>
    _reaches(after, before) && after.$2 - (after.$1 == before.$1 ? before.$2 : 0) >= _cardEdgeFrames;

/// The pair one in-progress event named and where its card lies in the capture.
class _ListenInterval {
  _ListenInterval(
      ConversationSessionEvent event, this.owner, this.device, this.root, this.start, this.current, this.previous)
      : session = event.clientSessionId,
        conversation = event.recordingId;
  final String session, conversation, owner, device, root;
  final _FramePosition start;
  _FramePosition? end;

  /// The pair the same connection named just before this one.
  final _ListenInterval? previous;

  /// The pair named after this one, on any connection.
  _ListenInterval? next;

  /// Where the phone cut this pair's card.
  _FramePosition? cut;

  /// Whether the connection that named this pair is still live. A closed pair no longer needs it.
  bool Function() current;
  bool conflicting = false;

  bool names(ConversationSessionEvent event) => session == event.clientSessionId && conversation == event.recordingId;

  /// Where this pair's card starts: at its event or, when the event came late, at the last earlier cut.
  /// Null while the card named just before is still open, because events can arrive in the wrong order.
  _FramePosition? get _from {
    _FramePosition? last;
    for (var pair = previous; pair != null; pair = pair.previous) {
      final cut = pair.cut;
      if (cut == null && last == null) return null;
      // Listen drops a card without speech and never closes it. A later cut settles the order.
      if (cut != null && (last == null || _reaches(cut, last))) last = cut;
    }
    return last != null && _reaches(start, last) ? last : start;
  }

  /// Whether [wal], already linked to this pair's card, lies wholly inside it and clear of both edges.
  bool covers(Wal wal) {
    final epoch = wal.sourceClockEpoch, first = wal.sourceFrameStart, from = _from, next = this.next;
    if (conflicting ||
        wal.ownerUid != owner ||
        wal.device != device ||
        wal.captureRoot != root ||
        epoch == null ||
        first == null ||
        wal.totalFrames <= 0 ||
        from == null ||
        !_clearOf(from, (epoch, first))) {
      return false;
    }
    final last = (epoch, first + wal.totalFrames), end = this.end, cut = this.cut;
    if (end != null && !_clearOf(last, end)) return false;
    // Listen usually names the next card only after it closed this one. Until then the file that reaches
    // the phone's cut may already hold the start of that card.
    if (next == null) return cut != null && _clearOf(last, cut);
    // Named across a reconnect, the next card may have started any time before its event.
    final until = identical(next.previous, this) ? next._from : null;
    return until != null && _clearOf(last, until);
  }
}

extension ListenSessionPairs on LocalWalSyncImpl {
  /// Listen may open a new server session on the same client capture. The next pair can be named
  /// before or after the previous card closes, so each pair keeps its own frames.
  void observeListenSession(ConversationSessionEvent event,
      {required String owner, required String capture, required String root, required bool Function() current}) {
    if (capture != _activeRecordingSessionId ||
        owner != _recordingOwner ||
        owner != _currentWalOwnerUid() ||
        owner.isEmpty ||
        owner == 'legacy' ||
        !current()) {
      return;
    }
    final now = root == _captureEvidenceRoot ? (_sourceClockEpoch, _nextSourceFramePosition) : _sourceHighWater(root);
    if (!event.inProgress) {
      for (final pair in _listenIntervals.where((pair) => pair.root == root && pair.names(event))) {
        pair.end ??= now;
      }
      return;
    }
    final last = _listenIntervals.lastOrNull;
    final sameConnection = last != null && last.root == root && last.current();
    if (last != null && last.end == null) {
      // A reconnect repeats the pair it resumed.
      if (last.root == root && last.names(event)) {
        last.current = current;
        return;
      }
      if (sameConnection) {
        last.end = now;
      } else {
        _listenIntervals.remove(last);
      }
    }
    // Contradictory bindings cannot be resolved by choosing the last message.
    if (_listenIntervals.any((pair) =>
        !pair.names(event) && (pair.session == event.clientSessionId || pair.conversation == event.recordingId))) {
      for (final pair in _listenIntervals) {
        pair.conflicting = true;
      }
      return;
    }
    final pair = _ListenInterval(event, owner, _deviceId ?? 'omi', root, now, current, sameConnection ? last : null);
    last?.next = pair;
    _listenIntervals.add(pair);
  }

  /// The position the next frame of [root] gets. Its restored and evicted rows are the durable high-water
  /// mark, so a restart never reuses an ordinal.
  _FramePosition _sourceHighWater(String? root) {
    if (root == null) return (0, 0);
    final rows = _wals.where((wal) => wal.captureRoot == root && wal.sourceFrameStart != null).toList();
    // Rows evicted to cold history keep their mark (wal_working_set.dart).
    final evicted = _evictedCaptureHighWater[root];
    final epoch = rows.map((wal) => wal.sourceClockEpoch ?? 0).fold(evicted?.epoch ?? 0, max);
    return (
      epoch,
      rows
          .where((wal) => wal.sourceClockEpoch == epoch)
          .map((wal) => wal.sourceFrameStart! + wal.totalFrames)
          .fold(evicted != null && evicted.epoch == epoch ? evicted.next : 0, max)
    );
  }
}

class _ConversationWalReservations {
  final _owners = Expando<Object>('conversationWalReservations');
  final failed = <_CloseKey, List<ConversationWalSnapshot>>{};
  Object? operator [](Wal wal) => _owners[wal];
  void operator []=(Wal wal, Object token) => _owners[wal] = token;

  ConversationWalSnapshot? takeFailed(_CloseKey key) {
    final cuts = failed[key];
    if (cuts == null) return null;
    final snapshot = cuts.removeAt(0);
    if (cuts.isEmpty) failed.remove(key);
    return snapshot;
  }
}

/// An exclusive conversation close admitted by one WAL ledger/account.
///
/// Callers can retain this token across asynchronous server responses, but
/// cannot replace its WAL identities or reuse it in another ledger session.
class ConversationWalSnapshot {
  final LocalWalSyncImpl _ledger;
  final int _generation;
  final String _ownerUid;
  final String? _recordingSessionId;
  final Object _reservation;
  final Map<Wal, String?> _walRecordings;
  final List<_ListenInterval> _pairs;
  final (String?, _FramePosition) _cut;
  String? _linkAwaitingSave;

  ConversationWalSnapshot._(
    this._ledger,
    this._generation,
    this._ownerUid,
    this._recordingSessionId,
    this._reservation,
    this._walRecordings,
    this._pairs,
    this._cut,
  );
}

extension _ConversationWalSnapshots on LocalWalSyncImpl {
  Future<ConversationWalSnapshot?> _finalizeAndSnapshotSession(int sessionStartSeconds, String? recordingSessionId) {
    final generation = _sessionGeneration;
    final owner = _currentWalOwnerUid();
    final normalizedRecording = recordingSessionId?.trim();
    final recording = normalizedRecording == null || normalizedRecording.isEmpty ? null : normalizedRecording;
    final key = (generation, owner, recording, sessionStartSeconds);
    final retry = _conversationWalReservations.takeFailed(key);
    if (retry != null) return _persistConversationCut(key, retry);
    final through = _now().millisecondsSinceEpoch ~/ 1000;

    // Ingress appends outside the I/O queue. Seal and reserve now, including
    // when an earlier flush is blocked, rather than draining the next session
    // when our queue entry eventually runs.
    _sealCurrentSession(generation, notifyListeners: false);
    final reservation = Object();
    final recordings = Map<Wal, String?>.identity();
    for (final wal in _wals) {
      if (_conversationWalReservations[wal] != null || wal.ownerUid != owner || !_canStampConversationWal(wal)) {
        continue;
      }
      final walRecording = wal.recordingSessionId;
      if (walRecording != null && walRecording.isNotEmpty && walRecording != recording) continue;
      final matchesRecording = recording != null && walRecording == recording;
      final inWindow = wal.timerStart >= sessionStartSeconds && wal.timerStart <= through;
      if (!matchesRecording && !inWindow) continue;
      _conversationWalReservations[wal] = reservation;
      recordings[wal] = walRecording;
    }
    final live = recording != null && recording == _activeRecordingSessionId && owner == _recordingOwner;
    final pairs = [
      if (live)
        for (final pair in _listenIntervals)
          if (pair.end != null || pair.current()) pair,
    ];
    final cut = (_captureEvidenceRoot, (_sourceClockEpoch, _nextSourceFramePosition));
    final snapshot = ConversationWalSnapshot._(this, generation, owner, recording, reservation, recordings, pairs, cut);

    return _persistConversationCut(key, snapshot);
  }

  Future<ConversationWalSnapshot?> _persistConversationCut(_CloseKey key, ConversationWalSnapshot snapshot) {
    return _enqueueBuffer(() async {
      if (!_ownsConversationSnapshot(snapshot)) return null;
      try {
        await _flush(snapshot._generation);
      } catch (_) {
        // The caller never received this token. A retry of the same close
        // must flush exactly its original reservation, without sealing new frames.
        if (_ownsConversationSnapshot(snapshot)) {
          (_conversationWalReservations.failed[key] ??= []).add(snapshot);
        }
        rethrow;
      }
      if (!_ownsConversationSnapshot(snapshot)) return null;
      _notifyUpdated(snapshot._generation);
      return snapshot;
    });
  }

  bool _ownsConversationSnapshot(ConversationWalSnapshot snapshot) =>
      identical(snapshot._ledger, this) &&
      _isCurrent(snapshot._generation) &&
      snapshot._ownerUid == _currentWalOwnerUid();

  bool _canStampConversationWal(Wal wal) =>
      // Park and background cuts without a live binding are reconciled
      // by their own capture time, never by a later socket's close.
      !_namesNoRecording(wal) &&
      !wal.isRingMarker &&
      !wal.playbackCopy &&
      wal.conversationId == null &&
      (wal.status == WalStatus.miss || (wal.status == WalStatus.synced && wal.syncedAt == 0));

  Future<void> _stampConversationSnapshot(ConversationWalSnapshot snapshot, String conversationId) {
    if (!_ownsConversationSnapshot(snapshot) || conversationId.isEmpty) return Future.value();
    return _enqueueBuffer(() async {
      if (!_ownsConversationSnapshot(snapshot)) return;
      for (final pair in snapshot._pairs) {
        if (pair.conversation == conversationId && pair.root == snapshot._cut.$1) pair.cut = snapshot._cut.$2;
      }
      var stamped = 0;
      for (final wal in _wals) {
        if (!snapshot._walRecordings.containsKey(wal) ||
            !identical(_conversationWalReservations[wal], snapshot._reservation) ||
            wal.ownerUid != snapshot._ownerUid ||
            wal.recordingSessionId != snapshot._walRecordings[wal] ||
            !_canStampConversationWal(wal)) {
          continue;
        }
        // A known recording identity remains authoritative even if an active
        // session rolls while the server is producing the conversation ID.
        final recording = wal.recordingSessionId;
        if (recording != null && recording.isNotEmpty && recording != snapshot._recordingSessionId) continue;
        final session = snapshot._pairs
            .where((pair) => pair.conversation == conversationId && pair.covers(wal))
            .firstOrNull
            ?.session;
        // Without proof of another pair the file keeps its capture session and the server decides.
        if (recording == null ||
            session == null ||
            session == recording ||
            !wal.bindSplitUpload(conversationId, session)) {
          wal.conversationId = conversationId;
        }
        if (_uploadTargetDeleted(wal)) _markCardDeleted(wal);
        stamped++;
      }
      if (stamped == 0 && snapshot._linkAwaitingSave != conversationId) return;
      snapshot._linkAwaitingSave = conversationId;
      if (await _saveWalsToFile(snapshot._generation) && _ownsConversationSnapshot(snapshot)) {
        snapshot._linkAwaitingSave = null;
        try {
          await refreshWatchCoverage(watchCoverage);
        } catch (e) {
          Logger.debug('Watch journal promotion deferred: $e');
        }
      }
      Logger.debug('stampConversationSnapshot: stamped $stamped WALs with conversation $conversationId');
    });
  }
}

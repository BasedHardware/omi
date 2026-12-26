part of 'local_wal_sync.dart';

typedef _CloseKey = (int generation, String owner, String? recording, int start);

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
  String? _linkAwaitingSave;

  // Only a mark made by this cut can be cleared by its successful Finish.
  final _pendingTranscript = <Wal>{};

  Future<void> setTranscriptPending(String id, {required bool incomplete}) => _ledger._enqueueBuffer(() async {
        if (id.isEmpty || !_ledger._ownsConversationSnapshot(this)) return;
        final previous = <Wal, (String?, bool)>{};
        for (final wal in _walRecordings.keys) {
          if (!identical(_ledger._conversationWalReservations[wal], _reservation) ||
              wal.recordingSessionId != _recordingSessionId ||
              !_ledger._isTrackedWal(wal) ||
              !_ledger._isLiveOnDeviceConfirmEligible(wal, _ownerUid)) {
            continue;
          }
          if (!_pendingTranscript.contains(wal) &&
              (!incomplete || wal.keptForTranscriptRecovery || wal.conversationId != null)) {
            continue;
          }
          if (wal.conversationId == id && wal.keptForTranscriptRecovery == incomplete) continue;
          previous[wal] = (wal.conversationId, wal.keptForTranscriptRecovery);
          wal.conversationId = id;
          wal.keptForTranscriptRecovery = incomplete;
        }
        if (previous.isEmpty) return;
        try {
          if (!await _ledger._saveWalsToFile(_generation)) throw StateError('Could not save transcript status');
        } catch (_) {
          previous.forEach((wal, before) {
            wal.conversationId = before.$1;
            wal.keptForTranscriptRecovery = before.$2;
          });
          rethrow;
        }
        if (incomplete) {
          _pendingTranscript.addAll(previous.keys);
        } else {
          _pendingTranscript.removeAll(previous.keys);
        }
        if (_ledger._ownsConversationSnapshot(this)) _ledger._notifyUpdated(_generation);
      });

  ConversationWalSnapshot._(
    this._ledger,
    this._generation,
    this._ownerUid,
    this._recordingSessionId,
    this._reservation,
    this._walRecordings,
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
    final snapshot = ConversationWalSnapshot._(this, generation, owner, recording, reservation, recordings);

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
      !wal.playbackCopy &&
      wal.conversationId == null &&
      (wal.status == WalStatus.miss || (wal.status == WalStatus.synced && wal.syncedAt == 0));

  Future<void> _stampConversationSnapshot(ConversationWalSnapshot snapshot, String conversationId) {
    if (!_ownsConversationSnapshot(snapshot) || conversationId.isEmpty) return Future.value();
    return _enqueueBuffer(() async {
      if (!_ownsConversationSnapshot(snapshot)) return;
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
        wal.conversationId = conversationId;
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

part of 'local_wal_sync.dart';

/// The files of recovered rows without a proven owner ([Wal.ownerUnproven]), each marked on disk by name and without an
/// account ([WaitingAudioFile]). A mark stays when its row goes: no account sees, plays, exports or uploads the file
/// through any other row, and nothing erases it. The marks are kept here in memory for lists; whatever sends, reads or
/// erases a file asks the disk once more.
extension WalWaitingAudio on LocalWalSyncImpl {
  /// True for every name while the marks cannot be read.
  bool audioWaits(String name) => _waitingAudioUnreadable || _waitingAudio.contains(walStoredFileKey(name));

  /// A playback copy lives in the cache, whatever the row calls itself: it can share a name, never the file. Sound still
  /// in memory has no file yet.
  bool _waits(Wal wal) =>
      wal.ownerUnproven ||
      (_waitingAudio.isNotEmpty || _waitingAudioUnreadable) &&
          !(wal.filePath?.startsWith('$walPlaybackCopyDirectory/') ?? false) &&
          (wal.storage != WalStorage.mem || (wal.filePath?.isNotEmpty ?? false)) &&
          audioWaits(wal.fileBasename);

  /// Whether this account may see, play or save [wal] right now.
  bool available(Wal wal) => !_waits(wal);

  /// Throws when the marks cannot be read: nobody can then tell which audio waits, so all of it goes out of sight.
  Future<void> _readWaitingAudio() async {
    try {
      _waitingAudio.addAll(await WaitingAudioFile.read());
    } catch (_) {
      if (!_waitingAudioUnreadable) {
        _waitingAudioUnreadable = true;
        if (!_initialIndexAdmissionPending && _reconcileCurrentOwnerSync()) _notifyUpdated(_sessionGeneration);
      }
      rethrow;
    }
    _waitingAudioUnreadable = false;
  }

  /// [_readWaitingAudio] for everyone but the start. The first good read after a failed one lists and uploads the other
  /// audio again, and repeats a start that failed. A new mark takes its rows out of the lists.
  Future<void> loadWaitingAudio() async {
    final failed = _waitingAudioUnreadable, known = _waitingAudio.length;
    await _readWaitingAudio();
    if (_initialIndexAdmissionPending) return _repeatFailedStart();
    if (!failed && _waitingAudio.length == known) return;
    await _saveWaitingAudio();
    await _logTickFailure('waiting audio', _reconcileAndPersistCurrentOwner());
    heldRevision.value++;
    unawaited(_wakeUploads());
  }

  Future<void> _repeatFailedStart() async {
    if (_headlessIndexLoad || !(_flushingTimer?.isActive ?? false)) return;
    await _initializationInFlight; // It can have failed just before the file became readable.
    if (_initialIndexAdmissionPending) await _initializeWals();
  }

  /// After a failed read only: tries again. While that fails too, every file goes on waiting.
  Future<void> _retryWaitingAudio() async {
    if (!_waitingAudioUnreadable || _initialIndexAdmissionPending) return;
    try {
      await loadWaitingAudio();
    } catch (error) {
      Logger.debug('Waiting audio not read: ${error.runtimeType}');
    }
  }

  bool get waitingAudioUnreadable => _waitingAudioUnreadable;

  /// Whether this phone's recordings are listed. False while a file it needs cannot be read.
  bool get recordingsListed => fleetInventoryReady && !_waitingAudioUnreadable;

  /// [recordingsListed] after one more try of a failed read, within [limit].
  Future<bool> recordingsReadable({Duration limit = const Duration(seconds: 10)}) async {
    if (!recordingsListed) await _retryRecordingsRead().timeout(limit, onTimeout: () {});
    return recordingsListed;
  }

  Future<void> _retryRecordingsRead() async {
    if (_initialIndexAdmissionPending) {
      await _repeatFailedStart();
      if (_initialIndexAdmissionPending && (_flushingTimer?.isActive ?? false)) return;
    }
    await _retryWaitingAudio();
    if (!_waitingAudioUnreadable) await walReady;
  }

  void _noteWaitingAudio(Iterable<Wal> rows) {
    for (final wal in rows) {
      if (!wal.ownerUnproven || (wal.filePath?.isEmpty ?? true)) continue;
      final name = walStoredFileKey(wal.fileBasename);
      if (_waitingAudio.add(name)) _unsavedWaitingAudio.add(name);
    }
  }

  /// False when a mark is not on disk. Its row then has to stay.
  Future<bool> _saveWaitingAudio() async {
    if (_waitingAudioUnreadable) return false;
    final names = _unsavedWaitingAudio.toList();
    try {
      await WaitingAudioFile.append(names);
      _unsavedWaitingAudio.removeAll(names);
      return _unsavedWaitingAudio.isEmpty;
    } catch (error) {
      Logger.debug('Waiting audio not saved: ${error.runtimeType}');
      return false;
    }
  }
}

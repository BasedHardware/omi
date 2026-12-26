part of 'local_wal_sync.dart';

/// The files of recovered rows without a proven owner ([Wal.ownerUnproven]), by name and without an account
/// ([WaitingAudioFile]). A name stays when its row goes: no account sees, plays, exports or uploads the file through any
/// other row, and nothing erases it.
extension WalWaitingAudio on LocalWalSyncImpl {
  /// True for every name while the list cannot be read.
  bool audioWaits(String name) => _waitingAudioUnreadable || _waitingAudio.contains(walStoredFileKey(name));

  /// A playback copy lives in the cache: it can share a name, never the file.
  bool _waits(Wal wal) =>
      wal.ownerUnproven ||
      (_waitingAudio.isNotEmpty || _waitingAudioUnreadable) && !wal.playbackCopy && audioWaits(wal.fileBasename);

  /// Throws when the list cannot be read: nobody can then tell which audio waits. The first good read after that lists
  /// and uploads the other audio again.
  Future<void> loadWaitingAudio() async {
    try {
      _waitingAudio.addAll((await WaitingAudioFile.read()).map(walStoredFileKey));
    } catch (_) {
      _waitingAudioUnreadable = true;
      rethrow;
    }
    if (!_waitingAudioUnreadable) return;
    _waitingAudioUnreadable = false;
    if (_initialIndexAdmissionPending) return; // The start goes on by itself.
    await _saveWaitingAudio();
    await _logTickFailure('waiting audio', _reconcileAndPersistCurrentOwner());
    heldRevision.value++;
    unawaited(_wakeUploads());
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
    if (_initialIndexAdmissionPending && !_headlessIndexLoad && (_flushingTimer?.isActive ?? false)) {
      await _initializationInFlight; // It can have failed just before the file became readable.
      if (_initialIndexAdmissionPending) await _initializeWals();
      if (_initialIndexAdmissionPending) return;
    }
    await _retryWaitingAudio();
    if (!_waitingAudioUnreadable) await walReady;
  }

  void _noteWaitingAudio(Iterable<Wal> rows) => _noteWaitingNames([
        for (final wal in rows)
          if (wal.ownerUnproven && (wal.filePath?.isNotEmpty ?? false)) wal.fileBasename,
      ]);

  void _noteWaitingNames(Iterable<String> names) {
    for (final name in names.map(walStoredFileKey)) {
      if (_waitingAudio.add(name)) _unsavedWaitingAudio.add(name);
    }
  }

  /// False when a name is not on disk. Its row then has to stay.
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

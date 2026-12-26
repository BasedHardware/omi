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

  /// Throws when the list cannot be read: nobody can then tell which audio waits.
  Future<void> loadWaitingAudio() async {
    try {
      _waitingAudio.addAll((await WaitingAudioFile.read()).map(walStoredFileKey));
      _waitingAudioUnreadable = false;
    } catch (_) {
      _waitingAudioUnreadable = true;
      rethrow;
    }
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

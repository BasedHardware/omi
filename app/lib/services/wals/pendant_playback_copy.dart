part of 'local_wal_sync.dart';

/// Pendant playback copies (ruling David 2026-11-29, CUSTODY rule 2 amendment).
///
/// Live pendant frames the socket delivered are not custody and used to be dropped at once. On
/// installs with the 7-day policy they are now appended to rolling 5-minute files in the app
/// cache, indexed as `playbackCopy` rows, so recent conversations play from the phone. A copy is
/// strictly extra retention: it is never uploaded, stamped, judged for transcript coverage or
/// adopted as an orphan, and it ages out with the policy, before any confirmed audio.
///
/// INV-CAP-1: the writer runs after a frame was accepted and delivered, outside the capture
/// queue. A disk or write failure drops the copy, never a frame, and never sets
/// `_pendantBlockedByStorage` or takes a storage-admission reservation.
extension _PendantPlaybackCopy on LocalWalSyncImpl {
  /// Kill switch: only an explicit `true` stops new copies; existing ones age out as usual.
  static const offFlag = 'pendant_playback_copy_off';

  /// A copy file rolls over after this much audio, or at any gap in the live stream.
  static const fileSeconds = 300;

  /// Free space a new copy file needs beyond custody's own reserve.
  static const headroomBytes = 1536 * 1024 * 1024;

  bool get _playbackCopyEnabled {
    final override = _playbackCopyEnabledOverride;
    if (override != null) return override();
    if (!SharedPreferencesUtil().localAudioRecentPolicy) return false;
    if (_pendingPhoneOnly || LocalSttCustody.keepsPhoneAudio) return false;
    try {
      return !AnalyticsManager().isBooleanFeatureEnabledCached(offFlag);
    } catch (_) {
      return true;
    }
  }

  /// Keeps a copy of delivered pendant [frames] that ended at [endSeconds]. Returns at once; the
  /// write happens on the copy queue.
  void _keepPlaybackCopy(List<WalFrame> frames, {required int endSeconds}) {
    final device = _deviceId;
    if (frames.isEmpty || device == null || device.isEmpty || device == 'phone' || device == 'phone-mic') return;
    if (!_playbackCopyEnabled) return;
    final generation = _sessionGeneration;
    final codec = _codec;
    final fps = _framesPerSecond <= 0 ? 100 : _framesPerSecond;
    final owner = _currentWalOwnerUid();
    final payloads = [for (final frame in frames) frame.payload];
    final startSeconds = endSeconds - payloads.length ~/ fps;
    _playbackCopyQueue = _playbackCopyQueue.then((_) async {
      try {
        await _appendPlaybackCopy(payloads, device, codec, fps, owner, startSeconds, generation);
      } catch (e) {
        // A copy is an optimisation: losing one changes nothing about custody.
        Logger.debug('Playback copy skipped: $e');
        _playbackCopyWal = null;
      }
    });
  }

  Future<void> _appendPlaybackCopy(
    List<List<int>> payloads,
    String device,
    BleAudioCodec codec,
    int fps,
    String owner,
    int startSeconds,
    int generation,
  ) async {
    if (!_isCurrent(generation)) return;
    var wal = _playbackCopyWal;
    final continues = wal != null &&
        _wals.any((tracked) => identical(tracked, wal)) &&
        wal.device == device &&
        wal.codec == codec &&
        wal.ownerUid == owner &&
        wal.seconds < fileSeconds &&
        (startSeconds - (wal.timerStart + wal.seconds)).abs() <= 2;
    var created = false;
    if (!continues) {
      _playbackCopyWal = null;
      final free = await _freeDiskBytes();
      if (!_isCurrent(generation)) return;
      if (free == null || free < minFreeDiskReserveBytes + headroomBytes) return;
      final safeDevice = device.replaceAll(RegExp(r'[^A-Za-z0-9-]'), '-');
      final name = 'audio_playback_${safeDevice}_${codec.name}_$startSeconds.bin';
      if (WalFileManager.sqliteIndexActive && await WalFileManager.fileIndexed(name)) return;
      if (!_isCurrent(generation)) return;
      wal = Wal(
        timerStart: startSeconds,
        codec: codec,
        seconds: 0,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        device: device,
        filePath: '$walPlaybackCopyDirectory/$name',
        ownerUid: owner,
        playbackCopy: true,
      );
      created = true;
    }
    final path = await (_playbackCopyPathOverride ?? Wal.getFilePath)(wal.filePath);
    if (path == null || !_isCurrent(generation)) return;
    final file = File(path);
    if (created) await file.parent.create(recursive: true);
    final bytes = encodeWalFrames(payloads);
    final write = _playbackCopyWriteOverride;
    if (write == null) {
      await file.writeAsBytes(bytes, mode: FileMode.append);
    } else {
      await write(path, bytes);
    }
    if (!_isCurrent(generation)) {
      // Sign-out can race a new copy before its row is indexed. The stale write
      // owns this file and must remove it before the queue can serve another account.
      try {
        if (!WalFileReservations.reserved(await WalFileManager.reservedFiles(), path) && await file.exists()) {
          await file.delete();
        }
      } catch (_) {
        // A cache file the OS already cleared is fine.
      }
      return;
    }
    if (created) {
      _wals.add(wal);
      _playbackCopyWal = wal;
    } else if (!_wals.any((tracked) => identical(tracked, wal))) {
      return; // Deleted (user, retention) while the bytes were written.
    }
    wal.totalFrames += payloads.length;
    wal.seconds = wal.totalFrames ~/ fps;
    // Persist new rows at once; growth is picked up by the next index save at the latest every
    // minute of audio, so a crash loses at most a minute of a copy's length, never a file.
    if (created || wal.seconds - _playbackCopySavedSeconds >= 60) {
      _playbackCopySavedSeconds = wal.seconds;
      await _saveWalsToFile(generation);
    }
  }

  /// Sign-out: playback copies belong to the session that heard them and are never retired for
  /// a later account. Files are deleted off the caller's path; rows leave memory at once.
  bool _dropPlaybackCopiesForSignOut() {
    final copies = _wals.where((wal) => wal.playbackCopy).toList();
    if (copies.isEmpty) return false;
    _wals.removeWhere((wal) => wal.playbackCopy);
    _playbackCopyWal = null;
    unawaited(() async {
      for (final wal in copies) {
        try {
          final path = await (_playbackCopyPathOverride ?? Wal.getFilePath)(wal.filePath);
          if (path != null && !WalFileReservations.reserved(await WalFileManager.reservedFiles(), path)) {
            final file = File(path);
            if (await file.exists()) await file.delete();
          }
        } catch (_) {
          // A file the OS already cleared is fine.
        }
      }
    }());
    return true;
  }
}

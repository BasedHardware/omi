part of 'local_wal_sync.dart';

/// Pendant frames whose saved copy is the pendant journal (lib/services/pendant_journal), not this WAL.
///
/// Both use one source clock, so a recording can move from the journal to the WAL without repeating a position.
extension PendantJournalFrames on LocalWalSyncImpl {
  /// 30 s, how long the background tail drain already leaves received audio on the pendant's ring.
  static const _evidenceFrames = 1500;

  /// As [LocalWalSyncImpl.onFrameCaptured], except that a frame [commit] saved never enters this WAL.
  @hotPath
  WalFrame onJournalFrame(WalFrame frame,
          {required String captureRoot, required bool Function(WalFrame positioned) commit}) =>
      _admitFrame(frame, captureRoot, commit);

  void _noteJournaledFrame(WalFrame frame) {
    _lastFrameAccepted = true;
    _lastLiveFrameAt = _now();
    _durableFlushGeneration[frame.payload] = _sessionGeneration;
    _lastJournaled = frame;
    // The pendant keeps every live frame on its ring until the phone proves it holds it. Without this
    // proof the next ring read would download and upload the same audio again.
    final run = _journalEvidence;
    final continues = run != null &&
        run.first.captureRoot == frame.captureRoot &&
        run.first.sourceClockEpoch == frame.sourceClockEpoch &&
        run.first.connectionEpoch == frame.connectionEpoch &&
        run.first.liveRingId == frame.liveRingId &&
        run.first.sourceFramePosition! + run.count == frame.sourceFramePosition &&
        frame.liveOrdinal != null &&
        run.first.liveOrdinal! + run.count == frame.liveOrdinal;
    if (run != null && !continues) unawaited(_proveJournaledFrames());
    if (frame.liveOrdinal == null) return;
    final count = continues ? run.count + 1 : 1;
    _journalEvidence = (first: continues ? run.first : frame, count: count);
    if (count >= _evidenceFrames) unawaited(_proveJournaledFrames());
  }

  /// The journaled frame before [part] when both are parts of one packet the pendant had to split. The journal
  /// only keeps whole packets, but the first part looks like one, so it moves here ahead of the second.
  WalFrame? _takeBackSplitPacket(WalFrame part) {
    final first = _lastJournaled;
    _lastJournaled = null;
    final counter = first == null ? null : _packetCounterOf(first);
    if (first == null ||
        counter == null ||
        _fragmentIndexOf(part) != 1 ||
        _packetCounterOf(part) != (counter + 1) & 0xFFFF ||
        part.captureRoot != first.captureRoot ||
        part.sourceClockEpoch != first.sourceClockEpoch ||
        part.sourceFramePosition != first.sourceFramePosition! + 1 ||
        !PendantJournal.instance
            .takeBack(_currentWalOwnerUid(), first.captureRoot!, first.sourceClockEpoch!, first.sourceFramePosition!)) {
      return null;
    }
    _durableFlushGeneration[first.payload] = null;
    final run = _journalEvidence;
    if (run != null && run.first.sourceFramePosition! + run.count == part.sourceFramePosition) {
      _journalEvidence = run.count == 1 ? null : (first: run.first, count: run.count - 1);
    }
    return first;
  }

  /// [device] leaves: without this, the frames of a proof that waited for more would be read from its ring again.
  void _proveJournalOf(String device) {
    if (device == _deviceId) unawaited(_proveJournaledFrames());
  }

  /// Records the proof before it first waits, so that the end of a connection does not overtake it.
  Future<void> _proveJournaledFrames() async {
    final run = _journalEvidence;
    final device = _deviceId;
    if (run == null || device == null) return;
    _journalEvidence = null;
    final (:first, :count) = run;
    final owner = _currentWalOwnerUid();
    try {
      final evidence = PendantJournal.instance
          .evidence(owner, first.captureRoot!, first.sourceClockEpoch!, first.sourceFramePosition!, count);
      if (evidence == null) return;
      await _custody.recordDurableLiveFrames(
        device,
        first.connectionEpoch!,
        first.liveOrdinal!,
        first.liveOrdinal! + count,
        CustodyWalRef(
          fileName:
              PendantJournal.evidenceName(first.captureRoot!, first.sourceClockEpoch!, first.sourceFramePosition!),
          bytes: evidence.bytes,
          frames: count,
          liveRingId: first.liveRingId,
          liveOrdinalStart: first.liveOrdinal,
          liveOrdinalEnd: first.liveOrdinal! + count,
          ownerUid: owner,
          liveDeviceId: device,
          fileSha256: evidence.digest,
        ),
      );
      await _maybeAdvanceCustody(device, first.connectionEpoch!, first.liveRingId);
    } catch (e) {
      Logger.debug('Journal ring evidence deferred: ${e.runtimeType}'); // The pendant keeps its copy.
    }
  }

  /// Copies confirmed journal audio for playback on this phone, under the ordinary playback settings.
  void keepJournalPlayback(JournalRun run, {required int sessionGeneration}) => _keepPlaybackCopy(
        (
          ownerUid: run.source.owner,
          deviceId: run.source.device,
          codec: BleAudioCodec.opusFS320,
          startSeconds: run.startMs ~/ 1000,
          sessionGeneration: sessionGeneration,
        ),
        run.packets,
        position: run.first,
      );

  /// Takes [run] as an offline recording of its own. Its file name once the file and its index row are durable.
  Future<String?> adoptJournalRun(JournalRun run, {required int sessionGeneration}) {
    final source = run.source;
    bool current() => _isCurrent(sessionGeneration) && source.owner == _currentWalOwnerUid();
    bool sameAudio(Wal wal) =>
        wal.ownerUid == source.owner &&
        wal.captureRoot == source.captureRoot &&
        wal.sourceClockEpoch == source.clockEpoch &&
        wal.sourceFrameStart == run.first;
    return _enqueueBuffer(() async {
      if (!current()) return null;
      // A flush that failed, or a stop before the journal let go, left the row from last time.
      var wal = _wals.where(sameAudio).firstOrNull;
      if (wal == null) {
        wal = Wal(
          timerStart: run.startMs ~/ 1000,
          codec: BleAudioCodec.opusFS320,
          data: run.packets,
          storage: WalStorage.mem,
          status: WalStatus.miss,
          device: source.device,
          deviceModel: source.deviceModel ?? 'Omi',
          deviceType: DeviceType.omi,
          seconds: run.packets.length ~/ 50,
          totalFrames: run.packets.length,
          ownerUid: source.owner,
          captureRoot: source.captureRoot,
          sourceFrameStart: run.first,
          sourceClockEpoch: source.clockEpoch,
          recordingSessionId: source.recording.isEmpty ? null : source.recording,
        );
        // Named to the fraction of a second, as the ordinary copy is: a short stretch starts where it was heard.
        wal.filePath = walEvidenceRunFileName(wal, run.startMs / 1000, 0, 50);
        _wals.add(wal);
      }
      await _flush(sessionGeneration);
      if (!current() || !await hasDurableWal(wal, admittedGeneration: sessionGeneration)) return null;
      _notifyUpdated(sessionGeneration);
      return wal.custodyPath.split('/').last;
    });
  }
}

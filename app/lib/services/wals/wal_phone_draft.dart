part of 'local_wal_sync.dart';

/// Commit a bounded, explicitly approved first recording. Until the index
/// transaction succeeds neither the cloud nor on-device drains may see it.
extension PhoneDraftCustody on LocalWalSyncImpl {
  Future<bool> savePhoneDraft({
    required String recording,
    required String owner,
    required int generation,
    required DateTime started,
    required List<List<int>> frames,
    required bool localOnly,
    required bool Function() current,
  }) =>
      _enqueueBuffer(() async {
        bool valid() => _isCurrent(generation) && owner == _currentWalOwnerUid() && current();
        if (!valid() || recording.isEmpty || frames.isEmpty) return false;
        final bytes = encodeWalFrames(frames);
        if (!await ensureStorageAdmission(bytes: bytes.length, admittedGeneration: generation)) return false;
        File? reserved;
        var committed = false;
        try {
          if (!valid()) return false;
          final wal = Wal(
            codec: BleAudioCodec.opus,
            timerStart: started.millisecondsSinceEpoch ~/ 1000,
            seconds: (frames.length + 99) ~/ 100,
            totalFrames: frames.length,
            syncedFrameOffset: 0,
            device: 'phone-mic',
            deviceModel: 'Phone Microphone',
            ownerUid: owner,
            recordingSessionId: recording,
            storage: WalStorage.disk,
            status: WalStatus.miss,
            fileSha256: sha256.convert(bytes).toString(),
          );
          final name = await _uniqueStorageFileName(wal);
          final path = await Wal.getFilePath(name);
          if (path == null || !valid()) return false;
          wal.filePath = name;
          final file = File(path);
          await file.create(exclusive: true);
          reserved = file;
          await LiveWalReceipt.writeReceiptlessAudio(file, bytes);
          // Retired rows participate in index commits but are invisible to both
          // drains. Promote only once the same account's index write succeeds.
          await _saveWalsToFile(generation, prepare: () {
            if (!valid() || _wals.any((w) => w.id == wal.id)) return false;
            final prefs = SharedPreferencesUtil.rawPreferences;
            final phoneOnly = localOnly ||
                LocalSttCustody.keepsPhoneAudio ||
                OnDeviceTranscriptionController.instance.shouldKeepAudioLocal;
            wal.onDeviceOnly = phoneOnly;
            wal.capturedOnDeviceOnly = phoneOnly;
            wal.holdForUser = !phoneOnly && (prefs == null || _cloudUploadNeedsHold(prefs));
            _retiredWals.add(wal);
            return true;
          }, finish: (saved) {
            committed = saved;
            if (saved && !valid()) return;
            if (saved) _wals.add(wal);
            _retiredWals.remove(wal);
          });
          if (!committed || !valid()) return false;
          _notifyUpdated(generation);
          if (wal.holdForUser) heldRevision.value++;
          if (isAutoUploadEligible(wal)) {
            unawaited(RecordingTransferCoordinator.instance.wake(WakeTrigger.liveTailDurable));
          }
          return true;
        } finally {
          _releaseAdmission(bytes.length);
          if (!committed && reserved != null) await LiveWalReceipt.discardReceiptlessAudio(reserved);
        }
      });
}

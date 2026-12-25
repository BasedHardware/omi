part of 'local_wal_sync.dart';

/// Custody of drained pendant audio, decided once at persist time (a mode switch never rewrites
/// it). Chunks are phone-only under on-device STT, except during the short window after the user
/// confirms a manual cloud Sync, so audio that Sync drains also goes to the cloud. In memory only:
/// after a restart the window is closed, which keeps audio on the phone (the safe side).
abstract final class DrainedAudioCustody {
  static const cloudSyncWindow = Duration(minutes: 15);
  static ({DateTime until, String owner, int revision})? _approval;

  @visibleForTesting
  static DateTime Function() now = DateTime.now;

  static void confirmCloudSync() {
    final prefs = SharedPreferencesUtil();
    _approval = (until: now().add(cloudSyncWindow), owner: prefs.uid, revision: prefs.sttRevision);
  }

  static void clearApproval() => _approval = null;

  /// [recordedAt] in epoch seconds: what was recorded after the confirmation was not part of it.
  /// With another choice now, sound that [pendant] may have recorded while this phone transcribed
  /// stays phone-only too, unless a confirmed Sync named it.
  static bool phoneOnlyAtPersist({int recordedAt = 0, String? pendant}) {
    final prefs = SharedPreferencesUtil();
    final approval = _approval;
    if (!prefs.onDeviceSttSelected) {
      return pendant != null &&
          OwnProviderPeriods.keepsOnPhone(recordedAt, pendant) &&
          OwnProviderPeriods.pendantApproval(recordedAt, pendant) == null;
    }
    return approval == null ||
        approval.owner != prefs.uid ||
        approval.revision != prefs.sttRevision ||
        !now().isBefore(approval.until) ||
        recordedAt * 1000 > approval.until.subtract(cloudSyncWindow).millisecondsSinceEpoch;
  }

  @visibleForTesting
  static void debugReset() {
    clearApproval();
    now = DateTime.now;
  }
}

extension _AudioDecodeFailedLookup on LocalWalSyncImpl {
  bool _matchesDecodeFailedCandidate(
    Wal wal, {
    required String device,
    required BleAudioCodec codec,
    required int frameCount,
    required String owner,
  }) =>
      wal.status == WalStatus.uploadRejected &&
      wal.uploadRejectionReason == WalUploadRejection.audioDecodeFailed &&
      wal.uploadRejectionStatusCode == 400 &&
      wal.storage == WalStorage.disk &&
      !wal.playbackCopy &&
      wal.device == device &&
      wal.codec == codec &&
      wal.totalFrames == frameCount &&
      wal.ownerUid == owner &&
      (wal.filePath?.isNotEmpty ?? false);

  bool hasAudioDecodeFailedCandidate({
    required String device,
    required BleAudioCodec codec,
    required int frameCount,
    required int admittedGeneration,
  }) {
    if (!_isCurrent(admittedGeneration)) return false;
    final owner = _currentWalOwnerUid();
    for (final wal in _wals) {
      if (_matchesDecodeFailedCandidate(
        wal,
        device: device,
        codec: codec,
        frameCount: frameCount,
        owner: owner,
      )) {
        return true;
      }
    }
    return false;
  }

  /// Finds an active-owner disk WAL already refused as HTTP 400
  /// `audio_decode_failed` whose on-disk bytes match [payloadSha256],
  /// persisting any backfilled `fileSha256` before returning for ring custody.
  Future<Wal?> findAudioDecodeFailedWal({
    required String device,
    required BleAudioCodec codec,
    required int frameCount,
    required String payloadSha256,
    required int byteLength,
    required int admittedGeneration,
  }) async {
    if (!_isCurrent(admittedGeneration)) return null;
    final owner = _currentWalOwnerUid();
    final candidates = [
      for (final wal in _wals)
        if (_matchesDecodeFailedCandidate(
              wal,
              device: device,
              codec: codec,
              frameCount: frameCount,
              owner: owner,
            ) &&
            (wal.fileSha256 == null || wal.fileSha256 == payloadSha256))
          wal,
    ];
    for (final wal in candidates) {
      final path = await Wal.getFilePath(wal.filePath);
      if (!_isCurrent(admittedGeneration)) return null;
      if (!_activeWals.containsIdentity(wal) || wal.ownerUid != owner || path == null) continue;
      final file = File(path);
      try {
        if (!await file.exists() || await file.length() != byteLength) continue;
        final existingDigest = wal.fileSha256 ?? (await sha256.bind(file.openRead()).first).toString();
        if (!_isCurrent(admittedGeneration) || !_activeWals.containsIdentity(wal) || wal.ownerUid != owner) {
          return null;
        }
        if (existingDigest == payloadSha256) {
          final needsPersist = wal.fileSha256 == null || !_confirmedDurableWalKeys.contains(_durableKey(wal));
          wal.fileSha256 ??= existingDigest;
          if (needsPersist &&
              (!await _saveWalsToFile(admittedGeneration) ||
                  !_isCurrent(admittedGeneration) ||
                  !_activeWals.containsIdentity(wal) ||
                  wal.ownerUid != owner)) {
            return null;
          }
          return wal;
        }
      } catch (_) {
        continue;
      }
    }
    return null;
  }
}

bool isRingMarkerName(String name) => name.startsWith('custody_empty_') && name.endsWith('.ring-empty');

/// Whether a ring marker file belongs to one of [owners]. Matches the encoded field, not
/// parsed JSON: the owner is written before the raw bytes, so a file cut short by a crash
/// still names the owner of any bytes it holds. Quotes in other values are escaped, so
/// none of them can look like this field.
bool ringMarkerNamesOwner(List<int> bytes, Set<String> owners) {
  final text = utf8.decode(bytes, allowMalformed: true);
  return owners.any((owner) => text.contains('"owner":${jsonEncode(owner)}'));
}

/// All device drains use this transaction: admission, identical length-prefixed
/// bytes, flushed file, indexed WAL, then proof of durability before device ACK.
/// Naming callbacks preserve the producer's existing collision sequence.
/// New default collision names keep the capture timestamp as the last token,
/// which is the server's filename wire contract. Existing files are untouched.
extension DeviceChunkPersistence on LocalWalSync {
  /// [raw] holds, by sequence, the bytes of records in the range that do not
  /// decode. The marker is then their only copy once the pendant frees them, so
  /// the file is read back first. It never gets the audio proof cleanup asks for.
  Future<Wal> persistEmptyRingRecords(
      {required Wal source,
      required int ringId,
      required int start,
      required int end,
      required int admittedGeneration,
      Map<int, Uint8List> raw = const {}}) async {
    if (end <= start) throw StateError('empty marker interval');
    final owner = SharedPreferencesUtil().uid;
    if (owner.isEmpty || sessionGeneration != admittedGeneration) {
      throw StateError('empty marker has no current owner');
    }
    final data = utf8.encode(jsonEncode({
      'kind': 'empty_ring_records_v1',
      'device': source.device,
      'ring': ringId,
      'start': start,
      'end': end,
      'owner': owner, // Before the raw bytes: see [ringMarkerNamesOwner].
      if (raw.isNotEmpty) 'raw': {for (final MapEntry(:key, :value) in raw.entries) '$key': base64Encode(value)},
    }));
    if (!await ensureStorageAdmission(bytes: data.length, admittedGeneration: admittedGeneration)) {
      throw StateError('empty marker storage refused');
    }
    final dir = await getApplicationDocumentsDirectory();
    // Named by content, a raw record saved again after a crash replaces its own file.
    final name = 'custody_empty_${raw.isEmpty ? const Uuid().v4() : sha256.convert(data)}.ring-empty';
    try {
      final file = File('${dir.path}/$name');
      await file.writeAsBytes(data, flush: true);
      if (raw.isNotEmpty && !listEquals(await file.readAsBytes(), data)) {
        throw StateError('raw ring record did not read back');
      }
      final marker = Wal(
          codec: source.codec,
          timerStart: source.timerStart,
          seconds: 0,
          totalFrames: 0,
          filePath: name,
          storage: WalStorage.disk,
          status: WalStatus.synced,
          ownerUid: owner,
          device: source.device,
          downloadRingId: ringId,
          downloadSeqStart: start,
          downloadSeqEnd: end,
          ringPosition:
              WalSourcePositions.enabled ? WalRingPosition(ringId, start, 0, List.filled(end - start, 0)) : null,
          downloadFileBytes: data.length,
          fileSha256: sha256.convert(data).toString());
      await addExternalWal(marker, admittedGeneration: admittedGeneration);
      if (!await hasDurableWal(marker, admittedGeneration: admittedGeneration)) {
        throw StateError('empty marker index not durable');
      }
      return marker;
    } catch (_) {
      releaseStorageAdmission(data.length);
      rethrow;
    }
  }

  Future<Wal> persistDeviceChunk({
    required Wal source,
    required Iterable<List<int>> frames,
    required int timerStart,
    required int admittedGeneration,
    required int Function() nextCollisionSequence,
    String? clockRun,
    String Function()? fileName,
    BleAudioCodec? codec,
    int? seconds,
    int? channel,
    int? sampleRate,
    String? deviceModel,
    WalStorage originalStorage = WalStorage.sdcard,
    int? downloadRingId,
    int? downloadSeqStart,
    int? downloadSeqEnd,
    List<int>? recordFrameCounts,
    String? recordingSessionId,
    // Phone-only custody for audio the on-device runner transcribes. Both fields are stamped so
    // repairLegacyImportedCustody keeps the flag and no upload path ever selects the chunk.
    bool phoneOnly = false,
    // Legacy windowed ring chunks carry no ring id but need a file digest so a
    // content receipt can be validated (legacy_ring_receipts.dart).
    bool stampFileDigest = false,
    // LittleFS prepares its restart proof after the file flush and before the index commit.
    Future<void> Function(Wal)? beforeRegistration,
  }) async {
    phoneOnly = phoneOnly ||
        OwnProviderHold.onPendant(source) &&
            DrainedAudioCustody.phoneOnlyAtPersist(recordedAt: timerStart, pendant: source.device);
    final frameCount = frames.length;
    if (frameCount == 0) throw StateError('refusing to persist an empty chunk');
    final data = encodeWalFrames(frames);
    final effectiveCodec = codec ?? source.codec;
    final self = this;
    final hasDecodeCandidate = self is LocalWalSyncImpl &&
        self.hasAudioDecodeFailedCandidate(
          device: source.device,
          codec: effectiveCodec,
          frameCount: frameCount,
          admittedGeneration: admittedGeneration,
        );
    final payloadSha256 =
        (downloadRingId != null || stampFileDigest || hasDecodeCandidate) ? sha256.convert(data).toString() : null;
    final refused = hasDecodeCandidate
        ? await self.findAudioDecodeFailedWal(
            device: source.device,
            codec: effectiveCodec,
            frameCount: frameCount,
            payloadSha256: payloadSha256!,
            byteLength: data.length,
            admittedGeneration: admittedGeneration,
          )
        : null;
    if (refused != null) {
      DebugLogManager.logEvent('pendant_chunk_decode_refused_skipped', {
        'bytes': data.length,
        'frames': frames.length,
      });
      return refused;
    }
    if (!await ensureStorageAdmission(bytes: data.length, admittedGeneration: admittedGeneration)) {
      throw StateError('storage admission refused (cap/disk reserve)');
    }
    try {
      final dir = await getApplicationDocumentsDirectory();
      var name = fileName?.call() ?? source.getFileNameByTimeStarts(timerStart, clockRun: clockRun) as String;
      if (fileName != null) {
        while (await File('${dir.path}/$name').exists()) {
          name = fileName();
        }
      } else if (await File('${dir.path}/$name').exists()) {
        final dot = name.lastIndexOf('.');
        final stem = dot > 0 ? name.substring(0, dot) : name;
        final ext = dot > 0 ? name.substring(dot) : '';
        final timestampSeparator = stem.lastIndexOf('_');
        final prefix = stem.substring(0, timestampSeparator);
        final timestamp = stem.substring(timestampSeparator + 1);
        do {
          final nonce = nextCollisionSequence();
          name = const bool.fromEnvironment('OMI_DEVICE_COLLISION_TIMESTAMP_LAST_OFF')
              ? '${stem}_u$nonce$ext'
              : '${deviceClockCollisionPrefix(prefix, nonce)}_$timestamp$ext';
        } while (await File('${dir.path}/$name').exists());
      }
      await File('${dir.path}/$name').writeAsBytes(data, flush: true);
      PhoneWorkCounters.walWritten += data.length;
      final fps = source.codec.getFramesPerSecond();
      final effectiveSeconds = seconds ?? (fps > 0 ? frameCount ~/ fps : 0);
      final wal = Wal(
          codec: codec ?? source.codec,
          channel: channel ?? source.channel,
          sampleRate: sampleRate ?? source.sampleRate,
          timerStart: timerStart,
          filePath: name,
          storage: WalStorage.disk,
          status: WalStatus.miss,
          device: source.device,
          deviceModel: deviceModel ?? source.deviceModel,
          seconds: effectiveSeconds,
          totalFrames: frameCount,
          originalStorage: originalStorage,
          recordingSessionId: recordingSessionId,
          downloadRingId: downloadRingId,
          downloadSeqStart: downloadSeqStart,
          downloadSeqEnd: downloadSeqEnd,
          ringPosition: downloadRingId != null && recordFrameCounts != null && WalSourcePositions.enabled
              ? WalRingPosition(downloadRingId, downloadSeqStart!, 0, recordFrameCounts)
              : null,
          downloadFileBytes: downloadRingId != null ? data.length : null,
          fileSha256: downloadRingId != null || stampFileDigest ? payloadSha256 : null,
          clockRun: clockRun,
          // A repaired copy keeps the mark and the approval of its original.
          ownProviderAt:
              source.ownProviderAt ?? OwnProviderPeriods.stamp(timerStart, effectiveSeconds, pendant: source.device),
          syncApproval: source.syncApproval ?? OwnProviderPeriods.pendantApproval(timerStart, source.device),
          onDeviceOnly: phoneOnly,
          capturedOnDeviceOnly: phoneOnly ? true : null);
      if (beforeRegistration != null) await beforeRegistration(wal);
      await addExternalWal(wal, admittedGeneration: admittedGeneration);
      if (!await hasDurableWal(wal, admittedGeneration: admittedGeneration)) {
        throw StateError('WAL not durable after registration');
      }
      return wal;
    } catch (_) {
      releaseStorageAdmission(data.length);
      rethrow;
    }
  }
}

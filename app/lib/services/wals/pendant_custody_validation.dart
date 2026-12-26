part of 'pendant_ring_custody.dart';

// Custody proof validation against the durable WAL index. Proofs read the shared, revision-fenced
// CustodyIndex instead of re-decoding wals.json per proof; a proof that overlaps an index write fails
// closed. OMI_CUSTODY_INDEX_LOOKUP_ENABLED=false restores the per-call index load.
const _lookupEnabled = bool.fromEnvironment('OMI_CUSTODY_INDEX_LOOKUP_ENABLED', defaultValue: true);
@visibleForTesting
bool? custodyLookupOverride;
bool get _useCustodyLookup => custodyLookupOverride ?? _lookupEnabled;

Future<bool> _validateSnapshot(CustodyWalRef ref, CustodyIndexRow? row, int revision,
        {Future<String> Function(File)? fileDigest}) async =>
    revision == WalFileManager.indexRevision &&
    await _validateIndexedWal(ref, row, fileDigest: fileDigest) &&
    revision == WalFileManager.indexRevision;

Future<Iterable<CustodyIndexRow>> _recoveryRows() async {
  if (_useCustodyLookup) return (await WalFileManager.loadCustodyIndex()).index.rows;
  return WalFileManager.loadIndexedWals();
}

/// The packets of the offline recording that took journal frames over, while it is still a copy that counts.
Future<List<List<int>>?> _adoptedPackets(String owner, String name) async {
  final row = (await WalFileManager.loadCustodyIndex()).index.first(name);
  if (row == null || row.ownerUid != owner || row.storage != WalStorage.disk || row.status == WalStatus.corrupted) {
    return null;
  }
  final path = await Wal.getFilePath(name);
  return path == null ? null : readLengthPrefixedFrames(File(path).openRead()).toList();
}

/// The pendant journal's rows prove a live range as a file does: same account, count and bytes, read again now.
Future<bool> _validateJournaled(CustodyWalRef ref) async {
  final owner = ref.ownerUid;
  if (owner == null || owner.isEmpty || SharedPreferencesUtil().uid != owner) return false;
  final held = await PendantJournal.instance
      .evidenceNamed(owner, ref.fileName, ref.frames, (file) => _adoptedPackets(owner, file));
  return held != null &&
      held.bytes == ref.bytes &&
      held.digest == ref.fileSha256 &&
      SharedPreferencesUtil().uid == owner;
}

Future<bool> walFileManagerCustodyValidator(CustodyWalRef ref) async {
  try {
    if (_useCustodyLookup) {
      final snapshot = await WalFileManager.loadCustodyIndex();
      return _validateSnapshot(ref, snapshot.index.first(ref.fileName), snapshot.revision);
    }
    Wal? indexed;
    for (final wal in await WalFileManager.loadIndexedWals()) {
      final name = (wal.filePath ?? wal.getFileName()).split('/').last;
      if (name == ref.fileName) {
        indexed = wal;
        break;
      }
    }
    return _validateIndexedWal(ref, indexed);
  } catch (_) {
    return false;
  }
}

Future<bool> _validateIndexedWal(CustodyWalRef ref, CustodyIndexRow? indexed,
    {Future<String> Function(File)? fileDigest}) async {
  try {
    if (PendantJournal.isEvidence(ref.fileName)) return await _validateJournaled(ref);
    if (indexed == null || indexed.status == WalStatus.corrupted) return false;
    if (ref.ownerUid == null ||
        ref.ownerUid!.isEmpty ||
        ref.ownerUid == 'legacy' ||
        indexed.ownerUid != ref.ownerUid ||
        SharedPreferencesUtil().uid != ref.ownerUid) {
      return false;
    }
    if (ref.fileSha256 == null ||
        !RegExp(r'^[a-f0-9]{64}$').hasMatch(ref.fileSha256!) ||
        indexed.fileSha256 != ref.fileSha256) {
      return false;
    }
    if (ref.downloadRingId == null && ref.liveRingId == null) return false;
    if (ref.liveRingId != null &&
        (ref.liveDeviceId == null ||
            ref.liveDeviceId!.isEmpty ||
            indexed.liveDeviceId != ref.liveDeviceId ||
            (ref.batchLiveSession == null && indexed.device != ref.liveDeviceId) ||
            ref.liveOrdinalStart == null ||
            ref.liveOrdinalEnd == null ||
            ref.liveOrdinalEnd! <= ref.liveOrdinalStart!)) {
      return false;
    }
    if (indexed.storage != WalStorage.disk || indexed.totalFrames != ref.frames) return false;
    if (ref.ownerUid != null && (indexed.ownerUid != ref.ownerUid || SharedPreferencesUtil().uid != ref.ownerUid)) {
      return false;
    }
    if (ref.downloadRingId != null) {
      if (!ringDrainRecoveryEnabled ||
          ref.ownerUid == null ||
          ref.ownerUid!.isEmpty ||
          ref.downloadDeviceId == null ||
          ref.downloadDeviceId!.isEmpty ||
          ref.downloadSeqStart == null ||
          ref.downloadSeqEnd == null ||
          ref.downloadSeqEnd! <= ref.downloadSeqStart! ||
          indexed.device != ref.downloadDeviceId) {
        return false;
      }
      final exactDownloadMatch = indexed.downloadFileBytes == ref.bytes &&
          indexed.downloadRingId == ref.downloadRingId &&
          indexed.downloadSeqStart == ref.downloadSeqStart &&
          indexed.downloadSeqEnd == ref.downloadSeqEnd;
      // Skipping duplicate HTTP 400 audio_decode_failed pendant chunks reuses the existing refused
      // disk WAL (including legacy, SD, live, or previous-ring rows), so byte/hash custody proves
      // retention without writing a duplicate file; healthy/other WALs require exact ring+seq match.
      final matchedDecodeRefusal = ref.frames > 0 &&
          indexed.status == WalStatus.uploadRejected &&
          indexed.uploadRejectionReason == WalUploadRejection.audioDecodeFailed &&
          indexed.uploadRejectionStatusCode == 400 &&
          !indexed.playbackCopy &&
          (indexed.downloadFileBytes == null || indexed.downloadFileBytes == ref.bytes);
      if (!exactDownloadMatch && !matchedDecodeRefusal) {
        return false;
      }
    }
    if (ref.batchLiveSession != null &&
        (!batchRingProofEnabled ||
            indexed.batchLiveSession != ref.batchLiveSession ||
            indexed.liveDeviceId != ref.liveDeviceId ||
            ref.ownerUid == null ||
            ref.ownerUid!.isEmpty ||
            indexed.ownerUid != ref.ownerUid ||
            SharedPreferencesUtil().uid != ref.ownerUid)) {
      return false;
    }
    if (ref.liveRingId != null && indexed.liveRingId != ref.liveRingId) return false;
    if (ref.liveOrdinalStart != null && indexed.liveOrdinalStart != ref.liveOrdinalStart) return false;
    if (ref.liveOrdinalEnd != null && indexed.liveOrdinalEnd != ref.liveOrdinalEnd) return false;
    final path = await Wal.getFilePath(ref.fileName);
    if (path == null) return false;
    final file = File(path);
    if (!await file.exists()) return false;
    final matches = (await file.length()) == ref.bytes;
    if (!matches ||
        (await (fileDigest?.call(file) ?? sha256.bind(file.openRead()).first.then((hash) => hash.toString()))) !=
            ref.fileSha256) {
      return false;
    }
    // Zero-frame proof is an explicit durable index row + canonical marker,
    // never the vacuous truth of an empty list of audio WALs.
    if (ref.frames == 0) {
      if (ref.downloadRingId == null || !ref.fileName.endsWith('.ring-empty')) return false;
      final marker = jsonDecode(await file.readAsString());
      if (marker is! Map ||
          marker['kind'] != 'empty_ring_records_v1' ||
          marker['device'] != ref.downloadDeviceId ||
          marker['ring'] != ref.downloadRingId ||
          marker['start'] != ref.downloadSeqStart ||
          marker['end'] != ref.downloadSeqEnd ||
          marker['owner'] != ref.ownerUid) {
        return false;
      }
    }
    return SharedPreferencesUtil().uid == ref.ownerUid;
  } catch (e) {
    Logger.debug('PendantRingCustody: WAL validation failed for ${ref.fileName}: $e');
    return false;
  }
}

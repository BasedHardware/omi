import 'wal.dart';

// Compact, read-only projection of the durable WAL index for pendant custody proofs: only the
// fields `_validateIndexedWal` reads, keyed by file name. Built once per WalFileManager.indexRevision
// (or published by the index worker for exactly the bytes it wrote); never used to mutate the index.
abstract interface class CustodyIndexRow {
  factory CustodyIndexRow.project(Wal wal) = _ProjectedRow;
  WalStatus get status;
  String? get ownerUid;
  String? get fileSha256;
  String? get liveDeviceId;
  String? get batchLiveSession;
  String get device;
  WalStorage get storage;
  int get totalFrames;
  int get storageTotalBytes;
  int? get downloadFileBytes;
  int? get downloadRingId;
  int? get downloadSeqStart;
  int? get downloadSeqEnd;
  int? get liveRingId;
  int? get liveOrdinalStart;
  int? get liveOrdinalEnd;
  String get custodyPath;
}

final class _ProjectedRow implements CustodyIndexRow {
  @override
  final WalStatus status;
  @override
  final String? ownerUid;
  @override
  final String? fileSha256;
  @override
  final String? liveDeviceId;
  @override
  final String? batchLiveSession;
  @override
  final String device;
  @override
  final WalStorage storage;
  @override
  final int totalFrames;
  @override
  final int storageTotalBytes;
  @override
  final int? downloadFileBytes;
  @override
  final int? downloadRingId;
  @override
  final int? downloadSeqStart;
  @override
  final int? downloadSeqEnd;
  @override
  final int? liveRingId;
  @override
  final int? liveOrdinalStart;
  @override
  final int? liveOrdinalEnd;
  @override
  final String custodyPath;

  _ProjectedRow(Wal wal)
      : status = wal.status,
        ownerUid = wal.ownerUid,
        fileSha256 = wal.fileSha256,
        liveDeviceId = wal.liveDeviceId,
        batchLiveSession = wal.batchLiveSession,
        device = wal.device,
        storage = wal.storage,
        totalFrames = wal.totalFrames,
        storageTotalBytes = wal.storageTotalBytes,
        downloadFileBytes = wal.downloadFileBytes,
        downloadRingId = wal.downloadRingId,
        downloadSeqStart = wal.downloadSeqStart,
        downloadSeqEnd = wal.downloadSeqEnd,
        liveRingId = wal.liveRingId,
        liveOrdinalStart = wal.liveOrdinalStart,
        liveOrdinalEnd = wal.liveOrdinalEnd,
        custodyPath = wal.custodyPath;
}

final class CustodyIndex {
  final _rows = <CustodyIndexRow>[];
  final _last = <String, CustodyIndexRow>{};
  final _firstDuplicate = <String, CustodyIndexRow>{};
  Iterable<CustodyIndexRow> get rows sync* {
    yield* _rows;
  }

  CustodyIndexRow? first(String name) => _firstDuplicate[name] ?? _last[name];
  CustodyIndexRow? last(String name) => _last[name];

  CustodyIndex(List<Wal> source) : this.fromRows(source.map(CustodyIndexRow.project));

  CustodyIndex.fromRows(Iterable<CustodyIndexRow> rows) {
    for (final row in rows) {
      final path = row.custodyPath;
      final slash = path.lastIndexOf('/');
      final name = slash < 0 ? path : path.substring(slash + 1);
      final previous = _last[name];
      if (previous != null) _firstDuplicate.putIfAbsent(name, () => previous);
      _last[name] = row;
      _rows.add(row);
    }
  }
}

// Cold WAL history (SCA-6336 PR 2). While wal_index.sqlite is the index, the UI
// isolate holds only the working set: every resident row (anything still in
// custody or waiting on the user) plus the newest terminal rows. Older terminal
// rows ("cold" history) stay in SQLite and are read through these queries, run
// on the read-only SQLite worker (WalFileManager) so they never delay a commit. See CUSTODY.md, "Working set".
import 'package:omi/services/wals/wal.dart';
import 'wal_history_summary.dart';
import 'package:omi/services/wals/wal_sqlite_index.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart';
import 'package:omi/utils/wal_index_row.dart';

/// Terminal rows kept warm at load, newest first; older terminal rows stay cold.
const walWarmTerminalRows = 200;

/// Rows per Offline Sync history page.
const walColdHistoryPageSize = 100;

/// The durable row identity of a live [wal], as [WalSqliteStore.rowKey] keys its JSON.
/// Kept on the row and rebuilt only when an identity field changes; loads and cold
/// reads build it on the SQLite worker, so the UI isolate encodes only changed rows.
String walRowKey(Wal wal) {
  final fields = (wal.ownerUid, wal.filePath, wal.device, wal.timerStart, wal.codec, wal.fileNum, wal.storageOffset);
  final memo = wal.rowKeyMemo;
  if (memo is (Object, String) && memo.$1 == fields) return memo.$2;
  walRowKeyEncodes++;
  final key = WalSqliteStore.rowKey({
    'owner_uid': wal.ownerUid,
    'file_path': wal.filePath,
    'device': wal.device,
    'timer_start': wal.timerStart,
    'codec': wal.codec.toString(),
    'file_num': wal.fileNum,
    'storage_offset': wal.storageOffset,
  });
  wal.rowKeyMemo = (fields, key);
  return key;
}

/// Keys [walRowKey] built in this isolate (tests: encodes per read are O(changes), not O(rows)).
int walRowKeyEncodes = 0;

/// Keyset cursor of a cold history page: the last row's start and key.
typedef WalColdCursor = ({int timerStart, String rowKey});

/// One filter over cold rows. Every field narrows; null fields match all.
/// Sendable to a background isolate (plain values only).
class WalColdQuery {
  const WalColdQuery({
    this.owners,
    this.walId,
    this.rowKey,
    this.filePaths,
    this.statuses,
    this.storage,
    this.syncedAtMax,
    this.syncedOnly = false,
    this.conversationId,
    this.overlap,
    this.unstampedOverlapOnly = false,
    this.after,
    this.limit,
  });

  /// Null: any owner. A null entry matches unstamped rows.
  final List<String?>? owners;
  final String? walId;

  /// The stored row with this key ([walRowKey]).
  final String? rowKey;

  /// Rows naming exactly one of these file paths.
  final List<String>? filePaths;
  final List<String>? statuses;
  final String? storage;

  /// Confirmed rows (synced_at > 0), at or before this second when set.
  final int? syncedAtMax;
  final bool syncedOnly;

  /// Stamped with this conversation, or (with [overlap]) overlapping its window.
  final String? conversationId;
  final ({int start, int end})? overlap;

  /// Playback admits time matches only for unstamped rows. On-device
  /// conversation results are always resident (WalSqliteStore.residentRow).
  final bool unstampedOverlapOnly;

  final WalColdCursor? after;
  final int? limit;

  (String, List<Object?>) sql() {
    final clauses = <String>[];
    final args = <Object?>[];
    final owners = this.owners;
    if (owners != null) {
      final named = owners.whereType<String>().toSet().toList();
      final terms = <String>[
        if (owners.contains(null)) 'owner_uid IS NULL',
        if (named.isNotEmpty) 'owner_uid IN (${List.filled(named.length, '?').join(',')})',
      ];
      args.addAll(named);
      clauses.add(terms.isEmpty ? '0' : terms.join(' OR '));
    }
    if (walId != null) {
      clauses.add('wal_id = ?');
      args.add(walId);
    }
    if (rowKey != null) {
      clauses.add('row_key = ?');
      args.add(rowKey);
    }
    final filePaths = this.filePaths;
    if (filePaths != null) {
      clauses.add(filePaths.isEmpty ? '0' : 'file_path IN (${List.filled(filePaths.length, '?').join(',')})');
      args.addAll(filePaths);
    }
    final statuses = this.statuses;
    if (statuses != null) {
      clauses.add(statuses.isEmpty ? '0' : 'status IN (${List.filled(statuses.length, '?').join(',')})');
      args.addAll(statuses);
    }
    if (storage != null) {
      clauses.add('storage = ?');
      args.add(storage);
    }
    if (syncedOnly || syncedAtMax != null) clauses.add('synced_at > 0');
    if (syncedAtMax != null) {
      clauses.add('synced_at <= ?');
      args.add(syncedAtMax);
    }
    final overlap = this.overlap;
    if (conversationId != null || overlap != null) {
      final terms = <String>[];
      if (conversationId != null) {
        terms.add('conversation_id = ?');
        args.add(conversationId);
      }
      if (overlap != null) {
        final guard = unstampedOverlapOnly ? 'conversation_id IS NULL AND ' : '';
        terms.add('(${guard}timer_start < ? AND timer_start + seconds > ?)');
        args.addAll([overlap.end, overlap.start]);
      }
      clauses.add(terms.join(' OR '));
    }
    final after = this.after;
    if (after != null) {
      clauses.add('(timer_start < ? OR (timer_start = ? AND row_key < ?))');
      args.addAll([after.timerStart, after.timerStart, after.rowKey]);
    }
    return (clauses.map((c) => '($c)').join(' AND '), args);
  }
}

/// A cold read: the decoded rows with their keys (newest first), how many rows
/// the query scanned before excluded and undecodable rows were dropped, and the
/// last scanned row's cursor, so a pager knows a short page still has more.
typedef WalColdRead = ({List<(String, Wal)> rows, int scanned, WalColdCursor? last});

/// Runs [query] against the store at [path]. Rows whose key is in [exclude]
/// (rows the ledger already holds) are left out in SQL, and so are ownerless rows after a
/// sign-out stamp failed or is still pending ([dropOwnerless]): such a row may be another
/// account's, so no account lists it. Native batch receipts stay visible: they are
/// never admitted without an owner, and native intake resolves theirs.
WalColdRead walColdRowsSync(String path, int coldBefore, WalColdQuery query, Iterable<String> exclude,
    {bool dropOwnerless = false}) {
  final (where, args) = query.sql();
  return walColdRowsWhereSync(path, coldBefore, where, args, query.limit, exclude, dropOwnerless: dropOwnerless);
}

/// [walColdRowsSync] for a query already turned into SQL ([WalColdQuery.sql]),
/// as the SQLite worker receives it: plain strings and values only.
WalColdRead walColdRowsWhereSync(
        String path, int coldBefore, String where, List<Object?> args, int? limit, Iterable<String> exclude,
        {bool dropOwnerless = false}) =>
    withWalSqliteStore(path, (store) {
      final raw =
          store.snapshot(() => store.coldRows(coldBefore, where: where, args: args, limit: limit, exclude: exclude));
      final rows = <(String, Wal)>[];
      for (final (:key, timerStart: _, :row) in raw) {
        if (row == null) continue;
        final wal = decodeColdRow(row, dropOwnerless: dropOwnerless);
        if (wal == null) continue;
        walRowKey(wal);
        rows.add((key, wal));
      }
      final last = raw.isEmpty ? null : (timerStart: raw.last.timerStart, rowKey: raw.last.key);
      return (rows: rows, scanned: raw.length, last: last);
    });

Wal? decodeColdRow(Map<String, dynamic> row, {required bool dropOwnerless}) {
  if (dropOwnerless &&
      row['owner_uid'] == null &&
      !'${row['file_path']}'.split('/').last.startsWith('audio_omibatch')) {
    return null;
  }
  try {
    return decodeWalIndexRow(row);
  } catch (_) {
    // As at load, an unreadable row stays stored.
    return null;
  }
}

/// Unresolved native receipts are invisible until intake establishes ownership.
bool walNeedsBatchOwner(Wal wal) =>
    (wal.ownerUid == null || wal.ownerUid!.isEmpty || wal.ownerUid == 'legacy') &&
    (wal.filePath?.split('/').last.startsWith('audio_omibatch') ?? false);

/// Detached rows in a read-only snapshot. Mutations re-resolve their durable keys.
class WalColdPage {
  WalColdPage(Iterable<Wal> rows, {required this.next}) : rows = List.unmodifiable(rows);
  final List<Wal> rows;

  /// Null when this was the last page.
  final WalColdCursor? next;
}

/// The cold history a ledger can page and summarise (implemented by the phone
/// ledger while wal_index.sqlite holds rows outside its working set).
abstract interface class WalColdHistory {
  /// True while some terminal rows of this session live only in SQLite.
  bool get hasColdHistory;

  /// Changes whenever the set of cold rows changes (a row read in, evicted,
  /// re-admitted or deleted), so loaded pages and summaries can be dropped.
  int get coldHistoryRevision;

  /// The next page of this session's cold rows, newest first.
  Future<WalColdPage> coldHistoryPage({WalColdCursor? after, int limit = walColdHistoryPageSize});

  /// Grouped totals over every cold row of this session.
  Future<ColdHistorySummary> coldHistorySummary();
}

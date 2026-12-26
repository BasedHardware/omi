part of 'wal_file_manager.dart';

/// Read-only views share the same owner-stamp fence and SQL exclusions as
/// hydration. Never send the ledger or the conversation to the reader.
abstract final class WalHistoryReader {
  /// `[coldBefore, where, args, limit, exclude, dropOwnerless]`: the query as SQL text and values, and
  /// the ledger's own row keys as a list, which the worker's SQL skips without decoding. Ownerless rows
  /// drop while a sign-out stamp failed in this process or is still pending ([pendingOwnerStamp]).
  static List<Object?> arguments(int before, WalColdQuery query, Set<String> exclude) {
    final (where, args) = query.sql();
    final dropOwnerless = WalFileManager._ownerStampFailed || WalFileManager.pendingOwnerStamp.isNotEmpty;
    return [before, where, args, query.limit, exclude.toList(), dropOwnerless];
  }

  static Future<WalColdPage?> page(WalColdQuery query, Set<String> exclude) =>
      _read(WalSqliteOp.coldPage, query, exclude, const []);

  /// Rows naming one of [skipFiles] are left out.
  static Future<ColdHistorySummary?> totals(WalColdQuery query, Set<String> exclude, Set<String> skipFiles) =>
      _read(WalSqliteOp.coldTotals, query, exclude, [skipFiles.toList(), walStorageFoldsCase]);

  static Future<WalColdPage?> playback(WalColdQuery query, Set<String> exclude, ({double start, double end}) window) =>
      _read(WalSqliteOp.coldPlayback, query, exclude,
          [query.owners!.single, query.conversationId, window.start, window.end]);

  static Future<T?> _read<T>(WalSqliteOp op, WalColdQuery query, Set<String> exclude, List<Object?> extra) async {
    await WalFileManager._ownerStamp;
    WalFileManager.coldReadsForTesting++;
    final path = WalFileManager._sqlitePath, before = WalFileManager._coldBefore;
    if (path == null || before == null) return null;
    return WalFileManager._sqliteIsolate<T>(op, path, [...arguments(before, query, exclude), ...extra]);
  }
}

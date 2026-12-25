// Reconciles pending recording edits with a durable index owned by another
// writer. Conflicting fields and ambiguous identities fail before admission.
import 'dart:io';

import 'package:collection/collection.dart';

typedef WalIndexRows = Map<int, Map<String, dynamic>>;

Object _identity(Map<String, dynamic> row) {
  final path = row['file_path'];
  if (path is String && path.isNotEmpty) return (row['owner_uid'], path);
  return (row['owner_uid'], row['device'], row['timer_start'], row['codec'], row['file_num'], row['storage_offset']);
}

/// Constructed only after another writer changes the durable namespace. Keep
/// identity lookup incremental so a single contended save does not turn every
/// subsequent journal append into a history scan.
class WalIndexRebaser {
  WalIndexRebaser(WalIndexRows rows) {
    for (final entry in rows.entries) {
      _add(entry.key, entry.value);
      if (entry.key >= _next) _next = entry.key + 1;
    }
  }
  final _tokens = <Object, int>{};
  final _duplicates = <Object, Set<int>>{};
  int _next = 0;

  void _add(int token, Map<String, dynamic> row) {
    final key = _identity(row);
    final existing = _tokens[key];
    if (existing != null && existing != token) {
      (_duplicates[key] ??= {existing}).add(token);
    } else {
      _tokens[key] = token;
    }
  }

  void _remove(int token, Map<String, dynamic> row) {
    final key = _identity(row);
    final duplicates = _duplicates[key];
    if (duplicates == null) {
      _tokens.remove(key);
    } else {
      duplicates.remove(token);
      _tokens[key] = duplicates.first;
      if (duplicates.length == 1) _duplicates.remove(key);
    }
  }

  /// Applies only fields changed since the originating ledger's read. Validate
  /// the entire delta before changing either the lookup or any durable row.
  ({WalIndexRows changed, List<int> removed}) rebase(
      WalIndexRows durable, WalIndexRows incoming, List<int> removed, Map<int, Map<String, dynamic>?> original) {
    const equal = DeepCollectionEquality();
    var next = _next;
    final claimed = <Object>{};
    final updates = <int, Map<String, dynamic>>{};
    final deletes = <int>[];
    for (final local in {...removed, ...incoming.keys}) {
      final before = original[local], after = incoming[local];
      if (before == null && after == null) continue;
      final key = _identity(before ?? after!);
      if (!claimed.add(key) || _duplicates.containsKey(key)) {
        throw const FileSystemException('ambiguous WAL recording identity');
      }
      final token = _tokens[key];
      if (after != null) {
        final dest = _identity(after);
        if (dest != key && (_tokens.containsKey(dest) || !claimed.add(dest))) {
          throw const FileSystemException('WAL recording identity already exists');
        }
      }
      if (token == null) {
        if (before != null && after != null) throw const FileSystemException('WAL recording changed or was removed');
        if (after != null) updates[next++] = after;
        continue;
      }
      final current = durable[token]!;
      if (after == null) {
        if (!equal.equals(before, current)) throw const FileSystemException('WAL recording changed before removal');
        deletes.add(token);
      } else if (before == null) {
        if (!equal.equals(after, current)) throw const FileSystemException('WAL recording identity already exists');
      } else {
        final merged = {...current};
        for (final field in {...before.keys, ...after.keys}) {
          if (equal.equals(before[field], after[field]) && before.containsKey(field) == after.containsKey(field)) {
            continue;
          }
          final matchesBefore =
              current.containsKey(field) == before.containsKey(field) && equal.equals(current[field], before[field]);
          final matchesAfter =
              current.containsKey(field) == after.containsKey(field) && equal.equals(current[field], after[field]);
          if (!matchesBefore && !matchesAfter) {
            throw FileSystemException('concurrent WAL field update: $field');
          }
          if (after.containsKey(field)) {
            merged[field] = after[field];
          } else {
            merged.remove(field);
          }
        }
        updates[token] = merged;
      }
    }
    for (final token in deletes) {
      _remove(token, durable[token]!);
    }
    for (final entry in updates.entries) {
      final old = durable[entry.key];
      if (old != null) _remove(entry.key, old);
      _add(entry.key, entry.value);
    }
    _next = next;
    return (changed: updates, removed: deletes);
  }
}

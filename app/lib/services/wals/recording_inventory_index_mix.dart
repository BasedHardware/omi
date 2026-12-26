// Counts-only mix of the main WAL index: which row classes hold its rows and encoded bytes, and
// how many exact copies of old synced history it carries. Read-only; nothing here selects or removes a row.
part of 'recording_inventory.dart';

/// Synced history younger than this (by confirmation or capture time) is never counted as compactable.
const indexMixHistorySeconds = 30 * 86400;

/// First-match row classes, in order. Every main-index row lands in exactly one.
const indexMixClasses = [
  'invalid',
  'not_disk',
  'playback_copy',
  'empty_ring_marker',
  'protected',
  'pending',
  'synced_unconfirmed',
  'synced_recent',
  'synced_old'
];

bool _set(Object? value) => value != null && value != false && value != 0 && value != '';

class _IndexMix {
  final rows = <String, int>{}, bytes = <String, int>{};
  // One group per identical encoded old synced row: file reference, copies and the bytes of one copy.
  final groups = <String, (String, int, int)>{};
  // Paths named by any other disk row: a copy sharing one with live or pending state is never extra.
  final otherPaths = <String>{};

  /// The measurement is optional: a failure loses only the mix, never the decoded rows or the census.
  static _IndexMix? tryOf(List rows, int nowSeconds, void Function()? checkpoint) {
    try {
      return of(rows, nowSeconds, checkpoint);
    } on RecordingCensusCancelled {
      rethrow;
    } catch (_) {
      return null;
    }
  }

  static _IndexMix of(List rows, int nowSeconds, void Function()? checkpoint) {
    final mix = _IndexMix();
    for (final row in rows) {
      checkpoint?.call();
      final encoded = jsonEncode(row);
      // Each row's bytes in the file, plus its separating comma.
      final size = utf8.encode(encoded).length + 1;
      final kind = _classify(row, nowSeconds);
      mix.rows[kind] = (mix.rows[kind] ?? 0) + 1;
      mix.bytes[kind] = (mix.bytes[kind] ?? 0) + size;
      final file = row is Map ? row['file_path'] : null;
      if (kind != 'synced_old') {
        if (file is String && file.isNotEmpty) mix.otherPaths.add(file);
        continue;
      }
      file as String;
      // Identical JSON means every field and value is equal. The hash only narrows the key within one path.
      final key = '$file\u0000${encoded.length}\u0000${encoded.hashCode}';
      final group = mix.groups[key];
      mix.groups[key] = group == null ? (file, 1, size) : (file, group.$2 + 1, size);
    }
    return mix;
  }

  static String _classify(Object? row, int now) {
    // Same minimum schema as the census's invalid_minimum_schema_rows, so both counts agree.
    if (row is! Map || !_validWalReferenceRow(row)) return 'invalid';
    if (row['storage'] != 'disk') return 'not_disk';
    // A valid disk row always names its file.
    final file = row['file_path'] as String;
    if (row['playback_copy'] == true) return 'playback_copy';
    final name = path.basename(file);
    if (name.startsWith('custody_empty_') || name.contains('.ring-empty')) return 'empty_ring_marker';
    const protectedFields = [
      'hold_for_user',
      'on_device_only',
      'on_device_conversation',
      'on_device_prepared_upload',
      'on_device_upload_failure',
      'kept_for_allowance',
      'allowance_held_until',
      'kept_for_transcript_recovery',
      'recovered_orphan',
      'live_file_write_id',
      'download_ring_id',
      'mobile_batch_hold_state',
      'job_id',
    ];
    if (protectedFields.any((field) => _set(row[field]))) return 'protected';
    if (row['status'] != 'synced') return 'pending';
    final syncedAt = row['synced_at'], start = row['timer_start'] as int;
    final owner = row['owner_uid'];
    if (syncedAt is! int || syncedAt <= 0 || owner is! String || owner.isEmpty || owner == 'legacy') {
      return 'synced_unconfirmed';
    }
    if (syncedAt > now || now - syncedAt < indexMixHistorySeconds || now - start < indexMixHistorySeconds) {
      return 'synced_recent';
    }
    return 'synced_old';
  }

  /// Counts only. A duplicate copy counts as extra only while its audio file is present; a group
  /// whose path any other row also names is reported apart, never as extra.
  Map<String, Object?> json(Map<String, _Metadata> files, String documents) {
    final variants = <String, int>{};
    for (final group in groups.values) {
      variants[group.$1] = (variants[group.$1] ?? 0) + 1;
    }
    var extraRows = 0, extraBytes = 0, missingRows = 0, variantRows = 0, duplicateGroups = 0;
    for (final (file, copies, size) in groups.values) {
      if (variants[file]! > 1 || otherPaths.contains(file)) {
        variantRows += copies;
        continue;
      }
      if (copies < 2) continue;
      final reference = _reference(
          RecordingInventoryRow(
              status: 'synced', captureSeconds: null, audioSeconds: null, indexBytes: 0, disk: true, filePath: file),
          documents);
      if (reference == null || files[reference] == null) {
        missingRows += copies - 1;
        continue;
      }
      duplicateGroups++;
      extraRows += copies - 1;
      extraBytes += (copies - 1) * size;
    }
    return {
      'rows': rows.values.fold<int>(0, (a, b) => a + b),
      'encoded_bytes': bytes.values.fold<int>(0, (a, b) => a + b),
      'by_class': {
        for (final kind in indexMixClasses) kind: {'rows': rows[kind] ?? 0, 'bytes': bytes[kind] ?? 0}
      },
      'duplicate_groups': duplicateGroups,
      'duplicate_extra_rows': extraRows,
      'duplicate_extra_bytes': extraBytes,
      'duplicate_file_missing_rows': missingRows,
      'same_path_variant_rows': variantRows,
    };
  }
}

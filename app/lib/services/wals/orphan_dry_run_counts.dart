// Observations only. This census projection owns no writer, lease or reclaim executor.
// It buckets every audio file by source, age, reclaim predicate and blocking gate, as counts.
part of 'recording_inventory.dart';

typedef OrphanDryRunObservation = ({DateTime at, bool reclaimOff});

const inventoryReclaimPassCap = 2000;

class _DryBucket {
  int files = 0, logical = 0, allocated = 0, unknown = 0;
  void add(int bytes, int? disk) {
    files++;
    logical += bytes;
    if (disk == null) {
      unknown++;
    } else {
      allocated += disk;
    }
  }

  Map<String, Object?> get json => {
        'files': files,
        'logical_bytes': logical,
        'allocated_bytes': unknown == 0 ? allocated : null,
        'known_allocated_bytes': allocated,
        'allocation_unknown_files': unknown
      };
}

// Read the same bounded tombstone schema as reclaim. Never create its
// directory, acquire its writer lease, checkpoint intents or replay entries.
Future<bool> _dryRunJournalReadable(String documents) async {
  final journal = File(path.join(documents, 'orphan_audio_reclaim', 'tombstones.json'));
  try {
    final parentType = await FileSystemEntity.type(journal.parent.path, followLinks: false);
    if (parentType == FileSystemEntityType.notFound) return true;
    if (parentType != FileSystemEntityType.directory) return false;
    if (!await journal.exists()) return true;
    if (await journal.length() > 256 * 1024) return false;
    final data = jsonDecode(await journal.readAsString());
    if (data is! Map || data['version'] != 1 || data['entries'] is! List) return false;
    final entries = data['entries'] as List;
    return entries.length <= 200 &&
        entries.every((e) => e is Map && e['key'] is String && const {'pending', 'completed'}.contains(e['state']));
  } catch (_) {
    return false;
  }
}

Map<String, int> _censusEvidence(Map<String, Object?> summary) => {
      'unreadable_metadata': summary['unreadable_metadata_files'] as int,
      'changed_metadata': summary['metadata_changed_during_read'] as int,
      'invalid_rows': summary['invalid_minimum_schema_rows'] as int,
      'missing_reference_identity': summary['rows_without_file_reference'] as int,
      'missing_file_references': summary['unique_missing_file_references'] as int,
      'stat_errors': summary['file_stat_errors'] as int,
      'links_skipped': summary['symlinks_skipped'] as int,
      'unreadable_directories': (summary['directories'] as List).where((d) => d['readable'] != true).length,
      'incomplete_preferences': summary['legacy_preferences_complete'] == true ? 0 : 1,
    };

String _sourceKind(String name, bool managed, OrphanAudioFile? orphan) {
  if (managed) return 'live_receipt';
  if (name.startsWith('audio_limitless_')) return 'limitless';
  if (name.startsWith('audio_omimobilebatch')) return 'mobile_batch';
  if (name.startsWith('audio_omibatch')) return 'native_batch';
  return orphan?.info != null ? 'framed_recording' : 'other_audio';
}

String _ageBand(String name, int seconds) {
  final time = _filenameTime(name);
  if (time == null || time < 1704067200 || time > seconds) return 'unknown';
  final days = (seconds - time) ~/ 86400;
  if (days <= 7) return '0_7';
  if (days <= 28) return '8_28';
  if (days <= 67) return '29_67';
  return 'over_67';
}

Map<String, Object?> _dryRunCounts(
    RecordingOrphanCensus census,
    Map<String, _Metadata> inventory,
    bool journalReadable,
    OrphanDryRunObservation observation,
    AllocationProbe allocated,
    void Function() checkpoint,
    String documents,
    List<RecordingInventoryRow>? sqliteRows,
    Iterable<List<RecordingInventoryRow>> evidenceRows,
    Map<String, _OwnerEvidence> receiptOwners) {
  // Compare physical files to all committed rows, including cold and other-owner
  // rows. A reference in an old JSON backup still protects the file from reclaim.
  final indexed = <String>{};
  if (sqliteRows != null) {
    for (final row in sqliteRows) {
      checkpoint();
      if (_reference(row, documents) case final ref?) indexed.add(path.basename(ref).toLowerCase());
    }
  }
  // Preserve conflicting or unknown ownership. No hint in a bounded local
  // attempt history is enough to prove that a file was never uploaded.
  final outside = <String, _OwnerEvidence?>{};
  var missing = 0;
  final now = observation.at;
  final seconds = now.millisecondsSinceEpoch ~/ 1000;
  final off = observation.reclaimOff;
  final summary = census.summary;
  final reasons = <String, _DryBucket>{}, sources = <String, _DryBucket>{}, ages = <String, _DryBucket>{};
  final proofs = <String, _DryBucket>{}, gates = <String, _DryBucket>{};
  final total = _DryBucket();
  final incomplete = _censusEvidence(summary);
  final eligible = <OrphanAudioFile>[];
  for (final f in census.orphans) {
    checkpoint();
    if (census.isDocumentsFile(f) && f.reclaimSkipReason(now) == null) eligible.add(f);
  }
  eligible.sort((a, b) => a.modifiedUs.compareTo(b.modifiedUs));
  final selected = eligible.take(inventoryReclaimPassCap).toSet();
  // The classifier emits in inventory iteration order. Advance both iterators
  // together so a long install never needs a second path-keyed map.
  final orphans = census.orphans.iterator;
  var more = orphans.moveNext();
  for (final meta in inventory.values) {
    checkpoint();
    final name = path.basename(meta.filePath);
    if (!_audio(name)) continue;
    if (sqliteRows != null &&
        meta.bytes > 0 &&
        (name.endsWith('.bin') || name.endsWith('.wav')) &&
        path.dirname(meta.filePath) == documents &&
        !indexed.contains(name.toLowerCase())) {
      final key = name.toLowerCase();
      outside[key] = outside.containsKey(key) ? _OwnerEvidence.unknown : receiptOwners[key];
      missing++;
    }
    final disk = allocated(meta.filePath);
    final f = more && orphans.current.filePath == meta.filePath ? orphans.current : null;
    if (f != null) more = orphans.moveNext();
    final managed = LiveWalReceipt.isManagedBasename(name);
    final source = _sourceKind(name, managed, f);
    final age = _ageBand(name, seconds);
    var reason = managed ? 'managed_receipt' : 'referenced';
    if (f != null) {
      reason = !census.isDocumentsFile(f) ? 'outside_documents' : f.reclaimSkipReason(now) ?? 'candidate';
      if (reason == 'candidate') {
        if (!selected.contains(f)) {
          reason = 'pass_cap';
        } else if (!f.unchanged()) {
          reason = 'file_changed';
        } else {
          // omi-perf-allow: sync-file-io -- read-only worker probe for at most 2,000 candidates.
          final sidecar = FileSystemEntity.typeSync(nativeBatchGeolocationSidecarPath(f.filePath), followLinks: false);
          if (sidecar != FileSystemEntityType.notFound && sidecar != FileSystemEntityType.file) reason = 'sidecar_type';
        }
      }
    }
    total.add(meta.bytes, disk);
    (sources[source] ??= _DryBucket()).add(meta.bytes, disk);
    (ages[age] ??= _DryBucket()).add(meta.bytes, disk);
    (reasons[reason] ??= _DryBucket()).add(meta.bytes, disk);
    (proofs[f == null ? 'outside_orphan_scope' : 'server_confirmation_unknown'] ??= _DryBucket()).add(meta.bytes, disk);
  }
  if (outside.isNotEmpty && census.owner.isNotEmpty && census.owner != 'legacy') {
    for (final row in evidenceRows.expand((rows) => rows)) {
      checkpoint();
      final ref = _reference(row, documents);
      if (ref == null || path.dirname(ref) != documents) continue;
      final key = path.basename(ref).toLowerCase();
      if (!outside.containsKey(key)) continue;
      final prior = outside[key];
      final evidence = _ownerEvidence(row.owner, census.owner);
      outside[key] = prior == null || prior == evidence ? evidence : _OwnerEvidence.unknown;
    }
  }
  final ambiguous = outside.values.where((owner) => owner == _OwnerEvidence.same).length;
  final stable = census.sourcesUnchanged();
  final reportable = sqliteRows != null &&
      census.complete &&
      stable &&
      summary['receipt_scan_errors'] == 0 &&
      summary['receipt_scan_truncated'] == false;
  final gateNames = [
    if (off) 'reclaim_off',
    if (!journalReadable) 'journal_unavailable',
    if (!census.complete) 'incomplete_census',
    if (summary['memory_snapshot_available'] != true) 'memory_unavailable',
    if (!stable) 'sources_changed',
    for (final e in incomplete.entries)
      if (e.key != 'missing_file_references' && e.value > 0) e.key,
  ];
  for (final gate in gateNames) {
    gates[gate] = proofs['server_confirmation_unknown'] ?? _DryBucket();
  }
  Map<String, Object?> buckets(Map<String, _DryBucket> group) => group.map((key, value) => MapEntry(key, value.json));
  return {
    'schema_version': 1,
    'snapshot_at_ms': now.millisecondsSinceEpoch,
    'files_observed': total.json,
    'audio_files_outside_sqlite': reportable ? missing : null,
    if (reportable)
      'offline_sync_coverage': {
        'proven_unsent': 0,
        'ambiguous': ambiguous,
        'unknown_owner': missing - ambiguous,
        'sqlite_rows': sqliteRows.length,
      },
    'source_kind': buckets(sources),
    'capture_age_days': buckets(ages),
    'file_predicate': buckets(reasons),
    'blocking_gates': buckets(gates),
    'census_evidence': incomplete,
    'proof_class': buckets(proofs),
    'server_confirmed_duplicate_files': null,
    'reclaim_off': off,
    'journal_readable': journalReadable,
    'commit_queue_entered': false,
    'writer_lease_acquired': false,
    'snapshot_gate_open': gateNames.isEmpty,
    'would_pass_snapshot': gateNames.isEmpty ? (reasons['candidate'] ?? _DryBucket()).json : _DryBucket().json,
    'sources_stable': stable,
    'census_complete': census.complete,
    'free_disk_bytes': summary['free_disk_bytes'],
    'snapshot_candidate_files': reasons['candidate']?.files ?? 0,
    'snapshot_candidate_logical_bytes': reasons['candidate']?.logical ?? 0,
    'snapshot_candidate_allocated_bytes': (reasons['candidate'] ?? _DryBucket()).json['allocated_bytes']
  };
}

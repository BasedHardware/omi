// Owns the daily counts report. Its only writable file destination is the report.
// Kill switch: --dart-define=OMI_ORPHAN_RECLAIM_DRY_RUN=false turns the audit off entirely.
import 'dart:convert';
import 'dart:io';

import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:uuid/uuid.dart';

import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

class OrphanDryRunReporter {
  static const enabled = bool.fromEnvironment('OMI_ORPHAN_RECLAIM_DRY_RUN', defaultValue: true);
  static const filename = 'orphan_reclaim_dry_run.json';
  static const incompleteFilename = 'orphan_reclaim_dry_run.incomplete.json';
  static const _lastReport = 'orphanReclaimDryRun.lastReportMs';
  static const _pending = 'orphanReclaimDryRun.pending';
  // A capturing phone may rarely finish a clean census, so incomplete passes are written too,
  // at most this often: each one re-probes allocation for every file.
  static const incompleteInterval = Duration(hours: 6);
  static final shared = OrphanDryRunReporter();
  bool _busy = false, _published = false, _seen = false, _priorInterrupted = false;
  int _incomplete = 0;
  Map<String, Object?>? _lastIncomplete;

  Future<bool> begin(Directory dir, SharedPreferences prefs, DateTime now, {bool allowed = enabled}) async {
    if (!enabled || !allowed || _busy || _published) return false;
    _busy = true;
    try {
      final nowMs = now.millisecondsSinceEpoch;
      final interval = const Duration(days: 1).inMilliseconds;
      var last = prefs.getInt(_lastReport);
      if (last != null && nowMs - last < interval) {
        _busy = false;
        return false;
      }
      final previous = await _read(File('${dir.path}/$filename'));
      if (previous == false) {
        _busy = false;
        return false;
      }
      if (previous is Map && previous['census_complete'] == true) {
        final observed = previous['observed_at_ms'] as int;
        if (last == null || observed > last) last = observed;
      }
      if (last != null && nowMs - last < interval) {
        _busy = false;
        return false;
      }
      // Incomplete passes live in their own file so they never replace the last clean report.
      final incomplete = await _read(File('${dir.path}/$incompleteFilename'));
      if (incomplete == false) {
        _busy = false;
        return false;
      }
      if (incomplete is Map) {
        final observed = incomplete['observed_at_ms'] as int;
        if (nowMs - observed < incompleteInterval.inMilliseconds) {
          _busy = false;
          return false;
        }
        // Restore the history a relaunch dropped, unless a clean report has superseded it.
        if (!_seen && (last == null || observed > last)) {
          final passes = incomplete['prior_incomplete_passes'];
          _incomplete = (passes is int ? passes : 0) + 1;
          _lastIncomplete = {
            'census_evidence': incomplete['census_evidence'],
            'blocking_gates': incomplete['blocking_gates'],
            'files_observed': incomplete['files_observed']
          };
          if (incomplete['prior_interrupted'] == true || incomplete['completed'] == false) _priorInterrupted = true;
        }
      }
      final pendingSince = prefs.getInt(_pending);
      if (!_seen) _priorInterrupted |= pendingSince != null && (last == null || pendingSince > last);
      _seen = true;
      if (!await prefs.setInt(_pending, nowMs)) throw StateError('marker unavailable');
      return true;
    } catch (_) {
      _busy = false;
      return false;
    }
  }

  /// The parsed report, null when absent, or false when it is not a readable small v1 report.
  static Future<Object?> _read(File report) async {
    final type = await FileSystemEntity.type(report.path, followLinks: false);
    if (type == FileSystemEntityType.notFound) return null;
    if (type != FileSystemEntityType.file || await report.length() > 128 * 1024) return false;
    final previous = jsonDecode(await report.readAsString());
    if (previous is! Map || previous['schema_version'] != 1 || previous['observed_at_ms'] is! int) return false;
    return previous;
  }

  Future<void> finish(Directory dir, SharedPreferences prefs, DateTime now, Map<String, Object?>? counts,
      {required bool interrupted,
      String? interruptionReason,
      Future<void> Function(Map<String, Object?>) emit = _emit,
      void Function(WalIndexMix) emitIndexMix = _emitIndexMix,
      Future<String> Function()? appVersion,
      void Function(OfflineSyncCoverage) emitCoverage = _emitCoverage}) async {
    if (!_busy) return;
    try {
      if (counts == null) {
        _incomplete++;
        _priorInterrupted = true;
        return;
      }
      final complete = counts['census_complete'] == true;
      final report = {
        ...counts,
        'observed_at_ms': now.millisecondsSinceEpoch,
        'completed': !interrupted,
        'lifecycle_result': !interrupted
            ? 'completed'
            : const {'admission_pending', 'background', 'headless', 'generation_changed'}.contains(interruptionReason)
                ? interruptionReason
                : 'interrupted',
        'prior_interrupted': _priorInterrupted,
        'prior_incomplete_passes': _incomplete,
        if (_lastIncomplete != null) 'last_incomplete': _lastIncomplete
      };
      final tmp = File('${dir.path}/.$filename.${const Uuid().v4()}.tmp');
      await tmp.create(exclusive: true);
      await tmp.writeAsString(jsonEncode(report), flush: true);
      await tmp.rename('${dir.path}/${complete ? filename : incompleteFilename}');
      // The index mix is read from the main index itself, so it rides every written pass.
      final mix = indexMixEventFor(report);
      if (mix != null) emitIndexMix(mix);
      if (!complete) {
        // Counts only, on the device. The daily report and its event wait for a clean census.
        _incomplete++;
        _lastIncomplete = {
          'census_evidence': counts['census_evidence'],
          'blocking_gates': counts['blocking_gates'],
          'files_observed': counts['files_observed']
        };
        _priorInterrupted |= interrupted;
        return;
      }
      _published = true;
      await prefs.setInt(_lastReport, now.millisecondsSinceEpoch);
      await emit(report);
      if (!interrupted && counts['sources_stable'] == true && counts['offline_sync_coverage'] is Map) {
        try {
          final version = await (appVersion?.call() ?? PackageInfo.fromPlatform().then((p) => p.version));
          if (!RegExp(r'^\d+\.\d+\.\d+$').hasMatch(version) || prefs.getBool('product_analytics_enabled') == false) {
            return;
          }
          final coverage = counts['offline_sync_coverage'] as Map;
          final event = OfflineSyncCoverage(
            provenUnsent: coverage['proven_unsent'] as int,
            ambiguous: coverage['ambiguous'] as int,
            unknownOwner: coverage['unknown_owner'] as int,
            sqliteRows: coverage['sqlite_rows'] as int,
          );
          // Exclusive creation arbitrates concurrent reporters. A sign-out
          // clears preferences but must not cause another observation.
          await File('${dir.path}/.offline-sync-coverage-$version').create(exclusive: true);
          emitCoverage(event);
        } on PathExistsException {
          // Already reported for this installation and version.
        } catch (_) {/* Measurement must never affect the queue. */}
      }
    } finally {
      _busy = false;
      await prefs.remove(_pending);
    }
  }

  static Future<void> _emit(Map<String, Object?> report) async {
    try {
      await DebugLogManager.logEvent('orphan_reclaim_dry_run', report);
    } finally {
      const TypedEvents().emit(eventFor(report));
    }
  }

  static void _emitCoverage(OfflineSyncCoverage event) => const TypedEvents().emit(event);

  static void _emitIndexMix(WalIndexMix event) => const TypedEvents().emit(event);

  static WalIndexMix? indexMixEventFor(Map<String, Object?> report) {
    final mix = report['wal_index_mix'];
    if (mix is! Map) return null;
    final classes = mix['by_class'] as Map;
    int count(String kind, String metric) => (classes[kind] as Map)[metric] as int;
    return WalIndexMix(
        rows: mix['rows'] as int,
        encodedBytes: mix['encoded_bytes'] as int,
        invalidRows: count('invalid', 'rows'),
        invalidBytes: count('invalid', 'bytes'),
        notDiskRows: count('not_disk', 'rows'),
        notDiskBytes: count('not_disk', 'bytes'),
        playbackCopyRows: count('playback_copy', 'rows'),
        playbackCopyBytes: count('playback_copy', 'bytes'),
        emptyRingMarkerRows: count('empty_ring_marker', 'rows'),
        emptyRingMarkerBytes: count('empty_ring_marker', 'bytes'),
        protectedRows: count('protected', 'rows'),
        protectedBytes: count('protected', 'bytes'),
        pendingRows: count('pending', 'rows'),
        pendingBytes: count('pending', 'bytes'),
        syncedUnconfirmedRows: count('synced_unconfirmed', 'rows'),
        syncedUnconfirmedBytes: count('synced_unconfirmed', 'bytes'),
        syncedRecentRows: count('synced_recent', 'rows'),
        syncedRecentBytes: count('synced_recent', 'bytes'),
        syncedOldRows: count('synced_old', 'rows'),
        syncedOldBytes: count('synced_old', 'bytes'),
        duplicateGroups: mix['duplicate_groups'] as int,
        duplicateExtraRows: mix['duplicate_extra_rows'] as int,
        duplicateExtraBytes: mix['duplicate_extra_bytes'] as int,
        duplicateFileMissingRows: mix['duplicate_file_missing_rows'] as int,
        samePathVariantRows: mix['same_path_variant_rows'] as int,
        censusComplete: report['census_complete'] == true);
  }

  static OrphanReclaimDryRun eventFor(Map<String, Object?> report) {
    final files = report['files_observed'] as Map;
    int bucket(String group, String key, String metric) {
      final value = (report[group] as Map)[key] as Map?;
      if (value == null) return 0;
      return value[metric] as int? ?? -1;
    }

    final evidence = report['census_evidence'] as Map;
    final prior = report['last_incomplete'] as Map?;
    final priorEvidence = prior?['census_evidence'] as Map?;

    return OrphanReclaimDryRun(
        audioFiles: files['files'],
        logicalBytes: files['logical_bytes'],
        allocatedBytes: files['allocated_bytes'] ?? -1,
        unknownAllocationFiles: files['allocation_unknown_files'],
        candidateFiles: report['snapshot_candidate_files'] as int,
        candidateLogicalBytes: report['snapshot_candidate_logical_bytes'] as int,
        candidateAllocatedBytes: (report['snapshot_candidate_allocated_bytes'] as int?) ?? -1,
        wallMs: report['census_wall_ms'] as int,
        cpuMs: ((report['census_process_cpu_seconds'] as num? ?? -0.001) * 1000).round(),
        freeBytes: (report['free_disk_bytes'] as int?) ?? -1,
        priorIncompletePasses: report['prior_incomplete_passes'] as int,
        reclaimOff: report['reclaim_off'] as bool,
        completed: report['completed'] as bool,
        priorInterrupted: report['prior_interrupted'] as bool,
        serverProofKnown: false,
        predicateReferencedFiles: bucket('file_predicate', 'referenced', 'files'),
        predicateReferencedLogicalBytes: bucket('file_predicate', 'referenced', 'logical_bytes'),
        predicateReferencedAllocatedBytes: bucket('file_predicate', 'referenced', 'allocated_bytes'),
        predicateCandidateFiles: bucket('file_predicate', 'candidate', 'files'),
        predicateCandidateLogicalBytes: bucket('file_predicate', 'candidate', 'logical_bytes'),
        predicateCandidateAllocatedBytes: bucket('file_predicate', 'candidate', 'allocated_bytes'),
        predicateManagedReceiptFiles: bucket('file_predicate', 'managed_receipt', 'files'),
        predicateManagedReceiptLogicalBytes: bucket('file_predicate', 'managed_receipt', 'logical_bytes'),
        predicateManagedReceiptAllocatedBytes: bucket('file_predicate', 'managed_receipt', 'allocated_bytes'),
        predicateOutsideDocumentsFiles: bucket('file_predicate', 'outside_documents', 'files'),
        predicateOutsideDocumentsLogicalBytes: bucket('file_predicate', 'outside_documents', 'logical_bytes'),
        predicateOutsideDocumentsAllocatedBytes: bucket('file_predicate', 'outside_documents', 'allocated_bytes'),
        predicateWorkingFiles: bucket('file_predicate', 'working', 'files'),
        predicateWorkingLogicalBytes: bucket('file_predicate', 'working', 'logical_bytes'),
        predicateWorkingAllocatedBytes: bucket('file_predicate', 'working', 'allocated_bytes'),
        predicateUnknownCaptureTimeFiles: bucket('file_predicate', 'unknown_capture_time', 'files'),
        predicateUnknownCaptureTimeLogicalBytes: bucket('file_predicate', 'unknown_capture_time', 'logical_bytes'),
        predicateUnknownCaptureTimeAllocatedBytes: bucket('file_predicate', 'unknown_capture_time', 'allocated_bytes'),
        predicateCaptureTooYoungFiles: bucket('file_predicate', 'capture_too_young', 'files'),
        predicateCaptureTooYoungLogicalBytes: bucket('file_predicate', 'capture_too_young', 'logical_bytes'),
        predicateCaptureTooYoungAllocatedBytes: bucket('file_predicate', 'capture_too_young', 'allocated_bytes'),
        predicateMtimeTooYoungFiles: bucket('file_predicate', 'mtime_too_young', 'files'),
        predicateMtimeTooYoungLogicalBytes: bucket('file_predicate', 'mtime_too_young', 'logical_bytes'),
        predicateMtimeTooYoungAllocatedBytes: bucket('file_predicate', 'mtime_too_young', 'allocated_bytes'),
        predicatePassCapFiles: bucket('file_predicate', 'pass_cap', 'files'),
        predicatePassCapLogicalBytes: bucket('file_predicate', 'pass_cap', 'logical_bytes'),
        predicatePassCapAllocatedBytes: bucket('file_predicate', 'pass_cap', 'allocated_bytes'),
        predicateFileChangedFiles: bucket('file_predicate', 'file_changed', 'files'),
        predicateFileChangedLogicalBytes: bucket('file_predicate', 'file_changed', 'logical_bytes'),
        predicateFileChangedAllocatedBytes: bucket('file_predicate', 'file_changed', 'allocated_bytes'),
        predicateSidecarTypeFiles: bucket('file_predicate', 'sidecar_type', 'files'),
        predicateSidecarTypeLogicalBytes: bucket('file_predicate', 'sidecar_type', 'logical_bytes'),
        predicateSidecarTypeAllocatedBytes: bucket('file_predicate', 'sidecar_type', 'allocated_bytes'),
        sourceLiveReceiptFiles: bucket('source_kind', 'live_receipt', 'files'),
        sourceLiveReceiptLogicalBytes: bucket('source_kind', 'live_receipt', 'logical_bytes'),
        sourceLiveReceiptAllocatedBytes: bucket('source_kind', 'live_receipt', 'allocated_bytes'),
        sourceLimitlessFiles: bucket('source_kind', 'limitless', 'files'),
        sourceLimitlessLogicalBytes: bucket('source_kind', 'limitless', 'logical_bytes'),
        sourceLimitlessAllocatedBytes: bucket('source_kind', 'limitless', 'allocated_bytes'),
        sourceMobileBatchFiles: bucket('source_kind', 'mobile_batch', 'files'),
        sourceMobileBatchLogicalBytes: bucket('source_kind', 'mobile_batch', 'logical_bytes'),
        sourceMobileBatchAllocatedBytes: bucket('source_kind', 'mobile_batch', 'allocated_bytes'),
        sourceNativeBatchFiles: bucket('source_kind', 'native_batch', 'files'),
        sourceNativeBatchLogicalBytes: bucket('source_kind', 'native_batch', 'logical_bytes'),
        sourceNativeBatchAllocatedBytes: bucket('source_kind', 'native_batch', 'allocated_bytes'),
        sourceFramedRecordingFiles: bucket('source_kind', 'framed_recording', 'files'),
        sourceFramedRecordingLogicalBytes: bucket('source_kind', 'framed_recording', 'logical_bytes'),
        sourceFramedRecordingAllocatedBytes: bucket('source_kind', 'framed_recording', 'allocated_bytes'),
        sourceOtherAudioFiles: bucket('source_kind', 'other_audio', 'files'),
        sourceOtherAudioLogicalBytes: bucket('source_kind', 'other_audio', 'logical_bytes'),
        sourceOtherAudioAllocatedBytes: bucket('source_kind', 'other_audio', 'allocated_bytes'),
        age07Files: bucket('capture_age_days', '0_7', 'files'),
        age07LogicalBytes: bucket('capture_age_days', '0_7', 'logical_bytes'),
        age07AllocatedBytes: bucket('capture_age_days', '0_7', 'allocated_bytes'),
        age828Files: bucket('capture_age_days', '8_28', 'files'),
        age828LogicalBytes: bucket('capture_age_days', '8_28', 'logical_bytes'),
        age828AllocatedBytes: bucket('capture_age_days', '8_28', 'allocated_bytes'),
        age2967Files: bucket('capture_age_days', '29_67', 'files'),
        age2967LogicalBytes: bucket('capture_age_days', '29_67', 'logical_bytes'),
        age2967AllocatedBytes: bucket('capture_age_days', '29_67', 'allocated_bytes'),
        ageOver67Files: bucket('capture_age_days', 'over_67', 'files'),
        ageOver67LogicalBytes: bucket('capture_age_days', 'over_67', 'logical_bytes'),
        ageOver67AllocatedBytes: bucket('capture_age_days', 'over_67', 'allocated_bytes'),
        ageUnknownFiles: bucket('capture_age_days', 'unknown', 'files'),
        ageUnknownLogicalBytes: bucket('capture_age_days', 'unknown', 'logical_bytes'),
        ageUnknownAllocatedBytes: bucket('capture_age_days', 'unknown', 'allocated_bytes'),
        proofOutsideOrphanScopeFiles: bucket('proof_class', 'outside_orphan_scope', 'files'),
        proofOutsideOrphanScopeLogicalBytes: bucket('proof_class', 'outside_orphan_scope', 'logical_bytes'),
        proofOutsideOrphanScopeAllocatedBytes: bucket('proof_class', 'outside_orphan_scope', 'allocated_bytes'),
        proofServerConfirmationUnknownFiles: bucket('proof_class', 'server_confirmation_unknown', 'files'),
        proofServerConfirmationUnknownLogicalBytes:
            bucket('proof_class', 'server_confirmation_unknown', 'logical_bytes'),
        proofServerConfirmationUnknownAllocatedBytes:
            bucket('proof_class', 'server_confirmation_unknown', 'allocated_bytes'),
        gateReclaimOffFiles: bucket('blocking_gates', 'reclaim_off', 'files'),
        gateReclaimOffLogicalBytes: bucket('blocking_gates', 'reclaim_off', 'logical_bytes'),
        gateReclaimOffAllocatedBytes: bucket('blocking_gates', 'reclaim_off', 'allocated_bytes'),
        gateJournalUnavailableFiles: bucket('blocking_gates', 'journal_unavailable', 'files'),
        gateJournalUnavailableLogicalBytes: bucket('blocking_gates', 'journal_unavailable', 'logical_bytes'),
        gateJournalUnavailableAllocatedBytes: bucket('blocking_gates', 'journal_unavailable', 'allocated_bytes'),
        gateSourcesChangedFiles: bucket('blocking_gates', 'sources_changed', 'files'),
        gateSourcesChangedLogicalBytes: bucket('blocking_gates', 'sources_changed', 'logical_bytes'),
        gateSourcesChangedAllocatedBytes: bucket('blocking_gates', 'sources_changed', 'allocated_bytes'),
        gateMemoryUnavailableFiles: bucket('blocking_gates', 'memory_unavailable', 'files'),
        gateMemoryUnavailableLogicalBytes: bucket('blocking_gates', 'memory_unavailable', 'logical_bytes'),
        gateMemoryUnavailableAllocatedBytes: bucket('blocking_gates', 'memory_unavailable', 'allocated_bytes'),
        evidenceUnreadableMetadata: evidence['unreadable_metadata'] as int,
        priorUnreadableMetadata: (priorEvidence?['unreadable_metadata'] as int?) ?? 0,
        evidenceChangedMetadata: evidence['changed_metadata'] as int,
        priorChangedMetadata: (priorEvidence?['changed_metadata'] as int?) ?? 0,
        evidenceInvalidRows: evidence['invalid_rows'] as int,
        priorInvalidRows: (priorEvidence?['invalid_rows'] as int?) ?? 0,
        evidenceMissingReferenceIdentity: evidence['missing_reference_identity'] as int,
        priorMissingReferenceIdentity: (priorEvidence?['missing_reference_identity'] as int?) ?? 0,
        evidenceMissingFileReferences: evidence['missing_file_references'] as int,
        priorMissingFileReferences: (priorEvidence?['missing_file_references'] as int?) ?? 0,
        evidenceStatErrors: evidence['stat_errors'] as int,
        priorStatErrors: (priorEvidence?['stat_errors'] as int?) ?? 0,
        evidenceLinksSkipped: evidence['links_skipped'] as int,
        priorLinksSkipped: (priorEvidence?['links_skipped'] as int?) ?? 0,
        evidenceUnreadableDirectories: evidence['unreadable_directories'] as int,
        priorUnreadableDirectories: (priorEvidence?['unreadable_directories'] as int?) ?? 0,
        evidenceIncompletePreferences: evidence['incomplete_preferences'] as int,
        priorIncompletePreferences: (priorEvidence?['incomplete_preferences'] as int?) ?? 0,
        snapshotGateOpen: report['snapshot_gate_open'] as bool,
        journalReadable: report['journal_readable'] as bool,
        sourcesStable: report['sources_stable'] as bool);
  }
}

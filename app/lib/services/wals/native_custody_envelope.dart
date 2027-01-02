// Pure fold-in for native park receipts, capture losses and Android batch journals.
// The caller verifies ownership and hashes the sealed file under its intake lock.
import 'custody_state_machine.dart';
import 'custody_legacy_projection.dart';
import 'wal.dart';

abstract final class NativeCustodyEnvelope {
  static final _job = RegExp(r'^[a-zA-Z0-9_-]{1,256}$');

  /// [now] is Unix seconds. [currentDigest] must come from the file, never the sidecar.
  /// A .park.json owner stamp alone is not an upload or seal receipt.
  static CustodyEvent? readSidecar(Map sidecar, {required int now, required String? currentDigest}) {
    final data = sidecar.containsKey('custody') ? sidecar['custody'] : sidecar;
    if (data is! Map) return null;
    if (!data.containsKey('schema_version')) {
      if (sidecar.containsKey('custody')) return null;
      if (data['conflict_retry_at_ms'] case int ms when ms > 0) {
        return ServerAnswered(ServerVerdict.recordCaptureConflict, now: now, retryAt: _seconds(ms));
      }
      if (data['kept_for_allowance'] == true && data['on_device_only'] == true) {
        return ServerAnswered(ServerVerdict.keptOnDevice, now: now);
      }
      final job = data['syncJobId'] ?? data['job_id'];
      final at = data['uploadedAt'] ?? data['uploaded_at'];
      final digest = data['sha256'] ?? data['upload_sha256'] ?? data['file_sha256'];
      if (job is String &&
          _job.hasMatch(job) &&
          at is int &&
          at > 0 &&
          isCustodyDigest(currentDigest) &&
          currentDigest == digest) {
        return ServerAnswered(ServerVerdict.accepted, now: now, jobId: job);
      }
      return null;
    }
    if (data['schema_version'] is! int || data['schema_version'] != 1) return null;
    final reason = data['reason'];
    if (data['state'] == 'lost') {
      // Loss markers have their own identity. Never attach one to recovered audio.
      if (currentDigest != null) return null;
      return switch ((reason, data['loss_code'])) {
        ('diskFull', 'disk_full') => const BytesLost(CustodyReason.diskFull),
        ('fileMissing', 'writer_open_failed') => const BytesLost(CustodyReason.fileMissing),
        _ => null,
      };
    }

    final digest = data['sha256'];
    if (digest is! String || !isCustodyDigest(digest) || !isCustodyDigest(currentDigest)) return null;
    if (data['state'] == 'serverConfirmed') {
      if (data['proof_digest'] != digest || reason != null) return null;
      return ServerAnswered(ServerVerdict.stored, now: now, storedDigest: digest, currentDigest: currentDigest);
    }
    if (digest != currentDigest) return null;
    final job = data['job_id'];
    if (job != null && (job is! String || !_job.hasMatch(job))) return null;
    final verdict = switch ((data['state'], reason)) {
      ('serverProcessing', null) when job != null => ServerVerdict.accepted,
      ('phoneOnly', 'keptForAllowance') => ServerVerdict.keptOnDevice,
      ('settledUnproved', 'covered') => ServerVerdict.covered,
      ('settledUnproved', 'silenceProved') => ServerVerdict.silenceProved,
      ('settledUnproved', 'noDisposition') => ServerVerdict.noDisposition,
      ('settledUnproved', 'conversationDeleted') => ServerVerdict.conversationDeleted,
      ('needsUser', 'privacyBlocked') => ServerVerdict.privacyBlocked,
      ('waitingServer', 'contentInProgress') => ServerVerdict.contentInProgress,
      ('waitingServer', 'recordCapturePending') => ServerVerdict.recordCapturePending,
      ('waitingServer', 'recordCaptureConflict') => ServerVerdict.recordCaptureConflict,
      ('waitingServer', 'byokConflict') => ServerVerdict.byokConflict,
      ('waitingServer', 'unknownAnswer') => ServerVerdict.unknown,
      _ => null,
    };
    if (verdict == null) return null;
    int? retryAt;
    if (data['state'] == 'waitingServer') {
      final ms = data['next_attempt_at_ms'];
      if (ms is! int || ms <= 0) return null;
      retryAt = _seconds(ms);
    }
    return ServerAnswered(verdict, now: now, jobId: job as String?, retryAt: retryAt);
  }

  // Round up: never retry before the native deadline.
  static int _seconds(int ms) => ms ~/ 1000 + (ms % 1000 == 0 ? 0 : 1);

  /// A native start can precede Dart's first sight of a sealed recording.
  static CustodyTransition? fold(CustodyRow row, CustodyEvent? event) {
    if (event == null) return null;
    if (event is ServerAnswered && event.verdict == ServerVerdict.accepted && row.state == CustodyState.queued) {
      row = transition(row, UploadStarted(leaseOwner: 'native', leaseUntil: event.now)).next;
    }
    final result = transition(row, event);
    // Stage 1 drops the handle on contentInProgress. Preserve it for RetryDue to poll.
    final next = result.next;
    if (event is ServerAnswered &&
        event.verdict == ServerVerdict.contentInProgress &&
        event.jobId != null &&
        result.accepted &&
        next.state == CustodyState.waitingServer &&
        next.jobId == null) {
      return CustodyTransition(
        CustodyRow(next.state,
            reason: next.reason,
            route: next.route,
            nextAttemptAt: next.nextAttemptAt,
            attempts: next.attempts,
            jobId: event.jobId,
            proofDigest: next.proofDigest),
        result.effect,
      );
    }
    return result;
  }

  /// Write the folded answer into the same fields read by old builds and the
  /// uploader. An existing job is never replaced by a stale journal.
  static bool applyToWal(Wal wal, Map sidecar, {required int now, required String currentDigest}) {
    if (wal.status != WalStatus.miss && wal.status != WalStatus.uploaded) return false;
    final event = readSidecar(sidecar, now: now, currentDigest: currentDigest);
    if (event is! ServerAnswered) return false;
    if (wal.jobId != null && wal.jobId != event.jobId && event.verdict != ServerVerdict.stored) return false;
    final result = fold(custodyOfWal(wal), event);
    if (result == null || !result.accepted) return false;
    final next = result.next;
    final at = sidecar['uploadedAt'] ?? sidecar['uploaded_at'];
    switch (next.state) {
      case CustodyState.serverConfirmed:
      case CustodyState.settledUnproved:
        wal
          ..status = WalStatus.synced
          ..syncedAt = now
          ..jobId = null;
        if (next.state == CustodyState.serverConfirmed) {
          wal
            ..fileSha256 = currentDigest
            ..custodyDigest = next.proofDigest
            ..audioEvidence = WalAudioEvidence.serverAudio;
        } else if (next.reason == CustodyReason.covered) {
          wal.audioEvidence = WalAudioEvidence.transcriptOnly;
        }
      case CustodyState.phoneOnly:
        wal
          ..onDeviceOnly = true
          ..keptForAllowance = true;
      case CustodyState.serverProcessing:
      case CustodyState.waitingServer:
      case CustodyState.needsUser:
        if (next.jobId != null) {
          wal
            ..status = WalStatus.uploaded
            ..jobId = next.jobId
            ..uploadedAt = at is int && at > 0 ? at : now
            ..custodyDigest = currentDigest;
        }
        if (next.state != CustodyState.serverProcessing) {
          wal.noteRecordWait(
              nowSeconds: now, longestServerHint: false, reason: next.reason, retryAt: next.nextAttemptAt);
        }
      default:
        return false;
    }
    return true;
  }
}

// Reads the legacy `Wal` JSON fields as one explicit custody row, and replays a legacy change as
// state-machine events, so Stage 1 can count where the two disagree (SCA-9544). Pure.
import 'package:omi/services/wals/custody_state_machine.dart';
import 'package:omi/services/wals/wal.dart' show Wal, WalStorage, WalStatus, WalUploadRejection, isRingMarkerName;

/// The in-flight lease is owned by the live uploader and never survives a restart.
CustodyRow custodyOfWal(Wal wal) {
  final sending = wal.sendingCustody;
  if (sending != null) return sending;
  // Most pending rows are ordinary queued files. Do not serialize their entire
  // payload (including timestamps and location) on every visible progress tick.
  if (wal.status == WalStatus.miss &&
      wal.storage == WalStorage.disk &&
      !wal.isRingMarker &&
      !wal.playbackCopy &&
      !wal.audioReclaimed &&
      wal.onDeviceConversation == null &&
      wal.onDeviceUploadFailure == null &&
      !wal.holdForUser &&
      !wal.onDeviceOnly &&
      !wal.recordWaitCopy &&
      wal.audioEvidence == null) {
    return CustodyRow(CustodyState.queued, attempts: wal.retryCount);
  }
  return custodyFromLegacy(wal.toJson());
}

/// The custody a stored legacy row stands for. Ambiguity never becomes proof: a `synced` row is
/// [CustodyState.serverConfirmed] only with the evidence and digest existing cleanup also demands.
CustodyRow custodyFromLegacy(Map<String, dynamic> row) {
  final path = row['file_path'];
  final job = row['job_id'] is String ? row['job_id'] as String : null;
  final digest = row['custody_sha256'];
  final fileDigest = row['file_sha256'];
  final proved = row['audio_evidence'] == 'server_audio' &&
      digest is String &&
      isCustodyDigest(digest) &&
      (fileDigest == null || fileDigest == digest);
  final onPhoneRoute = row['on_device_only'] == true;
  int seconds(String key) => row[key] is int ? row[key] as int : 0;

  CustodyRow at(CustodyState state, [CustodyReason? reason, int? next]) => CustodyRow(
        state,
        reason: reason,
        route: onPhoneRoute ? CustodyRoute.phone : CustodyRoute.cloud,
        nextAttemptAt: next,
        attempts: seconds('retry_count'),
        jobId: state == CustodyState.serverProcessing || state == CustodyState.waitingServer ? job : null,
        proofDigest: proved ? digest : null,
      );

  if (row['audio_reclaimed'] == true && path == null) return at(CustodyState.reclaimed);
  if (path is String && isRingMarkerName(path)) return at(CustodyState.settledUnproved, CustodyReason.emptyRing);
  if (row['playback_copy'] == true) return at(CustodyState.phoneOnly, CustodyReason.playbackCopy);

  final status = row['status'];
  if (status == 'corrupted') return at(CustodyState.lost, CustodyReason.fileMissing);
  if (status == 'synced' && proved && seconds('synced_at') > 0) return at(CustodyState.serverConfirmed);
  if (row['on_device_upload_failure'] == 'conversation_deleted') {
    return at(CustodyState.settledUnproved, CustodyReason.conversationDeleted);
  }
  if (row['on_device_conversation'] != null) {
    return at(CustodyState.settledUnproved, CustodyReason.transcribedOnPhone);
  }

  switch (status) {
    case 'synced':
      return at(
          CustodyState.settledUnproved,
          seconds('synced_at') == 0
              ? CustodyReason.socketSent
              : row['audio_evidence'] == 'transcript_only'
                  ? CustodyReason.covered
                  : CustodyReason.legacySynced);
    case 'uploaded':
      if (job != null && row['record_wait_reason'] == CustodyReason.contentInProgress.name) {
        return at(CustodyState.waitingServer, CustodyReason.contentInProgress, seconds('record_wait_next_attempt'));
      }
      if (row['server_held'] == true) return at(CustodyState.waitingServer, CustodyReason.serverHeld);
      if (row['allowance_held'] == true || seconds('allowance_held_until') > 0) {
        final until = seconds('allowance_held_until');
        return at(CustodyState.waitingServer, CustodyReason.allowanceHeld, until > 0 ? until : null);
      }
      return at(CustodyState.serverProcessing);
    case 'unsupportedAudio':
      return at(CustodyState.needsUser, CustodyReason.undecodable);
    case 'outsideRecoveryWindow':
      return at(CustodyState.phoneOnly, CustodyReason.outsideRecoveryWindow);
    case 'uploadRejected':
      return switch (row['upload_rejection_reason']) {
        WalUploadRejection.tooLarge ||
        WalUploadRejection.tooManyParts =>
          at(CustodyState.needsUser, CustodyReason.tooLarge),
        WalUploadRejection.audioDecodeFailed => at(CustodyState.needsUser, CustodyReason.undecodable),
        _ => at(CustodyState.waitingServer, CustodyReason.serverRefused,
            seconds('upload_refusal_last_attempt_at') + Duration.secondsPerDay),
      };
    case 'miss':
      final storage = row['storage'];
      if (storage == 'mem') return at(CustodyState.capturing);
      if (storage != 'disk') return at(CustodyState.queued, CustodyReason.onDevice);
      if (row['hold_for_user'] == true) return at(CustodyState.phoneOnly, CustodyReason.userHeld);
      if (onPhoneRoute) {
        return at(CustodyState.phoneOnly,
            row['kept_for_allowance'] == true ? CustodyReason.keptForAllowance : CustodyReason.onDeviceTranscription);
      }
      if (row['record_wait_copy'] == true) {
        final retry = seconds('record_wait_next_attempt');
        final until = retry > 0 ? retry : seconds('record_wait_until');
        final reason = CustodyReason.parse(row['record_wait_reason']) ?? CustodyReason.recordCapturePending;
        if (reason == CustodyReason.privacyBlocked) return at(CustodyState.needsUser, reason);
        return at(CustodyState.waitingServer, reason, until > 0 ? until : null);
      }
      return at(CustodyState.queued);
    default: // inProgress, or a status this build does not know: never claim it is safe to act on
      return at(CustodyState.capturing);
  }
}

const _verdicts = {
  CustodyReason.recordCapturePending: ServerVerdict.recordCapturePending,
  CustodyReason.recordCaptureConflict: ServerVerdict.recordCaptureConflict,
  CustodyReason.byokConflict: ServerVerdict.byokConflict,
  CustodyReason.contentInProgress: ServerVerdict.contentInProgress,
  CustodyReason.privacyBlocked: ServerVerdict.privacyBlocked,
  CustodyReason.allowanceHeld: ServerVerdict.allowanceHeld,
  CustodyReason.serverHeld: ServerVerdict.serverHeld,
  CustodyReason.serverRefused: ServerVerdict.refused,
  CustodyReason.tooLarge: ServerVerdict.tooLarge,
  CustodyReason.undecodable: ServerVerdict.undecodable,
  CustodyReason.covered: ServerVerdict.covered,
  CustodyReason.conversationDeleted: ServerVerdict.conversationDeleted,
};

/// The events that should have carried [from] to what the legacy fields now say ([to]). The legacy
/// fields do not record an upload in flight, so a start is inferred before an acceptance.
List<CustodyEvent> custodyEventsBetween(CustodyRow from, CustodyRow to, {required int now}) {
  if (from.state == to.state && from.reason == to.reason && from.proofDigest == to.proofDigest) return const [];
  final reason = to.reason;
  // Get [from] to where an upload could begin.
  final List<CustodyEvent> requeue = switch (from.state) {
    CustodyState.capturing => const [Sealed()],
    CustodyState.sending => [LeaseExpired(now: from.leaseUntil ?? now)],
    CustodyState.serverProcessing => const [JobExpired()],
    CustodyState.waitingServer =>
      from.jobId != null ? const [JobExpired()] : [RetryDue(now: from.nextAttemptAt ?? now)],
    CustodyState.phoneOnly || CustodyState.needsUser => const [ReleasedToCloud()],
    _ => const [],
  };
  // The server can answer about a queued, sent, accepted or waiting recording directly.
  final asked = from.state == CustodyState.capturing ||
          from.state == CustodyState.phoneOnly ||
          from.state == CustodyState.needsUser
      ? requeue
      : const <CustodyEvent>[];
  ServerAnswered answer(ServerVerdict verdict) => ServerAnswered(verdict,
      now: now,
      retryAt: to.nextAttemptAt,
      jobId: to.jobId,
      storedDigest: to.proofDigest,
      currentDigest: to.proofDigest);

  switch (to.state) {
    case CustodyState.capturing:
    case CustodyState.sending:
      return const [];
    case CustodyState.queued:
      return from.state == CustodyState.settledUnproved ? const [ReleasedToCloud()] : requeue;
    case CustodyState.serverProcessing:
      if (from.state == CustodyState.waitingServer && from.jobId != null && from.jobId == to.jobId) {
        return [RetryDue(now: from.nextAttemptAt ?? now)];
      }
      return [
        ...requeue,
        UploadStarted(leaseOwner: 'legacy', leaseUntil: now),
        // A legacy acceptance without a stored job handle still has one on the server.
        ServerAnswered(ServerVerdict.accepted, now: now, jobId: to.jobId ?? 'legacy'),
      ];
    case CustodyState.phoneOnly:
      return [KeptOnPhone(reason ?? CustodyReason.userHeld)];
    case CustodyState.settledUnproved when reason == CustodyReason.transcribedOnPhone:
      return const [TranscribedOnPhone()];
    case CustodyState.waitingServer:
    case CustodyState.needsUser:
    case CustodyState.settledUnproved:
      return [...asked, answer(_verdicts[reason] ?? ServerVerdict.noDisposition)];
    case CustodyState.serverConfirmed:
      return [...asked, answer(ServerVerdict.stored)];
    case CustodyState.reclaimed:
      return [ReclaimRequested(currentDigest: to.proofDigest ?? '')];
    case CustodyState.lost:
      return [BytesLost(reason ?? CustodyReason.fileMissing)];
  }
}

/// What the shadow stores for one legacy change, and whether the machine could follow it.
typedef CustodyShadowStep = ({CustodyRow row, bool agreed});

/// Replays one legacy change from the stored shadow row [prior]. The legacy reading always wins, so
/// one disagreement is counted once and never spreads to later changes.
CustodyShadowStep shadowCustodyStep(CustodyRow? prior, Map<String, dynamic>? before, Map<String, dynamic> after,
    {required int now}) {
  final target = custodyFromLegacy(after);
  if (prior == null) return (row: target, agreed: true);
  var row = prior;
  final oldBytes = before?['file_sha256'], newBytes = after['file_sha256'];
  if (oldBytes != null && newBytes != null && oldBytes != newBytes) row = transition(row, const AudioChanged()).next;
  var legal = true;
  for (final event in custodyEventsBetween(row, target, now: now)) {
    final step = transition(row, event);
    legal = legal && step.accepted;
    row = step.next;
  }
  // `legacySynced` and `socketSent` name what an old row cannot say; the machine has a reason.
  // A queued reason is only history: leaving the pendant's storage is a download, not a dispute.
  final sameReason = row.reason == target.reason ||
      target.state == CustodyState.queued ||
      target.reason == CustodyReason.legacySynced ||
      target.reason == CustodyReason.socketSent ||
      row.reason == CustodyReason.jobExpired ||
      row.reason == CustodyReason.bytesChanged;
  final agreed = legal && row.state == target.state && sameReason && row.proofDigest == target.proofDigest;
  return (row: target, agreed: agreed);
}

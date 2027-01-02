// The one transition owner for a phone recording's custody (SCA-9544). Pure: no I/O, no clock,
// no SQLite. Dispatch and server waits share these transitions with the typed SQLite projection.
// Contract: CUSTODY.md, "Custody state machine (shadow)".

enum CustodyState {
  capturing,
  queued,
  sending,
  serverProcessing,
  waitingServer,
  needsUser,
  phoneOnly,
  settledUnproved,
  serverConfirmed,
  reclaimed,
  lost;

  static CustodyState? parse(Object? name) => values.asNameMap()[name];

  /// The phone holds the recording's sealed bytes.
  bool get holdsBytes => this != capturing && this != reclaimed && this != lost;
}

/// Why a recording is in its state. Persisted by name; never server prose.
enum CustodyReason {
  // queued
  bytesChanged,
  jobExpired,
  onDevice, // still on the pendant or SD card, listed by a legacy row
  // waitingServer
  recordCapturePending,
  recordCaptureConflict,
  byokConflict,
  contentInProgress,
  allowanceHeld,
  serverHeld,
  serverUnavailable,
  serverRefused,
  unknownAnswer,
  // needsUser
  tooLarge,
  undecodable,
  signedOut,
  privacyBlocked,
  // phoneOnly
  userHeld,
  onDeviceTranscription,
  keptForAllowance,
  outsideRecoveryWindow,
  playbackCopy,
  // settledUnproved
  covered,
  silenceProved,
  noDisposition,
  conversationDeleted,
  transcribedOnPhone,
  socketSent,
  emptyRing,
  legacySynced,
  // lost
  ringOverwrite,
  diskFull,
  fileMissing;

  static CustodyReason? parse(Object? name) => values.asNameMap()[name];
}

enum CustodyRoute {
  cloud,
  phone;

  static CustodyRoute? parse(Object? name) => values.asNameMap()[name];
}

/// One recording's custody. Times are unix seconds.
class CustodyRow {
  const CustodyRow(
    this.state, {
    this.reason,
    this.route = CustodyRoute.cloud,
    this.nextAttemptAt,
    this.attempts = 0,
    this.leaseOwner,
    this.leaseUntil,
    this.jobId,
    this.proofDigest,
  });

  final CustodyState state;
  final CustodyReason? reason;
  final CustodyRoute route;
  final int? nextAttemptAt;
  final int attempts;
  final String? leaseOwner;
  final int? leaseUntil;
  final String? jobId;

  /// SHA-256 of the bytes the server proved it stored. Only [AudioChanged] clears it.
  final String? proofDigest;

  /// The same recording in another state. Everything that belongs to the old state (reason, wait,
  /// lease, job) is dropped unless given; attempts, route and proof stay with the recording.
  CustodyRow _to(
    CustodyState state, {
    CustodyReason? reason,
    CustodyRoute? route,
    int? nextAttemptAt,
    int? attempts,
    String? leaseOwner,
    int? leaseUntil,
    String? jobId,
    String? proofDigest,
  }) =>
      CustodyRow(
        state,
        reason: reason,
        route: route ?? this.route,
        nextAttemptAt: nextAttemptAt,
        attempts: attempts ?? this.attempts,
        leaseOwner: leaseOwner,
        leaseUntil: leaseUntil,
        jobId: jobId,
        proofDigest: proofDigest ?? this.proofDigest,
      );

  @override
  bool operator ==(Object other) =>
      other is CustodyRow &&
      other.state == state &&
      other.reason == reason &&
      other.route == route &&
      other.nextAttemptAt == nextAttemptAt &&
      other.attempts == attempts &&
      other.leaseOwner == leaseOwner &&
      other.leaseUntil == leaseUntil &&
      other.jobId == jobId &&
      other.proofDigest == proofDigest;

  @override
  int get hashCode =>
      Object.hash(state, reason, route, nextAttemptAt, attempts, leaseOwner, leaseUntil, jobId, proofDigest);

  @override
  String toString() => 'CustodyRow(${state.name}, ${reason?.name}, next=$nextAttemptAt, attempts=$attempts, '
      'job=${jobId != null}, proof=${proofDigest != null})';
}

/// What one server answer means for custody, whichever uploader received it.
enum ServerVerdict {
  accepted,
  stored,
  covered,
  silenceProved,
  noDisposition,
  conversationDeleted,
  recordCapturePending,
  recordCaptureConflict,
  byokConflict,
  contentInProgress,
  privacyBlocked,
  allowanceHeld,
  serverHeld,
  keptOnDevice,
  tooLarge,
  undecodable,
  signedOut,
  refused,
  unavailable,
  unknown;

  /// The single reading of an upload or job-poll answer. An answer nobody recognises is retried and
  /// never proves or settles anything.
  static ServerVerdict classify({required int statusCode, String? reasonCode, String? disposition}) {
    switch (reasonCode) {
      case 'record_capture_pending':
        return recordCapturePending;
      case 'record_capture_conflict':
        return recordCaptureConflict;
      case 'record_capture_byok_conflict':
        return byokConflict;
      case 'sync_content_in_progress':
        return contentInProgress;
      case 'allowance_held':
        return allowanceHeld;
      case 'batch_unit_held':
        return serverHeld;
      case 'kept_on_device':
        return keptOnDevice;
      case 'audio_decode_failed':
        return undecodable;
      case 'too_large' || 'too_many_parts':
        return tooLarge;
      case 'conversation_deleted':
        return conversationDeleted;
      case final String code when code.endsWith('_privacy_blocked'):
        return privacyBlocked;
    }
    if (statusCode == 202) return accepted;
    if (statusCode == 200) {
      return switch (disposition) {
        'stored' => stored,
        'covered' => covered,
        'silence_proved' => silenceProved,
        null || 'unproved' => noDisposition,
        _ => unknown,
      };
    }
    if (statusCode == 401) return signedOut;
    if (statusCode == 413) return tooLarge;
    if (statusCode == 400) return refused;
    if (statusCode == 429 || statusCode >= 500) return unavailable;
    return unknown;
  }
}

/// One part of a per-part receipt (`parts: [original_stored | silent]`, SCA-11601 PR-4).
enum PartReceipt { originalStored, silent }

sealed class CustodyEvent {
  const CustodyEvent();
}

/// The recorder closed the file: its bytes are durable and will not grow.
class Sealed extends CustodyEvent {
  const Sealed();
}

class UploadStarted extends CustodyEvent {
  const UploadStarted({required this.leaseOwner, required this.leaseUntil, this.retryAdmitted = false});

  /// Set only after the upload gate accepted a retry. The durable deadline
  /// still describes the last refusal until the new attempt gets an answer.
  final bool retryAdmitted;
  final String leaseOwner;
  final int leaseUntil;
}

/// An uploader died, or its connection ended, before any answer.
class LeaseExpired extends CustodyEvent {
  const LeaseExpired({required this.now});
  final int now;
}

class ServerAnswered extends CustodyEvent {
  const ServerAnswered(this.verdict,
      {required this.now, this.retryAt, this.jobId, this.storedDigest, this.currentDigest});
  final ServerVerdict verdict;
  final int now;

  /// The server's own retry time; the verdict's default wait applies without one.
  final int? retryAt;
  final String? jobId;

  /// For [ServerVerdict.stored]: the digest that was sent, and the file's digest right now.
  final String? storedDigest, currentDigest;
}

/// Reserved for SCA-11601 PR-4, which the server does not send yet: always refused until it does.
class PartsAnswered extends CustodyEvent {
  const PartsAnswered(this.parts);
  final List<PartReceipt> parts;
}

/// The server no longer knows the job (404, 410 or expired).
class JobExpired extends CustodyEvent {
  const JobExpired();
}

class RetryDue extends CustodyEvent {
  const RetryDue({required this.now});
  final int now;
}

class KeptOnPhone extends CustodyEvent {
  const KeptOnPhone(this.reason);
  final CustodyReason reason;
}

/// The user, a plan change or a new sign-in sends the recording to the cloud path.
class ReleasedToCloud extends CustodyEvent {
  const ReleasedToCloud();
}

class TranscribedOnPhone extends CustodyEvent {
  const TranscribedOnPhone();
}

class SignedOut extends CustodyEvent {
  const SignedOut();
}

/// The file's bytes were replaced (for example a codec repair). The only event that drops proof.
class AudioChanged extends CustodyEvent {
  const AudioChanged();
}

/// Automatic cleanup asks to delete the phone copy.
class ReclaimRequested extends CustodyEvent {
  const ReclaimRequested({required this.currentDigest});
  final String currentDigest;
}

class BytesLost extends CustodyEvent {
  const BytesLost(this.reason);
  final CustodyReason reason;
}

/// What the caller must do after committing the next row. An intent, never a side effect taken here.
enum CustodyEffect { none, upload, pollJob, scheduleRetry, askUser, deleteLocalBytes, reportLoss }

class CustodyTransition {
  const CustodyTransition(this.next, this.effect, {this.accepted = true});

  final CustodyRow next;
  final CustodyEffect effect;

  /// False when [next] is the unchanged row because the event is illegal in its state.
  final bool accepted;
}

const _shortWaitSeconds = 30;
const _daySeconds = 24 * 60 * 60;

bool isCustodyDigest(String? digest) => digest != null && RegExp(r'^[0-9a-f]{64}$').hasMatch(digest);

/// The next custody of [row] after [event]. Total: every state answers every event, and an illegal
/// one changes nothing.
CustodyTransition transition(CustodyRow row, CustodyEvent event) {
  final state = row.state;
  CustodyTransition refuse() => CustodyTransition(row, CustodyEffect.none, accepted: false);
  CustodyTransition ignore() => CustodyTransition(row, CustodyEffect.none);
  CustodyTransition queue([CustodyReason? reason]) =>
      CustodyTransition(row._to(CustodyState.queued, reason: reason, route: CustodyRoute.cloud), CustodyEffect.upload);

  if (state == CustodyState.reclaimed || state == CustodyState.lost) return refuse();

  switch (event) {
    case Sealed():
      return state == CustodyState.capturing ? queue() : refuse();

    case UploadStarted():
      final admitted = event.retryAdmitted &&
          row.jobId == null &&
          (state == CustodyState.waitingServer || state == CustodyState.needsUser);
      if (state != CustodyState.queued && !admitted) return refuse();
      return CustodyTransition(
          row._to(CustodyState.sending,
              leaseOwner: event.leaseOwner, leaseUntil: event.leaseUntil, attempts: row.attempts + 1),
          CustodyEffect.none);

    case LeaseExpired():
      if (state != CustodyState.sending || (row.leaseUntil ?? 0) > event.now) return refuse();
      return queue();

    case ServerAnswered():
      return _answer(row, event);

    case PartsAnswered():
      return refuse();

    case JobExpired():
      final hasJob =
          state == CustodyState.serverProcessing || (state == CustodyState.waitingServer && row.jobId != null);
      return hasJob ? queue(CustodyReason.jobExpired) : refuse();

    case RetryDue():
      if (state != CustodyState.waitingServer || (row.nextAttemptAt ?? 0) > event.now) return refuse();
      if (row.jobId == null) return queue();
      return CustodyTransition(row._to(CustodyState.serverProcessing, jobId: row.jobId), CustodyEffect.pollJob);

    case KeptOnPhone():
      if (state == CustodyState.sending ||
          state == CustodyState.settledUnproved ||
          state == CustodyState.serverConfirmed) {
        return refuse();
      }
      return CustodyTransition(
          row._to(CustodyState.phoneOnly, reason: event.reason, route: CustodyRoute.phone), CustodyEffect.none);

    case ReleasedToCloud():
      return state == CustodyState.phoneOnly || state == CustodyState.needsUser ? queue() : refuse();

    case TranscribedOnPhone():
      if (state != CustodyState.phoneOnly) return refuse();
      return CustodyTransition(
          row._to(CustodyState.settledUnproved, reason: CustodyReason.transcribedOnPhone), CustodyEffect.none);

    case SignedOut():
      // An accepted job finishes without the phone; only work the phone must still do is blocked.
      final blocked = state == CustodyState.queued ||
          state == CustodyState.sending ||
          (state == CustodyState.waitingServer && row.jobId == null);
      if (!blocked) return ignore();
      return CustodyTransition(row._to(CustodyState.needsUser, reason: CustodyReason.signedOut), CustodyEffect.askUser);

    case AudioChanged():
      if (state == CustodyState.capturing) return refuse();
      // A deliberate local hold outlives the repair; every other old answer was about other bytes.
      final held = state == CustodyState.phoneOnly;
      return CustodyTransition(
          CustodyRow(held ? state : CustodyState.queued,
              reason: held ? row.reason : CustodyReason.bytesChanged, route: held ? row.route : CustodyRoute.cloud),
          held ? CustodyEffect.none : CustodyEffect.upload);

    case ReclaimRequested():
      // The only automatic deletion: proved bytes, and exactly the bytes on disk now.
      if (state != CustodyState.serverConfirmed ||
          !isCustodyDigest(row.proofDigest) ||
          event.currentDigest != row.proofDigest) {
        return refuse();
      }
      return CustodyTransition(row._to(CustodyState.reclaimed), CustodyEffect.deleteLocalBytes);

    case BytesLost():
      // The server holds the bytes, so a vanished phone copy is not a loss.
      if (state == CustodyState.serverConfirmed) {
        return CustodyTransition(row._to(CustodyState.reclaimed), CustodyEffect.none);
      }
      return CustodyTransition(row._to(CustodyState.lost, reason: event.reason), CustodyEffect.reportLoss);
  }
}

CustodyTransition _answer(CustodyRow row, ServerAnswered event) {
  final state = row.state;
  CustodyTransition refuse() => CustodyTransition(row, CustodyEffect.none, accepted: false);

  if (state == CustodyState.capturing) return refuse();
  // Proof never downgrades while the bytes are unchanged: a late answer is heard and ignored.
  if (state == CustodyState.serverConfirmed) return CustodyTransition(row, CustodyEffect.none);

  if (event.verdict == ServerVerdict.stored) {
    if (!isCustodyDigest(event.storedDigest)) return refuse();
    if (event.storedDigest != event.currentDigest) {
      return CustodyTransition(row._to(CustodyState.queued, reason: CustodyReason.bytesChanged), CustodyEffect.upload);
    }
    return CustodyTransition(
        row._to(CustodyState.serverConfirmed, proofDigest: event.storedDigest), CustodyEffect.none);
  }

  // Settled without proof: retries have stopped, so only a stored receipt can still matter.
  if (state == CustodyState.settledUnproved) return CustodyTransition(row, CustodyEffect.none);
  // Nothing was asked of the server in these states.
  if (state == CustodyState.phoneOnly || state == CustodyState.needsUser) return refuse();

  CustodyTransition settle(CustodyReason reason) =>
      CustodyTransition(row._to(CustodyState.settledUnproved, reason: reason), CustodyEffect.none);
  CustodyTransition ask(CustodyReason reason) =>
      CustodyTransition(row._to(CustodyState.needsUser, reason: reason), CustodyEffect.askUser);
  CustodyTransition wait(CustodyReason reason, int seconds, {bool keepJob = false}) => CustodyTransition(
      row._to(CustodyState.waitingServer,
          reason: reason,
          nextAttemptAt: event.retryAt ?? event.now + seconds,
          jobId: keepJob ? event.jobId ?? row.jobId : null),
      CustodyEffect.scheduleRetry);

  switch (event.verdict) {
    case ServerVerdict.accepted:
      final job = event.jobId ?? row.jobId;
      if (job == null || state == CustodyState.queued) return refuse();
      return CustodyTransition(row._to(CustodyState.serverProcessing, jobId: job), CustodyEffect.pollJob);
    case ServerVerdict.covered:
      return settle(CustodyReason.covered);
    case ServerVerdict.silenceProved:
      return settle(CustodyReason.silenceProved);
    case ServerVerdict.noDisposition:
      return settle(CustodyReason.noDisposition);
    case ServerVerdict.conversationDeleted:
      return settle(CustodyReason.conversationDeleted);
    case ServerVerdict.contentInProgress:
      return wait(CustodyReason.contentInProgress, _shortWaitSeconds);
    case ServerVerdict.recordCapturePending:
      return wait(CustodyReason.recordCapturePending, _shortWaitSeconds);
    case ServerVerdict.recordCaptureConflict:
      return wait(CustodyReason.recordCaptureConflict, _daySeconds);
    case ServerVerdict.byokConflict:
      return wait(CustodyReason.byokConflict, _daySeconds);
    case ServerVerdict.allowanceHeld:
      return wait(CustodyReason.allowanceHeld, _daySeconds, keepJob: true);
    case ServerVerdict.serverHeld:
      return wait(CustodyReason.serverHeld, _daySeconds, keepJob: true);
    case ServerVerdict.refused:
      return wait(CustodyReason.serverRefused, _daySeconds);
    case ServerVerdict.unavailable:
      return wait(CustodyReason.serverUnavailable, _shortWaitSeconds, keepJob: true);
    case ServerVerdict.unknown:
      return wait(CustodyReason.unknownAnswer, _daySeconds, keepJob: true);
    case ServerVerdict.keptOnDevice:
      return CustodyTransition(
          row._to(CustodyState.phoneOnly, reason: CustodyReason.keptForAllowance, route: CustodyRoute.phone),
          CustodyEffect.none);
    case ServerVerdict.tooLarge:
      return ask(CustodyReason.tooLarge);
    case ServerVerdict.undecodable:
      return ask(CustodyReason.undecodable);
    case ServerVerdict.privacyBlocked:
      return ask(CustodyReason.privacyBlocked);
    case ServerVerdict.signedOut:
      return ask(CustodyReason.signedOut);
    case ServerVerdict.stored:
      return refuse(); // handled above
  }
}

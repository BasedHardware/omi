"""Per-unit handoff; ordinary worker tokens and upload ownership never transfer."""

import logging
import math
from typing import Any
from uuid import uuid4

from google.api_core.exceptions import FailedPrecondition

from database.batch_pipeline_staging import (
    result_attach_retirement_enabled,
    retire_attached_result,
    run_result_attach,
)
from database.batch_privacy_cert import post_intake_scope
from database.firestore_read_origin import read_origin
from database.batch_pipeline_recovery_fence import RecoveryFence
from database.batch_pipeline_legacy_period import record_period
from database.batch_pipeline_policy import (
    PROCESS_ENVIRONMENT,
    load_stage_policy,
    stage_in_transaction,
    record_policy_observations,
)
from database.batch_pipeline_projection_protocol import ProjectionBlocked, normalized_binding
from config.batch_language_recovery import MAX_AUDIO_SECONDS, SPEECH_FLOOR_SECONDS, below_speech_floor, language_guarded
from config.batch_pipeline_empty_asr import parked_empty_asr_max_per_hour
from config.batch_paid_attempt import attempted, renewed, retryable
from utils.batch_pipeline.correctness_metrics import record as record_correctness, record_recovery_settlement
from utils.batch_pipeline.contracts import (
    WorkResult,
    held_vad_census,
    held_silence_allowed,
    held_result_allowed,
    worker_vad_speech,
)
from utils.batch_pipeline.scheduler import Scheduler, owner_key
from utils.batch_pipeline.input_retention import (
    age_deleted,
    held_input_leg,
    input_expiring,
    staged_at,
    staged_enqueue,
    TERMINAL_SECONDS,
)
from utils.batch_pipeline.held_terminal import AUDIO_DELETED, RETAINED_DIGEST_CHANGED, refused_for_good
from database.batch_pipeline_allowance_hold import OWNERS as ALLOWANCE_OWNERS, STATE as ALLOWANCE_HELD
from config.batch_pipeline import batch_held_dead_letter_enabled, HELD_DEAD_LETTER_SECONDS
from utils.batch_pipeline.vendor_route_contracts import CUT_FIELD
from utils.observability.fallback import record_fallback
from utils.observability.reasons import DispatchRefusalReason

# A receipt proves words existed, but deliberately contains no transcript.
# Permit one replacement recognition only after the original intent's dwell.
MISSING_RESULT_DWELL_SECONDS = 900
MAX_MISSING_RESULT_RETRIES = 1
logger = logging.getLogger(__name__)


def has_words_receipt(marker):
    receipts = marker.get('recognizers') or {}
    if not isinstance(receipts, dict):
        return False
    return any(
        isinstance(receipt, dict)
        and receipt.get('provider') == provider
        and receipt.get('outcome') == 'words'
        and type(receipt.get('word_count')) is int
        and receipt['word_count'] > 0
        for provider, receipt in receipts.items()
        if provider in {'modulate', 'soniox'}
    )


# The first recognizer answered and the second has not been asked yet: kept on the marker while the unit waits.
FIRST_ANSWER = 'first_answer'


def first_answer(marker):
    """The settled answer of the first recognizer, if it is certain that the second was never asked; else None.

    A second that was refused, or claimed without its billable request leaving (``sent``), was not asked. Words of
    the first alone are no such answer: its transcript may only be lost, see ``retry_missing_result``."""
    receipts = marker.get('recognizers') or {}
    first, second = receipts.get('modulate') or {}, receipts.get('soniox')
    if marker.get('paid_state') or marker.get('paid_attempt'):
        return None
    if second is None:
        return first if first.get('outcome') in {'empty', 'error'} else None
    unasked = second.get('outcome') == 'refused' or (second.get('outcome') == 'started' and second.get('sent') is False)
    return first if unasked and first.get('outcome') in {'empty', 'words', 'error'} else None


def _await_second(job, answer):
    """Give the running intent back with the first answer on it. Only the second recognizer is asked later."""
    marker = {k: v for k, v in job['recovery'].items() if k not in {'provider', 'started_at', 'recognizers'}}
    job['recovery'] = {**marker, FIRST_ANSWER: answer}
    job['recovery_state'] = 'prepared'


def has_speech_floor_intent(marker):
    """A token-bound no-vendor floor close, kept separate from paid words receipts."""
    intent = marker.get('no_vendor_call') if isinstance(marker, dict) else None
    if not isinstance(intent, dict) or set(intent) != {'version', 'reason', 'vad_speech_seconds', 'floor_seconds'}:
        return False
    measured, floor = intent['vad_speech_seconds'], intent['floor_seconds']
    return (
        type(intent['version']) is int
        and intent['version'] == 1
        and intent['reason'] == 'speech_floor'
        and type(measured) in {int, float}
        and math.isfinite(measured)
        and type(floor) in {int, float}
        and math.isfinite(floor)
        and 0 < floor <= 10
        and 0 <= measured < floor
        and not marker.get('recognizers')
        and not marker.get('paid_attempt')
        and not marker.get('paid_state')
    )


def speech_floor_intent_matches(marker, floor_limit_seconds, measured_seconds):
    if not has_speech_floor_intent(marker):
        return False
    intent = marker['no_vendor_call']
    return intent['floor_seconds'] == floor_limit_seconds and intent['vad_speech_seconds'] == measured_seconds


def _entitled_for_allowance_release(owner_id: str) -> bool:
    """Live batch-lane entitlement verification; transient or invalid usage fails closed."""
    from config.support_credit import enabled as support_credit_enabled
    from database._client import get_data_plane_firestore_client
    from utils.stt_cap_dispatch import funded_allowance
    from utils.subscription import TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS
    from utils.support_credit import read_credit

    try:
        credit = (
            read_credit(owner_id, firestore_client=get_data_plane_firestore_client())
            if support_credit_enabled()
            else None
        )
        allowance = funded_allowance(owner_id, lane='batch', support_credit=credit)
    except Exception:
        return False
    if allowance.reason in TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS:
        return False
    return bool(allowance.managed)


def _active_operator_intent(job: dict) -> bool:
    return any(
        isinstance(job.get(key), dict) and job[key].get('state') not in {'completed', 'failed_held'}
        for key in ('silence_disposition', 'terminal_disposition', 'speech_redrive')
    )


def _allowance_staging_fences_ok(job: dict, existing: dict, now: float, *, allow_dead: bool) -> bool:
    allowance_dead = allow_dead and input_expiring(job) and job.get('input_expiring_leg') == 'allowance'
    if held_input_leg(job) != 'allowance' and not allowance_dead:
        return False
    if allow_dead and job.get('state') != 'dead' and held_input_leg(job) != 'allowance':
        return False
    if staged_enqueue(job) is None or job.get('result') or existing:
        return False
    if job.get('source_alias_of') or job.get('source_alias') or job.get('token'):
        return False
    lease = job.get('lease_until', 0)
    if type(lease) not in (int, float) or not math.isfinite(lease) or lease > now:
        return False
    route = job.get('stt_route')
    if route is not None and (not isinstance(route, dict) or route.get('stt_route') == 'provider'):
        return False
    return not _active_operator_intent(job)


def _decrement_allowance_hold(tx: Any, hold: dict[str, Any] | None, owner_key_value: str) -> None:
    if not hold:
        return
    hold['held_count'] = max(0, hold.get('held_count', 0) - 1)
    hold['active'] = hold['held_count'] > 0
    tx.put(ALLOWANCE_OWNERS, owner_key_value, hold)


RECOVERY_WALK_CURSOR = 'quarantine_recovery_walk'
RECOVERY_PARK_CURSOR = 'quarantine_recovery_park'
RECOVERY_PARKED_EMPTY_ASR_CURSOR = 'quarantine_recovery_parked_empty_asr'
RECOVERY_PARKED_LANGUAGE_CURSOR = 'quarantine_recovery_parked_language'
# Most parked rows are never retried, so re-reading a finished walk at once would only buy reads.
PARKED_EMPTY_ASR_WALK_INTERVAL_SECONDS = 86400


def recovery_walk_cursor(store, key=RECOVERY_WALK_CURSOR):
    return store.run(lambda tx: tx.get('control', key))


def checkpoint_recovery_walk(store, previous, after, key=RECOVERY_WALK_CURSOR):
    def commit(tx):
        if tx.get('control', key) == previous:
            tx.put('control', key, {'after': after, 'revision': previous.get('revision', 0) + 1})

    store.run(commit)


def empty_asr_hour_count(cursor, hour_bucket: int) -> int | None:
    """Never reset a newer bucket on clock skew or grant fresh capacity on a corrupt counter."""
    if 'hour_bucket' not in cursor and 'hour_count' not in cursor:
        return 0
    bucket = cursor.get('hour_bucket')
    if type(bucket) is not int or bucket > hour_bucket:
        return None
    if bucket < hour_bucket:
        return 0
    count = cursor.get('hour_count')
    return count if type(count) is int and count >= 0 else None


def empty_asr_walk_start(cursor, scope: str | None, now: float) -> float | None:
    """Start time of the walk to carry on or begin; None while a finished one is under a day old.

    Anything missing or unreadable begins a walk now, so it is recorded and cannot repeat at once.
    """
    started = cursor.get('walk_started_at')
    usable = (
        type(started) in (int, float)
        and math.isfinite(started)
        and started - now < PARKED_EMPTY_ASR_WALK_INTERVAL_SECONDS
        and cursor.get('scope') == scope
    )
    if cursor.get('walk_complete') is not True:
        return started if usable else now
    return None if usable and now - started < PARKED_EMPTY_ASR_WALK_INTERVAL_SECONDS else now


def checkpoint_empty_asr_parked_walk(store, previous, *, after, scope, walk_started_at, walk_complete):
    """Only the walk advances revision. Preserve charges committed since this page was read."""

    def commit(tx):
        current = tx.get('control', RECOVERY_PARKED_EMPTY_ASR_CURSOR)
        revision = current.get('revision', 0)
        if revision == previous.get('revision', 0):
            current.update(
                after=after,
                scope=scope,
                walk_started_at=walk_started_at,
                walk_complete=walk_complete,
                revision=revision + 1,
            )
            tx.put('control', RECOVERY_PARKED_EMPTY_ASR_CURSOR, current)

    store.run(commit)


# Any of these on a recovery marker means a provider attempt was started or settled.
RECOVERY_ATTEMPT_KEYS = (
    'started_at',
    'settled_at',
    'recognizers',
    'provider',
    'paid_attempt',
    'missing_result_history',
    FIRST_ANSWER,
)


def empty_asr_recovery_unattempted(job, now):
    """A never-attempted non-language empty_asr worker hold with usable staged input (#28410, #28519)."""
    if not isinstance(job, dict) or job.get('quarantine_reason') != 'worker_failed':
        return False
    worker_failure = job.get('worker_failure')
    if not isinstance(worker_failure, dict) or worker_failure.get('reason') != 'empty_asr':
        return False
    if language_guarded(job):
        return False
    marker = job.get('recovery') or {}
    if not isinstance(marker, dict) or any(key in marker for key in RECOVERY_ATTEMPT_KEYS):
        return False
    if any(job.get(key) for key in ('silence_disposition', 'terminal_disposition', 'speech_redrive')):
        return False
    staged = staged_enqueue(job)
    return staged is not None and not (age_deleted(job) and now - staged >= TERMINAL_SECONDS)


def held_recovery_can_prepare(job):
    marker = job.get('recovery') or {}
    if _active_operator_intent(job):
        return False
    settled = marker.get('settled_at')
    redriven = job.get('held_requeued_at')
    quarantined = job.get('quarantined_at')
    if (
        isinstance(settled, (int, float))
        and isinstance(redriven, (int, float))
        and isinstance(quarantined, (int, float))
        and not any(isinstance(stamp, bool) for stamp in (settled, redriven, quarantined))
    ):
        # A fenced redrive created a later worker attempt. Its quarantine
        # cannot reuse the settled recovery token from the previous episode.
        if 0 < settled <= redriven <= quarantined:
            return True
    # Never replace a provider attempt solely because a row says "held".
    return not any(key in marker for key in RECOVERY_ATTEMPT_KEYS)


def language_recovery_unattempted(job, now):
    """A language-guarded hold that no recovery, redrive or disposition has touched, whose staged
    input still exists: ordinary language recovery is still its path (#28410). Age ends only
    inputs the staging bucket still deletes by age (#27930)."""
    if not isinstance(job, dict):
        return False
    marker = job.get('recovery') or {}
    staged = staged_enqueue(job)
    return (
        language_guarded(job)
        and isinstance(marker, dict)
        and not any(key in marker for key in RECOVERY_ATTEMPT_KEYS)
        and not any(job.get(key) for key in ('silence_disposition', 'terminal_disposition', 'speech_redrive'))
        and staged is not None
        and not (age_deleted(job) and now - staged >= TERMINAL_SECONDS)
    )


class RecoveryStore(RecoveryFence):
    # Serving workers resolve an unpinned part from their own env; operator
    # subclasses replace this with explicit server settings or None (refuse).
    server_flags: Any = PROCESS_ENVIRONMENT

    def _run(self, body):
        # Recovery operates on admitted work. Scope both the explicit fence
        # and the buffered-write fence to the existing post-intake certificate.
        # A miss still walks live and uses the store's bounded contention retry.
        with post_intake_scope():
            return self.store.run(body)

    def expire_held(self, segment_id, now):
        if not batch_held_dead_letter_enabled():
            return 'disabled'

        def commit(tx):
            job, _ = self.checked(tx, segment_id)
            if expire_input_in_transaction(tx, job, now):
                return 'expired'
            return expire_held_in_transaction(tx, job, now)

        return self.store.run(commit)

    def park_quarantined(self, segment_id, now, *, before):
        """Remove a dormant GPU hold from queues while its staged input is still recoverable."""

        def commit(tx):
            job, _ = self.checked(tx, segment_id)
            quarantined_at = job.get('quarantined_at', 0)
            unparked_at = job.get('empty_asr_unparked_at')
            staged = staged_enqueue(job)
            recently_unparked = (
                job.get('recovery_state') == 'held'
                and isinstance(unparked_at, (int, float))
                and not isinstance(unparked_at, bool)
                and math.isfinite(unparked_at)
                and unparked_at >= before
            )
            if (
                recently_unparked
                or type(quarantined_at) not in (float, int)
                or not 0 < quarantined_at < before
                or staged is None
                or (age_deleted(job) and now - staged >= TERMINAL_SECONDS)
                or not Scheduler.held_requeue_eligible(tx, job, now, allow_dead=False)
            ):
                return False
            job.update(state='quarantine_parked', recovery_state='parked', quarantine_parked_at=now)
            tx.put('jobs', segment_id, job)
            return True

        return self._run(commit)

    def unpark_empty_asr(self, segment_id, owner_id, *, clock):
        """Return a parked, never-attempted non-language empty_asr hold to quarantined/held (#28410)."""

        def commit(tx):
            job, binding = self.checked(tx, segment_id)
            cursor = tx.get('control', RECOVERY_PARKED_EMPTY_ASR_CURSOR)
            # Sample on each transaction attempt, including a retry across a UTC hour boundary.
            now = clock()
            if (
                binding.owner_id != owner_id
                or job.get('state') != 'quarantine_parked'
                or job.get('recovery_state') != 'parked'
                or not empty_asr_recovery_unattempted(job, now)
                or not Scheduler.held_requeue_eligible(tx, job, now)
            ):
                return 'refused'
            hour_bucket = int(now // 3600)
            count = empty_asr_hour_count(cursor, hour_bucket)
            if count is None or count >= parked_empty_asr_max_per_hour():
                return 'rate_limited'
            cursor.update(hour_bucket=hour_bucket, hour_count=count + 1)
            tx.put('control', RECOVERY_PARKED_EMPTY_ASR_CURSOR, cursor)
            job.pop('quarantine_parked_at', None)
            job.update(
                state='quarantined',
                recovery_state='held',
                empty_asr_unparked_at=now,
                held_deadline_at=now + HELD_DEAD_LETTER_SECONDS,
            )
            tx.put('jobs', segment_id, job)
            return 'unparked'

        return self._run(commit)

    def unpark_language(self, segment_id, owner_id, now):
        """Return a parked, never-attempted language hold to quarantined/held for ordinary recovery (#28410).

        The content/privacy CAS and dormant-hold checks of requeue_quarantined, without the GPU ring that
        refuses this audio. A fresh held deadline keeps the dead-letter tick off it while recovery prepares.
        """

        def commit(tx):
            job, binding = self.checked(tx, segment_id)
            if (
                binding.owner_id != owner_id
                or job.get('state') != 'quarantine_parked'
                or job.get('recovery_state') != 'parked'
                or not language_recovery_unattempted(job, now)
                or not Scheduler.held_requeue_eligible(tx, job, now)
            ):
                return False
            job.pop('quarantine_parked_at', None)
            job.update(
                state='quarantined',
                recovery_state='held',
                language_unparked_at=now,
                held_deadline_at=now + HELD_DEAD_LETTER_SECONDS,
            )
            tx.put('jobs', segment_id, job)
            return True

        return self._run(commit)

    def requeue_quarantined(self, segment_id, now, *, dead_before=None, expected_job=None):
        """Operator and nightly entry: retain the content/privacy ownership CAS.

        Emit only a committed, newly spent held re-drive. Staging-input repairs
        (expected_job) do not consume grants or feed production paging.
        """

        def commit(tx):
            job, _ = self.checked(tx, segment_id)
            if expected_job is not None and job != expected_job:
                return None
            if dead_before is not None:
                expired_at = job.get('held_expired_at')
                if (
                    job.get('state') != 'dead'
                    or job.get('dead_letter_reason') != 'held_expired'
                    or isinstance(expired_at, bool)
                    or not isinstance(expired_at, (int, float))
                    or not math.isfinite(expired_at)
                    or expired_at >= dead_before
                ):
                    return None
            if dead_before is not None and refused_for_good(job):
                # Deleted audio, or a source that can never satisfy its
                # manifest: nightly maintenance must not spend a requeue on it.
                return None
            return Scheduler.requeue_quarantined_in_transaction(tx, job, now, account=expected_job is None)

        outcome = self.store.run(commit)
        if outcome is not None and outcome.spent:
            from utils.backlog_metrics import record_transition

            record_transition('held_redrive_budget_spent')
        return outcome is not None

    def release_allowance_input(self, segment_id, now, *, expected_job=None, entitled=None):
        """Release an allowance staging hold (pre-expiry or input_expiring terminal) only when entitled."""
        if expected_job is not None:
            candidate_uid = expected_job.get('owner_id')
            if not isinstance(candidate_uid, str) or not candidate_uid:
                return False
        else:
            _, binding = self.store.run(lambda tx: self.checked(tx, segment_id))
            candidate_uid = binding.owner_id
        allowed = (
            bool(entitled(candidate_uid))
            if callable(entitled)
            else (bool(entitled) if entitled is not None else _entitled_for_allowance_release(candidate_uid))
        )
        if not allowed:
            return False

        def commit(tx):
            job, binding = self.checked(tx, segment_id)
            if expected_job is not None and job != expected_job:
                return False
            if binding.owner_id != candidate_uid:
                return False
            existing = tx.get('results', segment_id)
            if not _allowance_staging_fences_ok(job, existing, now, allow_dead=True):
                return False
            previous_state = job.get('state')
            hold = tx.get(ALLOWANCE_OWNERS, job['owner_key']) if previous_state == ALLOWANCE_HELD else None
            if hold is not None:
                _decrement_allowance_hold(tx, hold, job['owner_key'])
            if previous_state == 'dead':
                for key in ('dead_letter_reason', 'input_expiring_at', 'input_expiring_leg'):
                    job.pop(key, None)
            Scheduler.release_allowance_in_transaction(tx, job, now)
            return True

        return bool(self.store.run(commit))

    def prepare(self, segment_id, owner_id, now):
        load_stage_policy(self.store, segment_id, 'recovery', server_flags=self.server_flags)
        # Generated outside the retryable transaction; a lost reply is reconciled
        # by rereading this same intent, never by issuing a second provider call.
        token = uuid4().hex

        def commit(tx):
            job, binding = self.checked(tx, segment_id)
            result = tx.get('results', segment_id)
            if (
                binding.owner_id != owner_id
                or job.get('state') != 'quarantined'
                or job.get('quarantine_reason') != 'worker_failed'
                or job.get('token')
                or job.get('lease_until', 0) > now
                or job.get('merge_pending') is not False
                or job.get('result')
                or result
            ):
                return None
            if job.get('recovery_state') == 'held' and held_recovery_can_prepare(job):
                previous = job.get('recovery') or {}
                job.pop('recovery_wake', None)
                job['recovery'] = {
                    'token': token,
                    'epoch': previous.get('epoch', 0) + 1,
                    'privacy_generation': binding.privacy_generation,
                    'prepared_at': now,
                }
                job['recovery_state'] = 'prepared'
                tx.put('jobs', segment_id, job)
            return job if job.get('recovery_state') in {'prepared', 'running'} else None

        return self._run(commit)

    def claim_wake(self, segment_id, token, now, lease_seconds, *, queue='', expected_seq=0):
        """Reserve the next delivery wake for a prepared intent.

        Scheduling metadata only: it never authorizes a provider call (start()
        remains the sole paid-intent fence). Returns the new wake sequence, or
        None while a wake is still leased or another sweeper already advanced it
        (``expected_seq`` is a compare-and-set on the wake the caller inspected).
        """

        def commit(tx):
            job, _ = self.checked(tx, segment_id)
            if (
                job.get('state') != 'quarantined'
                or job.get('recovery_state') != 'prepared'
                or job.get('recovery', {}).get('token') != token
            ):
                return None
            wake = job.get('recovery_wake') or {}
            current = wake.get('seq', 0) if wake.get('token') == token else 0
            if current != expected_seq or (wake.get('token') == token and wake.get('wake_until', 0) > now):
                return None
            job['recovery_wake'] = {
                'token': token,
                'seq': current + 1,
                'wake_until': now + lease_seconds,
                'queue': queue,
            }
            tx.put('jobs', segment_id, job)
            return current + 1

        return self._run(commit)

    def extend_wake(self, segment_id, token, seq, now, lease_seconds, *, probe_error=False):
        """Keep wake ``seq`` leased because its task still exists (or custody is unknown)."""

        def commit(tx):
            job, _ = self.checked(tx, segment_id)
            wake = job.get('recovery_wake') or {}
            if (
                job.get('state') != 'quarantined'
                or job.get('recovery_state') != 'prepared'
                or job.get('recovery', {}).get('token') != token
                or wake.get('token') != token
                or wake.get('seq') != seq
                # A concurrent shorten (held delivery) or extend already stands.
                or wake.get('wake_until', 0) > now
            ):
                return False
            errors = wake.get('probe_errors', 0) + 1 if probe_error else 0
            job['recovery_wake'] = {**wake, 'wake_until': now + lease_seconds, 'probe_errors': errors}
            tx.put('jobs', segment_id, job)
            return True

        return self._run(commit)

    def shorten_wake(self, segment_id, seq, now, rewake_seconds, *, outlast_lease=False):
        """Re-arm after wake ``seq`` was delivered (or failed to enqueue) and left the
        intent prepared. Only that same wake is re-armed, so a stale delivery never
        cuts the lease of a newer outstanding wake. The pause only ever shortens the
        lease unless ``outlast_lease``, for a unit held many times in a row."""

        def commit(tx):
            job, _ = self.checked(tx, segment_id)
            wake = job.get('recovery_wake')
            if (
                not wake
                or job.get('state') != 'quarantined'
                or job.get('recovery_state') != 'prepared'
                or wake.get('token') != job.get('recovery', {}).get('token')
                or wake.get('seq') != seq
                # Already re-armed at least as soon. An expired lease is re-armed
                # too, so a custody probe racing this delivery cannot restore
                # the full lease (extend_wake skips a live wake_until).
                or (not outlast_lease and now < wake.get('wake_until', 0) <= now + rewake_seconds)
            ):
                return False
            job['recovery_wake'] = {**wake, 'wake_until': now + rewake_seconds}
            tx.put('jobs', segment_id, job)
            return True

        return self._run(commit)

    def start(
        self,
        segment_id,
        token,
        now,
        *,
        provider="legacy_sync",
        operator_paid_attempt=False,
        local_silence=False,
        speech_floor_seconds=None,
        speech_floor_limit_seconds=None,
        legacy_usage_period=None,
    ):
        """``legacy_usage_period`` records a legacy funding decision (SCA-6157) with the intent."""

        def commit(tx):
            job, _ = self.checked(tx, segment_id)
            result = tx.get('results', segment_id)
            if (
                job.get('state') != 'quarantined'
                or job.get('recovery_state') != 'prepared'
                or job.get('recovery', {}).get('token') != token
                or job.get('result')
                or result
                or job.get('token')
                or job.get('lease_until', 0) > now
            ):
                return False
            job['recovery_state'] = 'running'
            if provider not in {'legacy_sync', 'modulate'}:
                raise ValueError('closed recovery provider required')
            if local_silence:
                if language_guarded(job) or job['recovery'].get('recognizers') or operator_paid_attempt:
                    raise ValueError('unattempted local silence required')
                # provider names the selected route, not an observed call. This
                # token-bound decision skips STT entirely, even if storage or
                # settle must later reconcile the deterministic result object.
                job['recovery']['no_vendor_call'] = {
                    'version': 1,
                    'reason': 'strict_vad_silence',
                    'vad_speech_seconds': 0,
                }
            if speech_floor_seconds is not None:
                if (
                    not isinstance(speech_floor_seconds, (int, float))
                    or isinstance(speech_floor_seconds, bool)
                    or not isinstance(speech_floor_limit_seconds, (int, float))
                    or isinstance(speech_floor_limit_seconds, bool)
                ):
                    raise ValueError('speech-floor limit requires its measured VAD evidence')
                floor_measure = float(speech_floor_seconds)
                floor_limit = float(speech_floor_limit_seconds)
                census = held_vad_census(job, floor_measure)
                if (
                    not math.isfinite(floor_limit)
                    or floor_limit != SPEECH_FLOOR_SECONDS
                    or local_silence
                    or not below_speech_floor(floor_measure)
                    or floor_measure >= floor_limit
                    or census is None
                    or not below_speech_floor(census)
                    or census >= floor_limit
                    or job['recovery'].get('recognizers')
                    or operator_paid_attempt
                ):
                    raise ValueError('unattempted unit below the speech floor required')
                # Below the floor there is no language to recognize: no vendor call, guarded or not.
                job['recovery']['no_vendor_call'] = {
                    'version': 1,
                    'reason': 'speech_floor',
                    'vad_speech_seconds': floor_measure,
                    'floor_seconds': floor_limit,
                }
            elif speech_floor_limit_seconds is not None:
                raise ValueError('speech-floor limit requires its measured VAD evidence')
            answer = job['recovery'].pop(FIRST_ANSWER, None)
            if answer is not None:
                if provider != 'modulate' or operator_paid_attempt or job['recovery'].get('no_vendor_call'):
                    raise ValueError('an answered intent only asks the second recognizer')
                job['recovery']['recognizers'] = {'modulate': answer}
            job['recovery']['provider'] = provider
            job['recovery']['started_at'] = now
            job.pop(CUT_FIELD, None)
            if operator_paid_attempt:
                attempted(job['recovery'], 'soniox', max_attempts=2)
            record_period(job, legacy_usage_period)
            tx.put('jobs', segment_id, job)
            return True

        return self._run(commit)

    def refuse_send(self, segment_id, token, now, refusal, *, started, spent=False):
        """``started``: the caller won ``start``; else a running attempt is not its own. ``spent``: a request that may
        cost money left, so the proof of it stays. Such a unit is prepared again only with the first recognizer's
        answer (``first_answer``), so that nobody is asked twice; else only deleted audio can end here.

        Deleted audio is held for good, so its recording goes on without it. (A card the store's own fence
        calls deleted never gets here: ``checked`` raises.) Any other piece is prepared again, unspent; one
        that waits on deleted time is marked, so later pieces pass it."""
        deleted = refusal.outcome == DispatchRefusalReason.DELETED

        def commit(tx):
            job, _ = self.checked(tx, segment_id)
            recovery = job.get('recovery') or {}
            if (
                job.get('state') != 'quarantined'
                or job.get('recovery_state') != ('running' if started else 'prepared')
                or recovery.get('token') != token
            ):
                return False
            answer = first_answer(recovery) if started else None
            if spent and not deleted and answer is None:
                raise ValueError('a spent intent is never prepared again')
            if not spent and answer is None:
                recovery = {k: v for k, v in recovery.items() if k not in {'provider', 'started_at', 'recognizers'}}
            job['recovery'] = recovery
            if deleted:
                job['recovery_state'] = 'failed_held'
                if batch_held_dead_letter_enabled():
                    job['held_deadline_at'] = now + HELD_DEAD_LETTER_SECONDS
                recovery.update(settled_at=now, refusal={'reason': AUDIO_DELETED})
            elif answer is not None:
                _await_second(job, answer)
            else:
                job['recovery_state'] = 'prepared'
            job.pop(CUT_FIELD, None)
            if not deleted and refusal.outcome != DispatchRefusalReason.UNAVAILABLE:
                job[CUT_FIELD] = True
            tx.put('jobs', segment_id, job)
            return True

        return self._run(commit)

    def observe_vad(self, segment_id, token, seconds):
        """A prepared intent can retain measured evidence without authorizing STT."""

        def commit(tx):
            job, _ = self.checked(tx, segment_id)
            if (
                job.get('state') != 'quarantined'
                or job.get('recovery_state') != 'prepared'
                or job.get('recovery', {}).get('token') != token
                or job.get('result')
            ):
                return False
            measured = held_vad_census(job, seconds)
            if job.get('measured_held_vad_speech_seconds') != measured:
                job['measured_held_vad_speech_seconds'] = measured
                tx.put('jobs', segment_id, job)
            return True

        return self._run(commit)

    def retry_missing_result(self, segment_id, token, now):
        """Requeue a paid words or no-vendor floor intent once; fence every old writer. An intent whose second
        recognizer was not asked yet waits for it again, as often as needed: the first answer stays (``first_answer``).

        Called only after an authorized artifact lookup found no result. This
        transaction rechecks custody, privacy, ownership, dwell and the receipt.
        It never calls a provider or reopens an explicit operator paid attempt.
        """
        next_token = uuid4().hex

        def commit(tx):
            job, _ = self.checked(tx, segment_id)
            existing = tx.get('results', segment_id)
            marker = job.get('recovery') or {}
            if (
                job.get('state') != 'quarantined'
                or job.get('quarantine_reason') != 'worker_failed'
                or job.get('recovery_state') != 'running'
                or marker.get('token') != token
                or now - marker.get('started_at', now) <= MISSING_RESULT_DWELL_SECONDS
                or not (has_words_receipt(marker) or has_speech_floor_intent(marker) or first_answer(marker))
                or job.get('result')
                or existing
                or job.get('token')
                or job.get('lease_until', 0) > now
                or job.get('merge_pending') is not False
                or job.get('speech_redrive')
                or job.get('silence_disposition')
                or job.get('terminal_disposition')
            ):
                return 'held'
            answer = first_answer(marker)
            if answer is not None:
                marker.update(token=next_token, prepared_at=now)
                _await_second(job, answer)
                tx.put('jobs', segment_id, job)
                return 'awaits_second'
            retries = marker.get('missing_result_retries', 0)
            if type(retries) is not int or not 0 <= retries < MAX_MISSING_RESULT_RETRIES or marker.get('paid_state'):
                # Preserve custody and the words evidence, but stop spending.
                # This is a local result failure, not an abandoned recognizer.
                marker.update(settled_at=now, failure={'stage': 'payload_validation', 'reason': 'operation_failed'})
                job['recovery_state'] = 'failed_held'
                if batch_held_dead_letter_enabled():
                    job['held_deadline_at'] = now + HELD_DEAD_LETTER_SECONDS
                tx.put('jobs', segment_id, job)
                return 'exhausted'
            marker['missing_result_history'] = [
                {key: marker[key] for key in ('token', 'started_at', 'recognizers', 'no_vendor_call') if key in marker}
            ]
            marker.update(token=next_token, prepared_at=now, missing_result_retries=retries + 1)
            for key in ('started_at', 'settled_at', 'failure', 'recognizers', 'provider', 'no_vendor_call'):
                marker.pop(key, None)
            job['recovery_state'] = 'prepared'
            tx.put('jobs', segment_id, job)
            return 'requeued'

        return self._run(commit)

    def hold_duration_limit(self, segment_id, token, now, *, audio_uri, audio_seconds):
        """Retain an impossible independent recovery without starting a paid intent."""
        if not math.isfinite(audio_seconds) or not MAX_AUDIO_SECONDS < audio_seconds <= 7200:
            return False

        def commit(tx):
            job, _ = self.checked(tx, segment_id)
            existing = tx.get('results', segment_id)
            if (
                job.get('state') != 'quarantined'
                or job.get('quarantine_reason') != 'worker_failed'
                or job.get('recovery_state') != 'prepared'
                or job.get('recovery', {}).get('token') != token
                or job.get('recovery', {}).get('started_at') is not None
                or not language_guarded(job)
                or job.get('audio_uri') != audio_uri
                or not math.isfinite(job['duration_seconds'])
                or abs(job['duration_seconds'] - audio_seconds) > 0.1
                or job.get('result')
                or existing
                or job.get('token')
                or job.get('lease_until', 0) > now
                or job.get('merge_pending') is not False
            ):
                return False
            job['recovery_state'] = 'failed_held'
            if batch_held_dead_letter_enabled():
                job['held_deadline_at'] = now + HELD_DEAD_LETTER_SECONDS
            job['measured_held_vad_speech_seconds'] = held_vad_census(job, 0)
            job['recovery'].update(
                settled_at=now,
                refusal={
                    'reason': 'independent_duration_limit',
                    'max_audio_seconds': MAX_AUDIO_SECONDS,
                    'audio_seconds': audio_seconds,
                },
            )
            tx.put('jobs', segment_id, job)
            return True

        return self._run(commit)

    def hold_invalid_manifest(self, segment_id, token, now, *, audio_uri):
        return self._hold_unrecoverable_input(
            segment_id, token, now, audio_uri=audio_uri, reason='invalid_retained_manifest'
        )

    def hold_input_missing(self, segment_id, token, now, *, audio_uri):
        return self._hold_unrecoverable_input(segment_id, token, now, audio_uri=audio_uri, reason='input_missing')

    def hold_retained_digest_changed(self, segment_id, token, now, *, audio_uri):
        return self._hold_unrecoverable_input(
            segment_id, token, now, audio_uri=audio_uri, reason=RETAINED_DIGEST_CHANGED
        )

    def _hold_unrecoverable_input(self, segment_id, token, now, *, audio_uri, reason):
        """Retain an unrecoverable input without starting a paid intent.

        failed_held leaves the recovery candidate set, so neither a task retry nor
        the sweep re-reads it. No input or unit data is deleted."""

        def commit(tx):
            job, _ = self.checked(tx, segment_id)
            existing = tx.get('results', segment_id)
            if (
                job.get('state') != 'quarantined'
                or job.get('quarantine_reason') != 'worker_failed'
                or job.get('recovery_state') != 'prepared'
                or job.get('recovery', {}).get('token') != token
                or job.get('recovery', {}).get('started_at') is not None
                or job.get('audio_uri') != audio_uri
                or job.get('result')
                or existing
                or job.get('token')
                or job.get('lease_until', 0) > now
                or job.get('merge_pending') is not False
            ):
                return False
            job['recovery_state'] = 'failed_held'
            if batch_held_dead_letter_enabled():
                job['held_deadline_at'] = now + HELD_DEAD_LETTER_SECONDS
            job['recovery'].update(settled_at=now, refusal={'reason': reason})
            tx.put('jobs', segment_id, job)
            return True

        return self._run(commit)

    def start_duration_limited(
        self,
        segment_id,
        token,
        now,
        *,
        audio_uri,
        audio_seconds,
        operator_paid_attempt=False,
        legacy_usage_period=None,
    ):
        """Operator take-over of a duration-limited intent: refusal -> running.

        The exact mirror of hold_duration_limit: only the never-started guarded
        intent that refusal settled, with no provider call, receipt or failure
        spent. One fenced transition straight into the running take-over, so a
        concurrent sweep cannot re-settle the refusal between reopen and start.
        A spent intent never reopens."""
        if not math.isfinite(audio_seconds) or not MAX_AUDIO_SECONDS < audio_seconds <= 7200:
            return False

        def commit(tx):
            job, _ = self.checked(tx, segment_id)
            existing = tx.get('results', segment_id)
            recovery = job.get('recovery') or {}
            if (
                job.get('state') != 'quarantined'
                or job.get('quarantine_reason') != 'worker_failed'
                or job.get('recovery_state') != 'failed_held'
                or recovery.get('token') != token
                or recovery.get('started_at') is not None
                or recovery.get('provider') is not None
                or recovery.get('recognizers')
                or recovery.get('failure') is not None
                or recovery.get('refusal')
                != {
                    'reason': 'independent_duration_limit',
                    'max_audio_seconds': MAX_AUDIO_SECONDS,
                    'audio_seconds': audio_seconds,
                }
                or not language_guarded(job)
                or job.get('audio_uri') != audio_uri
                or not math.isfinite(job['duration_seconds'])
                or abs(job['duration_seconds'] - audio_seconds) > 0.1
                or job.get('result')
                or existing
                or job.get('token')
                or job.get('lease_until', 0) > now
                or job.get('merge_pending') is not False
            ):
                return False
            recovery.pop('refusal', None)
            recovery.pop('settled_at', None)
            recovery.update(provider='modulate', started_at=now)
            if operator_paid_attempt:
                attempted(recovery, 'soniox', max_attempts=2)
            job['recovery_state'] = 'running'
            record_period(job, legacy_usage_period)
            tx.put('jobs', segment_id, job)
            return True

        return self._run(commit)

    def retry_paid_takeover(self, segment_id, token, now, *, legacy_usage_period=None):
        """One explicit operator retry, with a new token fencing late writers."""
        next_token = uuid4().hex

        def commit(tx):
            job, _ = self.checked(tx, segment_id)
            existing = tx.get('results', segment_id)
            marker = job.get('recovery') or {}
            if (
                marker.get('token') != token
                or not retryable(marker, job.get('recovery_state'))
                or not language_guarded(job)
                or marker.get('epoch') != 1
                or job.get('state') != 'quarantined'
                or job.get('quarantine_reason') != 'worker_failed'
                or job.get('result')
                or existing
                or job.get('token')
                or job.get('lease_until', 0) > now
                or job.get('merge_pending') is not False
                or job.get('speech_redrive')
                or job.get('silence_disposition')
                or job.get('terminal_disposition')
            ):
                return None
            job['recovery'] = renewed(marker, next_token)
            job['recovery'].update(started_at=now)
            attempted(job['recovery'], 'soniox')
            job['recovery_state'] = 'running'
            record_period(job, legacy_usage_period)
            tx.put('jobs', segment_id, job)
            return next_token

        return self._run(commit)

    def settle(
        self,
        segment_id,
        token,
        now,
        result_uri=None,
        *,
        outcome="success",
        failure=None,
        measured_held_vad_speech_seconds=None,
        independent_silence=False,
        speech_floor_limit_seconds=None,
        previous_token=None,
        started_at=None,
    ):
        """``started_at``: settle only this attempt. An intent given back unspent starts again with the same token."""
        retirement = bool(result_uri) and result_attach_retirement_enabled()

        def commit(tx):
            job, _ = self.checked(tx, segment_id)
            existing = tx.get('results', segment_id)
            marker = job.get('recovery') or {}
            previous_entry = next(
                (
                    entry
                    for entry in marker.get('missing_result_history', [])
                    if previous_token is not None and entry.get('token') == previous_token
                ),
                None,
            )
            intent_marker = previous_entry if previous_token is not None else marker
            floor_intent = has_speech_floor_intent(intent_marker)
            floor_result_matches = speech_floor_intent_matches(
                intent_marker, speech_floor_limit_seconds, measured_held_vad_speech_seconds
            )
            previous_evidence = (
                floor_result_matches
                if speech_floor_limit_seconds is not None
                else bool(previous_entry) and has_words_receipt(previous_entry) and not floor_intent
            )
            # A replacement may adopt its predecessor's late encrypted result
            # without starting another paid intent. Paid words and a no-vendor
            # floor close use distinct receipts. CAS against prepared keeps
            # adoption and the replacement's start mutually exclusive.
            previous_result = (
                previous_token is not None
                and job.get('recovery_state') == 'prepared'
                and result_uri is not None
                and failure is None
                and previous_evidence
            )
            if (
                job.get('state') != 'quarantined'
                or (job.get('recovery_state') != 'running' and not previous_result)
                or (previous_token is not None and not previous_result)
                or marker.get('token') != token
                or started_at not in (None, marker.get('started_at'))
                or job.get('result')
                or existing
            ):
                return False, 0
            # A receipt may arrive after the caller's artifact/read snapshot.
            # Never let a stale abandon decision erase newly recorded words, or an answer the second is still owed for.
            if failure == {'stage': 'provider', 'reason': 'abandoned_running'} and (
                has_words_receipt(job['recovery']) or first_answer(job['recovery'])
            ):
                return False, 0
            census = held_vad_census(job, measured_held_vad_speech_seconds)
            floor_intent_matches = (
                floor_result_matches
                if previous_token is not None
                else speech_floor_intent_matches(marker, speech_floor_limit_seconds, measured_held_vad_speech_seconds)
            )
            floor_context_valid = (
                floor_intent_matches and outcome == 'no_recoverable_speech'
                if speech_floor_limit_seconds is not None
                else not has_speech_floor_intent(intent_marker)
            )
            if result_uri and (
                not floor_context_valid
                or not held_result_allowed(
                    job,
                    outcome,
                    measured_held_vad_speech_seconds,
                    independent=independent_silence,
                    floor_limit_seconds=speech_floor_limit_seconds,
                )
            ):
                if job.get('measured_held_vad_speech_seconds') != census:
                    job['measured_held_vad_speech_seconds'] = census
                    tx.put('jobs', segment_id, job)
                return False, 0
            job['measured_held_vad_speech_seconds'] = census
            if result_uri is None:
                job.update(recovery_state='failed_held')
                if batch_held_dead_letter_enabled():
                    job['held_deadline_at'] = now + HELD_DEAD_LETTER_SECONDS
                if failure:
                    from utils.batch_pipeline.recovery_disposition import STAGES, REASONS

                    if failure.get('stage') not in STAGES or failure.get('reason') not in REASONS:
                        raise ValueError('closed recovery failure required')
                    job['recovery']['failure'] = dict(failure)
            else:
                retire_attached_result(tx, job, segment_id, result_uri, enabled=retirement)
                owner = tx.get('owners', owner_key(job['owner_id']))
                job.update(
                    result=WorkResult(segment_id, result_uri, outcome).to_dict(),
                    state='result_ready',
                    ready_at=now,
                    merge_pending=True,
                    recovery_state='recovered',
                )
                owner['revision'] = owner.get('revision', 0) + 1
                tx.put('owners', owner_key(job['owner_id']), owner)
            job['recovery']['settled_at'] = now
            tx.put('jobs', segment_id, job)
            # A retried transaction replaces the observation; only a commit reports it.
            settled[:] = [(dict(job['recovery'].get('recognizers') or {}), census, language_guarded(job))]
            return True, job['duration_seconds'] if result_uri is not None else 0

        settled: list = []
        changed, seconds = run_result_attach(self._run, commit, result_uri, enabled=retirement)
        if changed and settled:
            recognizers, census, guarded = settled[0]
            record_recovery_settlement(
                recognizers,
                census,
                guarded,
                'failed_held' if result_uri is None else 'words' if outcome == 'success' else outcome,
            )
        if changed and seconds:
            record_correctness(
                'no_recoverable_speech' if outcome == 'no_recoverable_speech' else 'recovered', seconds=seconds
            )
        return changed


def expire_input_in_transaction(tx, job, now):
    """Use the existing held scan and content/privacy CAS; never delete retained artifacts.

    Only an input the bucket still deletes by age can expire. Kept inputs stay held at any age.
    """
    from config.refactor_modes import batch_input_expiring_enabled
    from utils.batch_pipeline.input_retention import held_input_leg, staged_enqueue, TERMINAL_SECONDS, REASON
    from utils.batch_pipeline.held_terminal import assignment_held_without_recovery

    if not batch_input_expiring_enabled():
        return False
    stamp = staged_enqueue(job)
    leg = held_input_leg(job)
    lease = job.get('lease_until', 0)
    if (
        stamp is None
        or not age_deleted(job)
        or not leg
        or not math.isfinite(now)
        or now < stamp + TERMINAL_SECONDS
        or job.get('token')
        or type(lease) not in (int, float)
        or not math.isfinite(lease)
        or lease > now
    ):
        return False
    hold = None
    if leg == 'gpu':
        if not Scheduler.held_requeue_eligible(tx, job, now, allow_dead=False):
            return False
    elif leg == 'assignment':
        entry = tx.get('results', job['segment_id'])
        receipts = [entry.get('projection') or {}, *(entry.get('projection_parts') or {}).values()]
        if (
            entry.get('projection_state') != 'quarantine_held'
            or entry.get('owner_key') != owner_key(job['owner_id'])
            or entry.get('segment_id') != job['segment_id']
            or entry.get('projection_privacy_refusal')
            or any(part.get('privacy_reason') for part in receipts)
            or not any(
                part.get('disposition') == 'ambiguous_generation'
                and assignment_held_without_recovery(job, {**entry, 'projection': part})
                for part in receipts
            )
        ):
            return False
    elif leg == 'allowance':
        existing = tx.get('results', job['segment_id'])
        if not _allowance_staging_fences_ok(job, existing, now, allow_dead=False):
            return False
        if job.get('state') == ALLOWANCE_HELD:
            hold = tx.get(ALLOWANCE_OWNERS, job['owner_key'])
    else:
        return False
    if leg == 'allowance' and hold:
        _decrement_allowance_hold(tx, hold, job['owner_key'])
    if leg == 'gpu':
        binding = normalized_binding(job['projection_binding'])
        if not (binding.native_record or binding.record_origin or binding.partial_record):
            ledger_key = f'{binding.owner_id}/{binding.content_id}'
            ledger = tx.get('content', ledger_key)
            ledger['artifact_missing_units'] = sorted(
                set(ledger.get('artifact_missing_units') or []) | {job['segment_id']}
            )
            tx.put('content', ledger_key, ledger)
    job.update(
        state='dead',
        merge_pending=leg == 'gpu',
        dead_letter_reason=REASON,
        input_expiring_at=now,
        input_expiring_leg=leg,
    )
    tx.put('jobs', job['segment_id'], job)
    return True


def expire_held_in_transaction(tx, job, now):
    """CAS a dormant compute hold into a retained, reasoned dead letter.

    No artifact IO, TTL or conversation write. Callers retain RecoveryStore.checked
    and the store's commit-boundary privacy fence. Old rows get a full window.
    """
    if not batch_held_dead_letter_enabled():
        return 'disabled'
    if not Scheduler.held_requeue_eligible(tx, job, now, allow_dead=False):
        return 'held'
    deadline = job.get('held_deadline_at')
    if deadline is None:
        job['held_deadline_at'] = now + HELD_DEAD_LETTER_SECONDS
        tx.put('jobs', job['segment_id'], job)
        return 'stamped'
    if isinstance(deadline, bool) or not isinstance(deadline, (int, float)) or not math.isfinite(deadline):
        return 'held'  # Malformed metadata is not permission to expire custody.
    if deadline > now:
        return 'held'
    # The pre-existing redrive_dead route requires merge_pending. Preserve that
    # recovery contract even if this feature is disabled or its code reverted.
    job.update(state='dead', merge_pending=True, dead_letter_reason='held_expired', held_expired_at=now)
    tx.put('jobs', job['segment_id'], job)
    return 'expired'


def dead_held_candidates(client, namespace, limit=32, *, after_id=None):
    """Only this reason is nightly redriven; historical dead stock is untouched."""
    collection = client.collection(f'{namespace}_jobs')
    query = collection.where('state', '==', 'dead').where('dead_letter_reason', '==', 'held_expired')
    query = query.order_by('__name__')
    if after_id is not None:
        query = query.start_after({'__name__': collection.document(after_id)})
    return [(doc.id, doc.to_dict() or {}) for doc in query.limit(max(1, min(limit, 64))).stream()]


def held_expired_stock(client, namespace):
    query = client.collection(f'{namespace}_jobs').where('state', '==', 'dead')
    jobs = query.where('dead_letter_reason', '==', 'held_expired').count().get()[0][0].value
    results = client.collection(f'{namespace}_results').where('projection_state', '==', 'quarantine_held')
    return jobs + results.where('held_expired_reason', '==', 'held_expired').count().get()[0][0].value


@read_origin('job:batch_pipeline_quarantine_recovery:recovery_candidates')
def recovery_candidates(client, namespace: str, owner_id: str | None, limit: int = 10, *, after_id: str | None = None):
    """Only unattempted or reconcilable units; failed STT never hot-loops."""
    collection = client.collection(f'{namespace}_jobs')
    query = collection
    if owner_id is not None:
        query = query.where('owner_id', '==', owner_id)
    # A quarantine-held projection also marks its committed job recovery_state=held
    # for the held-partial scan; prepare() refuses those, so they must not fill the page.
    # Equality-only filters: served by single-field index merging, no composite.
    query = query.where('state', '==', 'quarantined')
    query = query.where('recovery_state', 'in', ['held', 'prepared', 'running'])
    if owner_id is None:
        # A document-reference cursor requires no extra document read.
        query = query.order_by('__name__')
        if after_id is not None:
            query = query.start_after({'__name__': collection.document(after_id)})
    return [(doc.id, (doc.to_dict() or {})['owner_id']) for doc in query.limit(max(1, min(limit, 64))).stream()]


@read_origin('job:batch_pipeline_quarantine_recovery:fresh_recovery_candidates')
def fresh_recovery_candidates(
    client,
    namespace: str,
    since: float,
    limit: int = 64,
    *,
    after: dict | None = None,
    catchup: bool = False,
    before: float | None = None,
    recovery_state: str = 'held',
):
    """Page fresh refusals by quarantine time; catch-up also reaches rows with only an admission clock."""
    collection = client.collection(f'{namespace}_jobs')
    clock = 'enqueued_at' if catchup else 'quarantined_at'
    query = (
        collection.where('state', '==', 'quarantined')
        .where('recovery_state', '==', recovery_state)
        .where(clock, '>=', since)
    )
    if before is not None:
        query = query.where(clock, '<', before)
    query = query.order_by(clock).order_by('__name__')
    if after:
        query = query.start_after({clock: after['at'], '__name__': collection.document(after['id'])})
    fields = ('owner_id', 'enqueued_at') if catchup else ('owner_id', 'enqueued_at', 'quarantined_at')
    rows = []
    for doc in query.select(fields).limit(max(1, min(limit, 64))).stream():
        job = doc.to_dict() or {}
        rows.append((doc.id, job.get('owner_id'), job[clock], job.get('enqueued_at')))
    return rows


PARKED_EMPTY_ASR_SELECT_FIELDS = (
    'owner_id',
    'recovery_state',
    'quarantine_reason',
    'worker_failure',
    'stt_route',
    'recovery',
    'audio_uri',
    'audio_staged_at',
    'enqueued_at',
    'silence_disposition',
    'terminal_disposition',
    'speech_redrive',
)


@read_origin('job:batch_pipeline_quarantine_recovery:parked_empty_asr_candidates')
def parked_empty_asr_candidates(client, namespace: str, limit: int = 64, *, after_id: str | None = None):
    """Parked rows in document order with minimal projected fields for empty_asr pre-filtering (#28410)."""
    collection = client.collection(f'{namespace}_jobs')
    query = collection.where('state', '==', 'quarantine_parked').order_by('__name__')
    if after_id is not None:
        query = query.start_after({'__name__': collection.document(after_id)})
    rows = query.select(PARKED_EMPTY_ASR_SELECT_FIELDS).limit(max(1, min(limit, 64))).stream()
    return [(doc.id, doc.to_dict() or {}) for doc in rows]


@read_origin('job:batch_pipeline_quarantine_recovery:parked_language_candidates')
def parked_language_candidates(client, namespace: str, owner_id: str | None, limit: int = 8, *, after_id=None):
    """Parked rows in document order, of one owner or of all (None). The caller keeps only
    never-attempted language holds; unparking moves a row out of this state (#28410)."""
    collection = client.collection(f'{namespace}_jobs')
    query = collection
    if owner_id is not None:
        query = query.where('owner_id', '==', owner_id)
    query = query.where('state', '==', 'quarantine_parked').order_by('__name__')
    if after_id is not None:
        query = query.start_after({'__name__': collection.document(after_id)})
    rows = query.select(['owner_id']).limit(max(1, min(limit, 64))).stream()
    return [(doc.id, (doc.to_dict() or {}).get('owner_id')) for doc in rows]


@read_origin('job:batch_pipeline_quarantine_recovery:held_candidates')
def held_candidates(client, namespace: str, limit: int = 32, *, after_id: str | None = None):
    """Held/failed_held units in document order for the partial scan; eligibility is rechecked per upload."""
    collection = client.collection(f'{namespace}_jobs')
    query = collection.where('recovery_state', 'in', ['held', 'failed_held']).order_by('__name__')
    if after_id is not None:
        # A document-reference cursor requires no extra document read.
        query = query.start_after({'__name__': collection.document(after_id)})
    return [(doc.id, doc.to_dict() or {}) for doc in query.limit(max(1, min(limit, 64))).stream()]


@read_origin('job:batch_pipeline_quarantine_recovery:input_expiring_candidates')
def input_expiring_candidates(client, namespace, now, *, after=None):
    """Bounded indexed clock streams (128 snapshots each) across held/allowance staging inputs.

    Legacy enqueue rows and stamped replacements have different expiry anchors.
    Advance independent age cursors even over filtered/fenced rows: fresh
    replacements in the legacy index must never pin its oldest prefix.
    """
    collection = client.collection(f'{namespace}_jobs')
    cutoff = now - TERMINAL_SECONDS
    streams = (
        (
            'enqueued_at',
            'enqueued_at',
            (('state', 'in', ['quarantined', 'committed']), ('recovery_state', 'in', ['held', 'failed_held'])),
        ),
        (
            'audio_staged_at',
            'audio_staged_at',
            (('state', 'in', ['quarantined', 'committed']), ('recovery_state', 'in', ['held', 'failed_held'])),
        ),
        ('allowance_held_enqueued_at', 'enqueued_at', (('state', '==', ALLOWANCE_HELD),)),
        ('allowance_held_audio_staged_at', 'audio_staged_at', (('state', '==', ALLOWANCE_HELD),)),
        (
            'allowance_retry_enqueued_at',
            'enqueued_at',
            (
                ('state', '==', 'retry'),
                ('compute_decision.outcome', '==', 'held'),
                ('compute_decision.reason', '==', 'allowance_exhausted'),
            ),
        ),
        (
            'allowance_retry_audio_staged_at',
            'audio_staged_at',
            (
                ('state', '==', 'retry'),
                ('compute_decision.outcome', '==', 'held'),
                ('compute_decision.reason', '==', 'allowance_exhausted'),
            ),
        ),
    )
    candidates, cursors, seen = [], {}, set()
    for cursor_key, field, filters in streams:
        query = collection
        for filter_field, op, value in filters:
            query = query.where(filter_field, op, value)
        query = query.where(field, '<=', cutoff).order_by(field).order_by('__name__')
        cursor = (after or {}).get(cursor_key)
        if cursor:
            query = query.start_after({field: cursor['at'], '__name__': collection.document(cursor['id'])})
        try:
            docs = list(query.limit(128).stream())
        except FailedPrecondition as error:
            message = str(error).lower()
            if not cursor_key.startswith('allowance_') or not (
                'requires an index' in message
                or ('index' in message and ('not ready' in message or 'building' in message))
            ):
                raise
            logger.warning(
                'event=batch_input_expiring action=query outcome=degraded stream=%s reason=index_not_ready',
                cursor_key,
            )
            record_fallback(
                component='firestore_read',
                from_mode='batch_input_expiring_allowance',
                to_mode='none',
                reason='unavailable',
                outcome='degraded',
                log=logger,
            )
            cursors[cursor_key] = cursor
            continue
        for doc in docs:
            job = doc.to_dict() or {}
            # Route by clock validity, not field presence. Malformed replacements
            # retain the earlier enqueue protection, without duplicate candidates.
            restaged = staged_at(job) is not None
            if field == 'enqueued_at' and restaged:
                continue
            if field == 'audio_staged_at' and not restaged:
                continue
            try:
                stamp, leg = staged_enqueue(job), held_input_leg(job)
            except (TypeError, AttributeError):
                continue  # Malformed eligibility metadata cannot pin the age cursor.
            if stamp is not None and stamp <= cutoff and leg and doc.id not in seen:
                seen.add(doc.id)
                candidates.append((doc.id, job))
        cursors[cursor_key] = {'at': docs[-1].to_dict()[field], 'id': docs[-1].id} if len(docs) == 128 else None
    return sorted(candidates, key=lambda pair: (staged_enqueue(pair[1]), pair[0])), cursors


def cancel_fenced_recovery(store, segment_id):
    """Revocation-only write, allowed after privacy rejects ordinary job writes."""
    if hasattr(store, 'cancel_fenced_recovery'):
        return store.cancel_fenced_recovery(segment_id)
    from google.cloud import firestore
    from database.batch_pipeline_privacy import (
        STRUCTURAL_REASONS,
        BatchPrivacyBlocked,
        assert_batch_write_allowed,
    )

    ref = store.client.collection(f'{store.namespace}_jobs').document(segment_id)

    @firestore.transactional
    def cancel(transaction):
        job = ref.get(transaction=transaction).to_dict() or {}
        if not job or not job.get('recovery'):
            return False
        binding = normalized_binding(job['projection_binding'])
        ids = [value for value in (job.get('conversation_id'), binding.target_conversation_id) if value]
        ids.extend(job.get('conversation_ids') or [])
        try:
            assert_batch_write_allowed(
                store.client,
                transaction,
                binding.owner_id,
                conversation_ids=ids,
                expected_generation=binding.privacy_generation,
            )
        except BatchPrivacyBlocked as error:
            if error.reason in STRUCTURAL_REASONS:
                return False
            transaction.update(ref, {'recovery_state': 'cancelled'})
            return True
        return False

    cancelled = cancel(store.client.transaction())
    if cancelled:
        from database.batch_pipeline_shadow_hook import mirror_refresh

        mirror_refresh(store.namespace, [('jobs', segment_id)])  # A2 shadow: no-op unless shadow mode
    return cancelled


def silence_disposition_eligible(job, *, include_unattempted=True):
    if job.get('state') not in {'quarantined', 'quarantine_parked'}:
        return False
    recovery_state = job.get('recovery_state')
    intent = job.get('recovery') or {}
    if recovery_state == 'failed_held' or (recovery_state == 'parked' and intent):
        return bool(intent.get('settled_at'))
    return (
        include_unattempted
        and recovery_state in {'held', 'parked'}
        and not intent
        and (job.get('worker_failure') or {}).get('reason') == 'empty_asr'
    )


class SilenceDispositionStore(RecoveryStore):
    """Explicit operator-only no-provider intent. The spent STT intent stays intact."""

    def __init__(self, store: Any, *, server_flags):
        """`server_flags` is the serving role's live settings for an unpinned unit,
        or None to refuse it; never this process's environment."""
        super().__init__(store)
        self.server_flags = server_flags

    def prepare_silence(self, segment_id, owner_id, plan_digest, now):
        from config.batch_pipeline import empty_asr_disposition_enabled

        if not empty_asr_disposition_enabled():
            raise ProjectionBlocked('disposition disabled')
        candidates, observations = {}, []
        token = uuid4().hex

        def commit(tx):
            observations.clear()
            job, binding = self.checked(tx, segment_id, allow_completed_silence=True)
            policy = stage_in_transaction(
                tx, job, 'recovery', candidates=candidates, observations=observations, server_flags=self.server_flags
            )
            if not policy.recovery_enabled:
                raise ProjectionBlocked('disposition disabled')
            existing = tx.get('results', segment_id)
            marker = job.get('silence_disposition') or {}
            if binding.owner_id != owner_id:
                raise ProjectionBlocked('disposition owner mismatch')
            if marker.get('plan_digest') == plan_digest and marker.get('state') == 'completed':
                return job
            if worker_vad_speech(job) is not None or not held_silence_allowed(job, 0):
                raise ProjectionBlocked('held speech blocks no-provider silence')
            if (
                binding.owner_id != owner_id
                or job.get('quarantine_reason') != 'worker_failed'
                or not silence_disposition_eligible(job)
                or job.get('speech_redrive')
                or job.get('token')
                or job.get('lease_until', 0) > now
                or job.get('merge_pending') is not False
                or job.get('result')
                or existing
            ):
                raise ProjectionBlocked('terminal held obligation required')
            if marker and (
                marker.get('plan_digest') != plan_digest
                or marker.get('privacy_generation') != binding.privacy_generation
            ):
                raise ProjectionBlocked('different disposition intent')
            if not marker:
                job['silence_disposition'] = {
                    'token': token,
                    'plan_digest': plan_digest,
                    'state': 'prepared',
                    'prepared_at': now,
                    'privacy_generation': binding.privacy_generation,
                }
                tx.put('jobs', segment_id, job)
            return job

        result = self.store.run(commit)
        record_policy_observations(observations)
        return result

    def complete_silence(
        self, segment_id, token, plan_digest, result_uri, now, *, measured_held_vad_speech_seconds=None
    ):
        from config.batch_pipeline import empty_asr_disposition_enabled

        if not empty_asr_disposition_enabled():
            return False

        retirement = bool(result_uri) and result_attach_retirement_enabled()

        def commit(tx):
            job, binding = self.checked(tx, segment_id, allow_completed_silence=True)
            existing = tx.get('results', segment_id)
            marker = job.get('silence_disposition') or {}
            if (
                marker.get('token') != token
                or marker.get('plan_digest') != plan_digest
                or marker.get('privacy_generation') != binding.privacy_generation
            ):
                return False
            if marker.get('state') == 'completed':
                return WorkResult(segment_id, result_uri, 'silence').matches_persisted(job.get('result'))
            if (
                not silence_disposition_eligible(job)
                or marker.get('state') != 'prepared'
                or job.get('result')
                or existing
                or job.get('token')
                or job.get('lease_until', 0) > now
                or job.get('merge_pending') is not False
            ):
                return False
            census = held_vad_census(job, measured_held_vad_speech_seconds)
            if worker_vad_speech(job) is not None or not held_silence_allowed(job, measured_held_vad_speech_seconds):
                if job.get('measured_held_vad_speech_seconds') != census:
                    job['measured_held_vad_speech_seconds'] = census
                    tx.put('jobs', segment_id, job)
                return False
            retire_attached_result(tx, job, segment_id, result_uri, enabled=retirement)
            owner = tx.get('owners', owner_key(job['owner_id']))
            job['measured_held_vad_speech_seconds'] = held_vad_census(job, measured_held_vad_speech_seconds)
            owner['revision'] = owner.get('revision', 0) + 1
            marker.update(state='completed', completed_at=now)
            job.update(
                state='result_ready',
                ready_at=now,
                merge_pending=True,
                recovery_state='recovered',
                result=WorkResult(segment_id, result_uri, 'silence').to_dict(),
            )
            tx.put('owners', owner_key(job['owner_id']), owner)
            tx.put('jobs', segment_id, job)
            return True

        return run_result_attach(self.store.run, commit, result_uri, enabled=retirement)

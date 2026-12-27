"""Fenced legacy recovery with bounded independent recognition for language guards."""

from utils.observability.stt_cap_dispatch import DispatchPath, DispatchReason, record_decision

from dataclasses import fields
from functools import partial
import hashlib
import math
import os
import random
import re
from urllib.parse import urlsplit
import logging
import threading
import time

from cachetools import TTLCache
from prometheus_client import Counter, Gauge, Histogram
from google.api_core.exceptions import NotFound

from utils.batch_pipeline import dispatch_hold, upload_entitlement, vendor_admission, vendor_route_metrics
from utils.batch_pipeline.admission import LegacyWaiver, admitted_as_byok
from utils.stt_cap_dispatch import sync_allowed, funded_allowance
from config.stt_cap_dispatch import offline_admission_enabled as cap_enabled
from utils.observability.stt_cap_dispatch import record_audio
from utils.observability.fallback import record_fallback
from config.batch_pipeline import (
    recovery_catchup_window_seconds,
    recovery_dispatch_batch_size,
    recovery_fresh_window_seconds,
    recovery_wake_lease_seconds,
    empty_asr_disposition_enabled,
    recovery_policy_refresh_enabled,
    second_multilingual_enabled,
)
from database.batch_pipeline_staging import ResultReservationUnavailable
from database.batch_pipeline_privacy import STRUCTURAL_REASONS, BatchPrivacyBlocked
from database.batch_pipeline_policy import load_stage_policy, refresh_disabled_recovery
from config.policy import kill_switch
from config.reliability_experiments import (
    RECOVERY_FRESH_DISPATCH_FLAG_KEY,
    SPEECH_FIRST_LID_FLAG_KEY,
    enabled as experiment_enabled,
    warm as experiment_warm,
)
from config.batch_pipeline_empty_asr import (
    ALL_OWNERS,
    language_guarded_empty_close_enabled,
    parked_empty_asr_max_per_hour,
    parked_empty_asr_owner_tag,
    parked_empty_asr_recovery_scope,
    safety_net_enabled,
    terminal_empty_allowed,
)
from config.stt_provider_policy import HELD_RECOVERY_SECOND_PROVIDER
from config.batch_language_recovery import (
    ALL_OWNERS,
    MAX_AUDIO_SECONDS,
    parked_recovery_scope,
    allowed as independent_allowed,
    long_recovery_allowed,
    enabled as independent_enabled,
    language_guarded,
    below_silence_threshold,
    below_speech_floor,
)
from database.batch_pipeline_recognizer_receipts import record_recognizer, record_sent
from database.batch_pipeline_projection_protocol import ProjectionBlocked
from database.batch_pipeline_quarantine_recovery import (
    FIRST_ANSWER,
    first_answer,
    RecoveryStore,
    recovery_candidates,
    checkpoint_recovery_walk,
    checkpoint_empty_asr_parked_walk,
    RECOVERY_PARK_CURSOR,
    RECOVERY_PARKED_EMPTY_ASR_CURSOR,
    RECOVERY_PARKED_LANGUAGE_CURSOR,
    empty_asr_hour_count,
    empty_asr_recovery_unattempted,
    empty_asr_walk_start,
    parked_empty_asr_candidates,
    fresh_recovery_candidates,
    recovery_walk_cursor,
    cancel_fenced_recovery,
    has_words_receipt,
    has_speech_floor_intent,
    language_recovery_unattempted,
    parked_language_candidates,
    MISSING_RESULT_DWELL_SECONDS,
)
from utils.batch_pipeline.contracts import (
    WorkItem,
    held_vad_census,
    held_silence_allowed,
    held_result_allowed,
    worker_vad_speech,
)
from utils.batch_pipeline.recovery_recognizers import (
    transcribe,
    second_transcribe,
    second_transcribe_async,
    recognizer_attempt,
    independent_ready,
)
from utils.batch_pipeline.silence_gate_shadow import observe_silence_gate
from utils.batch_pipeline.recovery_second_wait import SECOND_WAITS, saved_failure
from utils.batch_pipeline.recovery_steps import ProviderStep, run_sync, run_async
from utils.batch_pipeline.source_audio import InvalidRetainedManifest, RetainedPcmDigestChanged
from utils.batch_pipeline.recovery_disposition import (
    AUDIO_DURATION_TOLERANCE_SECONDS,
    inspect_audio,
    silence_payload,
    RecoveryFailure,
    RecoveryProviderFailed,
    result_outcome,
    result_vad_evidence,
    MultilingualEmpty,
    WordsWithoutVad,
    padded_empty,
    terminal_empty_payload,
    TWO_PROVIDER_EMPTY_EVIDENCE,
    SECOND_CHANCE_EMPTY_EVIDENCE,
    LANGUAGE_GUARD_EMPTY_EVIDENCE,
    independent_silence_payload,
    log_result_held,
    speech_floor_payload,
    speech_floor_seconds,
    speech_floor_limit_seconds,
    SPEECH_FLOOR_PROVIDER,
)

from utils.observability.queue_flow import record_queue_rows
from utils.observability.reasons import DispatchRefusalReason
from utils.cloud_tasks import enqueue_named_task, named_task_exists
from utils.stt.modulate_batch import wav_duration_seconds
from utils.sync.stage import current_stage

logger = logging.getLogger(__name__)

# A delivered wake that could not start (allowance, cap or transient refusal)
# is retried after 120s; each held delivery in a row doubles the pause.
REWAKE_AFTER_HELD_SECONDS = 120
MAX_REWAKE_SECONDS = 1800
# Consecutive failed custody probes before a new wake is minted regardless.
MAX_WAKE_PROBE_ERRORS = 3
# Billing label from config.stt_provider_policy.HELD_RECOVERY_SECOND_PROVIDER.
# Language-guarded units use the separately bounded Soniox recovery policy.
SECOND_PROVIDER = HELD_RECOVERY_SECOND_PROVIDER
SECOND_PROVIDER_CALLS = Counter(
    'omi_batch_recovery_second_provider_total',
    'Second multilingual recovery calls after an empty or failed Modulate response',
    ['provider', 'outcome'],
)

# The catch-up page takes this share of a window pass.
CATCHUP_SHARE_DIVISOR = 8
# Window pages read in one pass while rows of owners the rule does not admit fill them.
WINDOW_PAGES_PER_PASS = 4
# Parked empty_asr discovery caps: <= 4 projected pages of <= 64 rows (<= 256 reads/pass).
PARKED_EMPTY_ASR_SCAN_PAGES_PER_PASS = 4
PARKED_EMPTY_ASR_PAGE_SIZE = 64
PARKED_EMPTY_ASR_MAX_ATTEMPTS_PER_PASS = 16
# Window units the pass could not hand over (recovery off for the unit, fenced, an error) are left
# to the sweep for this long instead of being tried again on every pass. Bounded; oldest leave first.
FRESH_SKIP_LIMIT = 4096
FRESH_SKIP_SECONDS = 1800
HANDED_OVER = frozenset({'queued', 'pending', 'recovered', 'reconciled'})
DISPATCH_OUTCOMES = HANDED_OVER | {'held', 'disabled', 'cancelled', 'failed_held', 'result_held', 'parked'}
# Prefix omi_batch_pipeline_ so the sync-fleet keep-list already retains both series.
DISPATCHES = Counter(
    'omi_batch_pipeline_recovery_dispatch_total',
    'Quarantine recovery sweep candidates by discovery lane and dispatch outcome',
    ['lane', 'outcome'],
)
PARKED_EMPTY_ASR_RECOVERY = Counter(
    'omi_batch_pipeline_parked_empty_asr_recovery_total',
    'Parked, never-attempted non-language empty_asr holds returned to ordinary recovery',
    ['outcome'],
)
PARKED_EMPTY_ASR_OUTCOMES = DISPATCH_OUTCOMES | {'ineligible', 'refused', 'rate_limited', 'allowance_held', 'unpaid'}


def rewake_seconds(seq: int) -> float:
    """Pause after held wake number ``seq`` of one intent: 2, 4, 8, 16, then 30 minutes."""
    if seq <= 1:
        return REWAKE_AFTER_HELD_SECONDS
    return min(MAX_REWAKE_SECONDS, REWAKE_AFTER_HELD_SECONDS * 2 ** min(seq - 1, 4)) * random.uniform(0.75, 1.0)


def count_parked_empty_asr(outcome) -> None:
    # Telemetry only: it must never change a dispatch outcome.
    try:
        PARKED_EMPTY_ASR_RECOVERY.labels(outcome if outcome in PARKED_EMPTY_ASR_OUTCOMES else 'other').inc()
    except Exception:
        pass


REFUSED_TO_DISPATCH = Histogram(
    'omi_batch_pipeline_recovery_refused_to_dispatch_seconds',
    'Worker refusal to the first recovery task of a unit, by whether the fresh pass is on for the owner',
    ['fresh'],
    buckets=(5, 15, 30, 60, 120, 300, 900, 1800, 3600, 10800, 21600, 43200, 86400),
)


PARKED_LANGUAGE_RECOVERY = Counter(
    'omi_batch_pipeline_parked_language_recovery_total',
    'Never-attempted language holds sent to recovery instead of parked (walk) or taken back from parking (parked)',
    ['lane', 'outcome'],
)
PARKED_LANGUAGE_OUTCOMES = DISPATCH_OUTCOMES | {'ineligible', 'refused'}


def count_parked_language(lane, outcome) -> None:
    # Telemetry only: it must never change a dispatch outcome.
    try:
        PARKED_LANGUAGE_RECOVERY.labels(lane, outcome if outcome in PARKED_LANGUAGE_OUTCOMES else 'other').inc()
    except Exception:
        pass


WINDOW_OLDEST_WAIT = Gauge(
    'omi_batch_pipeline_recovery_window_oldest_wait_seconds',
    'Admission age of the oldest refused unit the last window pass found waiting, 0 when none (leader only)',
    ['lane'],
)


def count_dispatch(lane, outcome) -> None:
    # Telemetry only: it must never change a dispatch outcome.
    try:
        if outcome in ('disabled', 'held', 'result_held'):
            record_queue_rows('batch_quarantine', 'noop')
            record_queue_rows('batch_recovery', 'noop')
        DISPATCHES.labels(lane, outcome if outcome in DISPATCH_OUTCOMES else 'other').inc()
    except Exception:
        pass


def fresh_dispatch_on(owner_id) -> bool:
    return bool(recovery_fresh_window_seconds()) and experiment_enabled(RECOVERY_FRESH_DISPATCH_FLAG_KEY, owner_id)


def observe_first_dispatch(job, owner_id, now) -> None:
    # Telemetry only: it must never change a dispatch outcome.
    try:
        refused_at = job.get('quarantined_at')
        if isinstance(refused_at, (int, float)) and not isinstance(refused_at, bool):
            REFUSED_TO_DISPATCH.labels('on' if fresh_dispatch_on(owner_id) else 'off').observe(
                max(0.0, now - refused_at)
            )
    except Exception:
        pass


def log_failure(failure):
    # Called only outside a provider exception handler; never chain its context.
    try:
        logger.warning('event=batch_recovery_failure stage=%s reason=%s', failure['stage'], failure['reason'])
    except Exception:
        pass


def log_terminal_empty():
    record_fallback(component='stt_selection', from_mode='batch', to_mode='none', reason='other', outcome='degraded')
    logger.info('event=batch_terminal_empty stage=response_validation reason=no_recoverable_speech')


def metered(record, *args):
    # Metering is best-effort: it must never change a unit's disposition.
    try:
        record(*args)
    except Exception:
        pass


def record_accepted(owner_id, provider, seconds):
    if cap_enabled(owner_id, 'batch'):
        record_audio(
            'sync',
            'accepted',
            provider,
            seconds,
            funded_allowance(owner_id, lane='batch').reason == 'plan_allowance_exhausted',
        )


def second_provider_eligible(job, empty):
    # The language guard has its own bounded, ship-on independent path.
    if language_guarded(job):
        return independent_allowed(empty.duration)
    if SECOND_PROVIDER is None:
        return False
    return second_multilingual_enabled()


def speech_floor_close(job, owner_id, spans, measured, worker):
    """True when a unit with some measured speech, all of it below the floor, closes without a vendor call.

    Some VAD heard something (strict CPU spans, or a bound worker GPU VAD receipt when the CPU VAD heard
    nothing), and the strict CPU VAD, the worker receipt and the job's cumulative census are all below the floor.
    A unit no VAD heard keeps the existing silence rules. Behind ``speech_first_lid``; a cold flag read keeps
    today's route.
    """
    return (
        (bool(spans) or worker is not None)
        and below_speech_floor(measured)
        and below_speech_floor(held_vad_census(job, measured))
        and (worker is None or below_speech_floor(worker))
        and experiment_enabled(SPEECH_FIRST_LID_FLAG_KEY, owner_id)
    )


def local_close_payload(job, owner_id, duration, spans, measured, worker):
    """The result recovery may write without a vendor call, else None."""
    if not spans and not language_guarded(job) and worker is None:
        if not held_silence_allowed(job, measured):
            raise RecoveryFailure('payload_validation', 'invalid_payload')
        return silence_payload(duration)
    if speech_floor_close(job, owner_id, spans, measured, worker):
        return speech_floor_payload(duration, spans, worker)
    return None


def local_close_intent(local_payload) -> tuple[bool, float | None, float | None]:
    """(local silence, VAD measure, saved floor): token-bound no-vendor evidence for a local close."""
    if local_payload is None:
        return False, None, None
    if local_payload['outcome'] == 'silence':
        return True, None, None
    return False, speech_floor_seconds(local_payload), speech_floor_limit_seconds(local_payload)


def vendor_answered(payload):
    """A recognizer answered (metered and receipted); local silence and speech-floor closes did not."""
    return payload.get('outcome') != 'silence' and payload.get('words_provider') != SPEECH_FLOOR_PROVIDER


class QuarantineRecovery:
    def __init__(self, store, artifacts, *, stt=transcribe, second_stt=second_transcribe, clock=time.time):
        self.store, self.artifacts, self.stt, self.clock = store, artifacts, stt, clock
        self.second_stt = second_stt
        self.protocol = RecoveryStore(store)
        self._window_after: dict[str, dict | None] = {'fresh': None, 'catchup': None}
        # Parked non-language empty_asr pass (#28410): skip scans once the shared cap is exhausted.
        self._empty_asr_unit_offset = 0
        self._empty_asr_hour_exhausted: tuple[int, int] | None = None
        self._parked_owner_plans: TTLCache[str, str] = TTLCache(maxsize=4096, ttl=300)
        # Parked language pass (#28410): unit-list offset, per instance. The owner page cursor is
        # durable (control/quarantine_recovery_parked_language) so a new leader resumes it.
        self._parked_unit_offset = 0
        self._fresh_skip: dict[str, float] = {}
        # Candidates of one window pass are handed over side by side (Serving.dispatch_fresh_recovery).
        self._fresh_lock = threading.Lock()
        # The window pass has its own lock: it runs beside the sweep, and the fences of dispatch
        # (prepare, the wake claim's compare-and-set) already keep two dispatchers of one unit apart.
        self._window_sweeping = threading.Lock()
        # The serving pass and the dispatch loop share this instance.
        self._sweeping = threading.Lock()

    def _refreshed(self, segment_id, owner_id, job, policy):
        """A disabled snapshot with no paid intent follows today's recovery setting."""
        if not recovery_policy_refresh_enabled():
            return job, policy
        refreshed = refresh_disabled_recovery(self.store, segment_id, owner_id)
        return refreshed if refreshed is not None else (job, policy)

    def _second_eligible(self, job, empty):
        return second_provider_eligible(job, empty)

    def _second_allowed(self, item, owner_id, provider, waiver):
        """The allowance and consent are rechecked before spending the extra call."""
        return (self.second_stt is not second_transcribe or independent_ready()) and (
            waiver()
            or sync_allowed(owner_id, item.duration_seconds, provider, lane='batch', path=DispatchPath.QUARANTINE)
        )

    def _second_multilingual(
        self,
        item,
        owner_id,
        audio,
        empty,
        policy,
        *,
        guarded=False,
        token=None,
        first_empty=True,
        job=None,
        waiver=None,
        may_send=None,
    ):
        """At most one independent call inside the running intent; None leaves custody held."""
        waiver = waiver if waiver is not None else LegacyWaiver(job, DispatchPath.QUARANTINE)
        payload, outcome, word_count = None, 'refused', None
        provider = 'soniox' if guarded else SECOND_PROVIDER
        if provider is None:
            return None
        measured = sum(span['end'] - span['start'] for span in empty.spans)
        try:
            if self._second_allowed(item, owner_id, provider, waiver):
                if not record_recognizer(
                    self.store, item.segment_id, token, 'recovery', provider, 'started', None, measured, claim=True
                ):
                    return None
                outcome = 'error'
                record_fallback(
                    component='stt_selection',
                    from_mode='modulate',
                    to_mode=provider,
                    reason='other',
                    outcome='degraded',
                )
                reply = yield ProviderStep(
                    self.second_stt,
                    (item, audio, empty, not guarded) if self.second_stt is second_transcribe else (item, audio, empty),
                    second_transcribe_async if self.second_stt is second_transcribe else None,
                    may_send,
                )
                payload, outcome, word_count = recognizer_attempt(reply.result)
                if may_send is not None and may_send.refusals:
                    # 'refused' says that nothing was sent, so this recognizer can still be asked.
                    payload, outcome, word_count = None, 'error' if may_send.spent else 'refused', None
        except (BatchPrivacyBlocked, ProjectionBlocked):
            raise
        except Exception:
            payload, outcome = None, 'error'
        if outcome in {'words', 'empty', 'error'}:
            record_recognizer(
                self.store,
                item.segment_id,
                token,
                'recovery',
                provider,
                outcome,
                word_count,
                measured,
            )
        elif outcome == 'refused':
            record_recognizer(self.store, item.segment_id, token, 'recovery', provider, 'refused', None, measured)
        SECOND_PROVIDER_CALLS.labels(provider, outcome).inc()
        try:
            logger.info('event=batch_recovery_second_provider provider=%s outcome=%s', provider, outcome)
        except Exception:
            pass
        if outcome in ('words', 'empty'):
            metered(record_accepted, owner_id, provider, item.duration_seconds)
        # Both recognizers answered and both answers were validated empty.
        both_empty = {
            name: {'provider': name, 'outcome': 'empty', 'word_count': 0, 'vad_speech_seconds': measured}
            for name in ('modulate', provider)
        }
        if guarded:
            if (
                outcome == 'empty'
                and first_empty
                and below_silence_threshold(
                    held_vad_census(job or {'duration_seconds': item.duration_seconds}, measured)
                )
            ):
                return independent_silence_payload(empty.duration, empty.spans)
            if (
                language_guarded_empty_close_enabled()
                and outcome == 'empty'
                and first_empty
                and bool(empty.spans)
                and policy.terminal_empty_disposition
                and terminal_empty_allowed(empty.spans, recognizer_receipts=both_empty, language_guarded=True)
            ):
                # Parakeet never ran on a guarded unit; the evidence names the
                # language guard and the two recognizers that did answer.
                return terminal_empty_payload(
                    empty.duration,
                    empty.spans,
                    LANGUAGE_GUARD_EMPTY_EVIDENCE,
                    recognizer_receipts=both_empty,
                    language_guarded=True,
                )
            return payload
        if (
            outcome == 'empty'
            and first_empty
            and bool(empty.spans)
            and policy.terminal_empty_disposition
            and terminal_empty_allowed(empty.spans, recognizer_receipts=both_empty)
        ):
            evidence = (
                TWO_PROVIDER_EMPTY_EVIDENCE
                if (job or {}).get('worker_empty_evidence') == {'padded_retry': 'skipped_long_speech', 'version': 1}
                else SECOND_CHANCE_EMPTY_EVIDENCE
            )
            return terminal_empty_payload(empty.duration, empty.spans, evidence, recognizer_receipts=both_empty)
        return payload

    def _refuse_send(self, segment_id, token, refusal, *, started=False, spent=False):
        """Deleted audio ends here. Anything undecided keeps its audio and its unspent intent."""
        vendor_route_metrics.dispatch_blocked(refusal.outcome)
        settled = self.protocol.refuse_send(segment_id, token, self.clock(), refusal, started=started, spent=spent)
        return 'failed_held' if settled and refusal.outcome == DispatchRefusalReason.DELETED else 'held'

    def _refused_attempt(self, segment_id, token, may_send, *, answered=False):
        """How an attempt that the check stopped ends, or None. After a request that may cost money it fails like
        any other, so nothing is paid twice: the unit is held with its audio, as after a denied allowance.
        ``answered``: ``may_send`` is the second recognizer's, and the first answered or may have been paid. If the
        second was not asked, the unit waits for it."""
        if not may_send.refusals:
            return None
        refusal = may_send.refusals[0]
        if may_send.spent and refusal.outcome != DispatchRefusalReason.DELETED:
            vendor_route_metrics.dispatch_blocked(refusal.outcome)
            return None
        ended = self._refuse_send(segment_id, token, refusal, started=True, spent=may_send.spent or answered)
        if answered and ended == 'held':
            SECOND_WAITS.labels('waiting').inc()
        return ended

    def _refused_before_download(self, item, job):
        """``(refusal, decide_by_length)``. The declared time may be deleted while live audio follows the cut."""
        refusal = dispatch_hold.refusal(self.store, item, job)
        if refusal is None or not refusal.inside_live:
            return refusal, False
        # Still deleted at the longest length the decoder accepts?
        longest = dispatch_hold.refusal(
            self.store, item, job, seconds=item.duration_seconds + AUDIO_DURATION_TOLERANCE_SECONDS
        )
        if longest is not None and longest.outcome == DispatchRefusalReason.SPAN_OVERLAP:
            return None, True
        return longest, False

    def recover(self, segment_id, owner_id):
        """Synchronous operator/test entrypoint; serving uses recover_async."""
        return run_sync(self._recover_steps(segment_id, owner_id))

    async def recover_async(self, segment_id, owner_id):
        await experiment_warm(owner_id, SPEECH_FIRST_LID_FLAG_KEY)
        return await run_async(self._recover_steps(segment_id, owner_id))

    def _previous_result(self, job, item, token):
        """Adopt a predecessor upload that finished after its missing-object probe."""
        for entry in job['recovery'].get('missing_result_history', []):
            previous = entry['token']
            recovered = self.artifacts.recover_result(item, previous)
            if recovered is not None:
                uri, payload = recovered
                outcome = result_outcome(payload)
                measured = result_vad_evidence(payload)
                floor_limit = speech_floor_limit_seconds(payload)
                independent = payload.get('words_provider') == 'independent_empty_strict_vad'
                if not held_result_allowed(
                    job, outcome, measured, independent=independent, floor_limit_seconds=floor_limit
                ):
                    continue
                try:
                    changed = self.protocol.settle(
                        item.segment_id,
                        token,
                        self.clock(),
                        uri,
                        outcome=outcome,
                        measured_held_vad_speech_seconds=measured,
                        independent_silence=independent,
                        speech_floor_limit_seconds=floor_limit,
                        previous_token=previous,
                    )
                    return 'reconciled' if changed else 'held'
                except ResultReservationUnavailable:
                    continue
        return None

    def _fetch_recovery_audio(self, segment_id: str, token: str, item: WorkItem) -> tuple[bytes, str | None]:
        confirm_digest = kill_switch('BATCH_PIPELINE_RETAINED_DIGEST_HOLD_ENABLED', log=False)
        try:
            return (
                (
                    self.artifacts.fetch_audio(item, confirm_retained_digest=True)
                    if confirm_digest
                    else self.artifacts.fetch_audio(item)
                ),
                None,
            )
        except NotFound:
            # Only an authoritative missing object is terminal; outages still retry.
            if not self.protocol.hold_input_missing(segment_id, token, self.clock(), audio_uri=item.audio_uri):
                return b'', 'held'
            record_fallback(
                component='stt_selection',
                from_mode='batch',
                to_mode='none',
                reason='input_missing',
                outcome='degraded',
            )
            return b'', 'failed_held'
        except InvalidRetainedManifest:
            # Deterministic on the stored bytes: hold once instead of a 500 retry loop.
            if not self.protocol.hold_invalid_manifest(segment_id, token, self.clock(), audio_uri=item.audio_uri):
                return b'', 'held'
            logger.info('event=batch_quarantine_recovery outcome=failed_held reason=invalid_retained_manifest')
            return b'', 'failed_held'
        except RetainedPcmDigestChanged:
            if not confirm_digest:
                # Confirmation is off on this delivery: keep the 500.
                raise
            # Two reads of the same pinned ref disagree with the manifest
            # digest: no retry can satisfy it. Hold once, like a missing
            # input; nothing is deleted or re-read.
            if not self.protocol.hold_retained_digest_changed(
                segment_id, token, self.clock(), audio_uri=item.audio_uri
            ):
                return b'', 'held'
            record_fallback(
                component='stt_selection',
                from_mode='batch',
                to_mode='none',
                reason='retained_digest_changed',
                outcome='degraded',
            )
            return b'', 'failed_held'

    def _fetch_wanted_audio(self, segment_id: str, token: str, item: WorkItem, job: dict):
        """``(audio, send gate, ended)``. Deleted audio is downloaded only if its decoded length has to decide."""
        refusal, decide_by_length = self._refused_before_download(item, job)
        if refusal is not None:
            return b'', None, self._refuse_send(segment_id, token, refusal)
        audio, ended = self._fetch_recovery_audio(segment_id, token, item)
        if ended is not None:
            return b'', None, ended
        may_send = dispatch_hold.SendGate(self.store, item, job, seconds=wav_duration_seconds(audio))
        refusal = may_send.refusal() if decide_by_length else None
        if refusal is not None:
            return b'', None, self._refuse_send(segment_id, token, refusal)
        return audio, may_send, None

    def _resume_running(self, segment_id, token, job, item):
        """What a pass does with an attempt that another one started: take its result, or wait. Never runs STT."""
        recovered = self.artifacts.recover_result(item, token)
        if recovered is not None:
            uri, payload = recovered
            outcome = result_outcome(payload)
            measured = result_vad_evidence(payload)
            floor_limit = speech_floor_limit_seconds(payload)
            independent = payload.get('words_provider') == 'independent_empty_strict_vad'
            if not held_result_allowed(
                job, outcome, measured, independent=independent, floor_limit_seconds=floor_limit
            ):
                failure = {'stage': 'payload_validation', 'reason': 'invalid_payload'}
                return (
                    'failed_held'
                    if self.protocol.settle(
                        segment_id,
                        token,
                        self.clock(),
                        failure=failure,
                        measured_held_vad_speech_seconds=measured,
                    )
                    else 'held'
                )
            try:
                return (
                    'reconciled'
                    if self.protocol.settle(
                        segment_id,
                        token,
                        self.clock(),
                        uri,
                        outcome=outcome,
                        measured_held_vad_speech_seconds=measured,
                        independent_silence=independent,
                        speech_floor_limit_seconds=floor_limit,
                    )
                    else 'held'
                )
            except ResultReservationUnavailable:
                pass
        # Receipts contain counts, not the transcript. Requeue once
        # under a new token; the normal task path rechecks funding and
        # privacy before another call. Never run STT in this scan.
        if self.clock() - job['recovery']['started_at'] > MISSING_RESULT_DWELL_SECONDS:
            if (
                has_words_receipt(job['recovery'])
                or has_speech_floor_intent(job['recovery'])
                or first_answer(job['recovery'])
            ):
                retry = self.protocol.retry_missing_result(segment_id, token, self.clock())
                if retry == 'awaits_second':
                    SECOND_WAITS.labels('waiting').inc()
                logger.warning('event=batch_recovery_missing_result outcome=%s', retry)
                return 'held'
            # No usable receipt: retain the existing bounded dwell.
            failure = {'stage': 'provider', 'reason': 'abandoned_running'}
            started_at = job['recovery']['started_at']
            if self.protocol.settle(segment_id, token, self.clock(), failure=failure, started_at=started_at):
                log_failure(failure)
        return 'held'

    def _keep_result(self, segment_id, token, item, payload, *, second_only):
        """Store the words and settle the unit with them. ``second_only``: the first recognizer was asked earlier."""
        # Storage/commit failures leave running intact: the deterministic
        # encrypted object can be reconciled without repeating STT.
        stage = 'persist'
        try:
            outcome = result_outcome(payload)
            uri = self.artifacts.persist_recovery_result(item, payload, token)
            stage = 'settle'
            changed = self.protocol.settle(
                segment_id,
                token,
                self.clock(),
                uri,
                outcome=outcome,
                measured_held_vad_speech_seconds=result_vad_evidence(payload),
                independent_silence=payload.get('words_provider') == 'independent_empty_strict_vad',
                speech_floor_limit_seconds=speech_floor_limit_seconds(payload),
            )
            if changed and second_only:
                SECOND_WAITS.labels('finished').inc()
            if not changed:
                log_result_held('quarantine', 'settle', reason='refused')
            if changed and outcome == 'no_recoverable_speech':
                log_terminal_empty()
            if changed and outcome == 'silence':
                record_fallback(
                    component='stt_selection',
                    from_mode='batch',
                    to_mode='none',
                    reason='other',
                    outcome='recovered',
                )
            return 'recovered' if changed else 'result_held'
        except BatchPrivacyBlocked:
            raise
        except Exception as error:
            log_result_held('quarantine', stage, exception_type=type(error).__name__)
            return 'result_held'

    def _recover_steps(self, segment_id, owner_id):
        try:
            job, policy = load_stage_policy(self.store, segment_id, 'recovery')
            if not job or job.get('owner_id') != owner_id:
                return 'held'
            if not policy.recovery_enabled:
                job, policy = self._refreshed(segment_id, owner_id, job, policy)
            if not policy.recovery_enabled:
                return 'disabled'
            job = self.protocol.prepare(segment_id, owner_id, self.clock())
            if job is None:
                return 'held'
            item = WorkItem(**{field.name: job[field.name] for field in fields(WorkItem) if field.name in job})
            token = job['recovery']['token']
            if job['recovery_state'] == 'running':
                return self._resume_running(segment_id, token, job, item)
            previous = self._previous_result(job, item, token)
            if previous is not None:
                return previous
            answer = job['recovery'].get(FIRST_ANSWER)  # Only the second recognizer is still to be asked.
            byok = admitted_as_byok(job)
            # One legacy waiver per pass: its decision counts once across every check below.
            waiver = LegacyWaiver(job, DispatchPath.QUARANTINE)
            if byok and not language_guarded(job):
                record_decision(DispatchPath.QUARANTINE, True, DispatchReason.BYOK)
            disposition = (
                answer is not None
                or language_guarded(job)
                or empty_asr_disposition_enabled()
                or (safety_net_enabled() and self.stt is transcribe)
            )
            if (
                not disposition
                and (not byok or language_guarded(job))
                and not waiver()
                and not sync_allowed(owner_id, item.duration_seconds, lane='batch', path=DispatchPath.QUARANTINE)
            ):
                return 'held'
            audio, may_send, ended = self._fetch_wanted_audio(segment_id, token, item, job)
            if may_send is None:
                return ended
            duration = item.duration_seconds
            # The input-bound worker VAD is acoustic evidence for ordinary
            # empty/ownership failures too. A later zero CPU VAD cannot turn
            # that speech into silence or suppress the existing recovery call.
            worker = worker_vad_speech(job)
            local_payload, inspection_failure, measured_vad, inspected_spans = None, None, None, None
            if disposition:
                try:
                    _, duration, spans = inspect_audio(item, audio)
                    inspected_spans = spans
                    measured_vad = sum(span['end'] - span['start'] for span in spans)
                    if answer is None:
                        local_payload = local_close_payload(job, owner_id, duration, spans, measured_vad, worker)
                except RecoveryFailure as error:
                    inspection_failure = error
            if (
                language_guarded(job)
                and inspected_spans == []
                and not independent_allowed(duration)
                and not long_recovery_allowed(duration)
                and not (independent_enabled() and worker is not None)
            ):
                if duration > MAX_AUDIO_SECONDS and self.protocol.hold_duration_limit(
                    segment_id, token, self.clock(), audio_uri=item.audio_uri, audio_seconds=duration
                ):
                    logger.info('event=batch_quarantine_recovery outcome=failed_held reason=independent_duration_limit')
                    return 'failed_held'
                self.protocol.observe_vad(segment_id, token, 0)
                return 'held'

            # Privacy and the intent token are rechecked after download and
            # immediately before issuing the sole application-level STT call.
            if (
                local_payload is None
                and inspection_failure is None
                and (not byok or language_guarded(job))
                and not waiver()
                and not sync_allowed(owner_id, item.duration_seconds, lane='batch', path=DispatchPath.QUARANTINE)
            ):
                if measured_vad is not None:
                    self.protocol.observe_vad(segment_id, token, measured_vad)
                return 'held'
            # Existing guard-owned custody must drain safely even after the
            # new-admission guard is rolled back.
            # The worker's bound VAD receipt is the only evidence that may
            # locate recognized words when strict CPU VAD finds no speech.
            multilingual = (
                answer is not None or safety_net_enabled() or policy.speech_empty_multilingual or language_guarded(job)
            )
            second = 'soniox' if language_guarded(job) else SECOND_PROVIDER
            if answer is not None and second and not self._second_allowed(item, owner_id, second, waiver):
                return 'held'
            # Downloads/VAD/funding checks may have taken minutes. Recheck the
            # old upload immediately before minting the replacement's call.
            previous = self._previous_result(job, item, token)
            if previous is not None:
                return previous
            local_silence, floor_measure, floor_limit = local_close_intent(local_payload)
            if not self.protocol.start(
                segment_id,
                token,
                self.clock(),
                provider='modulate' if multilingual else 'legacy_sync',
                local_silence=local_silence,
                speech_floor_seconds=floor_measure,
                speech_floor_limit_seconds=floor_limit,
                legacy_usage_period=waiver.period,
            ):
                return 'held'
            from database.batch_pipeline_projection_protocol import normalized_binding

            if answer is not None:
                SECOND_WAITS.labels('returned').inc()
            elif local_payload is None and inspection_failure is None:
                observe_silence_gate(job, measured_vad)  # Telemetry only.
                record_fallback(
                    component='stt_selection',
                    from_mode='batch',
                    to_mode='modulate' if multilingual else 'legacy_sync',
                    reason='other',
                    outcome='degraded',
                )
            payload, empty, recognized_count, provider_failure = None, None, None, None
            try:
                if inspection_failure is not None:
                    raise inspection_failure
                if answer is not None:
                    raise saved_failure(answer, duration, inspected_spans)
                with vendor_admission.attempt(None, dispatch_check=may_send):
                    payload = (
                        local_payload
                        if local_payload is not None
                        else (
                            self.stt(
                                item,
                                normalized_binding(job['projection_binding']),
                                audio,
                                multilingual=multilingual,
                                force_recognition=language_guarded(job) or worker is not None,
                                worker_speech=worker,
                            )
                            if self.stt is transcribe
                            else self.stt(item, normalized_binding(job['projection_binding']), audio)
                        )
                    )
                result_outcome(payload)
                if vendor_answered(payload):
                    metered(record_accepted, owner_id, 'modulate' if multilingual else 'unknown', item.duration_seconds)
                    if language_guarded(job) or (multilingual and self.stt is transcribe):
                        raw_words = payload['words']
                        if not isinstance(raw_words, list):
                            raise RecoveryFailure('payload_validation', 'invalid_payload')
                        record_recognizer(
                            self.store,
                            segment_id,
                            token,
                            'recovery',
                            'modulate',
                            'words',
                            len(raw_words),
                            measured_vad,
                        )
            except BatchPrivacyBlocked:
                raise
            except Exception as error:
                if isinstance(error, RecoveryProviderFailed):
                    provider_failure = error
                    measured_vad = sum(span['end'] - span['start'] for span in error.spans)
                recognized_count = error.word_count if isinstance(error, WordsWithoutVad) else None
                failure = (
                    {'stage': error.stage, 'reason': error.reason}
                    if isinstance(error, RecoveryFailure)
                    else {'stage': 'provider', 'reason': 'operation_failed'}
                )
                if multilingual and isinstance(error, MultilingualEmpty):
                    empty = MultilingualEmpty(error.duration, error.spans, worker)
                    measured_vad = sum(span['end'] - span['start'] for span in error.spans)
                    if (
                        not language_guarded(job)
                        and policy.terminal_empty_disposition
                        and padded_empty(job)
                        and bool(error.spans)
                        and terminal_empty_allowed(error.spans)
                    ):
                        payload = terminal_empty_payload(error.duration, error.spans)
                        failure = None
            else:
                failure = None
            refused = self._refused_attempt(segment_id, token, may_send)
            if refused is not None:
                return refused
            first_empty = empty is not None
            # Preserve bounded outcomes for ordinary multilingual recovery too;
            # an absent receipt must not be mistaken for an empty recognizer.
            # Inspection failures and locally proven silence are not attempts.
            if (
                multilingual
                and answer is None
                and self.stt is transcribe
                and not language_guarded(job)
                and inspection_failure is None
                and local_payload is None
                and (failure or first_empty)
            ):
                record_recognizer(
                    self.store,
                    segment_id,
                    token,
                    'recovery',
                    'modulate',
                    'empty' if first_empty else 'words' if recognized_count else 'error',
                    0 if first_empty else recognized_count,
                    measured_vad,
                )
            if (
                failure
                and multilingual
                and empty is None
                and inspection_failure is None
                and (language_guarded(job) or failure['reason'] == 'provider_failed')
                and (inspected_spans is not None or provider_failure is not None)
            ):
                if provider_failure is not None:
                    duration, inspected_spans = provider_failure.duration, provider_failure.spans
                    measured_vad = sum(span['end'] - span['start'] for span in inspected_spans)
                if language_guarded(job) and answer is None:
                    record_recognizer(
                        self.store,
                        segment_id,
                        token,
                        'recovery',
                        'modulate',
                        'words' if recognized_count else 'error',
                        recognized_count,
                        measured_vad,
                    )
                empty = MultilingualEmpty(duration, inspected_spans, worker)
            # Outside the handler: neither metering nor a second provider may chain the first.
            if empty is not None:
                # A valid empty answer is still accepted, billed audio.
                if answer is None and (first_empty or recognized_count):
                    metered(record_accepted, owner_id, 'modulate', item.duration_seconds)
                if first_empty and answer is None and language_guarded(job):
                    record_recognizer(self.store, segment_id, token, 'recovery', 'modulate', 'empty', 0, measured_vad)
                if failure and self._second_eligible(job, empty):
                    ask_second = may_send.for_next(partial(record_sent, self.store, segment_id, token, second))
                    payload = yield from self._second_multilingual(
                        item,
                        owner_id,
                        audio,
                        empty,
                        policy,
                        guarded=language_guarded(job),
                        token=token,
                        first_empty=first_empty,
                        job=job,
                        waiver=waiver,
                        may_send=ask_second,
                    )
                    answered = answer is not None or may_send.spent
                    refused = self._refused_attempt(segment_id, token, ask_second, answered=answered)
                    if refused is not None:
                        return refused
                    if payload is not None:
                        failure = None
                elif failure and language_guarded(job):
                    record_recognizer(
                        self.store, segment_id, token, 'recovery', 'soniox', 'refused', None, measured_vad
                    )
            # Log outside the exception handler: logger failures must not chain a private exception.
            if failure:
                if not self.protocol.settle(
                    segment_id, token, self.clock(), failure=failure, measured_held_vad_speech_seconds=measured_vad
                ):
                    return 'held'
                log_failure(failure)
                if answer is not None:
                    SECOND_WAITS.labels('failed').inc()
                return 'failed_held'
            if payload is None:
                return 'held'
            return self._keep_result(segment_id, token, item, payload, second_only=answer is not None)
        except BatchPrivacyBlocked as error:
            if error.reason in STRUCTURAL_REASONS:
                vendor_route_metrics.dispatch_blocked(DispatchRefusalReason.UNAVAILABLE)
            return self._fenced(segment_id, error)
        except ProjectionBlocked:
            return 'held'

    def _fenced(self, segment_id, error):
        """A broken merge link is no deletion, so the intent stays. Every other fence ends it."""
        if error.reason in STRUCTURAL_REASONS:
            return 'held'
        cancel_fenced_recovery(self.store, segment_id)
        return 'cancelled'

    def dispatch(self, segment_id, owner_id):
        try:
            return self._dispatch(segment_id, owner_id)
        except BatchPrivacyBlocked as error:
            return self._fenced(segment_id, error)
        except ProjectionBlocked:
            return 'held'
        except Exception as error:
            # A broken queue must not move a guarded Soniox poll into a
            # maintenance thread. Keep the prepared obligation for dispatch.
            job, _ = load_stage_policy(self.store, segment_id, 'recovery')
            if job and language_guarded(job):
                logger.warning('event=batch_quarantine_recovery action=dispatch outcome=held')
                return 'held'
            # A lost create-task acknowledgement can race delivery. Both paths
            # adopt the SAME intent; only RecoveryStore.start may spend it.
            logger.warning(
                'event=batch_quarantine_recovery action=dispatch outcome=inline exception_type=%s',
                type(error).__name__,
            )
            record_fallback(
                component='sync_dispatch',
                from_mode='cloud_tasks',
                to_mode='inline',
                reason='enqueue_failed',
                outcome='degraded',
            )
            return self.recover(segment_id, owner_id)

    def _dispatch(self, segment_id, owner_id):
        existing, policy = load_stage_policy(self.store, segment_id, 'recovery')
        if not existing or existing.get('owner_id') != owner_id:
            return 'held'
        if not policy.recovery_enabled:
            existing, policy = self._refreshed(segment_id, owner_id, existing, policy)
        if not policy.recovery_enabled:
            return 'disabled'
        # prepare() is the existing durable privacy/ownership fence. Enqueue
        # acknowledgement loss never spends the intent. The HTTP handler or
        # inline fallback must win prepared -> running before a provider call.
        job = self.protocol.prepare(segment_id, owner_id, self.clock())
        if job is None:
            return 'held'
        if job['recovery_state'] == 'running':
            return self.recover(segment_id, owner_id)  # Artifact reconciliation only.
        audience = os.getenv('BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE', '').strip()
        target = urlsplit(audience)
        if (
            target.scheme != 'https'
            or not target.netloc
            or target.path not in ('', '/')
            or target.query
            or target.fragment
        ):
            raise ValueError('recovery task requires the serving origin audience')
        token = job['recovery']['token']
        digest = hashlib.sha256(segment_id.encode()).hexdigest()
        queue = os.getenv('BATCH_PIPELINE_RECOVERY_TASKS_QUEUE', '').strip() or os.getenv('SYNC_TASKS_QUEUE', '')
        lease, seq = recovery_wake_lease_seconds(), 0
        if lease:
            # One outstanding wake per intent. A leased wake is queued or being
            # delivered, so the sweep adds nothing. At expiry only an
            # authoritative NotFound for that task permits the next wake: a
            # task still waiting in a saturated queue keeps its lease. Parallel
            # deliveries remain fenced by RecoveryStore.start.
            now = self.clock()
            wake = job.get('recovery_wake') or {}
            current = wake.get('seq', 0) if wake.get('token') == token else 0
            if current and wake.get('wake_until', 0) > now:
                return 'pending'  # Read from prepare()'s snapshot: no extra transaction.
            if current and wake.get('probe_errors', 0) < MAX_WAKE_PROBE_ERRORS:
                previous = f'bpr-{current_stage()}-{digest}-{token}-w{current}'
                probe_error = False
                try:
                    alive = named_task_exists(wake.get('queue') or queue, previous)
                except Exception:
                    # Unknown custody keeps the old wake; bounded so a broken
                    # probe cannot strand the intent.
                    alive, probe_error = True, True
                if alive:
                    self.protocol.extend_wake(segment_id, token, current, now, lease, probe_error=probe_error)
                    return 'pending'
            seq = self.protocol.claim_wake(segment_id, token, now, lease, queue=queue, expected_seq=current)
            if seq is None:
                return 'pending'
            task_id = f'bpr-{current_stage()}-{digest}-{token}-w{seq}'
        else:
            # Kill switch: legacy time-bucketed wake on every sweep.
            task_id = f'bpr-{current_stage()}-{digest}-{token}-{int(self.clock() // 120)}'
        try:
            enqueue_named_task(
                queue,
                audience.rstrip('/') + '/v2/batch-pipeline/recover-quarantine',
                task_id,
                {'stage': current_stage(), 'segment_id': segment_id},
                audience=audience,
                invoker_sa=os.getenv('SYNC_TASKS_INVOKER_SA', '').strip(),
            )
        except Exception:
            # The task may not exist. If the inline fallback leaves the intent
            # prepared, re-wake on the 120s cadence rather than the full lease.
            if lease:
                try:
                    self.protocol.shorten_wake(segment_id, seq, self.clock(), REWAKE_AFTER_HELD_SECONDS)
                except Exception:
                    pass
            raise
        if seq == 1:
            observe_first_dispatch(job, owner_id, self.clock())
        return 'queued'

    def delivered(self, segment_id, outcome, task_name=None):
        """A delivery of wake ``-w<seq>`` that left the intent prepared re-arms that wake only.

        Legacy or unnamed deliveries change nothing."""
        match = re.search(r'-w([0-9]{1,9})$', str(task_name or '').rsplit('/', 1)[-1])
        if outcome == 'held' and match and recovery_wake_lease_seconds():
            seq = int(match.group(1))
            self.protocol.shorten_wake(segment_id, seq, self.clock(), rewake_seconds(seq), outlast_lease=True)

    def sweep(self):
        if not self._sweeping.acquire(blocking=False):
            return {}  # A concurrent scan of the same instance is already dispatching.
        try:
            return self._sweep()
        finally:
            self._sweeping.release()

    def _sweep(self):
        counts = {}
        budget = recovery_dispatch_batch_size()
        # Discovery is independent of today's admission/recovery cohort. Every
        # candidate is authorized by its recorded policy; rollback must drain it.
        cursor = recovery_walk_cursor(self.store)
        candidates = recovery_candidates(
            self.store.client, self.store.namespace, None, limit=budget, after_id=cursor.get('after')
        )
        now = self.clock()
        horizon = recovery_catchup_window_seconds(recovery_fresh_window_seconds())
        cutoff = now - horizon if horizon else None
        for segment_id, owner_id in candidates[:budget]:
            try:
                job, policy = load_stage_policy(self.store, segment_id, 'recovery')
                task = (
                    kill_switch('BATCH_PIPELINE_RECOVERY_TASKS_ENABLED', policy_id=policy.policy_id)
                    if policy
                    else False
                )
                quarantined_at = (job or {}).get('quarantined_at')
                unparked_at = (job or {}).get('empty_asr_unparked_at')
                recently_unparked = (
                    cutoff is not None
                    and isinstance(unparked_at, (int, float))
                    and not isinstance(unparked_at, bool)
                    and math.isfinite(unparked_at)
                    and unparked_at >= cutoff
                )
                aged = (
                    cutoff is not None
                    and not recently_unparked
                    and isinstance(quarantined_at, (int, float))
                    and not isinstance(quarantined_at, bool)
                    and 0 < quarantined_at < cutoff
                    and job.get('recovery_state') == 'held'
                )
                if aged and policy and policy.recovery_enabled and language_recovery_unattempted(job, now):
                    # Parking would strand it (#28410): language recovery is still its path.
                    outcome = (self.dispatch if task else self.recover)(segment_id, owner_id)
                    count_parked_language('walk', outcome)
                elif aged:
                    outcome = 'parked' if self.protocol.park_quarantined(segment_id, now, before=cutoff) else 'held'
                else:
                    outcome = (self.dispatch if task else self.recover)(segment_id, owner_id)
            except Exception as error:
                logger.warning(
                    'event=batch_quarantine_recovery action=dispatch outcome=retry exception_type=%s',
                    type(error).__name__,
                )
                outcome = 'held'
            counts[outcome] = counts.get(outcome, 0) + 1
            count_dispatch('walk', outcome)
            try:
                logger.info('event=batch_quarantine_recovery outcome=%s', outcome)
            except Exception:
                pass
        # Checkpoint only after the page has been handled. A crash before
        # checkpoint replays the page through the existing intent fences.
        after_id = candidates[budget - 1][0] if len(candidates) >= budget else None
        if after_id != cursor.get('after'):
            checkpoint_recovery_walk(self.store, cursor, after_id)
        if cutoff is not None:
            self._park_failed_holds(now, cutoff, budget)
        try:
            self._recover_parked_empty_asr(self.clock(), budget)
        except Exception as error:
            logger.warning(
                'event=batch_quarantine_recovery action=parked_empty_asr outcome=retry exception_type=%s',
                type(error).__name__,
            )
        try:
            self._recover_parked_language(now, budget)
        except Exception as error:
            logger.warning(
                'event=batch_quarantine_recovery action=parked_language outcome=retry exception_type=%s',
                type(error).__name__,
            )
        return counts

    def _park_failed_holds(self, now, cutoff, budget):
        cursor = recovery_walk_cursor(self.store, RECOVERY_PARK_CURSOR)
        rows = fresh_recovery_candidates(
            self.store.client,
            self.store.namespace,
            0,
            limit=budget,
            after=cursor.get('after'),
            before=cutoff,
            recovery_state='failed_held',
        )
        for segment_id, _, _, _ in rows:
            try:
                self.protocol.park_quarantined(segment_id, now, before=cutoff)
            except (BatchPrivacyBlocked, ProjectionBlocked):
                continue
        after = {'at': rows[-1][2], 'id': rows[-1][0]} if len(rows) == budget else None
        if after != cursor.get('after'):
            checkpoint_recovery_walk(self.store, cursor, after, RECOVERY_PARK_CURSOR)

    def _recover_parked_empty_asr(self, now, budget):
        """Return scoped parked, never-attempted non-language empty_asr holds to ordinary recovery (#28410)."""
        scope = parked_empty_asr_recovery_scope()
        if scope is None:
            return {}
        owners, units = scope
        max_per_hour = parked_empty_asr_max_per_hour()
        if max_per_hour <= 0:
            return {}
        hour_bucket = int(now // 3600)
        if self._empty_asr_hour_exhausted == (hour_bucket, max_per_hour):
            return {}
        cursor = recovery_walk_cursor(self.store, RECOVERY_PARKED_EMPTY_ASR_CURSOR)
        # This snapshot only bounds discovery. The unpark transaction enforces the cap.
        used = empty_asr_hour_count(cursor, hour_bucket)
        if used is None or used >= max_per_hour:
            self._empty_asr_hour_exhausted = (hour_bucket, max_per_hour)
            count_parked_empty_asr('rate_limited')
            return {}
        per_pass_cap = min(max(1, budget // CATCHUP_SHARE_DIVISOR), max_per_hour - used)
        outcomes = []
        unparked_this_pass = 0
        if units:
            unit_steps = min(len(units), max(per_pass_cap * 4, PARKED_EMPTY_ASR_MAX_ATTEMPTS_PER_PASS))
            start = self._empty_asr_unit_offset % len(units)
            step = 0
            while step < unit_steps and unparked_this_pass < per_pass_cap:
                segment_id = units[(start + step) % len(units)]
                unparked, outcome = self._recover_parked_empty_asr_unit(segment_id, None, now)
                count_parked_empty_asr(outcome)
                outcomes.append(outcome)
                if outcome == 'rate_limited':
                    self._empty_asr_unit_offset = (start + step) % len(units)
                    return self.tally(outcomes)
                step += 1
                if unparked:
                    unparked_this_pass += 1
            self._empty_asr_unit_offset = (start + step) % len(units)
        prev_after = cursor.get('after')
        prev_scope = cursor.get('scope')
        scope_key = hashlib.sha256(','.join(sorted(owners)).encode()).hexdigest()[:16] if owners else prev_scope
        after = prev_after if (owners and prev_scope == scope_key) else None
        new_after = after
        walk_started_at = empty_asr_walk_start(cursor, scope_key, now) if owners else None
        if walk_started_at is not None and unparked_this_pass < per_pass_cap:
            complete = False
            all_owners = ALL_OWNERS in owners
            attempts = 0
            max_attempts = max(per_pass_cap * 4, PARKED_EMPTY_ASR_MAX_ATTEMPTS_PER_PASS)
            try:
                for _ in range(PARKED_EMPTY_ASR_SCAN_PAGES_PER_PASS):
                    page = parked_empty_asr_candidates(
                        self.store.client,
                        self.store.namespace,
                        limit=PARKED_EMPTY_ASR_PAGE_SIZE,
                        after_id=after,
                    )
                    if not page:
                        new_after, complete = None, True
                        break
                    broke_early = False
                    for segment_id, projected in page:
                        previous_after, new_after = new_after, segment_id
                        owner_id = projected.get('owner_id')
                        if not owner_id:
                            continue
                        if not all_owners and parked_empty_asr_owner_tag(owner_id) not in owners:
                            continue
                        if projected.get('recovery_state') != 'parked' or not empty_asr_recovery_unattempted(
                            projected, now
                        ):
                            continue
                        unparked, outcome = self._recover_parked_empty_asr_unit(segment_id, owner_id, now)
                        count_parked_empty_asr(outcome)
                        outcomes.append(outcome)
                        if outcome == 'rate_limited':
                            new_after = previous_after
                            broke_early = True
                            break
                        attempts += 1
                        if unparked:
                            unparked_this_pass += 1
                            if unparked_this_pass >= per_pass_cap:
                                broke_early = True
                                break
                        if attempts >= max_attempts:
                            broke_early = True
                            break
                    if broke_early:
                        break
                    if len(page) < PARKED_EMPTY_ASR_PAGE_SIZE:
                        new_after, complete = None, True
                        break
                    after = page[-1][0]
                    new_after = after
            except Exception as error:
                logger.warning(
                    'event=batch_quarantine_recovery action=parked_empty_asr_page outcome=retry exception_type=%s',
                    type(error).__name__,
                )
            walk = dict(after=new_after, scope=scope_key, walk_started_at=walk_started_at, walk_complete=complete)
            if any(cursor.get(key) != value for key, value in walk.items()):
                checkpoint_empty_asr_parked_walk(self.store, cursor, **walk)
        return self.tally(outcomes)

    def _parked_empty_asr_unpark_allowed(self, job, owner_id) -> bool:
        """True when an unattempted parked empty_asr row can close locally free or is funded for paid STT."""
        raw_duration = job.get('duration_seconds')
        duration_seconds = (
            float(raw_duration)
            if isinstance(raw_duration, (int, float))
            and not isinstance(raw_duration, bool)
            and math.isfinite(raw_duration)
            and raw_duration >= 0
            else None
        )
        disposition = empty_asr_disposition_enabled() or (safety_net_enabled() and self.stt is transcribe)
        worker = (
            worker_vad_speech(job)
            if disposition and duration_seconds is not None and isinstance(job.get('audio_uri'), str)
            else None
        )
        measured = job.get('measured_held_vad_speech_seconds')
        measured_below_floor = measured is None or (
            isinstance(measured, (int, float)) and not isinstance(measured, bool) and below_speech_floor(measured)
        )
        if (
            disposition
            and worker is not None
            and below_speech_floor(worker)
            and measured_below_floor
            and experiment_enabled(SPEECH_FIRST_LID_FLAG_KEY, owner_id)
        ):
            return True
        if admitted_as_byok(job) or LegacyWaiver(job, DispatchPath.QUARANTINE)():
            return True
        if duration_seconds is None:
            return False
        return bool(sync_allowed(owner_id, duration_seconds, lane='batch', path=DispatchPath.QUARANTINE))

    def _recover_parked_empty_asr_unit(self, segment_id, owner_id, now) -> tuple[bool, str]:
        """Unpark one never-attempted non-language empty_asr hold and dispatch it. Never raises."""
        unparked = False
        try:
            # A plain read first: a row this pass does not take is never written, not even its policy.
            job = self.store.run(lambda tx: tx.get('jobs', segment_id))
            resolved_owner = owner_id or (job or {}).get('owner_id')
            if (
                not job
                or not resolved_owner
                or job.get('owner_id') != resolved_owner
                or job.get('state') != 'quarantine_parked'
                or job.get('recovery_state') != 'parked'
                or not empty_asr_recovery_unattempted(job, now)
            ):
                return False, 'ineligible'
            # Automatic retry of parked recordings is for paid owners only (David, 2026-12-22, SCA-6641).
            plan = self._parked_owner_plans.get(resolved_owner)
            if plan is None:
                plan = self._parked_owner_plans[resolved_owner] = upload_entitlement.classify(resolved_owner)
            if plan != 'paid':
                return False, 'unpaid'
            if not self._parked_empty_asr_unpark_allowed(job, resolved_owner):
                return False, 'allowance_held'
            _, policy = load_stage_policy(self.store, segment_id, 'recovery')
            if not policy or not policy.recovery_enabled:
                return False, 'disabled'
            result = self.protocol.unpark_empty_asr(segment_id, resolved_owner, clock=self.clock)
            if result != 'unparked':
                return False, result
            unparked = True
            task = kill_switch('BATCH_PIPELINE_RECOVERY_TASKS_ENABLED', policy_id=policy.policy_id)
            return True, (self.dispatch if task else self.recover)(segment_id, resolved_owner)
        except BatchPrivacyBlocked:
            return unparked, 'cancelled'
        except ProjectionBlocked:
            return unparked, 'refused'
        except Exception as error:
            logger.warning(
                'event=batch_quarantine_recovery action=unpark_empty_asr outcome=retry exception_type=%s',
                type(error).__name__,
            )
            return unparked, 'held'

    def _recover_parked_language(self, now, budget):
        """Return scoped parked, never-attempted language holds to ordinary recovery (#28410).

        Off unless BATCH_PIPELINE_PARKED_LANGUAGE_RECOVERY_ENABLED and an owner or unit scope are set.
        Takes an eighth of a dispatch pass, like the catch-up page. Each unit then goes through the same
        prepare, funding, privacy and one-attempt fences as any other recovery dispatch.
        """
        scope = parked_recovery_scope()
        if scope is None:
            return {}
        owners, units = scope
        limit = max(1, budget // CATCHUP_SHARE_DIVISOR)
        candidates = self._parked_units(units, limit)
        cursor = position = None
        if owners and len(candidates) < limit:
            cursor = recovery_walk_cursor(self.store, RECOVERY_PARKED_LANGUAGE_CURSOR)
            rows, position = self._parked_owner_page(owners, limit - len(candidates), cursor.get('after'))
            candidates += rows
        outcomes = []
        for segment_id, owner_id in candidates:
            outcome = self._recover_parked(segment_id, owner_id, now)
            count_parked_language('parked', outcome)
            outcomes.append(outcome)
        # Checkpoint only after the page has been handled, like the walk: a crash replays the page,
        # and every row it already took reads as ineligible.
        if cursor is not None and position != cursor.get('after'):
            checkpoint_recovery_walk(self.store, cursor, position, RECOVERY_PARKED_LANGUAGE_CURSOR)
        return self.tally(outcomes)

    def _parked_units(self, units, limit):
        """The next listed unit ids, rotating; a unit already back in recovery reads as ineligible."""
        if not units:
            return []
        start = self._parked_unit_offset % len(units)
        taken = [units[(start + step) % len(units)] for step in range(min(limit, len(units)))]
        self._parked_unit_offset = (start + len(taken)) % len(units)
        return [(segment_id, None) for segment_id in taken]

    def _parked_owner_page(self, owners, limit, stored):
        """Up to ``limit`` parked rows of the scoped owners after the stored position, and the next one.

        The position names its owner scope; a different scope starts from its first owner and row.
        """
        listed = [ALL_OWNERS] if ALL_OWNERS in owners else sorted(set(owners))
        scope = [None] if listed == [ALL_OWNERS] else listed
        scope_key = hashlib.sha256(','.join(listed).encode()).hexdigest()[:16]
        index, after = 0, None
        if isinstance(stored, dict) and stored.get('scope') == scope_key and type(stored.get('index')) is int:
            stored_id = stored.get('id')
            if 0 <= stored['index'] < len(scope) and (stored_id is None or (isinstance(stored_id, str) and stored_id)):
                index, after = stored['index'], stored_id
        rows = []
        for _ in range(min(len(scope), WINDOW_PAGES_PER_PASS)):
            want = limit - len(rows)
            page = parked_language_candidates(
                self.store.client, self.store.namespace, scope[index], limit=want, after_id=after
            )
            rows.extend(page)
            if len(page) >= want:
                after = page[-1][0]
                break
            index, after = (index + 1) % len(scope), None
        return rows, {'scope': scope_key, 'index': index, 'id': after}

    def _recover_parked(self, segment_id, owner_id, now):
        """Unpark one never-attempted language hold and dispatch it as the sweep would. Never raises."""
        try:
            # A plain read first: a row this pass does not take is never written, not even its policy.
            job = self.store.run(lambda tx: tx.get('jobs', segment_id))
            owner_id = owner_id or (job or {}).get('owner_id')
            if (
                not job
                or not owner_id
                or job.get('owner_id') != owner_id
                or job.get('state') != 'quarantine_parked'
                or job.get('recovery_state') != 'parked'
                or not language_recovery_unattempted(job, now)
            ):
                return 'ineligible'
            _, policy = load_stage_policy(self.store, segment_id, 'recovery')
            if not policy or not policy.recovery_enabled:
                return 'disabled'
            if not self.protocol.unpark_language(segment_id, owner_id, now):
                return 'refused'
            task = kill_switch('BATCH_PIPELINE_RECOVERY_TASKS_ENABLED', policy_id=policy.policy_id)
            return (self.dispatch if task else self.recover)(segment_id, owner_id)
        except Exception as error:
            logger.warning(
                'event=batch_quarantine_recovery action=unpark_language outcome=retry exception_type=%s',
                type(error).__name__,
            )
            return 'held'

    # -- Window pass: lately refused units first. Runs beside the sweep above, never inside it. --

    def begin_window_pass(self) -> bool:
        """False while another window pass of this instance is dispatching."""
        return self._window_sweeping.acquire(blocking=False)

    def end_window_pass(self) -> None:
        self._window_sweeping.release()

    @staticmethod
    def tally(outcomes):
        counts = {}
        for outcome in outcomes:
            counts[outcome] = counts.get(outcome, 0) + 1
        return counts

    def _window_candidates(self, lane, window, budget):
        """Refused units of admitted owners inside ``window`` that no recovery intent was prepared for.

        A hint beside the sweep: any failure here leaves every unit to the sweep.
        """
        if not window:
            self._window_after[lane] = None
            WINDOW_OLDEST_WAIT.labels(lane).set(0)
            return []
        now = self.clock()
        with self._fresh_lock:
            for segment_id in [key for key, until in self._fresh_skip.items() if until <= now]:
                self._fresh_skip.pop(segment_id, None)
            skipped = set(self._fresh_skip)
        admitted, oldest = [], None
        # Rows of owners the rule does not admit stay in the window; read on past them, bounded.
        for _ in range(WINDOW_PAGES_PER_PASS):
            try:
                rows = fresh_recovery_candidates(
                    self.store.client,
                    self.store.namespace,
                    now - window,
                    limit=budget,
                    after=self._window_after[lane],
                    catchup=lane == 'catchup',
                )
            except Exception as error:
                self._window_after[lane] = None
                logger.warning(
                    'event=batch_quarantine_recovery action=%s_page outcome=retry exception_type=%s',
                    lane,
                    type(error).__name__,
                )
                break
            full = len(rows) >= min(budget, 64)
            for index, (segment_id, owner_id, _, enqueued_at) in enumerate(rows):
                if len(admitted) >= budget:
                    # The pass is full: the next one continues right after the last row taken.
                    rows, full = rows[:index], True
                    break
                if (
                    owner_id
                    and segment_id not in skipped
                    and (lane == 'catchup' or experiment_enabled(RECOVERY_FRESH_DISPATCH_FLAG_KEY, owner_id))
                ):
                    admitted.append((segment_id, owner_id))
                    if isinstance(enqueued_at, (float, int)):
                        oldest = enqueued_at if oldest is None else min(oldest, enqueued_at)
            # A full page continues from its last row; a short one reached the newest unit, so the
            # next pass starts again at the window's oldest edge and finds what was refused since.
            self._window_after[lane] = {'at': rows[-1][2], 'id': rows[-1][0]} if full and rows else None
            if not full or len(admitted) >= budget:
                break
        try:
            # How long the oldest unit this pass found has been on the server; 0 when it found none.
            WINDOW_OLDEST_WAIT.labels(lane).set(max(0.0, now - oldest) if oldest is not None else 0)
        except Exception:
            pass
        return admitted

    def plan_windows(self):
        """One window pass's candidates as ``(segment_id, owner_id, lane)``; advances the window cursors.

        Empty unless the fresh window is set. The catch-up page takes an eighth of a pass, so old
        stock cannot fill the recovery queue ahead of new units.
        """
        budget = recovery_dispatch_batch_size()
        window = recovery_fresh_window_seconds()
        fresh = self._window_candidates('fresh', window, budget)
        catchup = self._window_candidates(
            'catchup',
            recovery_catchup_window_seconds(window) if window else 0,
            max(1, budget // CATCHUP_SHARE_DIVISOR),
        )
        planned, taken = [], set()
        for lane, rows in (('fresh', fresh), ('catchup', catchup)):
            for segment_id, owner_id in rows:
                if segment_id not in taken:
                    taken.add(segment_id)
                    planned.append((segment_id, owner_id, lane))
        return planned

    def dispatch_candidate(self, candidate):
        """Hand one window candidate to recovery, as the sweep would. Never raises: an error leaves the unit held."""
        segment_id, owner_id, lane = candidate
        try:
            _, policy = load_stage_policy(self.store, segment_id, 'recovery')
            task = kill_switch('BATCH_PIPELINE_RECOVERY_TASKS_ENABLED', policy_id=policy.policy_id) if policy else False
            outcome = (self.dispatch if task else self.recover)(segment_id, owner_id)
        except Exception as error:
            logger.warning(
                'event=batch_quarantine_recovery action=dispatch outcome=retry exception_type=%s',
                type(error).__name__,
            )
            outcome = 'held'
        try:
            logger.info('event=batch_quarantine_recovery outcome=%s', outcome)
        except Exception:
            pass
        count_dispatch(lane, outcome)
        if outcome not in HANDED_OVER:
            with self._fresh_lock:
                while len(self._fresh_skip) >= FRESH_SKIP_LIMIT:
                    self._fresh_skip.pop(next(iter(self._fresh_skip)), None)
                self._fresh_skip[segment_id] = self.clock() + FRESH_SKIP_SECONDS
        return outcome

    def window_pass(self):
        """Sequential window pass (tests, tools); serving hands the candidates over side by side."""
        if not self.begin_window_pass():
            return {}
        try:
            return self.tally([self.dispatch_candidate(candidate) for candidate in self.plan_windows()])
        finally:
            self.end_window_pass()

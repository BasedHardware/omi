"""Route a sealed native recording to the Go session log (Go Batch Phase 2a, SCA-4373).

Protected and external owners have separate default-off switches. An external
live-only owner can start a handoff atomically with the first native claim.
With the routes off, existing claims still settle.

Custody is one durable fact: the record's sync content ledger row. Python's
``admit`` answers ``busy`` for any non-empty row, so a Go fence there keeps the
Python lane out whatever any switch says. The fence is written before workerd
sees the audio, so a crash after an accepted admission can never let Python
admit the same recording too.

Handback to Python happens only when workerd proves it holds nothing that can
still publish: every chunk failed, or the session is absent after workerd
accepted it (erased). Absence alone proves nothing for a request whose reply
was never recorded, at any age. A session that stays unpublished, such as one parked for a
size rollover, stays Go-owned and is counted as stalled; Python never races a
publication that may still land.

A billed reseal never falls through to Python. Failed chunks retain a Go
operator handback. A refusal or confirmed absence instead permits a fresh
claim through the ordinary admission checks, retaining the usage receipt.

Each fence carries a unique ``claim_token`` and a ``submit_state``:

- ``retry``: definitive refusal or confirmed absence after an earlier debit.
  The next drain can replace only this exact handle and token.
- ``submitting``: claimed, and the reply is not recorded. The owning drain
  sends no byte after ``submit_lease_until - SUBMIT_HANDOFF_MARGIN_SECONDS``, a
  cutoff taken from the stored lease itself, never from a later clock. Inside
  the lease every other drain holds (``held_in_flight``). After it, the owner
  may have died after sending, and workerd could still commit: "absent" is
  not terminal (``held_unconfirmed``, ``stalled`` after 1 h); only workerd's
  own ``completed`` (close) or ``failed`` (hand back) settles it.
- ``submitted``: workerd accepted the request (2xx with a receipt). "absent" or
  "failed" is terminal and hands back.
- ``ambiguous``: the request returned 5xx, timed out, failed mid-send or got no
  receipt; workerd may still commit it. "absent" is never terminal here, even
  after the lease: only workerd's own ``completed`` (close) or ``failed``
  (hand back) settles it; otherwise it stays Go-owned and counts as stalled.

The owning drain hands back at once only on its own evidence that workerd
cannot hold the request (403/422, or no byte sent before the cutoff), by CAS
on its own token while still ``submitting``; only ``route()``'s submit path
takes that branch. A new claim never replaces a Go fence on its own reading:
only the exact fence (handle and token) that ``resume()`` proved terminal,
threaded into ``route()``, may be replaced.

A declared recording that Go already published or billed is a continuation:
its later seals finish on Go even after new declared intake is switched off, so
a rollback never strands its audio or splits its billing. One whose prior
submission failed or vanished unbilled returns to Python once, by CAS on its
exact fence, when new declared intake is off.

Consequence: a drain that dies between its claim and a recorded reply leaves
the recording held by Go and counted as stalled until workerd reports a
terminal status or an operator recovers it. Automatic recovery from absence
needs a workerd-enforced admission deadline (follow-up).
"""

from datetime import datetime, timezone
import hashlib
import io
import logging
import math
import time
import uuid
import wave

from prometheus_client import Counter

from config.batch_pipeline import Priority
from config.capture_retention import RETAINED_AT
from config.go_batch import (
    declared_record_selected,
    declared_server_batch_native_record_enabled,
    external_native_record_enabled,
    native_record_cohort_contains,
    native_record_owner_listed,
    protected_native_record_enabled,
    session_log_configured,
)
from config.record_audio import record_identity, require_record_audio_barrier
from config.record_drain import record_intake_priority
from database.batch_engine_pin import EXTERNAL_PIN, GoCohortRefused, read_pin, require_go_cohort, requires_python_byok
from database import record_pause_custody as custody
from database.batch_go_privacy import GO_BATCH_CUSTODY
from database.batch_pipeline_privacy import assert_batch_write_allowed, privacy_owner_key
from database import batch_pipeline_backfill_usage as backfill_usage, llm_usage, monthly_usage_totals
from database.batch_pipeline_projection_usage import charge_chain, commit_usage, extend_chain
from database.sync_content_documents import sync_content_document
from utils.batch_pipeline import go_session, speech_steps
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.go_transport import GoAdmissionRefused, GoAdmissionUnavailable
from utils.executors import db_executor, run_blocking, storage_executor, sync_executor

logger = logging.getLogger(__name__)

KIND = 'native_record'
# The pending obligation's marker. The ledger fence is the authority; the marker
# only says this row needs a Go status poll even after the allowlist changes.
MARKER = 'go_native_record'
POLL_SECONDS = 600
STALL_SECONDS = 3600
# One request (go_session.MAX_ADMISSION_BYTES) holds about an hour of PCM16; half
# of that keeps a whole recording in one request and far from the transcript
# size that forces a rollover, for which workerd has no durable handback yet.
MAX_ROUTE_SECONDS = 1800
# The claim stores submit_lease_until, minted from the clock at claim time. The
# owning drain sends no byte after submit_lease_until - SUBMIT_HANDOFF_MARGIN_SECONDS
# (checked before the request opens and before every body slice), so however
# long audio preparation or a pause took, the last byte leaves at least the
# margin before another drain may read "absent" on a submitting fence as terminal.
SUBMIT_LEASE_SECONDS = 600
SUBMIT_HANDOFF_MARGIN_SECONDS = 300
SAMPLE_RATE = 16000
# resume() found the fence terminal; route() may replace exactly that fence.
REROUTE = 'go_reroute'
# Absolute limit on new declared Record claims per UTC day, across replicas. The share is
# hashed, so it sets only an expected fraction; this bounds the count. About 1.7% of the
# ~60,000 eligible recordings a day: above 1% needs a new approval and a reviewed raise.
DECLARED_DAILY_CLAIM_CAP = 1000
# One counter row per UTC day, written in the claim transaction.
QUOTA_TABLE = 'declared_record_quota'

OUTCOMES = (
    'accepted',
    'fallback_refused',
    'fallback_unavailable',
    'fence_lost',
    'python_owned',
    'ineligible',
    'pin_not_go',
    'transport_unconfigured',
    'audio_unavailable',
    'completed',
    'completed_partial',
    'handback_absent',
    'handback_failed',
    'pending',
    'stalled',
    'held_reseal',
    'held_in_flight',
    'held_retained',
    'held_live_fence',
    'held_ambiguous',
    'held_unconfirmed',
)
ROUTES = Counter(
    'omi_batch_pipeline_go_native_record_total',
    'Native recordings routed to, held by, or handed back from the Go session log, by outcome',
    ['outcome'],
)
for _outcome in OUTCOMES:
    ROUTES.labels(_outcome)


# Keep the existing outcome series stable. Only fixed ineligibility reasons enter this counter.
_INELIGIBLE = Counter(
    'omi_batch_pipeline_go_native_record_ineligible_total', 'Native Record declines by first gate', ['reason']
)
_DECLINES = {
    reason: _INELIGIBLE.labels(reason)
    for reason in (
        'not_native',
        'partial',
        'discarded',
        'byok',
        'wal_present',
        'revision',
        'profile_distrust',
        'server_batch_only_declared',
        'server_batch_only_auto',
        'declared_unselected',
        'declared_cap',
        'language',
        'units',
        'too_long',
        'external_route',
        'recording_policy',
        'claim_changed',
        'other',
    )
}
_SKIPPED = Counter(
    'omi_batch_pipeline_go_native_record_skipped_total', 'Sealed Record attempts outside the native cohort', ['stage']
)
_CALLER_SKIP = _SKIPPED.labels('caller')
_RECHECK_SKIP = _SKIPPED.labels('recheck')

COMPLETIONS = Counter(
    'omi_batch_pipeline_go_native_record_completions_total',
    'Completed Go native Record settlements by capture mode and outcome',
    ['mode', 'outcome'],
)
for _mode in ('live', 'server_batch_declared'):
    for _comp_outcome in ('completed', 'completed_partial'):
        COMPLETIONS.labels(_mode, _comp_outcome)

# New declared Record intake under the per-recording share, one series for Release:
# eligible -> selected | unselected; selected -> routed | refused{reason}; routed -> completed.
# continued: a reseal of a recording Go already published or billed. returned: an
# unbilled, unpublished recording handed to Python after new declared intake was switched off.
# stalled: one poll of a share recording still not terminal an hour after routing (a poll, not a recording).
DECLARED = Counter(
    'omi_batch_pipeline_go_declared_record_total',
    'New declared Record recordings by selector stage; refusals carry a fixed reason',
    ['stage', 'reason'],
)
DECLARED_REFUSALS = (
    'recording_policy',
    'transport_unconfigured',
    'pin_not_go',
    'audio_unavailable',
    'claim_changed',
    'live_fence',
    'retained',
    'declared_cap',
    'python_owned',
    'workerd_refused',
    'workerd_unavailable',
    'fence_lost',
    'other',
)
for _stage in ('eligible', 'selected', 'unselected', 'routed', 'completed', 'continued', 'returned', 'stalled'):
    DECLARED.labels(_stage, '-')
for _reason in DECLARED_REFUSALS:
    DECLARED.labels('refused', _reason)


def _declared(stage, reason='-'):
    if stage == 'refused' and reason not in DECLARED_REFUSALS:
        reason = 'other'
    _count(DECLARED.labels(stage, reason))


def observe_declared_returned(fence):
    """Python committed an atomic handback of a declared Go recording."""
    if fence.get('declared_share') is True:
        _declared('returned')


ZERO_COMPLETION_ALARMS = Counter(
    'omi_batch_pipeline_go_native_record_zero_completion_alarms_total',
    'Warnings emitted when Go native Record sees attempts for 30 minutes with zero completions',
)
ZERO_COMPLETION_WINDOW_SECONDS = 1800
ZERO_COMPLETION_ALARM_INTERVAL_SECONDS = 600
_SERVING_EFFECT: dict[str, float | int | None] = {
    'first_attempt_at': None,
    'attempts': 0,
    'completions': 0,
    'last_alarm_at': None,
}


def reset_serving_effect():
    """Reset in-process zero-completion watchdog state (tests only)."""
    _SERVING_EFFECT.update(first_attempt_at=None, attempts=0, completions=0, last_alarm_at=None)


def observe_serving_effect(now: float, *, completed: bool = False) -> bool:
    """Emit a warning log and counter if attempts run >=30m with zero Go native Record completions."""
    if completed:
        _SERVING_EFFECT['completions'] = int(_SERVING_EFFECT['completions'] or 0) + 1
        return False
    first = _SERVING_EFFECT['first_attempt_at']
    if first is None:
        _SERVING_EFFECT['first_attempt_at'] = now
        first = now
    attempts = int(_SERVING_EFFECT['attempts'] or 0) + 1
    _SERVING_EFFECT['attempts'] = attempts
    if int(_SERVING_EFFECT['completions'] or 0) > 0:
        return False
    elapsed = now - float(first)
    last_alarm = _SERVING_EFFECT['last_alarm_at']
    if elapsed >= ZERO_COMPLETION_WINDOW_SECONDS and (
        last_alarm is None or now - float(last_alarm) >= ZERO_COMPLETION_ALARM_INTERVAL_SECONDS
    ):
        _SERVING_EFFECT['last_alarm_at'] = now
        _count(ZERO_COMPLETION_ALARMS)
        logger.warning(
            'event=go_native_record_zero_completions_alarm elapsed_seconds=%d attempts=%d',
            int(elapsed),
            attempts,
        )
        return True
    return False


def _count(counter):
    try:
        counter.inc()
    except Exception:
        pass  # Attribution cannot change custody or prevent admission.


def observe_caller_skip():
    _count(_CALLER_SKIP)


def _observe(outcome, content, reason='-'):
    ROUTES.labels(outcome).inc()
    if outcome == 'ineligible':
        _count(_DECLINES.get(reason, _DECLINES['other']))
    # A one-way record prefix only: never an owner, conversation or payload.
    logger.info('event=go_native_record outcome=%s reason=%s record=%s', outcome, reason, str(content or '-')[:16])


def observe_handback(state, content):
    _observe('handback_absent' if state is None else 'handback_failed', content)


def _fence_key(uid, content):
    return f'{uid}/{content}'


def go_owned(fence) -> bool:
    return fence.get('engine') == 'go' and fence.get('kind') == KIND


def in_flight(fence, now) -> bool:
    """The admission may still be on its way to workerd; "absent" is not terminal yet."""
    if fence.get('submit_state') != 'submitting':
        return False
    lease = fence.get('submit_lease_until')
    # A malformed lease fails closed: held and counted, never handed back.
    if isinstance(lease, bool) or not isinstance(lease, (int, float)):
        return True
    return now < lease


def ambiguous(fence) -> bool:
    """The admission's reply was ambiguous: workerd may still commit it, so "absent" is never terminal."""
    return fence.get('submit_state') == 'ambiguous'


def absence_terminal(fence) -> bool:
    """Only a session workerd accepted proves, by its absence, that nothing can publish.

    ``submitting`` (no reply recorded, at any lease age), ``ambiguous`` and any
    malformed state need workerd's own ``completed`` or ``failed``.
    """
    return fence.get('submit_state') == 'submitted'


def send_deadline(lease_until) -> float:
    """The last moment the owning drain may send a byte, bound to the claim's stored lease."""
    return lease_until - SUBMIT_HANDOFF_MARGIN_SECONDS


def _same_fence(fence, handle, token) -> bool:
    return go_owned(fence) and fence.get('job_id') == handle and fence.get('claim_token') == token


def _epoch_seconds(value) -> float | None:
    if isinstance(value, datetime):
        value = value.timestamp()
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if 0 < value < 1e11 else None


def finish_evidence(current, revision):
    """The explicit Finish, bound to its finalization job and the seal that completed its audio."""
    from database.native_finish_transcript import identity

    bound = identity(current)
    sealed_at = _epoch_seconds(current.get('record_sealed_at'))
    if bound is None or sealed_at is None:
        return None
    return {
        'job_id': bound['job_id'],
        'revision': bound['revision'],
        'upload_revision': revision,
        'sealed_at': sealed_at,
    }


def _server_batch_marked(pending, current) -> bool:
    snapshot = pending.get('record_snapshot') or {}
    return (
        snapshot.get('server_batch_only') is True
        or current.get('server_batch_only') is True
        or (current.get('external_data') or {}).get('server_batch_only') is True
    )


def _declared_server_batch_eligible(pending, current, *, continuation=False) -> bool:
    """Declared-language server_batch_only captures route to Go workerd behind its ops_kill.

    The switch gates new declared recordings only. A continuation of one Go already
    published or billed keeps every other check.
    """
    from config.server_batch import SUPPORTED
    from config.stt_provider_policy import normalized_stt_language
    from utils.batch_pipeline import live_receipt_overlap

    if not continuation and not declared_server_batch_native_record_enabled():
        return False
    snapshot = pending.get('record_snapshot') or {}
    language = snapshot.get('language') if snapshot else current.get('language')
    if normalized_stt_language(language if isinstance(language, str) else '') not in SUPPORTED:
        return False
    if (
        live_receipt_overlap.enabled()
        and current.get('client_platform') == 'ios'
        and bool(current.get('client_device_id'))
    ):
        return False
    return True


def ineligible(pending, current, units, *, untrusted_pin=False, continuation=False) -> str | None:
    """Anything the Go record path does not carry yet stays on Python."""
    from config.server_batch import AUTO_LANGUAGES, UNSUPPORTED
    from config.stt_provider_policy import normalized_stt_language

    revision = current.get('record_upload_revision')
    if current.get('record_lane_owner') != 'batch_live_v1':
        return 'not_native'
    if current.get('record_audio_partial') or pending.get('partial_coordinator'):
        return 'partial'
    # A discarded target has a restore obligation workerd cannot honor yet.
    if current.get('deleted') or current.get('discarded'):
        return 'discarded'
    if current.get('uses_custom_stt') or (
        (pending.get('policy') or {}).get('provider_reason') == 'byok'
        and pending.get('record_validated_byok') is not True
    ):
        return 'byok'
    # WAL custody stays on Python; never mix lanes for one recording.
    if current.get('record_wal_handoff_present'):
        return 'wal_present'
    if type(revision) is not int or revision < 1:
        return 'revision'
    # Profile distrust forces multi. Otherwise Python proves the snapshot's auto language only.
    if untrusted_pin:
        return 'profile_distrust'
    snapshot = pending.get('record_snapshot') or {}
    if _server_batch_marked(pending, current):
        language = snapshot.get('language') if snapshot else current.get('language')
        if normalized_stt_language(language if isinstance(language, str) else '') in AUTO_LANGUAGES:
            return 'server_batch_only_auto'
        if not _declared_server_batch_eligible(pending, current, continuation=continuation):
            return 'server_batch_only_declared'
    if normalized_stt_language(current.get('language')) in UNSUPPORTED:
        return 'language'
    if not units:
        return 'units'
    if sum(duration for _, duration, _ in units) > MAX_ROUTE_SECONDS:
        return 'too_long'
    return None


def unit_wav(read, refs) -> bytes:
    """Rebuild one record unit's PCM on its capture clock; gaps inside a unit are silence."""
    sources: dict[tuple, bytes] = {}
    pcm = bytearray()
    cursor = 0
    for ref in sorted(refs, key=lambda item: item['start_frame']):
        if int(ref.get('sample_rate', SAMPLE_RATE)) != SAMPLE_RATE:
            raise ValueError('record unit is not 16 kHz')
        identity = (ref['bucket'], ref['path'], int(ref['generation']))
        if identity not in sources:
            source = read({'path': ref['path'], 'bucket': ref['bucket'], 'generation': int(ref['generation'])})
            if hashlib.sha256(source).hexdigest() != ref['pcm_sha256']:
                raise ValueError('retained source changed')
            sources[identity] = source
        start, offset, frames = int(ref['start_frame']), int(ref['offset_frame']), int(ref['frames'])
        if start < cursor or frames <= 0:
            raise ValueError('record unit references overlap')
        piece = sources[identity][offset * 2 : (offset + frames) * 2]
        if len(piece) != frames * 2:
            raise ValueError('record unit reference exceeds its source')
        pcm += bytes((start - cursor) * 2) + piece
        cursor = start + frames
    out = io.BytesIO()
    with wave.open(out, 'wb') as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(SAMPLE_RATE)
        writer.writeframes(bytes(pcm))
    return out.getvalue()


def record_ranges(units, frames, revision):
    """One range per unit, ending where its audio ends and never past the next unit's start."""
    ranges = []
    for index, (start, _, _) in enumerate(units):
        end = start + frames[index] / SAMPLE_RATE
        if index + 1 < len(units):
            end = min(end, units[index + 1][0])
        ranges.append({'start': start, 'end': end, 'revision': revision})
    return ranges


def _wav_frames(wav):
    with wave.open(io.BytesIO(wav), 'rb') as reader:
        return reader.getnframes()


def _hold(store, segment, handle, now):
    def body(tx):
        latest = tx.get('jobs', segment)
        if latest.get('state') != 'record_pending' or (latest.get(MARKER) or {}).get('handle') != handle:
            return
        latest['available_at'] = max(latest.get('available_at', 0), now + POLL_SECONDS)
        tx.put('jobs', segment, latest)

    store.run(body)


def _admission_time(fence, revision, now, finished_at):
    # A paid reservation is a continuation even if rollback delayed the next
    # seal. Preserve its admitted priority, never the earlier authority checks.
    if fence.get('usage_committed_at') is not None:
        prior = fence.get('upload_revision')
        if fence.get('submit_state') == 'retry' and prior == revision:
            return fence['routed_at']
        routed = _epoch_seconds(fence.get('routed_at'))
        finish = _epoch_seconds(finished_at)
        if (
            fence.get('server_batch_only') is True
            and type(prior) is int
            and type(revision) is int
            and revision > prior
            and routed
            and finish
            and max(routed, finish) <= now
        ):
            return max(routed, finish)
    return now


def _remember_reseal(store, uid, content, segment, fence, revision, now):
    """Index an unsubmitted seal on the pending job, separate from failed SQL chunks."""

    def body(tx):
        latest = tx.get('jobs', segment)
        marker = latest.get(MARKER) or {}
        if latest.get('state') != 'record_pending' or not _same_fence(
            fence, marker.get('handle'), marker.get('claim_token')
        ):
            return
        ledger = tx.get('content', _fence_key(uid, content))
        if not _same_fence(ledger, fence['job_id'], fence['claim_token']) or ledger.get('usage_committed_at') is None:
            return
        target = tx.get('conversations', f"{uid}/{latest['conversation_id']}")
        if target.get('record_upload_revision') != revision:
            return
        pointer = {'upload_revision': revision, 'claim_token': fence['claim_token']}
        existing = latest.get('native_record_reseal') or {}
        if all(existing.get(key) == value for key, value in pointer.items()):
            return
        latest['native_record_reseal'] = {**pointer, 'created_at': now}
        tx.put('jobs', segment, latest)

    store.run(body)


def lookup_candidate(job) -> bool:
    return (
        (job.get('record_snapshot') or {}).get('server_batch_only') is True
        and not job.get('partial_coordinator')
        and declared_server_batch_native_record_enabled()
    )


def declared_selected(job) -> bool:
    """The per-recording share for new declared intake. Only first claims consult it."""
    return declared_record_selected(job.get('owner_id'), job.get('record_content_id'))


def prepare_drain_marker(tx, job, lookup):
    """Use the existing drain lease to index first submissions, even across rollback.

    A lookup marker confers no authority. Materialize the full marker from the
    durable ledger on the next lease before settlement, including after a crash.
    """
    marker = job.get(MARKER)
    if marker == {'lookup': True}:
        fence = tx.get('content', _fence_key(job['owner_id'], job['record_content_id']))
        if go_owned(fence):
            if custody.exposed(fence):
                job[custody.EXPOSED] = True
            job[MARKER] = {
                'handle': fence['job_id'],
                **{
                    k: fence[k]
                    for k in (
                        'claim_token',
                        'engine_epoch',
                        'upload_revision',
                        'routed_at',
                        'server_batch_only',
                        'byok',
                    )
                    if k in fence
                },
            }
            return
        job.pop(MARKER)
    if lookup and MARKER not in job:
        job[MARKER] = {'lookup': True}


def _claim_authority(tx, uid, cid, generation):
    # With no job rewrite, explicitly run the same privacy authority inside
    # the claim transaction. Reuse only snapshots exported by that live walk.
    snapshots = {}
    if hasattr(tx, 'transaction'):
        assert_batch_write_allowed(
            tx.client,
            tx.transaction,
            uid,
            conversation_ids=(cid,),
            expected_generation=generation,
            snapshots=snapshots,
        )
    else:
        tx.check_privacy(uid, (cid,), generation)
    return snapshots


def _claim(
    store,
    uid,
    content,
    segment,
    marker,
    now,
    prior_handle,
    prior_token,
    *,
    lease_until,
    external_evidence=None,
    enroll=False,
    declared_server_batch=False,
    continuation=False,
):
    """Write the Go fence with a durable job marker before workerd sees audio.

    ``lease_until`` is stored as ``submit_lease_until``; the caller derives its
    send cutoff from this same value.

    ``claimed``; ``python`` when Python owns the row; ``live`` when a Go fence is
    present that is not the exact one ``resume()`` proved terminal. ``stale``
    when the current pin or reservation no longer permits this submission.
    ``capped`` when a new declared recording finds today's absolute cap spent.
    ``retained`` prevents fallback to either engine.
    """

    # Resolve the runtime buckets outside the Firestore transaction.
    external = external_native_record_enabled(uid)
    protected = protected_native_record_enabled(uid)
    selected = declared_server_batch and declared_record_selected(uid, content)
    cap = DECLARED_DAILY_CLAIM_CAP
    slot_id = hashlib.sha256(f'declared/{uid}/{content}'.encode()).hexdigest()[:24]

    def body(tx):
        latest = tx.get('jobs', segment)
        fence = tx.get('content', _fence_key(uid, content))
        if latest.get('state') != 'record_pending' or (fence and not go_owned(fence)):
            return 'python'
        if go_owned(fence) and (prior_handle is None or not _same_fence(fence, prior_handle, prior_token)):
            return 'live'
        # Only the exact declared fence resume() proved terminal may continue past the intake gates.
        continuing = (
            continuation and declared_server_batch and go_owned(fence) and fence.get('server_batch_only') is True
        )
        quota = None
        if declared_server_batch and not fence:
            # A first claim rechecks the per-recording share and takes one slot of the
            # absolute daily cap in this transaction; any existing fence ignores both.
            if not selected:
                return 'stale'
            # The UTC day this claim commits in, never the earlier admission start.
            day = datetime.now(timezone.utc).strftime('%Y%m%d')
            quota = tx.get(QUOTA_TABLE, day)
            used = quota.get('claims', 0)
            slots = quota.get('slots', [])
            # A handback clears the fence, so a retry of the same recording is a first claim
            # again. It keeps the slot it already holds today and never takes a second.
            held = slot_id in slots if isinstance(slots, list) else False
            if not held and (type(used) is not int or not 0 <= used < cap):
                return 'capped'
        if fence.get('submit_state') == 'retry' and fence.get('upload_revision') == marker['upload_revision']:
            if marker['handle'] != fence.get('job_id'):
                return 'stale'
        # Audio preparation can outlive a handback or a partial reseal.
        # Serialize the claim with both the pin transition and the coordinator.
        owner = tx.get('owners', privacy_owner_key(uid))
        pin = read_pin(owner)
        if enroll:
            if (
                pin.engine != 'python'
                or pin.epoch + 1 != marker['engine_epoch']
                or EXTERNAL_PIN in owner
                or 'go_batch_handback_cursor' in owner
                or fence
            ):
                return 'stale'
        elif not pin.admits_go or pin.epoch != marker['engine_epoch']:
            return 'stale'
        elif EXTERNAL_PIN not in owner and (not protected or latest.get('record_validated_byok') is True):
            return 'stale'
        cid = latest.get('conversation_id')
        if (
            not cid
            or latest.get('owner_id') != uid
            or latest.get('partial_coordinator')
            or latest.get('record_content_id') != content
            or record_identity(uid, cid) != (content, segment)
        ):
            return 'stale'
        lookup = (
            declared_server_batch
            and not fence
            and latest.get(MARKER) == {'lookup': True}
            and not latest.get('capture_source_conversation_id')
            and latest.get('journal_generation') is None
        )
        # A continuation also skips the intake switch, so it reruns the live privacy authority too.
        snapshots = _claim_authority(tx, uid, cid, latest['privacy_generation']) if lookup or continuing else {}
        row = snapshots.get('conversations', {}).get(cid)
        if row is None:
            row = tx.get('conversations', f'{uid}/{cid}')
        if RETAINED_AT in row:
            return 'retained'
        admission_time = _admission_time(fence, marker['upload_revision'], now, row.get('finished_at'))
        barrier = require_record_audio_barrier(row)
        if (
            barrier['record_upload_revision'] != marker['upload_revision']
            or barrier['record_lane_owner'] != 'batch_live_v1'
            or barrier['record_audio_partial']
            or row.get('record_wal_handoff_present')
            or row.get('deleted')
            or row.get('discarded')
            or row.get('uses_custom_stt')
        ):
            return 'stale'
        if enroll or EXTERNAL_PIN in owner:
            if not external or external_evidence is None or (not enroll and owner[EXTERNAL_PIN] is not True):
                return 'stale'
            # Account funding can change while the worker prepares the WAV.
            account = snapshots['user'] if 'user' in snapshots else tx.get('users', uid)
            generation, language, byok = external_evidence
            if (latest.get('record_validated_byok') is True) != byok or not _external_account_allowed(account, byok):
                return 'stale'
            snapshot = latest.get('record_snapshot') or {}
            row_server_batch = (
                row.get('server_batch_only') is True
                or (row.get('external_data') or {}).get('server_batch_only') is True
            )
            snapshot_server_batch = snapshot.get('server_batch_only') is True
            if declared_server_batch:
                from config.server_batch import SUPPORTED
                from config.stt_provider_policy import normalized_stt_language

                if (
                    not (continuing or declared_server_batch_native_record_enabled())
                    or not (snapshot_server_batch or row_server_batch)
                    or normalized_stt_language(language if isinstance(language, str) else '') not in SUPPORTED
                ):
                    return 'stale'
            elif snapshot_server_batch or row_server_batch:
                return 'stale'
            if (
                latest.get('privacy_generation') != generation
                or snapshot.get('language') != language
                or row.get('language') != language
                or (not byok and (latest.get('policy') or {}).get('provider_reason') == 'byok')
                or not row.get('private_cloud_sync_enabled')
                or record_intake_priority(barrier['finished_at'], admission_time, gpu=True) != Priority.FRESH
            ):
                return 'stale'
            if enroll:
                try:
                    require_go_cohort(uid, account)
                except GoCohortRefused:
                    return 'stale'
                # As in begin_go_handoff, preserve the owner and mark it for
                # privacy notices even after the rollout percentage closes.
                key = privacy_owner_key(uid)
                tx.put('go_custody', key, {GO_BATCH_CUSTODY: True})
                tx.put(
                    'owners',
                    key,
                    {
                        **owner,
                        'batch_engine': 'to_go',
                        'batch_engine_epoch': marker['engine_epoch'],
                        EXTERNAL_PIN: True,
                        'handoff_started_at': datetime.fromtimestamp(now, timezone.utc),
                    },
                )
        if quota is not None and not held:
            tx.put(
                QUOTA_TABLE,
                day,
                {'claims': used + 1, 'cap': cap, 'day': day, 'slots': [*quota.get('slots', []), slot_id]},
            )
        # Counters follow only fences the per-recording share created (routed -> completed | returned).
        preserved_usage = (
            {key: fence[key] for key in _PRESERVED_USAGE_FIELDS if key in fence}
            if fence.get('usage_committed_at') is not None
            else {}
        )
        tx.put(
            'content',
            _fence_key(uid, content),
            {
                **preserved_usage,
                **({custody.EXPOSED: True} if lookup and custody.exposed(row) else {}),
                'engine': 'go',
                'kind': KIND,
                **({'server_batch_only': True, 'byok': bool(marker.get('byok'))} if declared_server_batch else {}),
                **({'declared_share': True} if quota is not None else {}),
                'engine_epoch': marker['engine_epoch'],
                'job_id': marker['handle'],
                'claim_token': marker['claim_token'],
                'submit_state': 'submitting',
                'submit_lease_until': lease_until,
                'status': 'go_session_receipt',
                'upload_revision': marker['upload_revision'],
                'routed_at': admission_time,
            },
        )
        if not lookup:
            if custody.exposed(row):
                latest[custody.EXPOSED] = True
            latest.pop('native_record_reseal', None)
            latest[MARKER] = marker
            latest['available_at'] = now + POLL_SECONDS
            tx.put('jobs', segment, latest)
        return 'claimed'

    return store.run(body)


def _submitted(store, uid, content, handle, token, now, state='submitted'):
    """The owning drain saw its request return: ``submitted`` (accepted) or ``ambiguous``."""
    assert state in ('submitted', 'ambiguous')

    def body(tx):
        fence = tx.get('content', _fence_key(uid, content))
        if not _same_fence(fence, handle, token) or fence.get('submit_state') != 'submitting':
            return False
        fence['submit_state'] = state
        fence['submitted_at'] = now
        tx.put('content', _fence_key(uid, content), fence)
        return True

    return store.run(body)


def _handback(store, uid, content, segment, handle, token, now, *, owner=False, observed=None):
    """Return custody to Python only for the exact Go fence that holds nothing publishable.

    ``retained`` keeps a previous debit with its Go recovery obligation.
    ``handed_back`` releases to Python; ``held`` awaits proof; ``lost`` when
    another claim replaced it. ``owner`` is only for ``route()``'s submit path:
    the owning drain's own refusal or no-byte evidence for its still-
    ``submitting`` request. Any other caller hands back on workerd's own
    ``failed`` (``observed``) once nothing is in flight, or on absence only
    for a ``submitted`` fence.
    """

    def body(tx):
        fence = tx.get('content', _fence_key(uid, content))
        if not _same_fence(fence, handle, token):
            return 'lost'
        if owner:
            if fence.get('submit_state') != 'submitting':
                return 'held'
        elif in_flight(fence, now) or (observed != 'failed' and not absence_terminal(fence)):
            return 'held'
        latest = tx.get('jobs', segment)
        if fence.get('usage_committed_at') is not None:
            # A usage-only ledger blocks Python admission forever. Keep Go custody
            # and the original charge chain, including after a pre-admission refusal.
            marker = latest.get(MARKER) or {}
            if (
                latest.get('state') != 'record_pending'
                or marker.get('handle') != handle
                or marker.get('claim_token') != token
            ):
                return 'lost'
            if observed == 'failed':
                _record_handback(latest, marker, now)
            else:
                latest['native_record_reseal'] = {
                    'upload_revision': fence['upload_revision'],
                    'claim_token': token,
                    'created_at': now,
                }
                fence['submit_state'] = 'retry'
                tx.put('content', _fence_key(uid, content), fence)
            latest['available_at'] = max(latest.get('available_at', 0), now + POLL_SECONDS)
            tx.put('jobs', segment, latest)
            return 'retained'
        tx.put('content', _fence_key(uid, content), {})
        if latest.get(MARKER) == {'lookup': True}:
            # The hint can remain until the reservation is consumed. A refusal
            # must still clear the ledger immediately, before Python staging.
            tx.check_privacy(uid, (latest['conversation_id'],), latest['privacy_generation'])
        elif MARKER in latest:
            latest.pop(MARKER)
            tx.put('jobs', segment, latest)
        return 'handed_back'

    return store.run(body)


def _record_handback(job, marker, now):
    # The operator resolves only failed, undeleted chunks via native_record_handback.sql.
    # Store the pointer outside MARKER so a later claim cannot replace it.
    job['native_record_handback_pending'] = True
    job.setdefault('native_record_handbacks', {}).setdefault(
        marker['handle'], {'upload_revision': marker['upload_revision'], 'created_at': now}
    )


def _close(store, segment, handle, token, status, now, resealing, current):
    def body(tx):
        latest = tx.get('jobs', segment)
        marker = latest.get(MARKER) or {}
        if (
            latest.get('state') != 'record_pending'
            or marker.get('handle') != handle
            or marker.get('claim_token') != token
        ):
            return False, None
        if status.get('status') == 'partial_failure' or status.get('failed_segments'):
            if resealing and handle in latest.get('native_record_handbacks', {}):
                return True, None
            _record_handback(latest, marker, now)
        if resealing:
            # The next seal still needs this reservation.
            tx.put('jobs', segment, latest)
            return True, None
        latest.update(
            state='committed',
            merge_pending=False,
            completed_at=now,
            **{MARKER: {**marker, 'completed_at': now, 'failed_segments': status.get('failed_segments', 0)}},
        )
        outcome = custody.stamp(latest, current, 'go_claimed')
        tx.put('jobs', segment, latest)
        return True, outcome

    closed, outcome = store.run(body)
    custody.finalized(outcome)
    return closed


async def _read_fence(store, uid, content):
    return await run_blocking(db_executor, store.run, lambda tx: tx.get('content', _fence_key(uid, content)))


async def _status(uid, handle):
    try:
        reply = await run_blocking(sync_executor, go_session.status, uid, handle)
    except GoAdmissionUnavailable:
        return 'unavailable', {}
    return (None if reply is None else reply.get('status')), (reply or {})


def _valid_declared_speech_seconds(status) -> float | None:
    seconds = status.get('speech_seconds')
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 <= seconds <= MAX_ROUTE_SECONDS:
        return None
    return float(seconds)


_PRESERVED_USAGE_FIELDS = (
    'usage_committed_at',
    'usage_committed_seconds',
    'usage_steps',
    'usage_step_times',
    'allowance_billed_seconds',
    'allowance_billing_started_at',
)


def _settle_declared_usage(store, uid, content, handle, token, speech_seconds, now):
    """Commit paid-once usage for a declared server_batch_only Go native Record completion.

    Reseals carry prior committed usage on the content ledger and bill only any
    incremental whole-second speech delta above ``usage_committed_seconds``.
    """
    client = getattr(store, 'client', None) or getattr(getattr(store, 'store', None), 'client', None)
    if client is not None and hasattr(client, 'transaction'):
        ledger_ref = sync_content_document(client, uid, content)
        binding = ProjectionBinding(uid, handle, content, (content,), record_origin=True, native_record=True)
        stamp = datetime.fromtimestamp(now, timezone.utc)
        hour_key = stamp.strftime('%Y-%m-%d-%H')
        plan = llm_usage.resolve_usage_plan_id(uid, firestore_client=client) if int(speech_seconds) else None

        def debit(tx):
            ledger = ledger_ref.get(transaction=tx).to_dict() or {}
            if not _same_fence(ledger, handle, token):
                raise RuntimeError('declared native record fence changed')
            if ledger.get('usage_committed_at') is None:
                accounting = {
                    'hour': hour_key,
                    'updates': (
                        backfill_usage.usage_updates(stamp, int(speech_seconds), plan, source='record_batch')
                        if int(speech_seconds)
                        else {}
                    ),
                }
                commit_usage(
                    client,
                    tx,
                    ledger_ref,
                    ledger,
                    binding,
                    accounting,
                    speech_seconds,
                    now,
                    monthly_usage_totals.queue_increment,
                )
                return ([0.0, speech_seconds], [now]) if speech_seconds > 0 else ([0.0], [])
            prior_seconds = float(ledger.get('usage_committed_seconds') or 0.0)
            if speech_seconds <= prior_seconds:
                return charge_chain(ledger)
            delta = max(0, int(speech_seconds) - int(prior_seconds))
            updates = backfill_usage.usage_updates(stamp, delta, plan, source='record_batch') if delta > 0 else {}
            if updates:
                owner_ref = client.collection('users').document(uid)
                tx.set(owner_ref.collection('hourly_usage').document(hour_key), updates, merge=True)
                monthly_usage_totals.queue_increment(tx, owner_ref, datetime.strptime(hour_key, '%Y-%m-%d-%H'), updates)
            steps, times = extend_chain(*charge_chain(ledger), speech_seconds, now)
            previous_billed = ledger.get('allowance_billed_seconds')
            billed = (
                previous_billed + delta
                if type(previous_billed) is int and 0 <= previous_billed <= int(prior_seconds)
                else None
            )
            tx.update(
                ledger_ref,
                {
                    'usage_committed_at': stamp,
                    'usage_committed_seconds': speech_seconds,
                    'usage_steps': steps,
                    'usage_step_times': times,
                    'allowance_billed_seconds': billed,
                },
            )
            return steps, times

        steps, times = backfill_usage.publish(client, uid, debit)
        speech_steps.record_speech_steps(binding, 'record_batch', steps, times, now)
        return True

    def body(tx):
        fence = tx.get('content', _fence_key(uid, content))
        if not _same_fence(fence, handle, token):
            return False
        prior_seconds = float(fence.get('usage_committed_seconds') or 0.0)
        if fence.get('usage_committed_at') is None or speech_seconds > prior_seconds:
            fence['usage_committed_at'] = datetime.fromtimestamp(now, timezone.utc)
            fence['usage_committed_seconds'] = max(prior_seconds, speech_seconds)
            tx.put('content', _fence_key(uid, content), fence)
        return True

    return store.run(body)


async def _settle(store, uid, content, segment, fence, now, current, *, prior_status=None, atomic_handback=False):
    """Poll one Go-owned session. None hands the recording back to Python in this pass."""
    handle, token = fence.get('job_id'), fence.get('claim_token')
    state, status = (prior_status['status'], prior_status) if prior_status is not None else await _status(uid, handle)

    async def held(outcome, reason):
        await run_blocking(db_executor, _hold, store, segment, handle, now)
        _observe_stall(fence, now, outcome, content, reason)
        return {'outcome': 'go_held'}

    if state is None and not absence_terminal(fence) and not in_flight(fence, now):
        # No accepted reply is recorded: workerd may still commit it, so absent proves nothing, at any age.
        return await held('held_ambiguous' if ambiguous(fence) else 'held_unconfirmed', 'absent')
    if state is None or state == 'failed':
        if in_flight(fence, now):
            # The claim's request may not have reached workerd yet: absent proves nothing.
            await run_blocking(db_executor, _hold, store, segment, handle, now)
            _observe('held_in_flight', content, 'absent' if state is None else 'failed')
            return {'outcome': 'go_held'}
        if atomic_handback and absence_terminal(fence) and fence.get('usage_committed_at') is None:
            # Keep the accepted receipt until Python commits. If staging fails or the
            # drain dies, the next drain can still re-poll this exact submission.
            return {'outcome': 'go_handback', 'fence': fence, 'observed': state}
        result = await run_blocking(
            db_executor, _handback, store, uid, content, segment, handle, token, now, observed=state
        )
        if result == 'handed_back':
            observe_handback(state, content)
            if fence.get('declared_share') is True:
                _declared('returned')
            return None
        if result == 'retained':
            _observe('held_reseal', content, state or 'absent')
            return {'outcome': 'go_held'}
        if result == 'held':
            # The fence changed after this drain read it (for example, the owner recorded a reply).
            return await held('held_unconfirmed', 'absent' if state is None else 'failed')
        _observe('fence_lost', content)
        return {'outcome': 'go_fence_lost'}
    if state in ('completed', 'partial_failure'):
        declared_server_batch = fence.get('server_batch_only') is True
        speech_seconds = _valid_declared_speech_seconds(status)
        if declared_server_batch and not fence.get('byok'):
            if speech_seconds is None:
                return await held('held_unconfirmed', 'declared_speech_seconds_missing')
            settled = await run_blocking(
                db_executor, _settle_declared_usage, store, uid, content, handle, token, speech_seconds, now
            )
            if not settled:
                _observe('fence_lost', content)
                return {'outcome': 'go_fence_lost'}
        if prior_status is not None and state == 'completed' and not status.get('failed_segments'):
            # The new revision still needs the reservation, even during rollback.
            return {'outcome': REROUTE}
        closed = await run_blocking(
            db_executor, _close, store, segment, handle, token, status, now, prior_status is not None, current
        )
        if prior_status is not None:
            return {'outcome': REROUTE if closed else 'go_fence_lost'}
        if closed:
            outcome = (
                'completed_partial' if (state == 'partial_failure' or status.get('failed_segments')) else 'completed'
            )
            mode = 'server_batch_declared' if declared_server_batch else 'live'
            if fence.get('declared_share') is True:
                _declared('completed')
            _observe(outcome, content)
            _count(COMPLETIONS.labels(mode, outcome))
            observe_serving_effect(now, completed=True)
            logger.info(
                'event=go_native_record_completion mode=%s outcome=%s speech_seconds=%.3f failed_segments=%d record=%s',
                mode,
                outcome,
                speech_seconds or 0.0,
                int(status.get('failed_segments') or 0),
                str(content or '-')[:16],
            )
        return {'outcome': 'go_completed', 'job_id': handle}
    await run_blocking(db_executor, _hold, store, segment, handle, now)
    _observe_stall(fence, now, 'pending', content, state)
    return {'outcome': 'go_pending', 'job_id': handle}


def _observe_stall(fence, now, outcome, content, reason):
    if _stalled(fence, now):
        outcome = 'stalled'
        if fence.get('declared_share') is True:
            _declared('stalled')
    _observe(outcome, content, reason)


def _stalled(fence, now) -> bool:
    routed_at = fence.get('routed_at')
    return isinstance(routed_at, (int, float)) and now - routed_at > STALL_SECONDS


def _continues_on_go(fence, prior) -> bool:
    """Go published or billed part of this recording, so its later seals finish on Go."""
    return fence.get('usage_committed_at') is not None or prior.get('status') in ('completed', 'partial_failure')


async def _terminal(uid, fence, now):
    """Return terminal proof and the status needed to settle a prior seal."""
    if fence.get('submit_state') == 'retry':
        return True, {}
    if in_flight(fence, now):
        return False, {}
    state, status = await _status(uid, fence.get('job_id'))
    return state in ('completed', 'partial_failure', 'failed') or (state is None and absence_terminal(fence)), status


async def resume(store, pending, current, *, now=None, python_admission=False):
    """Settle a recording the Go lane already owns, before any Python listing or download.

    A go_handback result authorizes an exact-receipt comparison at Python admission.
    Returns None when Python should continue with no Go fence proven terminal;
    ``{'outcome': 'go_reroute', ...}`` when Python should continue and route()
    may replace exactly the named terminal fence; otherwise the Go outcome.
    """
    uid = pending['owner_id']
    if not pending.get(MARKER) and not native_record_owner_listed(uid):
        return None
    now = time.time() if now is None else now
    content, segment = pending['record_content_id'], pending['segment_id']
    fence = await _read_fence(store, uid, content)
    if not go_owned(fence):
        return None
    if fence.get('submit_state') == 'retry' or fence.get('upload_revision') != current.get('record_upload_revision'):
        can_route = native_record_cohort_contains(uid) and not current.get('record_audio_partial')
        declared = fence.get('server_batch_only') is True
        # Rollback blocks new claims, but must not discard an earlier seal's successful speech.
        if can_route or declared:
            terminal, prior = await _terminal(uid, fence, now)
            if terminal:
                if prior.get('status') == 'partial_failure' or (declared and prior.get('status') == 'completed'):
                    result = await _settle(store, uid, content, segment, fence, now, current, prior_status=prior)
                    if not result or result['outcome'] != REROUTE:
                        return result
                continuation = declared and _continues_on_go(fence, prior)
                if declared and not continuation and not declared_server_batch_native_record_enabled():
                    # New declared intake is off and Go holds nothing published or billed:
                    # return the recording to Python once, by CAS on this exact fence.
                    observed = prior.get('status')
                    result = await run_blocking(
                        db_executor,
                        _handback,
                        store,
                        uid,
                        content,
                        segment,
                        fence.get('job_id'),
                        fence.get('claim_token'),
                        now,
                        observed=observed,
                    )
                    if result == 'handed_back':
                        observe_handback(observed, content)
                        if fence.get('declared_share') is True:
                            _declared('returned')
                        return None
                    if result == 'lost':
                        _observe('fence_lost', content)
                        return {'outcome': 'go_fence_lost'}
                    can_route = False
                elif declared and not fence.get('byok'):
                    await run_blocking(
                        db_executor,
                        _remember_reseal,
                        store,
                        uid,
                        content,
                        segment,
                        fence,
                        current.get('record_upload_revision'),
                        now,
                    )
                if can_route:
                    return {
                        'outcome': REROUTE,
                        'verified_terminal_handle': fence.get('job_id'),
                        'verified_terminal_token': fence.get('claim_token'),
                        **({'continuation': True} if continuation else {}),
                    }
        reason = 'prior_live' if can_route else 'route_off'
        await run_blocking(db_executor, _hold, store, segment, fence.get('job_id'), now)
        _observe('held_reseal', content, reason)
        return {'outcome': 'go_held'}
    atomic_handback = (
        python_admission
        and fence.get('server_batch_only') is True
        and not declared_server_batch_native_record_enabled()
        and not current.get('record_audio_partial')
        and not pending.get('partial_coordinator')
    )
    return await _settle(store, uid, content, segment, fence, now, current, atomic_handback=atomic_handback)


async def route(
    store,
    pending,
    current,
    units,
    read,
    *,
    untrusted_pin=False,
    provider_finish=False,
    verified_terminal_handle=None,
    verified_terminal_token=None,
    continuation=False,
    now=None,
):
    """Admit the whole sealed recording to workerd as one native_record request, or return None.

    A Go fence already on the row is replaced only when it is the exact fence
    resume() proved terminal (``verified_terminal_handle``/``_token``); any
    other Go fence belongs to a live claim and this drain holds.
    """
    uid = pending['owner_id']
    if not native_record_cohort_contains(uid):
        _count(_RECHECK_SKIP)
        return None
    now = time.time() if now is None else now
    observe_serving_effect(now, completed=False)
    content, segment = pending['record_content_id'], pending['segment_id']
    fence = await _read_fence(store, uid, content)
    if fence and not go_owned(fence):
        _observe('python_owned', content)
        return None

    async def held_live():
        # Another drain claimed after resume(): never replace or resubmit over it.
        await run_blocking(db_executor, _hold, store, segment, fence.get('job_id'), now)
        _observe('held_live_fence', content)
        return {'outcome': 'go_held'}

    if go_owned(fence) and (
        verified_terminal_handle is None or not _same_fence(fence, verified_terminal_handle, verified_terminal_token)
    ):
        return await held_live()

    declared_new = False

    async def decline(outcome, reason='-'):
        if declared_new:
            _declared('refused', reason if outcome == 'ineligible' else outcome)
        if not go_owned(fence):
            _observe(outcome, content, reason)
            return None
        # A Go-owned recording's reseal never splits onto Python; Python's admit is fenced anyway.
        await run_blocking(db_executor, _hold, store, segment, fence.get('job_id'), now)
        _observe('held_reseal', content, reason if reason != '-' else outcome)
        return {'outcome': 'go_held'}

    byok = pending.get('record_validated_byok') is True
    external_evidence = None
    admission_time = _admission_time(fence, current.get('record_upload_revision'), now, current.get('finished_at'))
    if (
        external_native_record_enabled(uid)
        and not provider_finish
        and record_intake_priority(current.get('finished_at'), admission_time, gpu=True) == Priority.FRESH
    ):
        external_evidence = (pending['privacy_generation'], current.get('language'), byok)
    if external_evidence is None and (byok or not protected_native_record_enabled(uid)):
        return await decline('ineligible', 'external_route')
    # resume() names a continuation only for the exact declared fence it proved terminal.
    continuation = continuation and go_owned(fence) and fence.get('server_batch_only') is True
    reason = ineligible(pending, current, units, untrusted_pin=untrusted_pin, continuation=continuation)
    if reason is not None:
        return await decline('ineligible', reason)
    if not fence and _server_batch_marked(pending, current):
        _declared('eligible')
        if not declared_selected(pending):
            # Outside the per-recording share: stays on Python with no Firestore read.
            _declared('unselected')
            return await decline('ineligible', 'declared_unselected')
        _declared('selected')
        declared_new = True
    if not session_log_configured():
        return await decline('transport_unconfigured')
    if not await run_blocking(
        db_executor, _recording_allowed, store, uid, external=external_evidence is not None, byok=byok
    ):
        return await decline('ineligible', 'recording_policy')
    from utils.batch_pipeline.go_session_intake import owner_pin

    pin = await run_blocking(db_executor, owner_pin, uid, store)
    enroll = external_evidence is not None and not fence and pin.engine == 'python' and pin.epoch < 2**63 - 1
    declared_server_batch = _server_batch_marked(pending, current)
    if declared_server_batch:
        if not (enroll or pin.admits_go):
            return await decline('pin_not_go')
        if not await run_blocking(sync_executor, go_session.native_record_ready, uid, declared_server_batch=True):
            return await decline('transport_unconfigured', 'declared_not_ready')
    elif enroll:
        if not await run_blocking(sync_executor, go_session.native_record_ready, uid):
            return await decline('transport_unconfigured', 'native_not_ready')
    elif not pin.admits_go:
        return await decline('pin_not_go')
    epoch = pin.epoch + 1 if enroll else pin.epoch
    revision = current['record_upload_revision']
    upload = await run_blocking(sync_executor, go_session.Upload, uid)
    try:
        try:
            frames = []
            for start, _, refs in units:
                wav = await run_blocking(storage_executor, unit_wav, read, refs)
                frames.append(await run_blocking(sync_executor, _wav_frames, wav))
                await run_blocking(
                    sync_executor,
                    upload.add,
                    wav,
                    start,
                    'gpu',
                    {
                        'engine_epoch': epoch,
                        'privacy_generation': pending['privacy_generation'],
                        'language': current.get('language') or 'multi',
                        'source': current.get('source') or 'omi',
                        'client_device_id': current.get('client_device_id') or '',
                        'conversation_id': pending['conversation_id'],
                        'is_locked': False,
                        'fresh': True,
                        'untrusted_capture': False,
                    },
                )
        except Exception as error:
            return await decline('audio_unavailable', type(error).__name__)
        # finish_evidence is pure, but it lives beside Firestore code: keep it off the event loop.
        finish = await run_blocking(sync_executor, finish_evidence, current, revision)
        record = {'ranges': record_ranges(units, frames, revision), 'finish': finish, 'byok': byok}
        handle = upload.handle()
        token = uuid.uuid4().hex
        # Minted from the clock now, after audio preparation; never earlier than ``now``.
        lease_until = max(now, time.time()) + SUBMIT_LEASE_SECONDS
        marker = {
            'handle': handle,
            'claim_token': token,
            'upload_revision': revision,
            'engine_epoch': epoch,
            'routed_at': admission_time,
            **({'server_batch_only': True, 'byok': byok} if declared_server_batch else {}),
        }
        claimed = await run_blocking(
            db_executor,
            _claim,
            store,
            uid,
            content,
            segment,
            marker,
            now,
            verified_terminal_handle,
            verified_terminal_token,
            lease_until=lease_until,
            external_evidence=external_evidence,
            enroll=enroll,
            declared_server_batch=declared_server_batch,
            continuation=continuation,
        )
        if claimed == 'retained':
            if declared_new:
                _declared('refused', 'retained')
            _observe('held_retained', content)
            return {'outcome': 'go_held'}
        if claimed == 'stale':
            return await decline('ineligible', 'claim_changed')
        if claimed == 'capped':
            return await decline('ineligible', 'declared_cap')
        if claimed == 'live':
            if declared_new:
                _declared('refused', 'live_fence')
            _observe('held_live_fence', content)
            return {'outcome': 'go_held'}
        if claimed != 'claimed':
            if declared_new:
                _declared('refused', 'python_owned')
            _observe('python_owned', content)
            return None
        try:
            # The cutoff is bound to the lease the claim stored, never to a later clock.
            await run_blocking(
                sync_executor,
                upload.submit,
                len(units),
                'fresh',
                record=record,
                send_by=send_deadline(lease_until),
            )
        except (GoAdmissionRefused, go_session.AdmissionEpochSealed):
            # Definitive: workerd refused it or it was never sent. The owner hands back at once.
            result = await run_blocking(
                db_executor, _handback, store, uid, content, segment, handle, token, now, owner=True
            )
            if result == 'retained':
                _observe('held_reseal', content, 'refused')
                return {'outcome': 'go_held'}
            if result == 'handed_back':
                if declared_new:
                    _declared('refused', 'workerd_refused')
                _observe('fallback_refused', content)
                return None
            _observe('fence_lost', content)
            return {'outcome': 'go_fence_lost'}
        except GoAdmissionUnavailable:
            # Ambiguous (5xx, timeout, mid-send failure, no receipt): workerd may still
            # commit it. Stay Go-owned until workerd itself reports completed or failed.
            if not await run_blocking(db_executor, _submitted, store, uid, content, handle, token, now, 'ambiguous'):
                _observe('fence_lost', content)
                return {'outcome': 'go_fence_lost'}
            if declared_new:
                # The claim stands and settles on workerd's own answer; count it as sent.
                _declared('routed')
            elif continuation:
                _declared('continued')
            _observe('fallback_unavailable', content)
            return {'outcome': 'go_pending', 'job_id': handle}
    finally:
        await run_blocking(sync_executor, upload.close)
    if not await run_blocking(db_executor, _submitted, store, uid, content, handle, token, now):
        _observe('fence_lost', content)
        return {'outcome': 'go_fence_lost'}
    if declared_new:
        _declared('routed')
    elif continuation:
        _declared('continued')
    _observe('accepted', content)
    return {'outcome': 'go', 'job_id': handle}


def _external_account_allowed(user, byok: bool) -> bool:
    from database.batch_account_authority_schema import account_recording_policy_denies, data_protection_denies

    if not user or account_recording_policy_denies(user) or data_protection_denies(user):
        return False
    if byok:
        state = user.get('byok')
        return isinstance(state, dict) and state.get('active') is True
    return not requires_python_byok(user)


def _recording_allowed(store, uid, *, external: bool, byok: bool) -> bool:
    from database.batch_account_authority_schema import account_recording_policy_denies

    snapshot = store.client.collection('users').document(uid).get(timeout=2, retry=None)
    user = snapshot.to_dict() or {}
    return _external_account_allowed(user, byok) if external else not account_recording_policy_denies(user)

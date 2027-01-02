"""Quarantine-hold writes and the follow-up sibling precheck that avoid no-op work (#27410).

A held upload's follow-up attempt cannot close anything until a sibling changes. Two kill switches
(both default on; ``false`` restores the previous path exactly):

* ``HOLD_UNCHANGED_SKIP_ENV``: the hold transaction no longer restamps an already-ready row's
  follow-up due clock with ``now``. A stamp at or before now is already due, and a later stamp is a
  deferral the hold must not cancel. The row is written only when another field would change.
* ``BATCH_PIPELINE_FOLLOWUP_SIBLING_PRECHECK_ENABLED``: a discovered follow-up attempt first checks, from hints, whether the
  completion attempt would end incomplete *and* the hold would write nothing. Only then does it
  stop before the session check, privacy proof, accounting and hold transaction. Any doubt falls
  through to the full path, which still verifies every sibling transactionally.
"""

import math
from threading import Lock
from typing import Any, Callable

from cachetools import TTLCache

from config.policy import ProjectionPolicy
from config.policy.kill_switches import kill_switch
from database.batch_pipeline_projection_finish import projection_finish_state_fields
from database.batch_pipeline_projection_followup_clock import DUE_FIELD
from database.batch_pipeline_projection_protocol import ProjectionBlocked, binding_from_hint, normalized_binding
from database.sync_ledger import BATCH_PARTIAL_STATUS, sync_content_ledger_ref
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.held_terminal import assignment_held_without_recovery, held_without_recovery
from utils.batch_pipeline.scheduler import owner_key
from utils.sync import capture_end

HOLD_UNCHANGED_SKIP_ENV = 'BATCH_PIPELINE_PROJECTION_HOLD_UNCHANGED_SKIP_ENABLED'
SETTLED_STATES = frozenset({'persisted', 'ready'})


# A deleted output blocks partial publication. Remember only that refusal, locally,
# until a sibling recovers or the hint expires. Targeted wakes always check live.
_deleted_outputs = TTLCache(maxsize=4096, ttl=3600)
_deleted_lock = Lock()


def note_deleted_output(client, binding, held):
    with _deleted_lock:
        _deleted_outputs[client, binding] = held


def hold_unchanged_skip_enabled() -> bool:
    return kill_switch(HOLD_UNCHANGED_SKIP_ENV, log=False)


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _finite_speech(result: dict) -> bool:
    value = (result.get('projection') or {}).get('speech_seconds')
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def _same(previous: Any, value: Any) -> bool:
    return type(previous) is type(value) and previous == value


def hold_fields(before: dict, now: float, *, async_projection: bool) -> dict:
    """The patch a hold stages for one ready row; empty when the row would not change.

    ``before`` is the row's preimage in the hold transaction.
    """
    fields = {
        'projection_state': 'ready',
        **projection_finish_state_fields('ready', now, async_projection=async_projection),
    }
    if not hold_unchanged_skip_enabled() or before.get('projection_state') != 'ready':
        return fields  # A state move stamps both clocks, as before.
    if not _finite(before.get(DUE_FIELD)):
        return fields  # A missing clock is filled, as before.
    # Not a state move: keep the existing stamp (due now, or a deferral) and repair only real drift.
    repair = {field: value for field, value in fields.items() if field != DUE_FIELD}
    return {} if all(_same(before.get(field), value) for field, value in repair.items()) else repair


def _bound(job: dict, binding: ProjectionBinding) -> bool:
    raw = job.get('projection_binding')
    try:
        return bool(raw) and normalized_binding(raw) == binding
    except (TypeError, ValueError, KeyError):
        return False


def is_parked_hold(job: dict) -> bool:
    return job.get('state') == 'quarantine_parked' and held_without_recovery(job)


def terminal_hold(job: dict, result: dict) -> bool:
    # Match both phases of partial accounting. A recoverable sibling can still add speech.
    return assignment_held_without_recovery(job, result) if result else held_without_recovery(job)


def partial_matches(ledger: dict, held: int) -> bool:
    return ledger.get('status') == BATCH_PARTIAL_STATUS and (ledger.get('result') or {}).get('held_segments') == held


def completion_cannot_progress(
    client: Any,
    binding: ProjectionBinding,
    rows: dict[str, tuple[dict, dict]],
    read: Callable[[str], tuple[dict, dict]],
    now: float,
) -> bool:
    """True only when ``complete_content`` would return None without writing (hints, never a fence).

    ``rows`` maps sibling ids to (job, result) hints already in hand; ``read`` fetches the others.
    Mirrors ``prepare_accounting`` (held=False) and ``hold_for_quarantine``: accounting validates each
    ready receipt in order and stops at the first non-erased sibling without one, and the hold writes only when a sibling is
    quarantined and a ready row would change or the sealed record's first notes are owed. Anything
    the hold would refuse (a binding mismatch) returns False, so the full path keeps its outcome.
    """
    parked = unsettled = blocked = changes = False
    recoverable = False
    held = 0
    for sid in binding.segment_ids:
        job, result = rows[sid] if sid in rows else read(sid)
        receipt = (result.get('projection') or {}).get('state')
        erased = result.get('projection_state') == 'erased'
        parked_job = is_parked_hold(job)
        parked = parked or parked_job
        quarantined = parked_job or receipt == 'quarantined' or job.get('state') == 'quarantined'
        if (quarantined or not erased) and not _bound(job, binding):
            # A missing or foreign sibling is not evidence of anything, and the hold refuses a quarantined
            # one even when its result is erased: take the full path.
            return False
        if quarantined:
            if (parked_job or job.get('state') == 'quarantined') and job.get('merge_pending') is not False:
                return False
            held += 1
            recoverable = recoverable or not terminal_hold(job, result)
        if not blocked and not erased and receipt == 'ready' and not _finite_speech(result):
            return False  # Accounting would refuse this ready receipt before it reaches an unready sibling.
        blocked = blocked or (not erased and receipt != 'ready')
        unsettled = unsettled or not (quarantined or erased or receipt == 'ready')
        if receipt == 'ready' and result.get('projection_state') in SETTLED_STATES:
            if (
                not _bound(job, binding)
                or job.get('owner_id') != binding.owner_id
                or result.get('owner_key') != owner_key(binding.owner_id)
                or result.get('segment_id') != sid
            ):
                return False
            policy = ProjectionPolicy.from_dict((job.get('policy_parts') or {}).get('projection') or {})
            changes = changes or bool(hold_fields(result, now, async_projection=policy.async_projection))
    if not blocked:
        return False  # Accounting can proceed: completion may commit.
    if not held:
        return True
    unsettled = unsettled or (parked and recoverable)
    if parked and not unsettled:
        with _deleted_lock:
            if _deleted_outputs.get((client, binding)) == held:
                return True
    if changes:
        return False
    if parked and not unsettled:
        # Even an unchanged ready hint may predate parking or a sibling's recovery.
        ledger = sync_content_ledger_ref(client, binding.owner_id, binding.content_id).get().to_dict() or {}
        if not partial_matches(ledger, held):
            return False
    if unsettled or not (
        capture_end.enabled()
        and binding.record_origin
        and not binding.partial_record
        and binding.target_conversation_id
    ):
        return True
    conversation = (
        client.collection('users')
        .document(binding.owner_id)
        .collection('conversations')
        .document(binding.target_conversation_id)
        .get()
        .to_dict()
        or {}
    )
    return capture_end.seal_barrier(conversation) is not None


def discovered_attempt_verdict(
    store: Any,
    segment: str,
    hint: tuple[dict, dict],
    page_rows: dict[str, tuple[dict, dict]],
    cached: dict[ProjectionBinding, bool],
    now: float,
) -> tuple[ProjectionBinding | None, bool]:
    """(binding, True when the attempt cannot progress) for one discovered page attempt.

    Runs off the event loop. ``page_rows`` are this page's (job, result) hints; ``cached`` holds
    verdicts already reached for this page. A missing or foreign binding returns (None, False).
    """
    job, entry = hint
    try:
        binding = binding_from_hint(job, entry)
    except (ProjectionBlocked, TypeError, ValueError, KeyError):
        return None, False
    if segment not in binding.segment_ids:
        return None, False
    if binding in cached:
        return binding, cached[binding]
    rows = {sid: page_rows[sid] for sid in binding.segment_ids if sid in page_rows}
    rows[segment] = (job, entry)

    def read(sid: str) -> tuple[dict, dict]:
        return (store.ref('jobs', sid).get().to_dict() or {}, store.ref('results', sid).get().to_dict() or {})

    return binding, completion_cannot_progress(store.client, binding, rows, read, now)

"""Held backlog units whose named live target never persisted: what may be released, and how projection places one.

A batch unit names the conversation listen had open at capture time. Under ``require_live_target`` assignment
refuses to create a row while that named row is absent (``live_target_not_persisted``): listen may still persist
it, and a new row would then be its twin. Once the capture ended ``AWAITING_WRITER_AGE_SECONDS`` ago, listen will
not persist it any more (a capped live session, a desktop session that never persisted), so the unit is held.

Nothing goes back by itself. An operator command (``scripts/missing_target_release.py``) releases one admitted
owner's held units in time order through ``release``. Projection then runs ``assign_or_place`` on a released unit:
assignment once more without the live-target fence, on its ordinary missing-target path. A tombstoned target still
supersedes (the user's deletion wins); any other missing target falls back to recorded-time assignment. Before
that, ``missing_target_placement_guard`` keeps the unit held unless its whole surroundings are clean and its
conversation would be long enough; inside the transaction it lets the plan write only new rows or this run's
unedited rows, stamped quiet. Record-origin units and fresh captures keep the fence.
"""

import logging

from prometheus_client import Counter

from config.batch_pipeline import missing_target_placement_admits, missing_target_placement_run_id
from config.policy import ProjectionPolicy
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_projection_protocol import (
    PROJECTION_HEAD_BLOCK_TYPE,
    PROJECTION_HEAD_BLOCKED_SINCE,
    ProjectionBlocked,
    ProjectionReplay,
    normalized_binding,
)
from database.batch_pipeline_projection_release import MAX_RELEASE_ATTEMPTS, ProjectionReleaseStore
from utils.batch_pipeline import missing_target_placement_guard as guard
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.held_terminal import assignment_held_without_recovery
from utils.batch_pipeline.input_retention import input_expiring
from utils.batch_pipeline.projection_hold_policy import capture_settled
from utils.batch_pipeline.projection_park import PARK_REASON_FIELD
from utils.batch_pipeline.projection_parts import split_result
from utils.conversations.v3.end_sides import ATTACH_KEY
from utils.sync.absorption_metrics import late_upload_assignment
from utils.sync.assignment_errors import SyncAssignmentConflict, SyncAssignmentConflictReason as Reason
from utils.sync.assignment_errors import SyncAssignmentSuperseded

logger = logging.getLogger(__name__)

PREFIX = 'placement_'
LIVE_TARGET_NOT_PERSISTED = Reason.LIVE_TARGET_NOT_PERSISTED.value
# The stored hold reason of an assignment conflict (projection_disposition.persist_disposition).
CONFLICT_HOLD = 'conflict'
# What a fresh capture's awaiting-writer conflict stamps on its chain head while it waits
# (Projector.resolve_failing_head); a live-target hold that waited first keeps the stamp.
CONFLICT_BLOCK = SyncAssignmentConflict.__name__
# Receipt states of speech a conversation already holds, or that was settled without one.
SETTLED = frozenset({'persisted', 'ready'})
# The live-target fence and the release redrive recheck: both refuse a target that is absent.
FENCE_KEYS = ('_batch_require_live_target', '_batch_redrive_target')
REFUSALS = {reason.value: reason.value.removeprefix(PREFIX) for reason in Reason if reason.value.startswith(PREFIX)}
OUTCOMES = frozenset({'placed', 'superseded', 'privacy', 'conflict', 'error', *REFUSALS.values()})
PLACEMENTS = Counter(
    'omi_batch_pipeline_missing_target_placement_total',
    'Projection of released held backlog units whose live target never persisted, by closed outcome',
    ['outcome'],
)


def admits(binding, job, now) -> bool:
    """Switch, owner and run id, a non-record unit, and a capture listen can no longer persist."""
    return bool(
        binding is not None
        and not binding.record_origin
        and missing_target_placement_admits(binding.owner_id)
        and missing_target_placement_run_id() is not None
        and capture_settled(job, now=now)
    )


def record(outcome: str) -> None:
    """Telemetry only: closed labels, no owner, unit or target id."""
    if outcome not in OUTCOMES:
        raise ValueError('unregistered missing-target placement outcome')
    PLACEMENTS.labels(outcome).inc()
    logger.info('event=batch_missing_target_placement outcome=%s', outcome)


def assign_or_place(assign, binding, job, entry, projector, parts=()):
    """``assign``; on the never-persisted target of a released unit, assign once more without the fence.

    The retry runs only when the guard rules nothing out, and its plan is fenced and stamped quiet.
    """

    assign = late_upload_assignment(assign, entry, binding, parts)

    def call(owner_id, incoming, **options):
        try:
            return assign(owner_id, incoming, **options)
        except SyncAssignmentConflict as error:
            run = missing_target_placement_run_id()
            if (
                error.subtype != LIVE_TARGET_NOT_PERSISTED
                or run is None
                or not entry.get('projection_redriven_at')
                or not admits(binding, job, projector.clock())
            ):
                raise
        view = _survey(projector.store, job, run)
        refused = Reason.PLACEMENT_WINDOW_FULL.value if view is None else view.refusal(view.unit)
        if view is not None and refused is None:
            own = (
                incoming['started_at'],
                incoming['finished_at'],
                guard.segment_words(incoming['transcript_segments']),
            )
            refused = guard.chain_refusal(view, own, _neighbour_speech(projector, view), incoming.get(ATTACH_KEY))
        if refused is not None:
            record(REFUSALS[refused])
            raise SyncAssignmentConflict('missing-target placement refused', subtype=refused)
        for key in FENCE_KEYS:
            incoming.pop(key, None)
        guard.quiet(incoming, run, projector.clock(), owner_id)
        options['validate_plan'] = guard.run_fence(options.get('validate_plan'), projector.store.client, owner_id, run)
        try:
            assigned = assign(owner_id, incoming, **options)
        except SyncAssignmentSuperseded:
            record('superseded')
            raise
        except SyncAssignmentConflict as error:
            record(REFUSALS.get(error.subtype, 'conflict'))
            raise
        except BatchPrivacyBlocked:
            # A deletion that landed since the refusal wins through the privacy fence.
            record('privacy')
            raise
        except Exception:
            record('error')
            raise
        record('placed')
        return assigned

    return call


def _survey(store, job: dict, run: str):
    return guard.survey(store.client, store.store.namespace, job['owner_key'], job, run)


def _neighbour_speech(projector, view: guard.Survey):
    """``speech(unit)``: what a neighbour puts in the conversation, ``(start, end, words)`` as ``build_incoming``
    builds it and sync admission leaves it, or None when it will not land there.

    A unit a conversation already holds counts while that is a row of this run the chain can join. One not landed
    yet counts when it was released, or is held for a stored reason release takes back, and the write would accept
    it (``writable``). A landed neighbour whose transcript cannot be read is no scrap: its words are in the row and
    cannot be counted, so the unit is refused as ``placement_unreadable`` and the release command stops there.
    """
    # Its imports need the runtime's secrets, which the release command checks for first.
    from utils.batch_pipeline.projection_segments import admitted_segments

    missing: dict[str, bool] = {}

    def speech(unit: dict) -> tuple | None:
        at = guard.moment(float(unit['capture_at']))
        landed = view.landed(at, at)
        try:
            job, entry, binding = projector.store.read(unit['segment_id'])
            target = binding.target_conversation_id
            if not admits(binding, job, projector.clock()) or not _requires_target(job) or not target:
                return None
            if target not in missing:
                missing[target] = target_state(projector.store.client, binding.owner_id, target) is None
            settled = (entry.get('projection') or {}).get('state') in SETTLED
            if not missing[target] or (settled and not landed):
                return None
            if not settled and not (
                returns(job, entry) and writable(projector.store, unit['segment_id'], binding, job, projector.clock())
            ):
                return None
            item = WorkItem(**{key: job[key] for key in WorkItem.__dataclass_fields__ if key in job})
            policy = ProjectionPolicy.from_dict(job['policy_parts']['projection'])
            ((part, payload),) = split_result(item, projector.load_result(item, entry['result']['result_uri']))
            segments, admitted, _ = admitted_segments(
                part, binding, payload, batch_segment_id=item.segment_id, policy=policy
            )
            end = guard.moment(part.capture_at + max(segment.end for segment in segments))
            return at, end, guard.segment_words([{'text': segment.text} for segment in admitted])
        except Exception as error:
            logger.warning(
                'event=batch_missing_target_placement outcome=words_unread landed=%s error=%s',
                landed,
                type(error).__name__,
            )
            if not landed:
                return None
        record(REFUSALS[Reason.PLACEMENT_UNREADABLE.value])
        raise SyncAssignmentConflict(
            'a landed neighbour cannot be read', subtype=Reason.PLACEMENT_UNREADABLE.value
        ) from None

    return speech


def _requires_target(job: dict) -> bool:
    return ((job.get('policy_parts') or {}).get('projection') or {}).get('require_live_target') is True


def target_state(client, owner_id: str, target: str, transaction=None) -> str | None:
    """None when the named conversation neither exists nor was deleted."""
    user = client.collection('users').document(owner_id)
    if user.collection('deleted_conversations').document(target).get(transaction=transaction).exists:
        return 'target_deleted'
    if user.collection('conversations').document(target).get(transaction=transaction).exists:
        return 'target_exists'
    return None


def writable(store, segment_id: str, binding, job: dict, now: float) -> bool:
    """Whether the write's own read-only fence (``ProjectionSession.prepare``: every input id, the ledger and the
    owner) accepts the unit. A held unit's receipt answers ``ProjectionReplay`` once those passed."""
    policy = ProjectionPolicy.from_dict(job['policy_parts']['projection'])  # Given, so none is pinned by the read.
    try:
        store.check(store.session(segment_id, binding, now, policy=policy))
    except ProjectionReplay:
        return True
    except (BatchPrivacyBlocked, ProjectionBlocked):
        return False
    return True


def _release_attempts(entry: dict) -> int | None:
    attempts = entry.get('projection_release_attempts', int(entry.get('projection_redriven_at') is not None))
    return attempts if type(attempts) is int and 0 <= attempts < MAX_RELEASE_ATTEMPTS else None


def _privacy_refused(entry: dict) -> bool:
    receipts = ((entry.get('projection') or {}), *(entry.get('projection_parts') or {}).values())
    return bool(entry.get('projection_privacy_refusal') or any(part.get('privacy_reason') for part in receipts))


def returns(job: dict, entry: dict) -> bool:
    """Whether a unit no conversation holds will be projected again: released and still pending, or held for a stored
    reason with a release left and nothing in the way of it (``ProjectionReleaseStore.release``'s own fences)."""
    if _privacy_refused(entry):
        return False
    if job.get('recovery_state') != 'held':
        return job.get('recovery_state') is None and bool(entry.get('projection_redriven_at'))
    return (
        _release_attempts(entry) is not None
        and assignment_held_without_recovery(job, entry)
        and releasable_hold(entry, stored_only=True)
    )


def releasable_hold(entry: dict, *, stored_only: bool = False) -> bool:
    """A hold release may hand to placement: the live-target conflict, or a placement refusal it rechecks.

    Every held receipt counts, the summary and each held part, because a summary names only its first held part.
    A hold stored before reasons were (neither field) qualifies only on positive evidence. Assignment conflicts
    are held per part, so its receipt names a part (``part_index``). A fresh capture's writer wait that ran out
    was held on a unit receipt (``_hold_failing_head``), and its head keeps the conflict's stamp. Any other unit
    receipt never qualifies: a poison head held on a first failure, a payload-contract hold before any part. Neither
    does a parked head (``projection_park`` stores no reason either) or a head that waited on something other than an
    assignment conflict: releasing that one would restart its 24 h retry window in front of the owner's later units.
    ``stored_only`` admits stored reasons alone: a chain member's words count toward a new row only when its hold
    names a reason release takes back.
    """
    if entry.get(PARK_REASON_FIELD):
        return False
    stamp = entry.get(PROJECTION_HEAD_BLOCK_TYPE) if entry.get(PROJECTION_HEAD_BLOCKED_SINCE) is not None else None
    parts = (entry.get('projection_parts') or {}).values()
    for hold in (entry.get('projection') or {}, *(part for part in parts if part.get('state') == 'quarantined')):
        stored = hold.get('hold_reason'), hold.get('hold_conflict_subtype')
        if stored == (None, None):
            if stored_only or stamp not in (None, CONFLICT_BLOCK):
                return False
            if hold.get('part_index') is None and stamp != CONFLICT_BLOCK:
                return False
        elif stored[0] != CONFLICT_HOLD or stored[1] not in {LIVE_TARGET_NOT_PERSISTED, *guard.RELEASABLE_SUBTYPES}:
            return False
    return True


def missing_target_hold(job: dict, entry: dict, binding) -> bool:
    """A unit held by the live-target fence, or by a placement refusal after it: what the command works on."""
    return bool(
        binding is not None
        and not binding.record_origin
        and binding.target_conversation_id
        and _requires_target(job)
        and entry.get('projection_state') in {'quarantine_held', 'persisted'}
        and (entry.get('projection') or {}).get('disposition') == 'ambiguous_generation'
        and assignment_held_without_recovery(job, entry)
        and releasable_hold(entry)
    )


def release_refusal(store, binding, job: dict, entry: dict, now: float, transaction=None) -> str | None:
    """Why a held unit stays held, or None when projection would look at it again. Closed tokens.

    Reads no transcript: a unit held as a scrap goes back only once its chain has landed beside it.
    """
    run = missing_target_placement_run_id()
    if not missing_target_hold(job, entry, binding):
        return 'other_hold'
    if input_expiring(job):
        return 'input_expiring'
    if _privacy_refused(entry):
        return 'privacy'
    scrap = entry['projection'].get('hold_conflict_subtype') == Reason.PLACEMENT_SCRAP.value
    if _release_attempts(entry) is None:
        return 'scrap' if scrap else 'no_releases_left'
    if run is None or not admits(binding, job, now):
        return 'not_admitted'
    target = target_state(store.client, binding.owner_id, binding.target_conversation_id, transaction)
    if target is not None:
        return target
    view = _survey(store, job, run)
    if view is None:
        return REFUSALS[Reason.PLACEMENT_WINDOW_FULL.value]
    refused = view.refusal(view.unit)
    if refused is None and scrap and not view.beside_landed():
        return 'scrap'
    return None if refused is None else REFUSALS[refused]


def release(store, segment_id: str, now: float, *, apply: bool) -> str | None:
    """Reset one held unit to pending, or say why not. Without ``apply`` it only says which, and writes nothing."""
    job = store.ref('jobs', segment_id).get().to_dict() or {}
    binding = normalized_binding(job['projection_binding']) if job.get('projection_binding') else None
    accepted = binding is not None and _requires_target(job) and writable(store, segment_id, binding, job, now)
    found: list[str | None] = ['fenced']

    def placeable(transaction, job, entry, binding) -> bool:
        refused = release_refusal(store, binding, job, entry, now, transaction)
        # A deleted input id or a lost ledger: projection could never write it.
        found[0] = 'blocked' if refused is None and not accepted else refused
        return found[0] is None

    if apply:
        return None if ProjectionReleaseStore(store).release(segment_id, now, placeable=placeable) else found[0]
    entry = store.ref('results', segment_id).get().to_dict() or {}
    placeable(None, job, entry, binding)
    return found[0]

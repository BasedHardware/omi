"""Backlog units whose named live target never persisted are placed by their own time.

A batch unit names the conversation listen had open at capture time. Under
``require_live_target`` assignment refuses to create a row while that named row
is absent (``live_target_not_persisted``): listen may still persist it, and a new
row would then be its twin. Once the capture ended ``AWAITING_WRITER_AGE_SECONDS``
ago, listen will not persist it any more (a capped live session, a desktop session
that never persisted). For an admitted owner's non-record unit, under a pilot run
id, assignment then runs once more without the live-target fence and takes its
ordinary missing-target path: a tombstoned target still supersedes (the user's
deletion wins), any other missing target falls back to recorded-time assignment.
Before that, ``missing_target_placement_guard`` keeps the unit held unless its whole
surroundings are clean and its conversation would be long enough; inside the
transaction it lets the plan write only new rows or this run's unedited rows,
stamped quiet. Everything else, including
record-origin units and fresh captures, keeps the fence. Release takes this module
as its placement hook (``ProjectionReleaseStore(placement=...)``), so the database
layer never imports it.
"""

import logging

from config.batch_pipeline import missing_target_placement_admits, missing_target_placement_run_id
from config.policy import ProjectionPolicy
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_projection_protocol import PROJECTION_HEAD_BLOCK_TYPE, PROJECTION_HEAD_BLOCKED_SINCE
from database.batch_pipeline_projection_release import MAX_RELEASE_ATTEMPTS, PLACEMENT_REFUSAL_FIELD
from utils.batch_pipeline import missing_target_placement_guard as guard
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.held_terminal import assignment_held_without_recovery
from utils.batch_pipeline.missing_target_placement_metrics import PLACEMENTS
from utils.batch_pipeline.projection_hold_policy import capture_settled
from utils.batch_pipeline.projection_park import PARK_REASON_FIELD
from utils.batch_pipeline.projection_parts import split_result
from utils.batch_pipeline.projection_segments import admitted_segments
from utils.conversations.v3.end_sides import ATTACH_KEY
from utils.sync.assignment_errors import SyncAssignmentConflict, SyncAssignmentConflictReason, SyncAssignmentSuperseded

logger = logging.getLogger(__name__)

LIVE_TARGET_NOT_PERSISTED = SyncAssignmentConflictReason.LIVE_TARGET_NOT_PERSISTED.value
SCRAP = SyncAssignmentConflictReason.PLACEMENT_SCRAP.value
REFUSED_FULL = SyncAssignmentConflictReason.PLACEMENT_WINDOW_FULL.value
# The stored hold reason of an assignment conflict (projection_disposition.hold_conflict).
CONFLICT_HOLD = 'conflict'
# What a fresh capture's awaiting-writer conflict stamps on its chain head while it waits
# (Projector.resolve_failing_head); a live-target hold that waited first keeps the stamp.
CONFLICT_BLOCK = SyncAssignmentConflict.__name__
# Receipt states of speech a conversation already holds, or that was settled without one.
SETTLED = frozenset({'persisted', 'ready'})
# The live-target fence and the release redrive recheck: both refuse a target that is absent.
FENCE_KEYS = ('_batch_require_live_target', '_batch_redrive_target')
REFUSALS = {
    subtype: subtype.removeprefix('placement_')
    for subtype in SyncAssignmentConflictReason
    if subtype.startswith('placement_')
}
OUTCOMES = {
    'forward': frozenset({'placed', 'superseded', 'privacy', 'conflict', 'error', *REFUSALS.values()}),
    'release': frozenset({'released', *(REFUSALS[subtype] for subtype in guard.RELEASABLE_SUBTYPES)}),
    # A placed row's title call that failed (historical_minimum); the claim retries it.
    'title': frozenset({'failed'}),
}


def admits(binding, job, now) -> bool:
    """Switch, owner and run id, a non-record unit, and a capture listen can no longer persist."""
    return bool(
        binding is not None
        and not binding.record_origin
        and missing_target_placement_admits(binding.owner_id)
        and missing_target_placement_run_id() is not None
        and capture_settled(job, now=now)
    )


def _refuse(path: str, subtype: str):
    record(path, REFUSALS[subtype])
    return SyncAssignmentConflict('missing-target placement refused', subtype=subtype)


def record(path: str, outcome: str) -> None:
    """Telemetry only: closed labels, no owner, unit or target id."""
    if outcome not in OUTCOMES.get(path, ()):
        raise ValueError('unregistered missing-target placement outcome')
    PLACEMENTS.labels(path, outcome).inc()
    logger.info('event=batch_missing_target_placement path=%s outcome=%s', path, outcome)


def assign_or_place(assign, binding, job, projector):
    """``assign``; on a never-persisted target of an admitted backlog unit, assign once more without the fence.

    The retry runs only when the guard rules nothing out, and its plan is fenced and stamped quiet.
    """

    def call(owner_id, incoming, **options):
        try:
            return assign(owner_id, incoming, **options)
        except SyncAssignmentConflict as error:
            if error.subtype != LIVE_TARGET_NOT_PERSISTED or not admits(binding, job, projector.clock()):
                raise
        run = missing_target_placement_run_id()
        view = _survey(projector.store, job, run)
        refused = REFUSED_FULL if view is None else view.refusal(view.unit)
        if refused is None:
            own = (
                incoming['started_at'],
                incoming['finished_at'],
                guard.segment_words(incoming['transcript_segments']),
            )
            refused = guard.chain_refusal(view, own, _neighbour_speech(projector, view), incoming.get(ATTACH_KEY))
        if refused is not None:
            raise _refuse('forward', refused)
        for key in FENCE_KEYS:
            incoming.pop(key, None)
        guard.quiet(incoming, run, projector.clock(), owner_id)
        options['validate_plan'] = guard.run_fence(options.get('validate_plan'), projector.store.client, owner_id, run)
        try:
            assigned = assign(owner_id, incoming, **options)
        except SyncAssignmentSuperseded:
            record('forward', 'superseded')
            raise
        except SyncAssignmentConflict as error:
            record('forward', REFUSALS.get(error.subtype, 'conflict'))
            raise
        except BatchPrivacyBlocked:
            # A deletion that landed since the refusal wins through the privacy fence.
            record('forward', 'privacy')
            raise
        except Exception:
            record('forward', 'error')
            raise
        record('forward', 'placed')
        return assigned

    return call


def _survey(store, job: dict, run: str):
    return guard.survey(store.client, store.store.namespace, job['owner_key'], job, run)


def _neighbour_speech(projector, view):
    """``speech(unit)``: what a neighbour puts in the conversation, ``(start, end, words)`` as ``build_incoming``
    builds it and sync admission leaves it, or None when it will not land there.

    A unit a conversation already holds counts while that is a row of this run the chain can join. One still held
    or pending counts when its target was never persisted or deleted and release would take it back.
    """
    missing: dict[str, bool] = {}

    def speech(unit: dict) -> tuple | None:
        try:
            job, entry, binding = projector.store.read(unit['segment_id'])
            target = binding.target_conversation_id
            if not admits(binding, job, projector.clock()) or not _requires_target(job) or not target:
                return None
            if target not in missing:
                missing[target] = target_missing(projector.store.client, binding.owner_id, target)
            settled = (entry.get('projection') or {}).get('state') in SETTLED
            if not missing[target] or not (settled or returns(job, entry)):
                return None
            item = WorkItem(**{key: job[key] for key in WorkItem.__dataclass_fields__ if key in job})
            policy = ProjectionPolicy.from_dict(job['policy_parts']['projection'])
            ((part, payload),) = split_result(item, projector.load_result(item, entry['result']['result_uri']))
            segments, admitted, _ = admitted_segments(
                part, binding, payload, batch_segment_id=item.segment_id, policy=policy
            )
            start = guard.moment(part.capture_at)
            end = guard.moment(part.capture_at + max(segment.end for segment in segments))
            if settled and not view.landed(start, start):
                return None
            return start, end, guard.segment_words([{'text': segment.text} for segment in admitted])
        except Exception as error:
            logger.warning(
                'event=batch_missing_target_placement path=forward outcome=words_unread error=%s', type(error).__name__
            )
            return None

    return speech


def _requires_target(job: dict) -> bool:
    return ((job.get('policy_parts') or {}).get('projection') or {}).get('require_live_target') is True


def target_missing(client, owner_id: str, target: str, transaction=None) -> bool:
    """The named conversation neither exists nor was deleted."""
    user = client.collection('users').document(owner_id)
    return not (
        user.collection('conversations').document(target).get(transaction=transaction).exists
        or user.collection('deleted_conversations').document(target).get(transaction=transaction).exists
    )


def returns(job: dict, entry: dict) -> bool:
    """Whether a unit no conversation holds will be projected again: still pending, or held for a stored reason
    with a release left and nothing in the way of it (``ProjectionReleaseStore.release``'s own fences)."""
    parts = (entry.get('projection_parts') or {}).values()
    if entry.get('projection_privacy_refusal') or any(part.get('privacy_reason') for part in parts):
        return False
    if job.get('recovery_state') != 'held':
        return job.get('recovery_state') is None
    attempts = entry.get('projection_release_attempts', int(entry.get('projection_redriven_at') is not None))
    return (
        type(attempts) is int
        and 0 <= attempts < MAX_RELEASE_ATTEMPTS
        and assignment_held_without_recovery(job, entry)
        and releasable_hold(entry, entry.get('projection') or {}, stored_only=True)
    )


def releasable_hold(entry: dict, receipt: dict, *, stored_only: bool = False) -> bool:
    """A hold release may hand to placement: the live-target conflict, or a placement refusal it rechecks.

    Every held receipt counts, the summary and each held part, because a summary names only its first held part.
    A hold stored before reasons were (neither field) qualifies only on positive evidence. Assignment conflicts
    are held per part, so its receipt names a part (``part_index``). A fresh capture's writer wait that ran out
    was held on a unit receipt (``_hold_failing_head``), and its head keeps the conflict's stamp; that admits it
    once, since the hold after it stores its reason. Any other unit receipt never qualifies: a poison head held
    on a first failure, a payload-contract hold before any part. Neither does a parked head (``projection_park``
    stores no reason either) or a head that waited on something other than an assignment conflict: a poison head
    held after a transient error, whose release would restart its 24 h retry window in front of the owner's later
    units. ``stored_only`` admits stored reasons alone: a chain member's words count toward a new row only when
    its hold names a reason release takes back.
    """
    if entry.get(PARK_REASON_FIELD):
        return False
    stamp = entry.get(PROJECTION_HEAD_BLOCK_TYPE) if entry.get(PROJECTION_HEAD_BLOCKED_SINCE) is not None else None
    parts = (entry.get('projection_parts') or {}).values()
    for hold in (receipt, *(part for part in parts if part.get('state') == 'quarantined')):
        stored = hold.get('hold_reason'), hold.get('hold_conflict_subtype')
        if stored == (None, None):
            if stored_only or stamp not in (None, CONFLICT_BLOCK):
                return False
            if hold.get('part_index') is None and stamp != CONFLICT_BLOCK:
                return False
        elif stored[0] != CONFLICT_HOLD or stored[1] not in {LIVE_TARGET_NOT_PERSISTED, *guard.RELEASABLE_SUBTYPES}:
            return False
    return True


def target_placeable(transaction, store, binding, job, entry, receipt, now) -> bool | str:
    """True for a held unit projection would place: its target was never persisted and never deleted.

    Only a unit whose recorded projection policy requires the live target can have been held by that fence, and
    only a hold ``releasable_hold`` admits. The guard's survey then runs as a bounded pre-read and answers as it
    will for projection. Release reads no transcript, so a unit held as a scrap goes back only once its chain has
    landed beside it. A guard refusal comes back as its subtype when nothing counted it yet (the forward path stored
    it, or release noted it), so release counts it once, after its commit, and notes it.
    """
    if (
        not admits(binding, job, now)
        or not binding.target_conversation_id
        or not _requires_target(job)
        or not releasable_hold(entry or {}, receipt or {})
        or not target_missing(store.client, binding.owner_id, binding.target_conversation_id, transaction)
    ):
        return False
    stored = (receipt or {}).get('hold_conflict_subtype')
    view = _survey(store, job, missing_target_placement_run_id())
    refused = REFUSED_FULL if view is None else view.refusal(view.unit)
    if refused is None and stored == SCRAP and not view.beside_landed():
        refused = SCRAP
    if refused is None:
        return True
    return False if refused in {stored, (entry or {}).get(PLACEMENT_REFUSAL_FIELD)} else refused

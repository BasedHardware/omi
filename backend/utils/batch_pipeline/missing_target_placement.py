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
Before that, ``missing_target_placement_guard`` keeps the unit held when a deleted
or existing conversation could already hold its speech, or when it would start a
conversation from a scrap; inside the transaction it lets the plan write only new
rows or this run's unedited rows, stamped quiet. Everything else, including
record-origin units and fresh captures, keeps the fence. Release takes this module
as its placement hook (``ProjectionReleaseStore(placement=...)``), so the database
layer never imports it.
"""

import logging

from config.batch_pipeline import missing_target_placement_admits, missing_target_placement_run_id
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_projection_protocol import normalized_binding
from database.batch_pipeline_projection_release import ProjectionReleaseStore
from utils.batch_pipeline import missing_target_placement_guard as guard
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.missing_target_placement_metrics import PLACEMENTS
from utils.batch_pipeline.projection_hold_policy import capture_settled
from utils.batch_pipeline.projection_park import PARK_REASON_FIELD
from utils.batch_pipeline.scheduler import owner_key
from utils.sync.assignment_errors import SyncAssignmentConflict, SyncAssignmentConflictReason, SyncAssignmentSuperseded

logger = logging.getLogger(__name__)

LIVE_TARGET_NOT_PERSISTED = SyncAssignmentConflictReason.LIVE_TARGET_NOT_PERSISTED.value
SCRAP = SyncAssignmentConflictReason.PLACEMENT_SCRAP.value
# The stored hold reason of an assignment conflict (projection_disposition.hold_conflict).
CONFLICT_HOLD = 'conflict'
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
        client = projector.store.client
        namespace = projector.store.store.namespace

        def words() -> int:
            members = guard.chain(client, namespace, owner_key(owner_id), binding, job)
            own = guard.segment_words(incoming.get('transcript_segments'))
            return guard.chain_words(members, own, lambda segment_id: _member_words(projector, segment_id))

        refused = guard.blocker(client, binding, job, run, words=words)
        if refused is not None:
            raise _refuse('forward', refused)
        for key in FENCE_KEYS:
            incoming.pop(key, None)
        guard.quiet(incoming, run, projector.clock(), owner_id)
        options['validate_plan'] = guard.run_fence(options.get('validate_plan'), client, owner_id, run)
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


def _member_words(projector, segment_id: str) -> int:
    """Words a chain member's committed result holds, while no conversation holds them yet; 0 when it is
    already placed or cannot be read (the chain stays a lower bound on what a new conversation would hold)."""
    try:
        job, entry, _ = projector.store.read(segment_id)
        result = entry.get('result') or {}
        if result.get('outcome') != 'success' or (entry.get('projection') or {}).get('state') == 'persisted':
            return 0
        item = WorkItem(**{key: job[key] for key in WorkItem.__dataclass_fields__ if key in job})
        return guard.segment_words(projector.load_result(item, result['result_uri']).get('words'))
    except Exception as error:
        logger.warning(
            'event=batch_missing_target_placement path=forward outcome=words_unread error=%s', type(error).__name__
        )
        return 0


def target_placeable(transaction, store, binding, job, entry, receipt, now) -> bool:
    """A held unit the forward rule would place: its target was never persisted and never deleted.

    Only a unit whose recorded projection policy requires the live target can have been held by that fence,
    and only a conflict hold qualifies: stored reason ``conflict`` with the live-target subtype or a rechecked
    placement refusal. A hold stored before reasons were (neither field) qualifies by the policy and the target
    reads alone; a parked head (``projection_park``) stores no reason either, so its park reason refuses it. The guard's reads then run as a bounded pre-read. Release counts no words, so a held scrap goes
    back only to join this run's row next to it; forward projection counts the chain for every other hold.
    """
    policy = ((job or {}).get('policy_parts') or {}).get('projection') or {}
    stored = (receipt or {}).get('hold_reason'), (receipt or {}).get('hold_conflict_subtype')
    if (
        not admits(binding, job, now)
        or not binding.target_conversation_id
        or policy.get('require_live_target') is not True
        or (entry or {}).get(PARK_REASON_FIELD)
        or not (
            stored == (None, None)
            or (stored[0] == CONFLICT_HOLD and stored[1] in {LIVE_TARGET_NOT_PERSISTED, *guard.RELEASABLE_SUBTYPES})
        )
    ):
        return False
    user = store.client.collection('users').document(binding.owner_id)
    target = binding.target_conversation_id
    if (
        user.collection('conversations').document(target).get(transaction=transaction).exists
        or user.collection('deleted_conversations').document(target).get(transaction=transaction).exists
    ):
        return False
    words = (lambda: 0) if stored[1] == SCRAP else None
    refused = guard.blocker(store.client, binding, job, missing_target_placement_run_id(), words=words)
    if refused is not None:
        record('release', REFUSALS[refused])
        return False
    return True


def pull_group(release_store, segment_id: str, now: float) -> None:
    """Release the other held units of the placed one's chain too, before and after it, so the chain lands
    together, not one scrap at a time.

    Each takes its own full release and its own forward check; a pulled release never pulls again.
    """
    store = release_store.store
    job = store.ref('jobs', segment_id).get().to_dict() or {}
    if not job.get('projection_binding'):
        return
    binding = normalized_binding(job['projection_binding'])
    for member in guard.chain(store.client, store.store.namespace, owner_key(binding.owner_id), binding, job)[1:]:
        if member.get('recovery_state') != 'held':
            continue
        neighbour = ProjectionReleaseStore(store, placement=release_store.placement)
        neighbour.pulled = True
        try:
            neighbour.release(member['segment_id'], now)
        except Exception as error:
            # The scan still visits this unit on its own pass.
            logger.warning(
                'event=batch_missing_target_placement path=release outcome=pull_error error=%s', type(error).__name__
            )

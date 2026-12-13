"""Backlog units whose named live target never persisted are placed by their own time.

A batch unit names the conversation listen had open at capture time. Under
``require_live_target`` assignment refuses to create a row while that named row
is absent (``live_target_not_persisted``): listen may still persist it, and a new
row would then be its twin. Once the capture ended ``AWAITING_WRITER_AGE_SECONDS``
ago, listen will not persist it any more (a capped live session, a desktop session
that never persisted). For an admitted owner's non-record unit, assignment then
runs once more without the live-target fence and takes its ordinary missing-target
path: a tombstoned target still supersedes (the user's deletion wins), any other
missing target falls back to recorded-time assignment. Everything else, including
record-origin units and fresh captures, keeps the fence.
"""

import logging

from prometheus_client import Counter

from config.batch_pipeline import missing_target_placement_admits
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from utils.batch_pipeline.projection_hold_policy import capture_settled
from utils.sync.assignment_errors import SyncAssignmentConflict, SyncAssignmentConflictReason, SyncAssignmentSuperseded

logger = logging.getLogger(__name__)

LIVE_TARGET_NOT_PERSISTED = SyncAssignmentConflictReason.LIVE_TARGET_NOT_PERSISTED.value
# The live-target fence and the release redrive recheck: both refuse a target that is absent.
FENCE_KEYS = ('_batch_require_live_target', '_batch_redrive_target')
PLACEMENTS = Counter(
    'omi_batch_pipeline_missing_target_placement_total',
    'Held or holding units whose never-persisted live target was dropped for recorded-time placement',
    ['path', 'outcome'],
)
OUTCOMES = {
    'forward': frozenset({'placed', 'superseded', 'privacy', 'conflict', 'error'}),
    'release': frozenset({'released'}),
}


def admits(binding, job, now) -> bool:
    """Switch and owner, a non-record unit, and a capture listen can no longer persist."""
    return bool(
        binding is not None
        and not binding.record_origin
        and missing_target_placement_admits(binding.owner_id)
        and capture_settled(job, now=now)
    )


def record(path: str, outcome: str) -> None:
    """Telemetry only: closed labels, no owner, unit or target id."""
    if outcome not in OUTCOMES.get(path, ()):
        raise ValueError('unregistered missing-target placement outcome')
    PLACEMENTS.labels(path, outcome).inc()
    logger.info('event=batch_missing_target_placement path=%s outcome=%s', path, outcome)


def assign_or_place(assign, binding, job, now):
    """``assign``; on a never-persisted target of an admitted backlog unit, assign once more without the fence."""

    def call(owner_id, incoming, **options):
        try:
            return assign(owner_id, incoming, **options)
        except SyncAssignmentConflict as error:
            if error.subtype != LIVE_TARGET_NOT_PERSISTED or not admits(binding, job, now):
                raise
        for key in FENCE_KEYS:
            incoming.pop(key, None)
        try:
            assigned = assign(owner_id, incoming, **options)
        except SyncAssignmentSuperseded:
            record('forward', 'superseded')
            raise
        except SyncAssignmentConflict:
            record('forward', 'conflict')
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


def target_placeable(transaction, client, binding, job, receipt, now) -> bool:
    """A held unit the forward rule would place: its target was never persisted and never deleted.

    Only a unit whose recorded projection policy requires the live target can have been held by
    that fence. A stored hold subtype other than ``live_target_not_persisted`` names another hold;
    rows held before the subtype was stored qualify by the policy and the target reads alone.
    """
    policy = ((job or {}).get('policy_parts') or {}).get('projection') or {}
    subtype = (receipt or {}).get('hold_conflict_subtype')
    if (
        not admits(binding, job, now)
        or not binding.target_conversation_id
        or policy.get('require_live_target') is not True
        or subtype not in {None, LIVE_TARGET_NOT_PERSISTED}
    ):
        return False
    user = client.collection('users').document(binding.owner_id)
    target = binding.target_conversation_id
    return not (
        user.collection('conversations').document(target).get(transaction=transaction).exists
        or user.collection('deleted_conversations').document(target).get(transaction=transaction).exists
    )

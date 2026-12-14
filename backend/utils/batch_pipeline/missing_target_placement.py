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
from config.policy import ProjectionPolicy
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_projection_protocol import PROJECTION_HEAD_BLOCK_TYPE, PROJECTION_HEAD_BLOCKED_SINCE
from database.batch_pipeline_projection_release import PLACEMENT_REFUSAL_FIELD
from utils.batch_pipeline import missing_target_placement_guard as guard
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.missing_target_placement_metrics import PLACEMENTS
from utils.batch_pipeline.projection_hold_policy import capture_settled
from utils.batch_pipeline.projection_park import PARK_REASON_FIELD
from utils.batch_pipeline.projection_parts import split_result
from utils.batch_pipeline.projection_segments import admitted_segments
from utils.batch_pipeline.scheduler import owner_key
from utils.sync.assignment_errors import SyncAssignmentConflict, SyncAssignmentConflictReason, SyncAssignmentSuperseded

logger = logging.getLogger(__name__)

LIVE_TARGET_NOT_PERSISTED = SyncAssignmentConflictReason.LIVE_TARGET_NOT_PERSISTED.value
SCRAP = SyncAssignmentConflictReason.PLACEMENT_SCRAP.value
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
        client = projector.store.client
        namespace = projector.store.store.namespace

        # Assignment groups this part by its own span, not the unit's (``projection_parts.split_result``).
        span = incoming['started_at'], incoming['finished_at']

        def words() -> int:
            members = guard.chain(client, namespace, owner_key(owner_id), binding, job)
            own = (*span, guard.segment_words(incoming.get('transcript_segments')))
            return guard.chain_words(
                client, binding, run, members, own, lambda member: _member_words(projector, member['segment_id'])
            )

        refused = guard.blocker(client, binding, job, run, span=span, words=words)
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


def _member_words(projector, segment_id: str) -> list[tuple] | None:
    """``(start, end, words)`` of each part a chain member would still bring, as ``build_incoming`` spans and words
    it: the part's segments, then those sync admission keeps (``admitted_segments``), so a dropped silence marker
    or credit counts nothing. A part a receipt already settled, or one with nothing left after admission
    (``persist_empty``), makes no row and links nothing. None when the member will not land beside this unit: a
    record-origin unit (``admits`` never takes one), already in a conversation, held for good or for no stored
    reason, or unreadable."""
    try:
        job, entry, binding = projector.store.read(segment_id)
        result = entry.get('result') or {}
        if (
            binding.record_origin
            or result.get('outcome') != 'success'
            or (entry.get('projection') or {}).get('state') in SETTLED
        ):
            return None
        if job.get('recovery_state') == 'held' and not releasable_hold(
            entry, entry.get('projection') or {}, stored_only=True
        ):
            return None  # Held for good, or for no stored reason: nothing shows it will land.
        item = WorkItem(**{key: job[key] for key in WorkItem.__dataclass_fields__ if key in job})
        policy = ProjectionPolicy.from_dict(job['policy_parts']['projection'])
        payload = projector.load_result(item, result['result_uri'])
        receipts = entry.get('projection_parts') or {}
        found = []
        for index, (part, part_payload) in enumerate(split_result(item, payload)):
            if not part_payload['words'] or (receipts.get(str(index)) or {}).get('state') in SETTLED:
                continue
            segments, admitted, _ = admitted_segments(
                part, binding, part_payload, batch_segment_id=segment_id, policy=policy
            )
            if admitted:
                end = part.capture_at + max(segment.end for segment in segments)
                words = guard.segment_words([{'text': segment.text} for segment in admitted])
                found.append((guard.moment(part.capture_at), guard.moment(end), words))
        return found
    except Exception as error:
        logger.warning(
            'event=batch_missing_target_placement path=forward outcome=words_unread error=%s', type(error).__name__
        )
        return None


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
    """True for a held unit the forward rule would place: its target was never persisted and never deleted.

    Only a unit whose recorded projection policy requires the live target can have been held by that fence, and
    only a hold ``releasable_hold`` admits. The guard's reads then run as a bounded pre-read. Release counts no
    words, so a held scrap goes back only to join this run's row next to it; forward projection counts the chain
    for every other hold. Each held part is judged by its own span, as projection will place it, and one that may
    land takes the unit back. A guard refusal (the first held part's) comes back as its subtype when nothing counted
    it yet (the forward path stored it, or release noted it), so release counts it once, after its commit, and notes
    it.
    """
    policy = ((job or {}).get('policy_parts') or {}).get('projection') or {}
    if (
        not admits(binding, job, now)
        or not binding.target_conversation_id
        or policy.get('require_live_target') is not True
        or not releasable_hold(entry or {}, receipt or {})
    ):
        return False
    user = store.client.collection('users').document(binding.owner_id)
    target = binding.target_conversation_id
    if (
        user.collection('conversations').document(target).get(transaction=transaction).exists
        or user.collection('deleted_conversations').document(target).get(transaction=transaction).exists
    ):
        return False
    run = missing_target_placement_run_id()
    refused, rows = guard.unit_rows(store.client, binding, job)
    holds = _held_spans(entry or {}, receipt or {}, job)
    if refused is None:
        verdicts = [
            guard.part_blocker(rows, binding, run, span, words=(lambda: 0) if stored == SCRAP else None)
            for span, stored in holds
        ]
        if None in verdicts:
            return True
        refused = verdicts[0]
    return (
        False if refused in {*(stored for _, stored in holds), (entry or {}).get(PLACEMENT_REFUSAL_FIELD)} else refused
    )


def _held_spans(entry: dict, receipt: dict, job: dict) -> list[tuple]:
    """Each held part's span and stored subtype, oldest first. A receipt without a span takes the whole unit's."""
    parts = entry.get('projection_parts') or {}
    held = [parts[key] for key in sorted(parts, key=int) if parts[key].get('state') == 'quarantined'] or [receipt]
    return [
        (
            (
                guard.unit_span(job)
                if hold.get('capture_at') is None or hold.get('audio_end') is None
                else (guard.moment(hold['capture_at']), guard.moment(hold['audio_end']))
            ),
            hold.get('hold_conflict_subtype'),
        )
        for hold in held
    ]

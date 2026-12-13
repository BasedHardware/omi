"""Which held backlog units missing-target placement may place, and the fence on every row it writes.

Each rule keeps the unit held when it cannot rule the risk out:

- Deletion. A tombstone matches by id only, and stores the deleted conversation's ``created_at``, not its
  end. Any tombstone whose conversation began within ``MAX_CONVERSATION_SECONDS`` before the capture ended,
  and that was deleted after the capture began, could hold this speech. Tombstones written before
  ``TOMBSTONE_CREATED_AT_SINCE`` may lack ``created_at``, so earlier captures stay held. An overlapping
  soft-deleted row counts too.
- Coverage. Any other conversation of the owner whose span overlaps the capture and holds content (any
  source or device). Time overlap overstates duplicates; a false "covered" only keeps the unit held.
- Scraps. A unit that would start a conversation needs ``MIN_NEW_CONVERSATION_SECONDS`` of measured speech
  across the units assignment chains to it (same missing target, gaps under ``CONTINUE_GAP_SECONDS``).
- Rows. Inside the assignment transaction a plan may only create rows, or change rows of this run that carry
  no user edit (``run_fence``): placement never appends into a conversation it did not create. Created rows
  carry the run id and the historical tier and stay out of v3 intake (``quiet``), so recovery sends no push,
  mail, export, webhook or task, and a run can be listed and undone.
"""

from datetime import datetime, timedelta, timezone

from config.batch_pipeline import PLACEMENT_RUN_FIELD
from config.conversations_v3 import SPEECH_LANDED_FIELD
from config.recorded_time_tolerances import CONTINUE_GAP_SECONDS
from database import missing_target_placement_reads as reads
from utils.sync.assignment_errors import SyncAssignmentConflict, SyncAssignmentConflictReason as Reason

# No code caps a legacy live conversation (MAX_EPISODE_SECONDS is a silence timeout; v3 windows stop at 3 h).
# A Dec 13 2026 sample of 10,824 recent conversations had 29 over 4 h (26 desktop) and a longest of 18.6 h,
# none over a day, so a day bounds what a tombstone's conversation can cover.
MAX_CONVERSATION_SECONDS = 24 * 3600
# #21000 (2026-10-09) began storing the conversation's created_at on every tombstone.
TOMBSTONE_CREATED_AT_SINCE = datetime(2026, 10, 10, tzinfo=timezone.utc)
# Measured (VAD) speech a new conversation needs: about 25 words, the smart-merge floor
# (config/conversation_smart_merge.py MIN_WORDS) at conversational pace.
MIN_NEW_CONVERSATION_SECONDS = 10.0
# How far ahead the chain read looks; the chain itself breaks at the first gap of CONTINUE_GAP_SECONDS.
NEIGHBOUR_REACH_SECONDS = 1800.0
# Markers a user action leaves on a conversation (assignment.auto_mergeable, fragment_visibility.is_user_curated,
# manual speaker labels, the v3 title lock, user merge metadata and smart-merge roles below).
USER_EDIT_FIELDS = (
    'user_title',
    'starred',
    'folder_user_set',
    'sync_relevance_user_kept',
    'has_photos',
    'photos',
    'has_transcript_corrections',
    'manual_speaker_assignments',
    'title_locked',
)
# Rechecked before release; the row refusals need a user's or operator's hand and are never released here.
RELEASABLE_SUBTYPES = frozenset(
    {
        Reason.PLACEMENT_DELETED_NEARBY.value,
        Reason.PLACEMENT_COVERED.value,
        Reason.PLACEMENT_SCRAP.value,
    }
)
V3_INTAKE_FIELDS = ('v3_pending', 'v3_pending_since', SPEECH_LANDED_FIELD)
# Stamped on a job a placement release admitted (with its chain): projection under the same run skips the
# scrap rule its chain passed, and rechecks everything else.
ADMITTED_RUN_FIELD = 'missing_target_placement_run'


def _moment(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, timezone.utc)


def _value(value):
    return getattr(value, 'value', value)


def user_edited(row: dict) -> bool:
    return bool(
        any(row.get(field) for field in USER_EDIT_FIELDS)
        or _value(row.get('visibility')) not in (None, 'private')
        or (row.get('smart_merge') or {}).get('role')
        or (row.get('external_data') or {}).get('merge_metadata')
    )


def blocker(
    client, namespace: str, owner_key: str, binding, job: dict, run: str, *, speech: float | None, grouped: bool = False
) -> str | None:
    """The refusal subtype that keeps this unit held, or None when placement may proceed.

    Bounded reads only (``database.missing_target_placement_reads``). The capture window comes from the
    job, so forward placement and release decide the same way. ``speech`` is the unit's own measured
    speech; ``grouped`` marks a unit released with a chain that already passed the scrap rule.
    """
    start_epoch = float(job['capture_at'])
    end_epoch = start_epoch + float(job['duration_seconds'])
    start, end = _moment(start_epoch), _moment(end_epoch)
    if start < TOMBSTONE_CREATED_AT_SINCE:
        return Reason.PLACEMENT_DELETED_NEARBY.value
    tombstones = reads.tombstones_created_between(
        client, binding.owner_id, end - timedelta(seconds=MAX_CONVERSATION_SECONDS), end
    )
    if tombstones is None or any(
        not isinstance(row.get('deleted_at'), datetime) or row['deleted_at'] >= start for row in tombstones
    ):
        return Reason.PLACEMENT_DELETED_NEARBY.value
    gap = timedelta(seconds=CONTINUE_GAP_SECONDS)
    rows = reads.rows_touching(client, binding.owner_id, start - gap, end + gap)
    if rows is None:
        return Reason.PLACEMENT_COVERED.value
    joins_run = False
    for row in rows:
        if row.get('sync_merged_into'):
            continue  # A redirect donor: its speech lives in the survivor, which is read too.
        overlaps = row['started_at'] <= end and row['finished_at'] >= start
        if row.get('deleted'):
            if overlaps:
                return Reason.PLACEMENT_DELETED_NEARBY.value
            continue
        if row.get(PLACEMENT_RUN_FIELD) == run and (row.get('source'), row.get('client_device_id')) == (
            binding.source,
            binding.client_device_id,
        ):
            # This run's own row from the same capture: assignment appends and dedupes there.
            joins_run = True
            continue
        if overlaps and row.get('has_content') is not False:
            return Reason.PLACEMENT_COVERED.value
    if joins_run or grouped:
        return None
    if chain_speech(client, namespace, chain(client, namespace, owner_key, binding, job), speech) < (
        MIN_NEW_CONVERSATION_SECONDS
    ):
        return Reason.PLACEMENT_SCRAP.value
    return None


def chain(client, namespace: str, owner_key: str, binding, job: dict) -> list[dict]:
    """This unit, then the later units assignment would join to it, oldest first.

    Same missing target, a successful result, and each gap under ``CONTINUE_GAP_SECONDS`` (the recorded-time
    grouping assignment uses). Forward only: the earliest unit of a chain sees all of it, a later one a lower
    bound, and a unit before the placed one joins its row on its own next release.
    """
    start = float(job['capture_at'])
    members, end = [job], start + float(job['duration_seconds'])
    for row in reads.committed_from(client, namespace, owner_key, start, start + NEIGHBOUR_REACH_SECONDS):
        if (
            row.get('segment_id') == job['segment_id']
            or (row.get('projection_binding') or {}).get('target_conversation_id') != binding.target_conversation_id
            or (row.get('result') or {}).get('outcome') != 'success'
            or not isinstance(row.get('capture_at'), (int, float))
            or not isinstance(row.get('duration_seconds'), (int, float))
        ):
            continue
        if row['capture_at'] - end >= CONTINUE_GAP_SECONDS:
            break
        members.append(row)
        end = max(end, row['capture_at'] + row['duration_seconds'])
    return members


def chain_speech(client, namespace: str, members: list[dict], speech: float | None) -> float:
    """The unit's own measured speech plus its held chain members', read until the minimum is reached.

    Units not yet projected have no measurement and count nothing, so the total is a lower bound.
    """
    total = max(0.0, float(speech or 0.0))
    for member in members[1:]:
        if total >= MIN_NEW_CONVERSATION_SECONDS:
            break
        if member.get('recovery_state') == 'held':
            total += reads.held_speech_seconds(client, namespace, member['segment_id'])
    return total


def quiet(incoming: dict, run: str) -> None:
    """Stamp the run and the historical tier; leave v3 intake, so the row is an ordinary sync row."""
    incoming[PLACEMENT_RUN_FIELD] = run
    incoming['processing_tier'] = 'historical'
    incoming['terminal_no_derived_effects'] = True
    if incoming.get('recording'):
        incoming['recording'] = None
        for field in V3_INTAKE_FIELDS:
            incoming.pop(field, None)


def run_fence(validate_plan, client, owner_id: str, run: str):
    """``validate_plan`` plus: the plan writes only new rows, or this run's rows that carry no user edit."""
    conversations = client.collection('users').document(owner_id).collection('conversations')

    def fenced(transaction, payload):
        if validate_plan is not None:
            validate_plan(transaction, payload)
        existing = conversations.document(payload['id']).get(transaction=transaction).to_dict()
        before = set((existing or {}).get('sync_merged_from') or ())
        changed = [] if existing is None else [existing]
        for donor in sorted(set(payload.get('sync_merged_from') or ()) - before - {payload['id']}):
            row = conversations.document(donor).get(transaction=transaction).to_dict()
            if row is not None:
                changed.append(row)
        for row in changed:
            if row.get(PLACEMENT_RUN_FIELD) != run:
                raise SyncAssignmentConflict(
                    'placement would change a row it did not create', subtype=Reason.PLACEMENT_EXISTING_ROW
                )
            if user_edited(row):
                raise SyncAssignmentConflict(
                    'placement would change a user-edited row', subtype=Reason.PLACEMENT_USER_EDITED
                )

    return fenced

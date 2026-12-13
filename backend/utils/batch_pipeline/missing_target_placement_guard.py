"""Which held backlog units missing-target placement may place, and the fence on every row it writes.

Each rule keeps the unit held when it cannot rule the risk out:

- Deletion. A tombstone matches by id only, and stores the deleted conversation's ``created_at``, not its
  span. Any tombstone or soft-deleted conversation created within ``DELETION_WINDOW_SECONDS`` on either side
  of the capture could hold this speech. Tombstones written before ``TOMBSTONE_CREATED_AT_SINCE`` may lack
  ``created_at``, so earlier captures stay held. An overlapping soft-deleted row counts too.
- Coverage. The share of the capture that other conversations of the owner with content already span (any
  source or device): ``FULLY_COVERED`` or more is covered, ``PARTLY_COVERED`` or more partly covered, and
  only less may be placed. Time overlap overstates duplicates; a false "covered" only keeps the unit held.
- Scraps. A unit that would start a conversation needs ``MIN_HOME_WORDS``, the minimum a live capture needs to
  be listed on Home with a summary, across the units assignment chains to it (same missing target, gaps under
  ``CONTINUE_GAP_SECONDS``). Only forward projection counts them, from the chain's results; release leaves
  the rule to it.
- Rows. Inside the assignment transaction a plan may only create a conversation, or add a unit of the same
  chain to the conversation this run is building, when it carries no user edit (``run_fence``). A plan
  that would join, extend or absorb any other conversation is refused: placement never changes one. Created rows
  carry the run id and the historical tier, the one mark every derived consumer checks, and stay out of v3
  intake (``quiet``), so recovery sends no push, mail, export, webhook or task, and a run can be listed and
  undone. The idle backlog's ``title_emoji`` marker gets each row one title call, whose overview it keeps.
"""

from datetime import datetime, timedelta, timezone

from config.batch_pipeline import PLACEMENT_RUN_FIELD
from config.conversations_v3 import SPEECH_LANDED_FIELD
from config.historical_tier import TIER
from config.recorded_time_tolerances import CONTINUE_GAP_SECONDS
from database import missing_target_placement_reads as reads
from utils.conversations.v3.word_floor import MIN_HOME_WORDS, text_word_count
from utils.sync.assignment_errors import SyncAssignmentConflict, SyncAssignmentConflictReason as Reason

# How far from the capture, on either side, a deleted conversation may have been created and still hold its
# speech (chief of staff, 2026-12-13). No code caps a live conversation (MAX_EPISODE_SECONDS is a silence
# timeout); a sample of 10,824 recent conversations had 4 over 12 h, all desktop, the longest 18.6 h.
DELETION_WINDOW_SECONDS = 12 * 3600
# #21000 (2026-10-09) began storing the conversation's created_at on every tombstone.
TOMBSTONE_CREATED_AT_SINCE = datetime(2026, 10, 10, tzinfo=timezone.utc)
# Share of the capture other conversations already span: the duplicate classes of the 2026-12-13 measurement.
FULLY_COVERED = 0.60
PARTLY_COVERED = 0.15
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
# Rechecked before release. A scrap is final: release cannot count words, and the row refusals need a
# user's or operator's hand.
RELEASABLE_SUBTYPES = frozenset(
    {
        Reason.PLACEMENT_DELETED_NEARBY.value,
        Reason.PLACEMENT_COVERED.value,
        Reason.PLACEMENT_PARTLY_COVERED.value,
    }
)
V3_INTAKE_FIELDS = ('v3_pending', 'v3_pending_since', SPEECH_LANDED_FIELD)
# The idle backlog mode whose automatic run makes one title call and nothing else (historical_minimum).
TITLE_MODE = 'title_emoji'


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


def blocker(client, binding, job: dict, run: str, *, words=None) -> str | None:
    """The refusal subtype that keeps this unit held, or None when placement may proceed.

    Bounded reads only (``database.missing_target_placement_reads``). The capture window comes from the
    job, so forward placement and release decide the same way. ``words`` counts the words of the
    conversation this unit would start (``chain_words``); release passes none and skips the scrap rule.
    """
    start_epoch = float(job['capture_at'])
    end_epoch = start_epoch + float(job['duration_seconds'])
    start, end = _moment(start_epoch), _moment(end_epoch)
    if start < TOMBSTONE_CREATED_AT_SINCE:
        return Reason.PLACEMENT_DELETED_NEARBY.value
    low, high = start - timedelta(seconds=DELETION_WINDOW_SECONDS), end + timedelta(seconds=DELETION_WINDOW_SECONDS)
    # Each read answers None on a full page ("cannot rule out"), which holds the unit too.
    for deleted in (reads.tombstones_created_between, reads.soft_deleted_created_between):
        if deleted(client, binding.owner_id, low, high) != []:
            return Reason.PLACEMENT_DELETED_NEARBY.value
    gap = timedelta(seconds=CONTINUE_GAP_SECONDS)
    rows = reads.rows_touching(client, binding.owner_id, start - gap, end + gap)
    if rows is None:
        return Reason.PLACEMENT_COVERED.value
    joins_run, spans = False, []
    for row in rows:
        if row.get('sync_merged_into'):
            continue  # A redirect donor: its speech lives in the survivor, which is read too.
        overlap = (max(row['started_at'], start), min(row['finished_at'], end))
        if row.get('deleted'):
            if overlap[0] <= overlap[1]:
                return Reason.PLACEMENT_DELETED_NEARBY.value
            continue
        if row.get(PLACEMENT_RUN_FIELD) == run and (row.get('source'), row.get('client_device_id')) == (
            binding.source,
            binding.client_device_id,
        ):
            # The conversation this run is building from the same capture: the unit joins its chain there.
            joins_run = True
            continue
        if overlap[0] <= overlap[1] and row.get('has_content') is not False:
            spans.append(overlap)
    share = covered_share(spans, start, end)
    if share >= FULLY_COVERED:
        return Reason.PLACEMENT_COVERED.value
    if share >= PARTLY_COVERED:
        return Reason.PLACEMENT_PARTLY_COVERED.value
    if joins_run or words is None:
        return None
    return Reason.PLACEMENT_SCRAP.value if words() < MIN_HOME_WORDS else None


def covered_share(spans: list[tuple[datetime, datetime]], start: datetime, end: datetime) -> float:
    """The share of ``[start, end]`` the union of ``spans`` (already clipped to it) covers; any touch of an
    instant capture covers all of it."""
    total = (end - start).total_seconds()
    if not spans:
        return 0.0
    if total <= 0:
        return 1.0
    covered, reach = 0.0, start
    for low, high in sorted(spans):
        low = max(low, reach)
        if high > low:
            covered += (high - low).total_seconds()
            reach = high
    return covered / total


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


def chain_words(members: list[dict], own_words: int, member_words) -> int:
    """The unit's own words plus its chain members' (``member_words(segment_id)``), read until the minimum.

    A member whose words cannot be read counts nothing, so the total is a lower bound.
    """
    total = own_words
    for member in members[1:]:
        if total >= MIN_HOME_WORDS:
            break
        total += member_words(member['segment_id'])
    return total


def segment_words(segments) -> int:
    """Words in transcript segments or result words, counted as the v3 Home minimum counts them."""
    return text_word_count(' '.join(str(row.get('text') or row.get('word') or '') for row in segments or ()))


def quiet(incoming: dict, run: str, now: float) -> None:
    """Stamp the run, the historical tier and one title call; leave v3 intake, so the row is a quiet sync row.

    The idle ``title_emoji`` marker keeps the row past the enrichment age gate and buys the one title call;
    ``overview`` keeps the summary that call returns.
    """
    incoming[PLACEMENT_RUN_FIELD] = run
    incoming['processing_tier'] = TIER
    incoming['terminal_no_derived_effects'] = True
    marker = incoming.get('_batch_idle_marker') or {}
    incoming['_batch_idle_marker'] = dict(
        mode=TITLE_MODE, period=marker.get('period'), opened_at=None, projected_at=now, overview=True
    )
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
                    'placement would change an existing conversation', subtype=Reason.PLACEMENT_WOULD_CHANGE_EXISTING
                )
            if user_edited(row):
                raise SyncAssignmentConflict(
                    'placement would change a user-edited row', subtype=Reason.PLACEMENT_USER_EDITED
                )

    return fenced

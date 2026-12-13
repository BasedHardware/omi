"""Which held backlog units missing-target placement may place, and the fence on every row it writes.

Each rule keeps the unit held when it cannot rule the risk out:

- Deletion. A tombstone matches by id only, and stores the deleted conversation's ``created_at``, not its
  span. Any tombstone or soft-deleted conversation created within ``DELETION_WINDOW_SECONDS`` on either side
  of the capture could hold this speech. Tombstones of conversations deleted before #21000 was deployed lack
  ``created_at``, so captures before ``TOMBSTONE_CREATED_AT_SINCE`` stay held. An overlapping soft-deleted row
  counts too. More than a page of conversations created in the window cannot be checked (``window_full``).
- Coverage. The share of the capture that other conversations of the owner with content already span (any
  source or device): ``FULLY_COVERED`` or more is covered, ``PARTLY_COVERED`` or more partly covered, and
  only less may be placed. Time overlap overstates duplicates; a false "covered" only keeps the unit held.
- Scraps. A unit that would start a conversation needs ``MIN_HOME_WORDS``, the minimum a live capture needs to
  be listed on Home with a summary, across its whole chain: the units assignment groups with it (same missing
  target, gaps under ``CONTINUE_GAP_SECONDS``), before and after it, built only from units that would land with
  it (``chain_words``). Every unit of a chain finds the same chain, so the release order does not matter. Only
  forward projection counts words; release counts none, so a held scrap goes back only to join this run's row
  next to it.
- Rows. Inside the assignment transaction a plan may only create a conversation, or add a unit of the same
  chain to the conversation this run is building, when it carries no user edit (``run_fence``); a row the user
  edited is never one this run joins. A plan that would join, extend or absorb any other conversation is
  refused: placement never changes one. Created rows carry the run id and the historical tier, the one mark
  every derived consumer checks, and stay out of v3 intake (``quiet``), so recovery sends no push, mail,
  export, webhook or task, and a run can be listed and undone. The idle backlog's ``title_emoji`` marker gets
  each row one title call, whose overview it keeps; assignment keeps a row off Home while its transcript is
  under ``MIN_HOME_WORDS`` (``assignment_policy.gate_placed_home``).
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from config.batch_pipeline import PLACEMENT_RUN_FIELD
from config.conversations_v3 import SPEECH_LANDED_FIELD
from config.historical_tier import TIER
from config.recorded_time_tolerances import CONTINUE_GAP_SECONDS
from database import missing_target_placement_reads as reads
from utils.conversations.deterministic_minimum import build_deterministic_minimum_structured
from utils.conversations.v3.word_floor import MIN_HOME_WORDS, text_word_count
from utils.sync.assignment_errors import SyncAssignmentConflict, SyncAssignmentConflictReason as Reason

# How far from the capture, on either side, a deleted conversation may have been created and still hold its
# speech (chief of staff, 2026-12-13). No code caps a live conversation (MAX_EPISODE_SECONDS is a silence
# timeout); a sample of 10,824 recent conversations had 4 over 12 h, all desktop, the longest 18.6 h.
DELETION_WINDOW_SECONDS = 12 * 3600
# #21000 began storing the conversation's created_at on every tombstone; its first production deploy
# (gcp_backend run 37929369543) finished at this time. A capture this much later has every conversation of its
# deletion window created, so deleted, after that deploy.
CREATED_AT_TOMBSTONES_DEPLOYED = datetime(2026, 10, 9, 15, 3, 9, tzinfo=timezone.utc)
TOMBSTONE_CREATED_AT_SINCE = CREATED_AT_TOMBSTONES_DEPLOYED + timedelta(seconds=DELETION_WINDOW_SECONDS)
DELETION_WINDOW = timedelta(seconds=DELETION_WINDOW_SECONDS)
GAP = timedelta(seconds=CONTINUE_GAP_SECONDS)
# Share of the capture other conversations already span: the duplicate classes of the 2026-12-13 measurement.
FULLY_COVERED = 0.60
PARTLY_COVERED = 0.15
# How far the chain read looks on either side; the chain itself breaks at the first gap of CONTINUE_GAP_SECONDS.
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
# Rechecked before release. Release counts no words, so a scrap goes back only to join this run's row next to
# it; the row refusals need a user's or operator's hand.
RELEASABLE_SUBTYPES = frozenset(
    {
        Reason.PLACEMENT_DELETED_NEARBY.value,
        Reason.PLACEMENT_WINDOW_FULL.value,
        Reason.PLACEMENT_COVERED.value,
        Reason.PLACEMENT_PARTLY_COVERED.value,
        Reason.PLACEMENT_SCRAP.value,
    }
)
V3_INTAKE_FIELDS = ('v3_pending', 'v3_pending_since', SPEECH_LANDED_FIELD)
# The idle backlog mode whose automatic run makes one title call and nothing else (historical_minimum), and the
# stand-in title provenance that call replaces (conversation_idle_policy grants it only over the stand-in).
TITLE_MODE = 'title_emoji'
STAND_IN = 'server_minimum'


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
    conversation this unit would start (``chain_words``); without it the scrap rule is skipped.
    """
    start, end = _span(job)
    if start < TOMBSTONE_CREATED_AT_SINCE:
        return Reason.PLACEMENT_DELETED_NEARBY.value
    low, high = start - DELETION_WINDOW, end + DELETION_WINDOW
    # A full page of tombstones is itself deletions nearby; a full page of conversations cannot be checked.
    if reads.tombstones_created_between(client, binding.owner_id, low, high) != []:
        return Reason.PLACEMENT_DELETED_NEARBY.value
    soft_deleted = reads.soft_deleted_created_between(client, binding.owner_id, low, high)
    if soft_deleted is None:
        return Reason.PLACEMENT_WINDOW_FULL.value
    if soft_deleted:
        return Reason.PLACEMENT_DELETED_NEARBY.value
    rows = reads.rows_touching(client, binding.owner_id, start - GAP, end + GAP)
    if rows is None:
        return Reason.PLACEMENT_COVERED.value
    refused, joins_run = _row_rule(rows, binding, run, start, end)
    if refused is not None:
        return refused
    if joins_run or words is None:
        return None
    return Reason.PLACEMENT_SCRAP.value if words() < MIN_HOME_WORDS else None


def _span(job: dict) -> tuple[datetime, datetime]:
    start = float(job['capture_at'])
    return _moment(start), _moment(start + float(job['duration_seconds']))


def _row_rule(rows: list[dict], binding, run: str, start: datetime, end: datetime) -> tuple[str | None, bool]:
    """The coverage rule over the rows touching ``[start, end]``: its refusal, and whether the unit joins this
    run's row."""
    joins_run, spans = False, []
    for row in rows:
        if row.get('sync_merged_into'):
            continue  # A redirect donor: its speech lives in the survivor, which is read too.
        overlap = (max(row['started_at'], start), min(row['finished_at'], end))
        if row.get('deleted'):
            if overlap[0] <= overlap[1]:
                return Reason.PLACEMENT_DELETED_NEARBY.value, joins_run
            continue
        if (
            row.get(PLACEMENT_RUN_FIELD) == run
            and (row.get('source'), row.get('client_device_id')) == (binding.source, binding.client_device_id)
            and not user_edited(row)
        ):
            # The conversation this run is building from the same capture: the unit joins its chain there.
            joins_run = True
            continue
        if overlap[0] <= overlap[1] and row.get('has_content') is not False:
            spans.append(overlap)
    share = covered_share(spans, start, end)
    if share >= FULLY_COVERED:
        return Reason.PLACEMENT_COVERED.value, joins_run
    if share >= PARTLY_COVERED:
        return Reason.PLACEMENT_PARTLY_COVERED.value, joins_run
    return None, joins_run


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
    """This unit, then the other units of its chain, oldest first: the units assignment groups with it.

    Same missing target, a successful result, and each gap under ``CONTINUE_GAP_SECONDS`` (the recorded-time
    grouping assignment uses), read ``NEIGHBOUR_REACH_SECONDS`` on either side. Every unit of a chain finds the
    same chain, whatever order its units are released and projected in; a full page or a chain longer than the
    reach only shortens it, so its words stay a lower bound. ``chain_words`` drops the members that would not land
    and rebuilds the chain from the rest, inside these bounds.
    """
    start = float(job['capture_at'])
    rows = [job]
    for row in reads.committed_from(
        client, namespace, owner_key, start - NEIGHBOUR_REACH_SECONDS, start + NEIGHBOUR_REACH_SECONDS
    ):
        if (
            row.get('segment_id') == job['segment_id']
            or (row.get('projection_binding') or {}).get('target_conversation_id') != binding.target_conversation_id
            or (row.get('result') or {}).get('outcome') != 'success'
            or not isinstance(row.get('capture_at'), (int, float))
            or not isinstance(row.get('duration_seconds'), (int, float))
        ):
            continue
        rows.append(row)
    rows.sort(key=lambda row: (float(row['capture_at']), row['segment_id']))
    group, end = [], None
    for row in rows:
        if end is not None and row['capture_at'] - end >= CONTINUE_GAP_SECONDS:
            if any(member is job for member in group):
                break
            group, end = [], None
        group.append(row)
        finish = float(row['capture_at']) + float(row['duration_seconds'])
        end = finish if end is None else max(end, finish)
    return [job, *(row for row in group if row is not job)]


def chain_words(client, binding, run: str, members: list[dict], own_words: int, member_words) -> int:
    """The words of the conversation this unit would start: its own, then those of the ``chain`` members that
    would land with it, read until the minimum.

    A member lands when no conversation holds it yet, it is not held for good, its words can be read
    (``member_words(member)`` answers None otherwise) and its own deletion and coverage rules pass. Any other
    member is dropped, and the chain is rebuilt around the unit from the members left, so one past a dropped
    member counts only when another member that lands bridges the gap. The rules run in memory over one read of
    each kind across the whole chain's window; a full page lands no member. The total is a lower bound on what a
    new conversation would hold.
    """
    if own_words >= MIN_HOME_WORDS or len(members) < 2:
        return own_words
    pending = {index: _span(member) for index, member in enumerate(members)}
    low, high = pending.pop(0)
    first, last = min(low, *(span[0] for span in pending.values())), max(high, *(span[1] for span in pending.values()))
    owner = binding.owner_id
    tombstones = reads.tombstones_created_between(client, owner, first - DELETION_WINDOW, last + DELETION_WINDOW)
    soft_deleted = reads.soft_deleted_created_between(client, owner, first - DELETION_WINDOW, last + DELETION_WINDOW)
    rows = reads.rows_touching(client, owner, first - GAP, last + GAP)
    if tombstones is None or soft_deleted is None or rows is None:
        return own_words
    deleted = [row.get('created_at') for row in (*tombstones, *soft_deleted)]

    def lands(start: datetime, end: datetime) -> bool:
        if start < TOMBSTONE_CREATED_AT_SINCE or any(
            created is None or start - DELETION_WINDOW <= created <= end + DELETION_WINDOW for created in deleted
        ):
            return False
        return _row_rule(rows, binding, run, start, end)[0] is None  # It clips every row to the member's span.

    total, grown = own_words, True
    while grown and total < MIN_HOME_WORDS:
        grown = False
        for index, (start, end) in list(pending.items()):
            if start - high >= GAP or low - end >= GAP:
                continue  # Not beside the chain yet; a member that lands later may bridge to it.
            del pending[index]
            count = member_words(members[index]) if lands(start, end) else None
            if count is not None:
                total, low, high, grown = total + count, min(low, start), max(high, end), True
                if total >= MIN_HOME_WORDS:
                    break
    return total


def segment_words(segments) -> int:
    """Words in transcript segments or result words, counted as the v3 Home minimum counts them."""
    return text_word_count(' '.join(str(row.get('text') or row.get('word') or '') for row in segments or ()))


def quiet(incoming: dict, run: str, now: float, owner_id: str) -> None:
    """Stamp the run, the historical tier and one title call; leave v3 intake, so the row is a quiet sync row.

    The idle ``title_emoji`` marker keeps the row past the enrichment age gate and buys the one title call;
    ``overview`` keeps the summary that call returns. The call is granted only over the stand-in title, which
    v3 intake (``triggers.mark_new``) cleared, so it is put back.
    """
    incoming[PLACEMENT_RUN_FIELD] = run
    incoming['processing_tier'] = TIER
    incoming['terminal_no_derived_effects'] = True
    marker = incoming.get('_batch_idle_marker') or {}
    incoming['_batch_idle_marker'] = dict(
        mode=TITLE_MODE, period=marker.get('period'), opened_at=None, projected_at=now, overview=True, run=run
    )
    if incoming.get('recording'):
        incoming['recording'] = None
        for field in V3_INTAKE_FIELDS:
            incoming.pop(field, None)
    if (incoming.get('structured') or {}).get('title_provenance') != STAND_IN:
        speech = SimpleNamespace(
            started_at=incoming.get('started_at'),
            transcript_segments=[
                SimpleNamespace(text=segment.get('text')) for segment in incoming.get('transcript_segments') or ()
            ],
        )
        incoming['structured'] = build_deterministic_minimum_structured(speech, uid=owner_id).model_dump()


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

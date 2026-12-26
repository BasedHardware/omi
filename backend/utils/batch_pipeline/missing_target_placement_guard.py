"""Whether missing-target placement may place a held backlog unit, and the fence on every row it writes.

One answer, used for the unit being placed and for every neighbour whose words it counts, so a unit counted
toward a conversation is one that will land in it. ``survey`` reads what surrounds a unit once; ``Survey.refusal``
says why a unit may not land; ``chain_refusal`` says whether its conversation would reach ``MIN_HOME_WORDS``.

Only clean chains are placed. Leaving a unit held is today's situation; a short conversation is not. A unit
stays held when

- a deletion is near: a tombstone or soft-deleted conversation created within ``DELETION_WINDOW`` either side of
  it, one overlapping it, or a capture from before tombstones stored ``created_at`` (``TOMBSTONE_CREATED_AT_SINCE``).
  The one exception is a row of this run that this run's own merge absorbed, while the row it went into is live
  (``_own_merge``). Every other deletion counts, the absorbing row's included;
- another conversation of the owner lies within ``GAP`` of its audio, unless this run is building it from the same
  capture and no user or other pipeline has touched it (``Survey.joinable``);
- it is unclear: an untrusted clock, longer than ``GAP`` (so it could project as several parts), a
  unit of another source, device or lock state within ``GAP``, or overlapping audio (the same audio held twice);
- its chain is short. The chain is the owner's clean units linked by gaps under ``GAP`` between the spans
  assignment writes (first to last word). Some run of them that holds this unit and starts within
  ``REACH_SECONDS`` must have the words. Every unit of that run finds the same run, landed or not, so release order
  does not matter;
- more surrounds it than one page shows.

Inside the assignment transaction ``run_fence`` still refuses a plan that would change any other conversation.
Created rows carry the run id and the historical tier, the one mark every derived consumer checks, and stay out of
v3 intake (``quiet``), so recovery sends no push, mail, export, webhook or task, and a run can be listed and undone.
The idle backlog's ``title_emoji`` marker gets each row one title call, whose overview it keeps; assignment keeps a
row off Home while its transcript is under ``MIN_HOME_WORDS`` (``assignment_policy.gate_placed_home``).
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
import zlib

from config.batch_pipeline import PLACEMENT_RUN_FIELD
from config.conversations_v3 import SPEECH_LANDED_FIELD
from config.historical_tier import TIER
from config.recorded_time_tolerances import CONTINUE_GAP_SECONDS
from database import missing_target_placement_reads as reads
from database.owner_edit_fields import OWNER_EDIT_FIELDS
from utils.conversations.deterministic_minimum import build_deterministic_minimum_structured
from utils.conversations.v3.end_sides import separated_by_end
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
# The longest run of neighbours, first start to last, whose words may be counted together, and how far the survey
# reads so that every unit in such a run is judged on its own full surroundings.
REACH_SECONDS = 600.0
SURVEY_SECONDS = REACH_SECONDS + 4 * CONTINUE_GAP_SECONDS
# Two units of one capture never overlap; more than this is the same audio held twice.
OVERLAP_SECONDS = 1.0
# Markers a user action leaves on a conversation (OWNER_EDIT_FIELDS, the v3 title lock, user merge metadata and
# smart-merge roles below), plus non-user markers assignment never joins (assignment.auto_mergeable).
USER_EDIT_FIELDS = (
    *OWNER_EDIT_FIELDS,
    'title_locked',
    'v3_derived',
    'sync_live_target',
)
CORRECTIONS = 'user_corrections'
# Release asks the same question before it takes a hold back; a plan the write fence refused needs a hand.
RELEASABLE_SUBTYPES = frozenset(
    {
        Reason.PLACEMENT_DELETED_NEARBY.value,
        Reason.PLACEMENT_WINDOW_FULL.value,
        Reason.PLACEMENT_NEAR_EXISTING.value,
        Reason.PLACEMENT_UNCLEAR.value,
        Reason.PLACEMENT_SCRAP.value,
        Reason.PLACEMENT_UNREADABLE.value,
    }
)
V3_INTAKE_FIELDS = ('v3_pending', 'v3_pending_since', SPEECH_LANDED_FIELD)
# The idle backlog mode whose automatic run makes one title call and nothing else (historical_minimum), and the
# stand-in title provenance that call replaces (conversation_idle_policy grants it only over the stand-in).
TITLE_MODE = 'title_emoji'
STAND_IN = 'server_minimum'


def moment(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, timezone.utc)


def _value(value):
    return getattr(value, 'value', value)


def user_edited(row: dict, uid: str | None = None) -> bool:
    return bool(
        any(row.get(field) for field in USER_EDIT_FIELDS if field != CORRECTIONS)
        or _corrections_edited(row, uid)
        or _value(row.get('visibility')) not in (None, 'private')
        or (row.get('smart_merge') or {}).get('role')
        or (row.get('external_data') or {}).get('merge_metadata')
    )


def _corrections_edited(row: dict, uid: str | None) -> bool:
    """Whether stored ``user_corrections`` hold any correction. Every write stores even ``[]`` through the protected
    JSON codec (``conversations._protect_json_value``), so only a value that reads back empty is no edit."""
    raw = row.get(CORRECTIONS)
    if not raw or isinstance(raw, list):
        return bool(raw)
    try:
        if isinstance(raw, bytes):
            payload = zlib.decompress(raw) if row.get('user_corrections_compressed') else raw
        elif uid is not None:
            # An enhanced-level row is encrypted; the key loads only where the runtime has the secret.
            from utils import encryption

            payload = zlib.decompress(bytes.fromhex(encryption.decrypt(raw, uid)))
        else:
            return True
        return json.loads(payload) != []
    except Exception:
        return True  # Unreadable corrections are never taken for none.


def unit_span(job: dict) -> tuple[datetime, datetime]:
    """The unit's whole audio: never shorter than the speech assignment writes."""
    start = float(job['capture_at'])
    return moment(start), moment(start + float(job['duration_seconds']))


def capture_key(binding) -> tuple:
    """What assignment needs equal before it joins two captures (``live_overlap.compatible_capture``)."""
    return binding.get('source'), binding.get('client_device_id'), bool(binding.get('is_locked'))


def _beside(start: datetime, end: datetime, low: datetime, high: datetime) -> bool:
    """Whether assignment groups the two spans (``conversation_continuity.intervals_connect``)."""
    return start - high < GAP and low - end < GAP


@dataclass(frozen=True)
class Survey:
    """What surrounds one unit: the owner's committed units, live rows and deletions near it."""

    unit: dict
    units: list[dict]  # this unit included
    rows: list[dict]  # conversations whose span meets the surveyed time
    deletions: list[dict]  # tombstones and soft-deleted conversations
    run: str

    def joinable(self, row: dict, unit: dict) -> bool:
        """A row this run is building from the unit's capture, which assignment would join the unit to.

        An open row also counts for a locked unit: an earlier locked piece opened it because the owner pays
        (``paid_upload_lock``). If the plan ended since, the unit gets its own locked row beside it.
        """
        owner = self.unit['projection_binding']['owner_id']
        source, device, _ = key = _key(unit)
        return (
            row.get(PLACEMENT_RUN_FIELD) == self.run
            and capture_key(row) in (key, (source, device, False))
            and not user_edited(row, owner)
        )

    def refusal(self, unit: dict) -> str | None:
        """Why this unit may not land, its chain aside. The same for the unit placed and each one it counts."""
        start, end = unit_span(unit)
        if start < TOMBSTONE_CREATED_AT_SINCE or any(_deletion_near(row, start, end) for row in self.deletions):
            return Reason.PLACEMENT_DELETED_NEARBY.value
        if unit.get('capture_time_trust') is not None or float(unit['duration_seconds']) > CONTINUE_GAP_SECONDS:
            return Reason.PLACEMENT_UNCLEAR.value
        if any(
            _beside(row['started_at'], row['finished_at'], start, end) and not self.joinable(row, unit)
            for row in self.rows
        ):
            return Reason.PLACEMENT_NEAR_EXISTING.value
        for other in self.units:
            if other['segment_id'] == unit['segment_id']:
                continue
            low, high = unit_span(other)
            overlap = (min(high, end) - max(low, start)).total_seconds()
            if overlap > OVERLAP_SECONDS or (_beside(low, high, start, end) and _key(other) != _key(unit)):
                return Reason.PLACEMENT_UNCLEAR.value
        return None

    def landed(self, start: datetime, end: datetime) -> bool:
        """Whether a row touches the instant or span of a unit ``refusal`` cleared: then one its chain can join."""
        return any(row['started_at'] <= end and start <= row['finished_at'] for row in self.rows)

    def neighbours(self, ends=None) -> list[dict]:
        """The other units that could land near this one, nearest first."""
        at = float(self.unit['capture_at'])
        near = [
            unit
            for unit in self.units
            if unit['segment_id'] != self.unit['segment_id']
            and not separated_by_end(moment(float(unit['capture_at'])), ends)
            and self.refusal(unit) is None
        ]
        return sorted(near, key=lambda unit: (abs(float(unit['capture_at']) - at), unit['segment_id']))

    def beside_landed(self) -> bool:
        """Whether a clean unit beside this one is in a row of this run: a held scrap's chain is landing."""
        own = unit_span(self.unit)
        return any(_beside(*unit_span(unit), *own) and self.landed(*unit_span(unit)) for unit in self.neighbours())


def _key(unit: dict) -> tuple:
    return capture_key(unit['projection_binding'])


def _deletion_near(row: dict, start: datetime, end: datetime) -> bool:
    created = row.get('created_at')
    if not isinstance(created, datetime) or start - DELETION_WINDOW <= created <= end + DELETION_WINDOW:
        return True
    low, high = row.get('started_at'), row.get('finished_at')
    return low is not None and high is not None and low <= end and start <= high


def _own_merge(row: dict, rows: dict[str, dict], run: str, load) -> bool:
    """A deleted row of this run that this run's merges absorbed into a row of this run that is still live."""
    seen = set()
    while row is not None and row.get(PLACEMENT_RUN_FIELD) == run and row.get('deleted'):
        survivor = row.get('sync_merged_into')
        if not survivor or survivor in seen:
            return False
        seen.add(survivor)
        row = rows.get(survivor) or load(survivor)
    return row is not None and row.get(PLACEMENT_RUN_FIELD) == run


def survey(client, namespace: str, owner_key: str, job: dict, run: str) -> Survey | None:
    """Read what surrounds the unit, wide enough to judge every unit its chain may count. None when a page is full.

    Four bounded metadata reads (``database.missing_target_placement_reads``). A full page of tombstones is
    itself deletions nearby, and is kept as one.
    """
    owner = job['projection_binding']['owner_id']
    start, end = unit_span(job)
    reach = timedelta(seconds=SURVEY_SECONDS)
    low, high = start - reach, end + reach
    units = reads.committed_between(client, namespace, owner_key, low.timestamp(), high.timestamp())
    created = reads.rows_created_between(client, owner, low - DELETION_WINDOW, high + DELETION_WINDOW)
    touching = reads.rows_touching(client, owner, low - GAP, high + GAP)
    if units is None or created is None or touching is None:
        return None
    tombstones = reads.tombstones_created_between(client, owner, low - DELETION_WINDOW, high + DELETION_WINDOW)
    rows = {row['id']: row for row in (*created, *touching)}

    def load(conversation_id: str) -> dict | None:
        return reads.row(client, owner, conversation_id)

    deleted = [row for row in rows.values() if row.get('deleted') and not _own_merge(row, rows, run, load)]
    return Survey(
        unit=job,
        units=[
            unit
            for unit in units
            if (unit.get('result') or {}).get('outcome') == 'success'
            and isinstance(unit.get('capture_at'), (int, float))
            and isinstance(unit.get('duration_seconds'), (int, float))
        ],
        rows=touching,  # A deleted one is also in ``deletions``, or was absorbed by one of this run's.
        deletions=[*([{}] if tombstones is None else tombstones), *deleted],
        run=run,
    )


def chain_refusal(view: Survey, own: tuple, speech, ends=None) -> str | None:
    """None when the conversation the surveyed unit lands in reaches ``MIN_HOME_WORDS``, else the scrap refusal.

    ``own`` and ``speech(neighbour)`` are ``(start, end, words)`` as assignment writes them; None is a neighbour
    that will not land. Neighbours are read nearest first, each once and only when its audio is in reach, until
    some run of linked units that holds this one, its starts within ``REACH_SECONDS``, has the words.
    """
    if own[2] >= MIN_HOME_WORDS:
        return None
    chain, loose, unread = [own], [], view.neighbours(ends)

    def linked(spans):
        return next((one for one in spans if any(_beside(*one[:2], *each[:2]) for each in chain)), None)

    # Speech lies inside its unit's audio, so audio out of reach of the chain cannot link to it.
    while (unit := next((unit for unit in unread if linked([unit_span(unit)])), None)) is not None:
        unread.remove(unit)
        found = speech(unit)
        if found is None or not found[2]:
            continue  # No words, no row (``persist_empty``): it links nothing.
        loose.append(found)
        while (link := linked(loose)) is not None:
            loose.remove(link)
            chain.append(link)
        if _run_reaches(sorted(chain), own):
            return None
    return Reason.PLACEMENT_SCRAP.value


def _run_reaches(chain: list[tuple], own: tuple) -> bool:
    at = chain.index(own)
    reach = timedelta(seconds=REACH_SECONDS)
    for first in range(at + 1):
        words = 0
        for last in range(first, len(chain)):
            if chain[last][0] - chain[first][0] > reach:
                break
            words += chain[last][2]
            if last >= at and words >= MIN_HOME_WORDS:
                return True
    return False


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
        mode=TITLE_MODE, period=marker.get('period'), opened_at=None, projected_at=now, overview=True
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
            if row.get(PLACEMENT_RUN_FIELD) != run or user_edited(row, owner_id):
                raise SyncAssignmentConflict(
                    'placement would change an existing conversation', subtype=Reason.PLACEMENT_WOULD_CHANGE_EXISTING
                )

    return fenced

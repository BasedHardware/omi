"""What a deleted conversation leaves in the living ones beside it: their titles and summaries.

One outline names every conversation of a stretch, and nothing stored says which words a name came from. So a
title written while the deleted words were readable is not proof of anything. Once ``record_deletion`` has cut the
recordings, each living conversation on them or within the outline's silence gap is checked once.

- the deletion cuts into its time: lines that touch deleted time leave its transcript, and its title and summary go
  with them and are written again from the lines that remain;
- its time is untouched: it keeps both, unless they name something only the deleted conversation said;
- its notes were already written again after an earlier deletion and it loses no line now: it keeps both;
- another device heard deleted lines too: the lines leave its transcript unless it holds its own copy of the talk;
- it is an early recording that is closed: no notes are owed, and one under the hold of these recordings is not touched.

New notes wait until the deletion has erased the conversation (``policy.NOTES_AFTER_ERASURE``, ``wake_neighbours``).
They are notes only: nobody is told again, and the tasks, memories and own words of the owner stay. A notes pass that
began before (``policy.NOTES_VOID_BEFORE``) stores nothing. A deletion that stopped before the erasure gives them back in
its delayed purge: by then its marker alone keeps its words out of every prompt.

``UNREAD`` marks the deleted time on the recordings of the neighbour the deletion did not name, and ``UNREAD_LINES``
the deleted lines inside time a neighbour owns: no outline, line or title of a later builder pass takes them from there.
A recording can have no room for that. The neighbour then names those lines itself (``UNMARKED``). It names the whole time
of a deleted conversation whose words nobody could read.

The commit of the deletion puts ``UNCHECKED`` on its marker, so none is forgotten: what the request does not get to is
finished in the background, and what that leaves, by the delayed purge (``finish_neighbours``). ``CLEAN_OF`` then names
the deletion on the conversation; one the deletion cuts into shows no title and summary before that
(``media_disclosure``). Nothing here logs an id or a word.

With ``CONVERSATIONS_V3_BESIDE_DELETION`` off, a deletion cuts and marks as ever and nothing beside it is read or written.
What is owed stays on its marker, and its last purge waits without using up its attempts (``owed``).
"""

from collections.abc import Callable, Iterable, Mapping
from concurrent import futures
from concurrent.futures import Future
import contextvars
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import partial
import logging
import threading
from types import SimpleNamespace
from typing import Any, TypeVar

from google.cloud import firestore

from config.conversations_v3 import beside_deletion_enabled, boundary_seconds, stretch_cohesion_enabled
from database._client import get_firestore_client
from database import conversations, conversations_v3 as store, conversations_v3_unread_lines as unread_lines
from database import conversation_headroom, conversations_v3_leases as leases, home_visibility_index, rpc_deadline
from database.conversation_disclosure import (
    CLEAN_OF,
    CLEANED_AT,
    UNCHECKED,
    UNMARKED,
    UNREAD,
    UNREAD_LINES,
    WAITING_NOTES,
)
from database.conversation_disclosure import unmarked_lines
from database.conversation_epoch import EpochWriter, bump_conversation_epoch
from database.conversations_v3_deleted_words import CLOCKS, Said, strings, words
from database.conversations_v3_row_codec import decode_row
from database.legal_holds import LEGAL_HOLDS_COLLECTION, validate_legal_hold_snapshot
from database.transcript_multipart import InvalidMultipartTranscript
from database.transcript_pointer import (
    TranscriptPointerError,
    TranscriptPointerUnloaded,
    run_preloaded_transaction_with_contention_retry,
)
from models.finalization_owner import python_owns_finalization
from models.pre_pairing_quarantine import is_pre_pairing_quarantine_held, is_pre_pairing_quarantined
from utils.conversations.deterministic_minimum import deterministic_minimum_title
from utils.conversations.summary_delivery import unmarked_owner_overview
from utils.conversations.v3 import policy
from utils.conversations.v3.word_floor import MIN_TASK_WORDS, text_word_count
from utils.executors import beside_deletion_executor, postprocess_executor, submit_with_context
from utils.home_feed import list_transcript
from utils.home_feed.projection import stamp as stamp_home_display
from utils.observability.fallback import record_fallback
from utils.open_loops.extraction import OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD, OPEN_LOOP_EXTRACTIONS_FIELD

logger = logging.getLogger(__name__)

_CLAIM_FIELDS = ['claims', 'deleted_spans', 'deleted', 'is_locked']
# Other stored text made from the transcript or the notes.
_RETOLD = (
    'apps_results',
    'plugins_results',
    'live_summary',
    policy.LIVE_SUMMARY_FIELD,
    OPEN_LOOP_EXTRACTIONS_FIELD,
    OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD,
)
_TEMPLATES = ('apps_results', 'plugins_results')  # lists, one entry for each template
# Read without the transcript, to find the few conversations a deletion concerns.
_WINDOW_FIELDS = [
    'status',
    'started_at',
    'finished_at',
    'deleted',
    'v3_process_pending',
    'v3_recording_ids',
    'summary_covers_through',
    'structured',
    'user_title',
    'user_overview',
    CLEAN_OF,
    UNMARKED,
    'v3_claims_transferred_to',
    *_RETOLD,
]
_Whereabouts = tuple[set[str], set[str]]
_MOVED_FIELDS = ['deleted', 'v3_claims_transferred_to', 'sync_merged_into']
# What the owner may have ticked, edited or exported stays as it is.
_KEPT_LISTS = ('action_items', 'events')
# A delete request waits this long for the step: before the erasure, and after it. The work has a thread of its own and
# goes on without the request, up to ``_WORK_SECONDS``. What is left then is on the marker, for the delayed purge.
_SECONDS, _WAKE_SECONDS, _WORK_SECONDS = 2.0, 1.0, 25.0
# The work can wait that long for one of its threads without losing any of its time. Then it is over before the purge may
# think that it was left alone (``_LEFT_ALONE``).
_PATIENCE = 20.0
# Under ``UNCHECKED``: conversations another device recorded at the same time, when the deleted words were gone before
# they could be compared, and those this step never writes. Nobody can tell what they repeat, so they stay owed for good
# and are not looked at again.
_BLIND = 'blind'
# Under ``UNCHECKED``, as long as something is left: those a look that knew the deleted words is done with. They get no
# second one when nobody can tell where a conversation that is left went.
_COMPARED = 'compared'
# Under ``UNCHECKED``: a repeated deletion could read what the first one could not, so its ``unmarked`` replaces the time
# that a conversation may name instead of the lines.
_EXACT = 'exact'
# Under ``UNCHECKED``: when the last deleted line ended. Missing when the lines could not be read.
_LAST_SAID = 'last_said'
# How far the last line of a conversation is expected to run past its end. Its lines are read only when that matters.
_LAST_LINE = timedelta(minutes=2)
# From when on nobody else is at work on what the marker of a deletion still names.
_LEFT_ALONE = timedelta(seconds=60)
# More conversations than this beside one deletion are not looked at in one pass.
_MOST_ROWS = 500
# As many are looked up one by one in a transaction, to find where a merge took them.
_MOST_FOLLOWED = 50
# As many earlier deletions are cleaned up together with a new one.
_MOST_EARLIER = 20
# A merge by hand has taken over the text of a neighbour and not yet its recordings. Only now are the deleted words known,
# so they are compared with the merged conversation as soon as it has them.
_MERGE_LOOKS, _MERGE_SECONDS = 3, 3.0

# (deleted conversation, start, end) on a recording
_Cut = tuple[str, datetime, datetime]
_T = TypeVar('_T')


def _start(work: Callable[[], _T], seconds: float, latest: float | None = None) -> Future[_T]:
    """``work`` on a thread of its own. No request it sends to Firestore outlives ``seconds`` from now, or with
    ``latest`` from when it gets its thread, but then no later than that."""
    end = rpc_deadline.now() + seconds if latest is None else latest

    def bounded() -> _T:
        with rpc_deadline.rpc_deadline(min(end, rpc_deadline.now() + seconds)):
            return work()

    return submit_with_context(beside_deletion_executor, bounded)


def _latest() -> float:
    return rpc_deadline.now() + _WORK_SECONDS + _PATIENCE


def _later(seconds: float, step: Callable[[], Any], context: contextvars.Context) -> None:
    """``step`` after ``seconds``, without a thread of any pool until then."""

    def run() -> None:
        try:
            context.run(step)
        except Exception as error:  # The pool is closed: the marker names what is left.
            _log_error(error)

    timer = threading.Timer(seconds, run)
    timer.daemon = True
    timer.start()


def _log_error(error: Exception) -> None:
    logger.warning('event=v3_beside_deletion outcome=error exception_type=%s', type(error).__name__)


def _go_on(work: Callable[[], Any], wait: float) -> bool:
    """Return whether the work succeeded within the wait. A timeout leaves it running."""
    try:
        future = _start(work, _WORK_SECONDS, _latest())
        done, _ = futures.wait([future], timeout=max(0.0, wait))
        return bool(done) and future.result() is not False
    except Exception as error:
        _log_error(error)
        _count(['error'])
        return False


def unchecked_neighbours(raw: Mapping[str, Any], gone: 'Deleted | None' = None) -> dict[str, Any]:
    """Plan the marker from the card's sources alone, before reading any words. ``gone`` adds the times of deleted
    lines that got no mark, for a look that no longer has the words."""
    if raw.get('v3_claims_transferred_to'):
        return {}
    pieces = raw.get('recording_pieces') or []
    recordings = {*(raw.get('v3_recording_ids') or []), *(piece['recording_id'] for piece in pieces)}
    if not recordings:
        return {}
    until = datetime.now(timezone.utc) + _LEFT_ALONE
    time = {'start': raw.get('started_at'), 'end': raw.get('finished_at')}
    more: dict[str, Any] = {'unmarked': gone.unmarked} if gone and gone.unmarked else {}
    if gone and gone.exact:
        more[_EXACT] = True
    if gone and gone.row and (said := _last_said(gone.row)):
        more[_LAST_SAID] = said
    before = gone.before if gone and gone.emptied else {}
    return {UNCHECKED: {'recordings': sorted(recordings), **time, **before, 'until': until, **more}}


def _last_said(row: Mapping[str, Any]) -> datetime | None:
    """When the last line ends. One can run past the end of its conversation."""
    start, end = row.get('started_at'), row.get('finished_at')
    try:
        ends = [float(segment.get('end') or 0) for segment in row.get('transcript_segments') or []]
        return max(end, start + timedelta(seconds=max(ends, default=0))) if start and end else None
    except (TypeError, ValueError, OverflowError):
        return None


@dataclass
class Deleted:
    """The conversation a deletion cuts out, as its transaction read it."""

    raw: dict[str, Any]
    row: dict[str, Any] | None  # decoded; None when its words are unknown
    seconds: float  # what is left of ``_SECONDS``
    snapshot: Any = None
    unmarked: list[dict[str, Any]] = field(default_factory=list)  # ``UNMARKED`` entries: lines no recording marks
    spans: list[dict[str, Any]] = field(default_factory=list)  # what the cut takes out of its recordings
    exact: bool = False  # see ``_EXACT``
    before: Mapping[str, Any] = field(default_factory=dict)  # ``UNCHECKED`` of an earlier attempt

    @property
    def emptied(self) -> bool:
        """An earlier attempt hid the conversation and had to take its content along: no words is not an answer."""
        return bool(self.raw.get('deleted')) and 'structured' not in self.raw

    def marked(
        self, cid: str, writes: list[tuple[Any, dict[str, Any], Any]], marker: Mapping[str, Any]
    ) -> list[tuple[Any, dict[str, Any], Any]]:
        """The writes of ``recording_cuts.plan_cut``, with the deleted lines that no cut covers marked too.

        Such a line is rare and its recording can be long, so only then the whole recording is read. The version of
        the cut still decides: when the recording has changed since, the deletion starts over. ``marker`` is the one of
        an earlier attempt: its recordings are cut already, and only it knows which lines have no mark.
        """
        self.before = marker.get(UNCHECKED) or {}
        earlier = self.before.get('unmarked') or []
        self.spans = [s for _, patch, _ in writes for s in patch['deleted_spans'] if s.get('conversation_id') == cid]
        lines = unread_lines.uncovered(self.row or {}, self.spans) if writes else []
        # Until every recording is seen to have room.
        named = unread_lines.beside(cid, lines) if self.row or not writes else unread_lines.unknown(cid, self.raw)
        self.unmarked = unread_lines.limited(_once([*earlier, *named]))
        lines, nameless = [s for s in lines if s['id']], [s for s in lines if not s['id']]
        if not lines:
            return writes
        started = rpc_deadline.now()
        try:
            with rpc_deadline.rpc_deadline(started + self.seconds):
                marks = [
                    unread_lines.marked(ref, {**(ref.get().to_dict() or {}), **patch}, lines)
                    for ref, patch, _ in writes
                ]
        except Exception as error:
            _log_error(error)
            return writes
        finally:
            self.seconds -= rpc_deadline.now() - started
        if None not in marks:
            self.unmarked = unread_lines.limited(_once([*earlier, *unread_lines.beside(cid, nameless)]))
        return [(ref, {**patch, **(mark or {})}, version) for (ref, patch, version), mark in zip(writes, marks)]

    def read_again(self, uid: str, cid: str, collection: Any) -> None:
        """Without the haste of the request. Broken notes do not keep the lines unknown; lines nobody can read stay
        named by their time."""
        if self.emptied:
            return
        known: set[str] = set()
        repeated = not self.spans  # an earlier attempt cut the recordings
        if repeated:
            self.spans, known = _cut_before(collection, self.raw, cid)
        for data in (None, {**self.raw, 'structured': {}}):
            try:
                row = self.row or decode_row(uid, self.snapshot, data=data) or {}
            except Exception as error:
                _log_error(error)
                continue
            if data is None:
                self.row = row
            if self.spans:
                named = [mark for mark in self.unmarked if mark.get('ids')]
                lines = [line for line in unread_lines.uncovered(row, self.spans) if line['id'] not in known]
                marks = _once([*named, *unread_lines.beside(cid, lines)])
                self.unmarked = unread_lines.limited(marks)
                self.exact = repeated and self.unmarked is marks
            return


def _cut_before(collection: Any, raw: Mapping[str, Any], cid: str) -> tuple[list[dict[str, Any]], set[str]]:
    """The deleted spans of ``cid`` that its recordings hold already, and the ids of the lines they mark."""
    fields = [*_CLAIM_FIELDS, UNREAD_LINES]
    try:
        found = [
            collection.document(rid).get(field_paths=fields).to_dict() or {}
            for rid in raw.get('v3_recording_ids') or []
        ]
    except Exception as error:
        _log_error(error)
        return [], set()
    spans = [span for row in found for span in row.get('deleted_spans') or [] if span.get('conversation_id') == cid]
    return spans, {mark['id'] for row in found for mark in row.get(UNREAD_LINES) or []}


def _outdated(mark: Mapping[str, Any], unchecked: Mapping[str, Any], cid: str) -> bool:
    """Whether a mark leaves out the whole time of ``cid`` although its lines are known by now.

    A deleted line without an id is named by a time as well, but by its own.
    """
    whole = unchecked.get(_EXACT) and mark.get('conversation_id') == cid and not mark.get('ids')
    return bool(whole) and (mark.get('start'), mark.get('end')) == (unchecked.get('start'), unchecked.get('end'))


def read_deleted(client, uid: str, snapshot, earlier: Deleted | None = None) -> Deleted:
    """Never raises: a deletion does not wait for its own words. ``earlier``: from a lost commit of this deletion."""
    raw = snapshot.to_dict() or {}
    if earlier and earlier.raw == raw:
        return earlier
    started, row, seconds = rpc_deadline.now(), None, earlier.seconds if earlier else _SECONDS
    if (unread := Deleted(raw, None, seconds, snapshot)).emptied:
        return unread
    try:
        rpc_deadline.bind_firestore_client(client)
        wait = max(0.0, min(_SECONDS / 2, seconds))
        row = _start(lambda: decode_row(uid, snapshot), wait).result(timeout=wait)
    except Exception as error:
        logger.warning('event=v3_beside_deletion outcome=unread exception_type=%s', type(error).__name__)
    return Deleted(raw, row, seconds - (rpc_deadline.now() - started), snapshot)


def _notes(row: Mapping[str, Any], *, without: Iterable[str] = ()) -> list[Any]:
    """The title and every text of the summary."""
    structured = row.get('structured') or {}
    sections = strings(structured.get('sections'))
    return [*(structured.get(key) for key in ('title', 'overview', 'gist') if key not in without), *sections]


def _owner_overview(row: Mapping[str, Any]) -> str:
    return str(row.get('user_overview') or unmarked_owner_overview(dict(row)) or '')


def _written(row: Mapping[str, Any]) -> list[Any]:
    """What was written about a living conversation; the owner's own words are theirs."""
    owned = {'title': str(row.get('user_title') or '').strip(), 'overview': _owner_overview(row)}
    return _notes(row, without=[key for key, text in owned.items() if text])


def _touching(row: Mapping[str, Any], cuts: list[_Cut], beyond: timedelta = timedelta()) -> list[_Cut]:
    """The cuts that reach the conversation, or a line of it that runs past its end."""
    start, end = row.get('started_at'), row.get('finished_at')
    if not start or not end:
        return []
    last = max((segment.get('end') or 0 for segment in row.get('transcript_segments') or []), default=0)
    end = max(end, start + timedelta(seconds=last)) + beyond
    return [cut for cut in cuts if cut[1] < end and cut[2] > start]


def _notes_owed(row: Mapping[str, Any], segments: list[dict[str, Any]]) -> bool:
    """The rule of ``service._process``; a hidden card that never had notes does not get any now."""
    if (
        is_pre_pairing_quarantined(row)
        or row.get('is_locked')  # a notes pass skips it; opened later, it gets them on its page
        or row.get('v3_unopened')
        or not (row.get('v3_notes_written') or row.get('v3_process_pending') or not row.get('home_hidden'))
    ):
        return False
    if row.get('kind') in {'media', 'background'}:
        return False
    return policy.manual_intent(row) or sum(text_word_count(s.get('text') or '') for s in segments) >= MIN_TASK_WORDS


def _rewrite(
    uid: str,
    cid: str,
    raw: dict[str, Any],
    row: dict[str, Any],
    kept: list[dict[str, Any]],
    shorter: bool,
    retold: dict[str, Any],
    deleted_id: str,
) -> dict[str, Any]:
    """The patch that takes title and summary away and says who writes them again. ``retold``: see ``_without``."""
    title, overview = str(row.get('user_title') or '').strip(), _owner_overview(row)
    held = list(dict.fromkeys([*(raw.get(policy.NOTES_AFTER_ERASURE) or []), deleted_id]))
    revision = int(raw.get('sync_content_revision') or 0) + 1
    patch: dict[str, Any] = {
        'title_locked': bool(title),
        'summary_covers_through': None,
        # A notes pass that read the old transcript can no longer write its result.
        'sync_content_revision': revision,
        policy.NOTES_VOID_BEFORE: revision,
        **({'user_overview': overview} if overview else {}),
        **retold,
    }
    if not kept:  # its own reader already answers 404: nothing to name, nothing to list
        reason = raw.get('home_hidden_reason') if is_pre_pairing_quarantined(row) else 'source_unavailable'
        patch.update(v3_process_pending=False, home_hidden=True, home_hidden_reason=reason)
    # The next builder pass names an open one, or one whose words are still being transcribed.
    elif row.get('status') != 'in_progress' and row.get('tile_state') != 'transcribing':
        owed = _notes_owed(row, kept)
        if not owed and not title:
            spoken = [SimpleNamespace(text=segment.get('text')) for segment in kept]
            title = deterministic_minimum_title(SimpleNamespace(transcript_segments=spoken))
        if owed:
            patch[policy.NOTES_AFTER_ERASURE] = held
            was_quiet = raw.get(policy.REWRITE_WAS_QUIET)
            # A pass that was owed before is no rewrite: it still makes the memories, and a normal one the tasks.
            rewrite = was_quiet is not None or not raw.get('v3_process_pending')
            if rewrite and (row.get('v3_notes_written') or row.get('summary_covers_through')):
                patch[policy.REWRITE_WAS_QUIET] = bool(raw.get('v3_quiet_repair') if was_quiet is None else was_quiet)
                patch['v3_quiet_repair'] = True
        patch.update(
            v3_process_pending=owed,
            v3_process_attempts=0,
            v3_process_retry_after=None,
            v3_process_failed=False,
            v3_process_failure_reason=None,
            summary_retryable=False,
            tile_state='done',  # ``wake_neighbours`` says when they are being written
        )
    else:
        patch[policy.NOTES_AFTER_ERASURE] = held
    structured = row.get('structured') or {}
    lists = {key: structured[key] for key in _KEPT_LISTS if structured.get(key)}
    content: dict[str, Any] = {'structured': {'title': title, 'overview': overview, **lists}}
    if shorter:
        content['transcript_segments'] = kept
    prepared = conversations._prepare_conversation_for_write(  # pyright: ignore[reportPrivateUsage] -- reuse the authoritative encryption codec
        content,
        uid,
        raw.get('data_protection_level') or 'standard',
        preserve_transcript_identity=bool(raw.get('has_transcript_corrections')),
        conversation_id=cid,
        conversation_state=raw,
        allow_offload=False,
        home_list_context={**raw, **patch},
    )
    if shorter:
        prepared.setdefault(list_transcript.FIELD, firestore.DELETE_FIELD)
    prepared.update(patch)
    prepared.update(stamp_home_display(uid, {**row, **patch, **content}, 'conversation'))
    conversations.clear_client_processing(prepared)
    return home_visibility_index.stamp(prepared, raw)


def _unnamed(raw: Mapping[str, Any]) -> dict[str, Any]:
    """The patch that takes the line below an open conversation's early name away.

    Without the words it was made from, the next pass plans a new name, however little was said since.
    """
    state = raw.get(policy.EARLY_NAME) or {}
    if not state.get('ciphertext'):
        return {}
    made = ('ciphertext', 'covered', 'words')
    return {policy.EARLY_NAME: {key: value for key, value in state.items() if key not in made}}


def _without(uid: str, raw: Mapping[str, Any], repeats: Callable[[Iterable[Any]], bool]) -> dict[str, Any]:
    """The patch that takes away what ``repeats`` the deleted conversation in the other texts, and nothing else."""
    patch: dict[str, Any] = {}
    for key in _TEMPLATES:
        entries = raw.get(key) or []
        clean = [entry for entry in entries if not repeats(strings(entry))]
        if len(clean) != len(entries):
            patch[key] = clean or firestore.DELETE_FIELD
    if raw.get('live_summary') is not None and repeats(strings(raw['live_summary'])):
        patch['live_summary'] = firestore.DELETE_FIELD
    # These two are encrypted, and only caches: they go unread, and new ones are made while the conversation is open.
    if raw.get(policy.LIVE_SUMMARY_FIELD) is not None:
        patch[policy.LIVE_SUMMARY_FIELD] = firestore.DELETE_FIELD
    patch.update(_unnamed(raw))
    loops = conversations.get_open_loop_extractions(uid, dict(raw))
    if loops and repeats(strings(loops)):
        patch[OPEN_LOOP_EXTRACTIONS_FIELD] = patch[OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD] = firestore.DELETE_FIELD
    return patch


def _outside(cut: _Cut, claims: Iterable[Mapping[str, Any]]) -> list[_Cut]:
    """The parts of a deleted time that none of ``claims`` owns. A claim without a time may own all of it."""
    parts = [cut]
    for claim in claims:
        first, last = claim.get('start'), claim.get('end')
        if not first or not last:
            return []
        parts = [
            (cid, start, end)
            for cid, left, right in parts
            for start, end in ((left, min(right, first)), (max(left, last), right))
            if start < end
        ]
    return parts


def _also_heard(tx, ref, row: Mapping[str, Any], touching: list[_Cut]) -> list[tuple[Any, dict[str, Any] | None]]:
    """(recording, its ``UNREAD`` patch): the deleted time on each recording of the neighbour, less what others own.

    All of it, not only what the neighbour owns by now: the words another device heard may still be on their way. None
    when the recording has no room left for the marks.
    """
    found = []
    for rid in row.get('v3_recording_ids') or [] if touching else []:
        recording = ref.parent.document(rid)
        stored = recording.get(field_paths=['claims', UNREAD], transaction=tx).to_dict() or {}
        known = list(stored.get(UNREAD) or [])
        gone = {ref.id, *(cid for cid, _, _ in touching)}
        others = [claim for claim in stored.get('claims') or [] if claim.get('conversation_id') not in gone]
        parts = [part for cut in touching for part in _outside(cut, others)]
        marks = [{'conversation_id': cid, 'start': start, 'end': end} for cid, start, end in parts]
        if new := [mark for mark in marks if mark not in known]:
            patch = {UNREAD: [*known, *new]}
            whole = recording.get(transaction=tx).to_dict() or {}
            full = conversation_headroom.needs_space({**whole, **patch}, recording.id, unread_lines.RESERVE)
            found.append((recording, None if full else patch))
    return found


def _overlaps(row, unchecked) -> bool:
    return bool(
        unchecked.get('start')
        and unchecked.get('end')
        and row.get('started_at')
        and row.get('finished_at')
        and row['started_at'] < unchecked['end']
        and row['finished_at'] > unchecked['start']
    )


def _spoken_at_once(row: Mapping[str, Any], lines: Iterable[Mapping[str, Any]], unchecked: Mapping[str, Any]) -> bool:
    """Whether ``Said.heard_in`` would have to compare one of ``lines``: its middle lies in the deleted time."""
    last = unchecked.get(_LAST_SAID) or unchecked['end'] + _LAST_LINE
    middles = (row['started_at'] + timedelta(seconds=(line['start'] + line['end']) / 2) for line in lines)
    return any(unchecked['start'] - CLOCKS <= middle <= last + CLOCKS for middle in middles)


def _meeting(row: Mapping[str, Any], unchecked: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The times of deleted lines without a mark that a conversation on the same recordings reaches."""
    times = unchecked.get('unmarked') or []
    if not times or not set(row.get('v3_recording_ids') or []).intersection(unchecked['recordings']):
        return []
    cuts = [(time['conversation_id'], time['start'], time['end']) for time in times]
    reached = _touching(row, cuts, timedelta() if row.get('transcript_segments') else _LAST_LINE)
    return [time for time, cut in zip(times, cuts) if cut in reached]


def _once(marks: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """A step that runs again names the same line again."""
    once: list[dict[str, Any]] = []
    for mark in marks:
        if mark not in once:
            once.append(mark)
    return once


def _lines_read(uid: str, row: Mapping[str, Any]) -> list[dict[str, Any]] | None:
    """The lines of a row that a merge can hand over as it is stored, encoded. None when they cannot be read."""
    stored = row.get('transcript_segments')
    if not stored or isinstance(stored, list):
        return stored or []
    try:
        packed = bool(row.get('transcript_segments_compressed'))
        return conversations.decode_transcript_segments_verified(uid, stored, packed)
    except TranscriptPointerUnloaded:
        raise  # The transaction starts again with it.
    except (TranscriptPointerError, InvalidMultipartTranscript, ValueError):
        return None  # An interrupted removal of a merged source takes its transcript first.


def merged_marks(
    tx: Any,
    uid: str,
    markers: Any,
    target: Mapping[str, Any],
    sources: Iterable[Mapping[str, Any]],
    recordings: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """What a merged conversation takes over from its sources: every unmarked line, and the deletions it is clean of.

    It is not clean of one that a source reaches without being clean of it, nor of one whose check has yet to look at a
    source. That one can repeat a deleted line where no deleted time says so.
    """
    sources = list(sources)
    own = [target] if target.get(CLEAN_OF) or target.get(UNMARKED) else []  # a new one holds nothing of its own yet
    parts = [*own, *sources]
    hidden = unread_lines.limited(_once(mark for part in parts for mark in unmarked_lines(part)))
    clean = dict.fromkeys(cid for part in parts for cid in part.get(CLEAN_OF) or [])
    for part in parts if clean else ():
        cuts = [
            (span['conversation_id'], span['start'], span['end'])
            for rid in part.get('v3_recording_ids') or []
            for span in (recordings.get(rid) or {}).get('deleted_spans') or []
            if span.get('conversation_id') and span.get('start') and span.get('end')
        ]
        lines = _lines_read(uid, part) if cuts else []
        reached = _touching({**part, 'transcript_segments': lines}, cuts, _LAST_LINE if lines is None else timedelta())
        for cid in {cut[0] for cut in reached}.difference(part.get(CLEAN_OF) or []):
            clean.pop(cid, None)
    for cid in list(clean):
        # An older target without a mark was perhaps never compared. A new one is on no marker, so asking is harmless.
        open_ones = [part for part in (target, *sources) if cid not in (part.get(CLEAN_OF) or [])]
        if open_ones and _still_checked(tx, markers.document(cid), open_ones):
            clean.pop(cid)
    marks: dict[str, Any] = {UNMARKED: hidden, CLEAN_OF: list(clean)}
    changed = {key: value for key, value in marks.items() if value != (target.get(key) or [])}
    if changed.get(CLEAN_OF):
        changed[CLEANED_AT] = datetime.now(timezone.utc)
    return changed


def _heard_elsewhere(tx, uid, ref, recordings, lines, *, mixed):
    """The repeated lines, their marks, and the lines whose recording has no room for one.

    A mixed transcript stores line ids but no recording per line.
    """
    found, ids, homeless = [], set(), []
    for rid in recordings:
        recording = ref.parent.document(rid)
        snapshot = recording.get(transaction=tx)
        stored = snapshot.to_dict() or {}
        heard = lines
        if mixed or len(recordings) > 1:
            source = decode_row(uid, snapshot, data=dict(stored)) or {}
            present = {s.get('id') for s in source.get('transcript_segments') or []}
            heard = [line for line in lines if line['id'] in present]
        ids.update(line['id'] for line in heard)
        if stored and heard:
            marks = unread_lines.marked(recording, stored, heard)
            if marks is None:
                homeless += heard
            else:
                found.append((recording, marks))
    return ids, found, homeless


def _lineage(row: Mapping[str, Any]) -> set[str]:
    """The conversation and all that automatic merges and merges by hand put into it."""
    merge = (row.get('external_data') or {}).get('merge_metadata') or {}
    by_hand = [merge.get(key) or [] for key in ('source_conversation_ids', 'earlier_source_ids', 'joined_source_ids')]
    return {str(row.get('id'))}.union(row.get('sync_merged_from') or [], *by_hand)


def _still_checked(tx, marker, rows: Iterable[Mapping[str, Any]]) -> bool | None:
    """Whether that deletion has yet to be compared with one of ``rows``, or with what was merged into one.

    None when its marker says nothing: the check is over, or the deletion is older than the check.
    """
    unchecked = (marker.get(field_paths=[UNCHECKED], transaction=tx).to_dict() or {}).get(UNCHECKED)
    if not unchecked:
        return None
    if unchecked.get('left') is None:
        return True
    owed = {*unchecked['left'], *(unchecked.get(_BLIND) or [])}
    lines = set[str]().union(*(_lineage(row) for row in rows))
    if not owed or not owed.isdisjoint(lines):
        return bool(owed)
    if len(owed) > _MOST_FOLLOWED:
        return True
    # What the builder merged says so on the conversation that went, not on the one that stayed.
    now, lost = _now_in(marker.parent, marker.parent.parent.collection('conversations'), owed, tx=tx)
    return bool(lost) or not now.isdisjoint(lines)


def _being_opened(tx, ref) -> bool:
    """Whether somebody opened the conversation and its summary is at the model."""
    lease = ref.parent.parent.collection(leases.LEASE_COLLECTION).document('summary-' + ref.id)
    row = lease.get(transaction=tx).to_dict() or {}
    return bool(row.get('token') and row.get('until') and row['until'] > datetime.now(timezone.utc))


def _clean(tx, uid, ref, marker, hold, deleted_id, cuts, said: Said | None, unchecked) -> str:
    """One neighbour, in one transaction. Returns what was done, never what was read."""
    snapshot = ref.get(transaction=tx)
    raw = snapshot.to_dict() or {}
    known = list(raw.get(CLEAN_OF) or [])
    timed = any(_outdated(mark, unchecked, deleted_id) for mark in unmarked_lines(raw))
    if deleted_id in known and not timed:
        return 'known'
    if (
        not raw
        or raw.get('deleted')
        or raw.get('v3_claims_transferred_to')
        or raw.get('transcript_corrections_moved_to')
    ):
        return 'gone'  # Deleted since, or merged: another conversation can hold its lines by now (``_now_in``).
    if not raw.get('v3_derived') or raw.get('backfilled') or raw.get('data_protection_level') == 'private':
        return 'never'
    if is_pre_pairing_quarantine_held(raw) or not python_owns_finalization(raw):
        return 'skipped'  # until the hold ends, or Python has it back
    # Not every deletion runs under the gate that keeps a hold out, and this rewrites stored words.
    held = validate_legal_hold_snapshot(hold.get(transaction=tx))
    if held is not None and held['active']:
        return 'held'
    row = decode_row(uid, snapshot, data=dict(raw)) or {}
    if timed:
        known = [cid for cid in known if cid != deleted_id]
        exact = [mark for mark in unmarked_lines(raw) if not _outdated(mark, unchecked, deleted_id)]
        raw = {**raw, UNMARKED: exact}
    touching = _touching(row, cuts)
    earlier = list(dict.fromkeys(cid for cid, _, _ in touching if cid not in (*known, deleted_id)))
    stored = raw.get('transcript_segments')
    # Raw lines, so that what is written back is what was stored. Parts and offloaded text are not edited here.
    inline = not isinstance(stored, dict)
    lines = (
        conversations.decode_transcript_segments_verified(
            uid, stored or [], bool(raw.get('transcript_segments_compressed'))
        )
        if inline
        else row.get('transcript_segments') or []
    )
    origin = row.get('started_at')
    bounds = [((a - origin).total_seconds(), (b - origin).total_seconds()) for _, a, b in touching if origin]
    # The reader's own rule (conversation_disclosure.project_intervals).
    kept = [s for s in lines if not any(s['start'] < right and s['end'] > left for left, right in bounds)]
    # The next builder pass can put these lines into the conversation, and one since the deletion may have.
    hidden = _meeting(row, unchecked)
    named = unread_lines.matcher({unread_lines.BESIDE: [mark for mark in hidden if mark.get('ids')]})
    if origin is not None:
        kept = [s for s in kept if not named(s, *(origin + timedelta(seconds=s[key]) for key in ('start', 'end')))]
    recordings = set(row.get('v3_recording_ids') or [])
    other = recordings.difference(unchecked['recordings'])
    marked, homeless = [], []
    at_once = bool(other) and _overlaps(row, unchecked)
    blind = at_once and said is None and _spoken_at_once(row, kept, unchecked)
    if said and at_once and origin is not None:
        echoes, heard = [], set()
        for segment in kept:
            start, end = (origin + timedelta(seconds=segment[key]) for key in ('start', 'end'))
            if said.heard_in(segment.get('text'), start, end):
                echoes.append({'id': segment.get('id'), 'start': start, 'end': end, 'text': segment.get('text')})
                heard.add(id(segment))
        if echoes:
            mixed = other != recordings
            if not mixed and 2 * sum(text_word_count(s['text']) for s in echoes) > sum(
                text_word_count(s['text']) for s in lines
            ):
                return 'kept'  # A separate copy the owner can delete in its own right.
            nameless = [line for line in echoes if not line['id']]  # nothing but its time can say which it is
            named_echoes = [line for line in echoes if line['id']]
            repeated, marked, homeless = _heard_elsewhere(tx, uid, ref, other, named_echoes, mixed=mixed)
            homeless += nameless
            kept = [s for s in kept if (s['id'] not in repeated if s.get('id') else id(s) not in heard)]
    lost = len(kept) != len(lines)
    shorter = lost and inline
    if lost and not inline and origin is not None:
        # They stay stored, so the conversation names them.
        still = {id(s) for s in kept}
        homeless = [
            {'id': None, **s, **{key: origin + timedelta(seconds=s[key]) for key in ('start', 'end')}}
            for s in lines
            if id(s) not in still
        ]
    # A deletion from before this step existed is cleaned up with the new one. One whose own check still waits is not:
    # nothing here compares the conversation with what that one said. Nor is one that no check ever named, when a second
    # recording can hold what was said at its time.
    itself, done = {**raw, 'id': ref.id}, []
    for cid in earlier[:_MOST_EARLIER]:
        waits = _still_checked(tx, marker.parent.document(cid), [itself])
        times = [{'start': start, 'end': end, _LAST_SAID: end} for name, start, end in touching if name == cid]
        if waits is None and len(recordings) > 1:
            waits = any(_spoken_at_once(row, kept, time) for time in times)
        if not waits:
            done.append(cid)
    own = words(s.get('text') for s in kept)

    def repeats(texts: Iterable[Any]) -> bool:
        return said is None or said.named_in(texts, own)

    if blind and not lost and not touching and not hidden:
        return 'blind'  # its title and summary may be its own, and new ones would read the same lines
    foreign = repeats(_written(row))
    marked += _also_heard(tx, ref, row, touching)
    remade = bool(
        known
        and raw.get(policy.NOTES_VOID_BEFORE)
        and not earlier
        and row.get('v3_notes_written')
        and row.get('summary_covers_through')
        and not row.get('v3_process_pending')
    )
    if not lost and not foreign and not timed and (remade or not touching):  # title and summary stay
        patch = _without(uid, raw, repeats)
        if raw.get('v3_process_pending') or policy.live_summary_target(row):
            # A pass still at the model could have read the deleted title as context.
            revision = int(row.get('sync_content_revision') or 0) + 1
            held = list(dict.fromkeys([*(raw.get(policy.NOTES_AFTER_ERASURE) or []), deleted_id]))
            patch.update(
                {
                    'sync_content_revision': revision,
                    policy.NOTES_VOID_BEFORE: revision,
                    policy.NOTES_AFTER_ERASURE: held,
                    'v3_process_attempts': 0,
                    'v3_process_retry_after': None,
                }
            )
        elif not policy.covered(row) and _being_opened(tx, ref):
            # So could the summary somebody is opening: it is refused, and made again when the page asks.
            revision = int(row.get('sync_content_revision') or 0) + 1
            patch.update({'sync_content_revision': revision, policy.NOTES_VOID_BEFORE: revision})
        # The change journal reads no line, so to it a deletion that begins this soon after the end reaches the conversation
        # until that is clean of it (backend-go/internal/adapters/reviewstore/beside_deletion.go).
        reached = _touching({**row, 'transcript_segments': []}, cuts, _LAST_LINE)
        if not patch and not touching and not hidden and deleted_id not in {cut[0] for cut in reached}:
            return 'kept'
    else:
        whole = {key: firestore.DELETE_FIELD for key in _RETOLD if raw.get(key) is not None}
        retold = {**whole, **_unnamed(raw)} if lost or touching else _without(uid, raw, repeats)
        patch = _rewrite(uid, ref.id, raw, row, kept, shorter, retold, deleted_id)
    hidden += unread_lines.beside(deleted_id, homeless)
    if hidden or timed:
        patch[UNMARKED] = unread_lines.limited(_once([*unmarked_lines(raw), *hidden]))
    waiting = None
    if policy.NOTES_AFTER_ERASURE in patch:
        waiting = (marker.get(field_paths=[WAITING_NOTES], transaction=tx).to_dict() or {}).get(WAITING_NOTES) or []
    for recording, marks in marked:
        if marks:
            tx.update(recording, marks)
    # Without its marks a later builder pass can bring a line back, so the conversation is not clean of the deletion.
    unmarked = any(marks is None for _, marks in marked)
    clean = {CLEAN_OF: [*known, *done, deleted_id], CLEANED_AT: datetime.now(timezone.utc)}
    tx.update(ref, {**patch, **({CLEAN_OF: known} if unmarked or blind else clean)})
    if waiting is not None:
        tx.update(marker, {WAITING_NOTES: list(dict.fromkeys([*waiting, ref.id]))})
    if unmarked or blind:
        return 'unmarked' if unmarked else 'blind'
    if hidden:
        return 'hidden'
    return 'cleared' if patch else 'kept'


def _marker(client, uid: str, deleted_id: str) -> Any:
    return client.collection('users').document(uid).collection('deleted_conversations').document(deleted_id)


def _now_in(markers, collection, cids: Iterable[str], *, client: Any = None, tx: Any = None) -> _Whereabouts:
    """Where those conversations are by now, as a merge moves one into another.

    And those of which nothing says where they went: a merge by hand leaves no trace of its sources.
    """
    found: set[str] = set()
    lost: set[str] = set()
    ahead, seen = set(cids), set()
    while ahead:
        seen |= ahead
        moved: set[str] = set()
        refs = [collection.document(cid) for cid in ahead]
        for snapshot in (
            client.get_all(refs, field_paths=_MOVED_FIELDS)
            if client is not None
            else [ref.get(field_paths=_MOVED_FIELDS, transaction=tx) for ref in refs]
        ):
            row, cid = snapshot.to_dict() or {}, snapshot.reference.id
            target = row.get('v3_claims_transferred_to') or row.get('sync_merged_into')
            if not target and (not snapshot.exists or row.get('deleted')):
                mark = markers.document(cid).get(transaction=tx).to_dict() or {}
                target = mark.get('sync_merged_into')
                if not target and (mark.get('kept_by_merge') or not mark):
                    lost.add(cid)
            elif not target:
                found.add(cid)
            if target:
                moved.add(target)
        ahead = moved - seen
    return found, lost


def _concerned(
    client, collection, uid, deleted_id, unchecked, said: Said | None
) -> tuple[dict[str, list[_Cut]], set[str] | None]:
    """{conversation: the deleted times on the recordings it shares}, first those the reader would go on showing.

    And all it chose from, or None when it could not see all: more conversations at one time than ``_MOST_ROWS``.
    """
    cuts: dict[str, list[_Cut]] = {}
    complete = True
    for rid in unchecked['recordings']:
        recording = collection.document(rid).get(field_paths=_CLAIM_FIELDS).to_dict() or {}
        spans = [
            (span['conversation_id'], span['start'], span['end'])
            for span in recording.get('deleted_spans') or []
            if span.get('conversation_id') and span.get('start') and span.get('end')
        ]
        for claim in recording.get('claims') or []:
            if claim.get('conversation_id') not in (None, deleted_id):
                cuts.setdefault(claim['conversation_id'], []).extend(spans)
    if unchecked.get('start') and unchecked.get('end'):
        # One outline can name both sides of a silence shorter than the builder's gap.
        silence, _ = boundary_seconds(cohesion=stretch_cohesion_enabled())
        reach = timedelta(seconds=silence, microseconds=-1)
        first, last = unchecked['start'] - reach, unchecked['end'] + reach
        rows = store.overlapping(uid, first, last, limit=_MOST_ROWS, firestore_client=client)
        complete = rows is not None
        for row in rows or []:
            if row['id'] != deleted_id:
                cuts.setdefault(row['id'], [])
    if not cuts:
        return {}, set() if complete else None
    snapshots = client.get_all([collection.document(cid) for cid in cuts], field_paths=_WINDOW_FIELDS)
    rows_beside = {snapshot.reference.id: snapshot.to_dict() or {} for snapshot in snapshots}
    left = unchecked.get('left')
    if left is not None:
        left, lost = _now_in(_marker(client, uid, deleted_id).parent, collection, left, client=client)
        if lost:  # Any conversation that nobody compared while the words were there can hold the lines of one.
            left |= rows_beside.keys() - set(unchecked.get(_COMPARED) or [])
    found = []
    for cid, row in rows_beside.items():
        # A builder pass since then can have put an unmarked line into any conversation.
        if left is not None and cid not in left and not _meeting(row, unchecked):
            continue
        touched = any(cut[0] == deleted_id for cut in _touching(row, cuts[cid], _LAST_LINE))
        timed = any(_outdated(mark, unchecked, deleted_id) for mark in unmarked_lines(row))
        if (
            not row.get('deleted')
            and not row.get('v3_claims_transferred_to')
            and (timed or deleted_id not in (row.get(CLEAN_OF) or ()))
            and (
                touched
                or timed
                or row.get('v3_process_pending')
                or row.get('status') == 'in_progress'  # its live summary may be at the model
                or not policy.covered(row)  # so may the one somebody is opening
                or _meeting(row, unchecked)
                or (
                    _overlaps(row, unchecked)
                    and set(row.get('v3_recording_ids') or []).difference(unchecked['recordings'])
                )
                or said is None
                or said.named_in(_written(row))
                or _without(uid, row, said.named_in)
            )
        ):
            found.append((touched, cid))
    return {cid: cuts[cid] for _, cid in sorted(found)}, set(cuts) if complete else None


def _look(client, uid, deleted_id, unchecked: Mapping[str, Any], said: Said | None, outcomes: list[str]) -> bool:
    """Every conversation beside a deletion, once. False when some are left; the marker then names them."""
    collection = client.collection('users').document(uid).collection('conversations')
    marker = _marker(client, uid, deleted_id)
    try:
        concerned, everyone = _concerned(client, collection, uid, deleted_id, unchecked, said)

        def compared(left: Iterable[str]) -> dict[str, list[str]]:
            return {} if said is None or not everyone else {_COMPARED: sorted(everyone.difference(left))}

        if everyone is None:
            outcomes.append('error')
        elif concerned:
            marker.update({UNCHECKED: {**unchecked, 'left': list(concerned), **compared(concerned)}})
        left, blind = [], list(unchecked.get(_BLIND) or [])
        for cid, cuts in concerned.items():
            ref = collection.document(cid)
            try:
                with bump_conversation_epoch(uid, cid, writer=EpochWriter.V3_PROJECTION):
                    outcome = run_preloaded_transaction_with_contention_retry(
                        client,
                        firestore.transactional(_clean),
                        uid,
                        ref,
                        marker,
                        client.collection(LEGAL_HOLDS_COLLECTION).document(uid),
                        deleted_id,
                        cuts,
                        said,
                        unchecked,
                    )
            except Exception as error:
                outcome = 'error'
                _log_error(error)
            outcomes.append(outcome)
            if outcome in {'error', 'held', 'unmarked', 'gone', 'skipped'}:
                left.append(cid)
            if outcome in {'blind', 'never'} and cid not in blind:
                blind.append(cid)
            if outcome in {'cleared', 'hidden', 'unmarked', 'blind'}:
                submit_with_context(postprocess_executor, conversations.sync_conversation_search_index_public, uid, cid)
        if everyone is not None:
            # Also when the time is up: the next pass goes on from here.
            with rpc_deadline.override(rpc_deadline.now() + _SECONDS):
                owed = {**unchecked, 'left': left, **({_BLIND: blind} if blind else {}), **compared(left)}
                marker.update({UNCHECKED: owed if left or blind else firestore.DELETE_FIELD})
    except Exception as error:
        outcomes.append('error')
        _log_error(error)
        return False
    return everyone is not None and not left


def clean_neighbours(client, uid, deleted_id, gone: Deleted) -> None:
    """After ``deleted_id`` is cut out of its recordings. Never raises: the deletion itself is already durable.

    The request waits for what is left of ``_SECONDS``. The rest is done without it, while the deleted words are still
    in memory; they are stored nowhere.
    """
    if not unchecked_neighbours(gone.raw) or not beside_deletion_enabled():
        return
    latest, context = _latest(), contextvars.copy_context()

    def work() -> None:
        if gone.row is None or not gone.spans:
            gone.read_again(uid, deleted_id, client.collection('users').document(uid).collection('conversations'))
        said = None if gone.row is None else Said.of(gone.row, _notes(gone.row))
        look(said, unchecked_neighbours(gone.raw, gone)[UNCHECKED], ['error'] if gone.unmarked else [], _MERGE_LOOKS)

    def look(said: Said | None, unchecked: Mapping[str, Any], outcomes: list[str], looks: int) -> None:
        if not _look(client, uid, deleted_id, unchecked, said, outcomes) and looks and 'gone' in outcomes:
            so_far = [outcome for outcome in outcomes if outcome != 'gone']
            again = partial(look, said, unchecked, so_far, looks - 1)
            _later(_MERGE_SECONDS, lambda: _start(again, _WORK_SECONDS, latest), context)
            return
        if said is None and set(outcomes) - {'known'}:
            outcomes.append('error')
        _count(outcomes)
        if {'cleared', 'hidden'} & set(outcomes):
            _wake_all(client, uid, [deleted_id])  # for those the end of the deletion came too early for

    _go_on(work, gone.seconds)


def owed(marker: Mapping[str, Any]) -> bool:
    """Whether a deletion still owes the conversations beside it a look or their notes."""
    unchecked = marker.get(UNCHECKED)
    return bool(marker.get(WAITING_NOTES) or (unchecked and unchecked.get('left') != []))


def finish_neighbours(uid: str, deleted_ids: Iterable[str], *, firestore_client) -> bool | None:
    """What the request of a deletion left behind. False when some of it still is, None when it may be at work.

    The deleted words are gone by now. A conversation that was not compared with them loses its title and summary and
    gets new ones, whatever they said. One that another device recorded at the same time can repeat them in its own
    lines: it is not counted as clean, and the marker goes on naming it.
    """
    if not beside_deletion_enabled():
        return False
    done: bool | None = True
    for deleted_id in deleted_ids:
        unchecked = (_marker(firestore_client, uid, deleted_id).get(field_paths=[UNCHECKED]).to_dict() or {}).get(
            UNCHECKED
        )
        if not unchecked or unchecked.get('left') == []:
            continue
        if unchecked['until'] > datetime.now(timezone.utc):
            done = done and None
            continue
        outcomes: list[str] = []
        with rpc_deadline.rpc_deadline(rpc_deadline.now() + _WORK_SECONDS):
            if not _look(firestore_client, uid, deleted_id, unchecked, None, outcomes):
                done = False
        _count(outcomes)
    return done


def _count(outcomes: list[str]) -> None:
    if {'error', 'hidden', 'unmarked', 'blind'} & set(outcomes):
        record_fallback(component='other', from_mode='rewrite', to_mode='hidden', reason='other', outcome='degraded')


def _wake(tx, ref, marker, deleted_id: str) -> bool:
    raw = ref.get(transaction=tx).to_dict() or {}
    waiting = (marker.get(field_paths=[WAITING_NOTES], transaction=tx).to_dict() or {}).get(WAITING_NOTES) or []
    left = [cid for cid in waiting if cid != ref.id]
    tx.update(marker, {WAITING_NOTES: left or firestore.DELETE_FIELD})
    held = list(raw.get(policy.NOTES_AFTER_ERASURE) or [])
    if deleted_id not in held:
        return False
    held.remove(deleted_id)
    due = bool(raw.get('v3_process_pending')) and not held
    tx.update(
        ref,
        {
            policy.NOTES_AFTER_ERASURE: held or firestore.DELETE_FIELD,
            **({'tile_state': 'writing'} if due and raw.get('status') != 'in_progress' else {}),
        },
    )
    return due


def _wake_all(client, uid: str, deleted_ids: Iterable[str], last: bool = False) -> bool:
    """A failed transaction leaves its id on the marker for another attempt."""
    due, done = False, True
    try:
        client = rpc_deadline.bind_firestore_client(client or get_firestore_client())
        collection = client.collection('users').document(uid).collection('conversations')
        for deleted_id in deleted_ids:
            marker = _marker(client, uid, deleted_id)
            waiting = (marker.get(field_paths=[WAITING_NOTES]).to_dict() or {}).get(WAITING_NOTES)
            if not waiting or (not last and collection.document(deleted_id).get(field_paths=['deleted']).exists):
                continue
            for cid in waiting:
                with bump_conversation_epoch(uid, cid, writer=EpochWriter.V3_PROJECTION):
                    due |= run_preloaded_transaction_with_contention_retry(
                        client, firestore.transactional(_wake), collection.document(cid), marker, deleted_id
                    )
    except Exception as error:
        _log_error(error)
        _count(['error'])
        done = False
    if due:
        from utils.conversations.v3 import triggers

        triggers.enqueue_pending(uid, source='beside_deletion')
    return done


def wake_neighbours(uid: str, deleted_ids: Iterable[str], *, firestore_client=None, last: bool = False) -> bool:
    """After the erasure of ``deleted_ids``: the conversations beside them get their notes now.

    Called at the end of a deletion, which waits for ``_WAKE_SECONDS``, and again by its delayed purge. Never raises. A
    conversation that still exists wakes nobody, except in the ``last`` pass: nothing would come back for its neighbours,
    and so that pass does the whole work on its own thread.
    """
    if not beside_deletion_enabled():
        return False
    work = partial(_wake_all, firestore_client, uid, list(deleted_ids), last)
    if not last:
        return _go_on(work, _WAKE_SECONDS)
    try:
        with rpc_deadline.rpc_deadline(rpc_deadline.now() + _WORK_SECONDS):
            return work()
    except Exception as error:  # the wake of the builder; the notes are released by then
        _log_error(error)
        return False

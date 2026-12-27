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
"""

from collections.abc import Callable, Iterable, Mapping
from concurrent import futures
from concurrent.futures import Future
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import logging
from types import SimpleNamespace
from typing import Any, TypeVar

from google.cloud import firestore

from config.conversations_v3 import boundary_seconds, stretch_cohesion_enabled
from database._client import get_firestore_client
from database import conversations, conversations_v3 as store, conversations_v3_unread_lines as unread_lines
from database import conversation_headroom, home_visibility_index, rpc_deadline
from database.conversation_disclosure import CLEAN_OF, UNCHECKED, UNMARKED, UNREAD, WAITING_NOTES
from database.conversation_epoch import EpochWriter, bump_conversation_epoch
from database.conversations_v3_deleted_words import Said, strings, words
from database.conversations_v3_row_codec import decode_row
from database.legal_holds import LEGAL_HOLDS_COLLECTION, validate_legal_hold_snapshot
from database.transcript_pointer import run_preloaded_transaction_with_contention_retry
from models.finalization_owner import python_owns_finalization
from models.pre_pairing_quarantine import is_pre_pairing_quarantine_held, is_pre_pairing_quarantined
from utils.conversations.deterministic_minimum import deterministic_minimum_title
from utils.conversations.summary_delivery import unmarked_owner_overview
from utils.conversations.v3 import policy
from utils.conversations.v3.word_floor import MIN_TASK_WORDS, text_word_count
from utils.executors import postprocess_executor, submit_with_context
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
    'structured',
    'user_title',
    'user_overview',
    CLEAN_OF,
    'v3_claims_transferred_to',
    *_RETOLD,
]
_MOVED_FIELDS = ['deleted', 'v3_claims_transferred_to', 'sync_merged_into']
# What the owner may have ticked, edited or exported stays as it is.
_KEPT_LISTS = ('action_items', 'events')
# A delete request waits this long for the step: before the erasure, and after it. The work has a thread of its own and
# goes on without the request, up to ``_WORK_SECONDS``. What is left then is on the marker, for the delayed purge.
_SECONDS, _WAKE_SECONDS, _WORK_SECONDS = 2.0, 1.0, 25.0
# How far the last line of a conversation is expected to run past its end. Its lines are read only when that matters.
_LAST_LINE = timedelta(minutes=2)
# From when on nobody else is at work on what the marker of a deletion still names.
_LEFT_ALONE = timedelta(seconds=60)
# More conversations than this beside one deletion are not looked at in one pass.
_MOST_ROWS = 500

# (deleted conversation, start, end) on a recording
_Cut = tuple[str, datetime, datetime]
_T = TypeVar('_T')


def _start(work: Callable[[], _T], seconds: float) -> Future[_T]:
    """``work`` on a thread of its own; no request it sends to Firestore outlives ``seconds``."""
    end = rpc_deadline.now() + seconds

    def bounded() -> _T:
        with rpc_deadline.rpc_deadline(end):
            return work()

    return submit_with_context(postprocess_executor, bounded)


def _log_error(error: Exception) -> None:
    logger.warning('event=v3_beside_deletion outcome=error exception_type=%s', type(error).__name__)


def _go_on(work: Callable[[], Any], wait: float) -> bool:
    """Return whether the work succeeded within the wait. A timeout leaves it running."""
    try:
        future = _start(work, _WORK_SECONDS)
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
    unmarked = {'unmarked': gone.unmarked} if gone and gone.unmarked else {}
    return {UNCHECKED: {'recordings': sorted(recordings), **time, 'until': until, **unmarked}}


@dataclass
class Deleted:
    """The conversation a deletion cuts out, as its transaction read it."""

    raw: dict[str, Any]
    row: dict[str, Any] | None  # decoded; None when its words are unknown
    seconds: float  # what is left of ``_SECONDS``
    snapshot: Any = None
    unmarked: list[dict[str, Any]] = field(default_factory=list)  # ``UNMARKED`` entries: lines no recording marks
    spans: list[dict[str, Any]] = field(default_factory=list)  # what the cut takes out of its recordings

    def marked(
        self, cid: str, writes: list[tuple[Any, dict[str, Any], Any]], marker: Mapping[str, Any]
    ) -> list[tuple[Any, dict[str, Any], Any]]:
        """The writes of ``recording_cuts.plan_cut``, with the deleted lines that no cut covers marked too.

        Such a line is rare and its recording can be long, so only then the whole recording is read. The version of
        the cut still decides: when the recording has changed since, the deletion starts over. ``marker`` is the one of
        an earlier attempt: its recordings are cut already, and only it knows which lines have no mark.
        """
        earlier = (marker.get(UNCHECKED) or {}).get('unmarked') or []
        self.spans = [s for _, patch, _ in writes for s in patch['deleted_spans'] if s.get('conversation_id') == cid]
        lines = unread_lines.uncovered(self.row or {}, self.spans) if writes else []
        # Until every recording is seen to have room.
        named = unread_lines.beside(cid, lines) if self.row or not writes else unread_lines.unknown(cid, self.raw)
        self.unmarked = _once([*earlier, *named])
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
            self.unmarked = earlier
        return [(ref, {**patch, **(mark or {})}, version) for (ref, patch, version), mark in zip(writes, marks)]

    def read_again(self, uid: str, cid: str) -> None:
        """Without the haste of the request. Broken notes do not keep the lines unknown; lines nobody can read stay
        named by their time."""
        for data in (None, {**self.raw, 'structured': {}}):
            try:
                row = decode_row(uid, self.snapshot, data=data) or {}
            except Exception as error:
                _log_error(error)
                continue
            if data is None:
                self.row = row
            if self.spans:
                named = [mark for mark in self.unmarked if mark.get('ids')]
                self.unmarked = _once([*named, *unread_lines.beside(cid, unread_lines.uncovered(row, self.spans))])
            return


def read_deleted(client, uid: str, snapshot, earlier: Deleted | None = None) -> Deleted:
    """Never raises: a deletion does not wait for its own words. ``earlier``: from a lost commit of this deletion."""
    raw = snapshot.to_dict() or {}
    if earlier and earlier.raw == raw:
        return earlier
    started, row, seconds = rpc_deadline.now(), None, earlier.seconds if earlier else _SECONDS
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
            if row.get('v3_notes_written') or row.get('summary_covers_through'):
                was_quiet = raw.get(policy.REWRITE_WAS_QUIET)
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
    # This one is encrypted, and only a cache: it goes unread, and the open page asks for a new one.
    if raw.get(policy.LIVE_SUMMARY_FIELD) is not None:
        patch[policy.LIVE_SUMMARY_FIELD] = firestore.DELETE_FIELD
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


def merged_marks(
    target: Mapping[str, Any], sources: Iterable[Mapping[str, Any]], recordings: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any]:
    """What a merged conversation takes over from its sources: every unmarked line, and the deletions it is clean of.

    It is not clean of one that a source reaches without being clean of it.
    """
    own = [target] if target.get(CLEAN_OF) or target.get(UNMARKED) else []  # a new one holds nothing of its own yet
    parts = [*own, *sources]
    hidden = _once(mark for part in parts for mark in part.get(UNMARKED) or [])
    clean = dict.fromkeys(cid for part in parts for cid in part.get(CLEAN_OF) or [])
    for part in parts if clean else ():
        cuts = [
            (span['conversation_id'], span['start'], span['end'])
            for rid in part.get('v3_recording_ids') or []
            for span in (recordings.get(rid) or {}).get('deleted_spans') or []
            if span.get('conversation_id') and span.get('start') and span.get('end')
        ]
        for cid in {cut[0] for cut in _touching(part, cuts)}.difference(part.get(CLEAN_OF) or []):
            clean.pop(cid, None)
    marks = {UNMARKED: hidden, CLEAN_OF: list(clean)}
    return {key: value for key, value in marks.items() if value != (target.get(key) or [])}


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


def _still_checked(tx, marker, cid: str) -> bool:
    """Whether the check of that deletion has yet to look at ``cid``."""
    unchecked = (marker.get(field_paths=[UNCHECKED], transaction=tx).to_dict() or {}).get(UNCHECKED)
    return bool(unchecked) and (unchecked.get('left') is None or cid in unchecked['left'])


def _clean(tx, uid, ref, marker, hold, deleted_id, cuts, said: Said | None, unchecked) -> str:
    """One neighbour, in one transaction. Returns what was done, never what was read."""
    snapshot = ref.get(transaction=tx)
    raw = snapshot.to_dict() or {}
    known = list(raw.get(CLEAN_OF) or [])
    if deleted_id in known:
        return 'known'
    if not raw or raw.get('deleted') or raw.get('v3_claims_transferred_to'):
        return 'gone'  # Deleted since, or merged: another conversation can hold its lines by now (``_now_in``).
    if (
        not raw.get('v3_derived')
        or raw.get('is_locked')
        or raw.get('backfilled')
        or raw.get('data_protection_level') == 'private'
        or is_pre_pairing_quarantine_held(raw)
        or not python_owns_finalization(raw)
    ):
        return 'skipped'
    # Not every deletion runs under the gate that keeps a hold out, and this rewrites stored words.
    held = validate_legal_hold_snapshot(hold.get(transaction=tx))
    if held is not None and held['active']:
        return 'held'
    row = decode_row(uid, snapshot, data=dict(raw)) or {}
    touching = _touching(row, cuts)
    earlier = list(dict.fromkeys(cid for cid, _, _ in touching if cid not in (*known, deleted_id)))
    # A deletion from before this step existed is cleaned up with the new one. One whose own check still waits is not:
    # nothing here compares the conversation with what that one said.
    done = [cid for cid in earlier if not _still_checked(tx, marker.parent.document(cid), ref.id)]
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
    if said and other and origin is not None and _overlaps(row, unchecked):
        echoes = []
        for segment in kept:
            start, end = (origin + timedelta(seconds=segment[key]) for key in ('start', 'end'))
            if segment.get('id') and said.heard_in(segment.get('text'), start, end):
                echoes.append({'id': segment['id'], 'start': start, 'end': end, 'text': segment.get('text')})
        if echoes:
            mixed = other != recordings
            if not mixed and 2 * sum(text_word_count(s['text']) for s in echoes) > sum(
                text_word_count(s['text']) for s in lines
            ):
                return 'kept'  # A separate copy the owner can delete in its own right.
            repeated, marked, homeless = _heard_elsewhere(tx, uid, ref, other, echoes, mixed=mixed)
            kept = [s for s in kept if s.get('id') not in repeated]
    lost = len(kept) != len(lines)
    shorter = lost and inline
    if lost and not inline and origin is not None:
        # They stay stored, so the conversation names them.
        ids = {s.get('id') for s in kept}
        homeless = [
            {**s, **{key: origin + timedelta(seconds=s[key]) for key in ('start', 'end')}}
            for s in lines
            if s.get('id') and s['id'] not in ids
        ]
    own = words(s.get('text') for s in kept)

    def repeats(texts: Iterable[Any]) -> bool:
        return said is None or said.named_in(texts, own)

    foreign = repeats(_written(row))
    marked += _also_heard(tx, ref, row, touching)
    remade = bool(
        known
        and not earlier
        and row.get('v3_notes_written')
        and row.get('summary_covers_through')
        and not row.get('v3_process_pending')
    )
    if not lost and not foreign and (remade or not touching):  # title and summary stay
        patch = _without(uid, raw, repeats)
        if raw.get('v3_process_pending') or policy.live_summary_target(row):
            # A pass still at the model could have read the deleted title as context.
            revision = int(raw.get('sync_content_revision') or 0) + 1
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
        if not patch and not touching and not hidden:
            return 'kept'
    else:
        whole = {key: firestore.DELETE_FIELD for key in _RETOLD if raw.get(key) is not None}
        retold = whole if lost or touching else _without(uid, raw, repeats)
        patch = _rewrite(uid, ref.id, raw, row, kept, shorter, retold, deleted_id)
    hidden += unread_lines.beside(deleted_id, homeless)
    if hidden:
        patch[UNMARKED] = _once([*(raw.get(UNMARKED) or []), *hidden])
    waiting = None
    if policy.NOTES_AFTER_ERASURE in patch:
        waiting = (marker.get(field_paths=[WAITING_NOTES], transaction=tx).to_dict() or {}).get(WAITING_NOTES) or []
    for recording, marks in marked:
        if marks:
            tx.update(recording, marks)
    # Without its marks a later builder pass can bring a line back, so the conversation is not clean of the deletion.
    unmarked = any(marks is None for _, marks in marked)
    tx.update(ref, {**patch, CLEAN_OF: known if unmarked else [*known, *done, deleted_id]})
    if waiting is not None:
        tx.update(marker, {WAITING_NOTES: list(dict.fromkeys([*waiting, ref.id]))})
    if unmarked:
        return 'unmarked'
    if hidden:
        return 'hidden'
    return 'cleared' if patch else 'kept'


def _marker(client, uid: str, deleted_id: str) -> Any:
    return client.collection('users').document(uid).collection('deleted_conversations').document(deleted_id)


def _now_in(client, collection, uid: str, cids: Iterable[str]) -> set[str] | None:
    """Where those conversations are by now, as a merge moves one into another. None when nothing says where."""
    found: set[str] = set()
    ahead, seen = set(cids), set()
    while ahead:
        seen |= ahead
        moved: set[str] = set()
        for snapshot in client.get_all([collection.document(cid) for cid in ahead], field_paths=_MOVED_FIELDS):
            row, cid = snapshot.to_dict() or {}, snapshot.reference.id
            target = row.get('v3_claims_transferred_to') or row.get('sync_merged_into')
            if not target and (not snapshot.exists or row.get('deleted')):
                mark = _marker(client, uid, cid).get().to_dict() or {}
                target = mark.get('sync_merged_into')
                if not target and (mark.get('kept_by_merge') or not mark):
                    return None
            elif not target:
                found.add(cid)
            if target:
                moved.add(target)
        ahead = moved - seen
    return found


def _concerned(client, collection, uid, deleted_id, unchecked, said: Said | None) -> tuple[dict[str, list[_Cut]], bool]:
    """{conversation: the deleted times on the recordings it shares}, first those the reader would go on showing.

    And whether these are all: more conversations at one time than ``_MOST_ROWS`` are not.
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
    left = None if unchecked.get('left') is None else _now_in(client, collection, uid, unchecked['left'])
    if not cuts:
        return {}, complete
    found = []
    for snapshot in client.get_all([collection.document(cid) for cid in cuts], field_paths=_WINDOW_FIELDS):
        row, cid = snapshot.to_dict() or {}, snapshot.reference.id
        # A builder pass since then can have put an unmarked line into any conversation.
        if left is not None and cid not in left and not _meeting(row, unchecked):
            continue
        touched = any(cut[0] == deleted_id for cut in _touching(row, cuts[cid], _LAST_LINE))
        if (
            not row.get('deleted')
            and not row.get('v3_claims_transferred_to')
            and deleted_id not in (row.get(CLEAN_OF) or ())
            and (
                touched
                or row.get('v3_process_pending')
                or row.get('status') == 'in_progress'  # its live summary may be at the model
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
    return {cid: cuts[cid] for _, cid in sorted(found)}, complete


def _look(client, uid, deleted_id, unchecked: Mapping[str, Any], said: Said | None, outcomes: list[str]) -> bool:
    """Every conversation beside a deletion, once. False when some are left; the marker then names them."""
    collection = client.collection('users').document(uid).collection('conversations')
    marker = _marker(client, uid, deleted_id)
    try:
        concerned, complete = _concerned(client, collection, uid, deleted_id, unchecked, said)
        if not complete:
            outcomes.append('error')
        elif concerned:
            marker.update({UNCHECKED: {**unchecked, 'left': list(concerned)}})
        left = []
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
            if outcome in {'error', 'held', 'unmarked', 'gone'}:
                left.append(cid)
            if outcome in {'cleared', 'hidden', 'unmarked'}:
                submit_with_context(postprocess_executor, conversations.sync_conversation_search_index_public, uid, cid)
        if complete:
            # Also when the time is up: the next pass goes on from here.
            with rpc_deadline.override(rpc_deadline.now() + _SECONDS):
                marker.update({UNCHECKED: {**unchecked, 'left': left} if left else firestore.DELETE_FIELD})
    except Exception as error:
        outcomes.append('error')
        _log_error(error)
        return False
    return complete and not left


def clean_neighbours(client, uid, deleted_id, gone: Deleted) -> None:
    """After ``deleted_id`` is cut out of its recordings. Never raises: the deletion itself is already durable.

    The request waits for what is left of ``_SECONDS``. The rest is done without it, while the deleted words are still
    in memory; they are stored nowhere.
    """
    if not unchecked_neighbours(gone.raw):
        return

    def work() -> None:
        if gone.row is None:
            gone.read_again(uid, deleted_id)
        said = None if gone.row is None else Said.of(gone.row, _notes(gone.row))
        unchecked = unchecked_neighbours(gone.raw, gone)[UNCHECKED]
        outcomes = ['error'] if gone.unmarked else []
        _look(client, uid, deleted_id, unchecked, said, outcomes)
        if said is None and set(outcomes) - {'known'}:
            outcomes.append('error')
        _count(outcomes)
        if {'cleared', 'hidden'} & set(outcomes):
            _wake_all(client, uid, [deleted_id])  # for those the end of the deletion came too early for

    _go_on(work, gone.seconds)


def finish_neighbours(uid: str, deleted_ids: Iterable[str], *, firestore_client) -> bool | None:
    """What the request of a deletion left behind. False when some of it still is, None when it may be at work.

    The deleted words are gone by now. A conversation that was not compared with them loses its title and summary and
    gets new ones, whatever they said.
    """
    done: bool | None = True
    for deleted_id in deleted_ids:
        unchecked = (_marker(firestore_client, uid, deleted_id).get(field_paths=[UNCHECKED]).to_dict() or {}).get(
            UNCHECKED
        )
        if not unchecked:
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
    if {'error', 'hidden', 'unmarked'} & set(outcomes):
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
    and so that pass waits for the whole work.
    """
    wait = _WORK_SECONDS if last else _WAKE_SECONDS
    return _go_on(lambda: _wake_all(firestore_client, uid, list(deleted_ids), last), wait)

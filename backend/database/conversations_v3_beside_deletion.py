"""What a deleted conversation leaves in the living ones beside it: their titles and summaries.

One outline names every conversation of a stretch, and nothing stored says which words a name came from. So a
title written while the deleted words were readable is not proof of anything. Once ``record_deletion`` has cut the
recordings, each living conversation on them is looked at once:

- the deletion cuts into its time: lines that touch deleted time leave its transcript, and its title and summary go
  with them and are written again from the lines that remain;
- its time is untouched: it keeps both, unless they hold a word only the deleted conversation said;
- its notes were already written again after an earlier deletion and it loses no line now: it keeps both.

New notes wait until the deletion has erased the conversation (``policy.NOTES_AFTER_ERASURE``, ``wake_neighbours``).
They are notes only: nobody is told again, and the tasks, memories and own words of the owner stay.

Another device may have heard the deleted words too. ``UNREAD`` marks that time on the recordings of the neighbour the
deletion did not name, and ``UNREAD_LINES`` the deleted lines inside time a neighbour owns: no outline, line or title
of a later builder pass takes them from there.

``CLEAN_OF`` then names the deletion, and only for a named deletion does ``media_disclosure`` show the title and summary
again. Whatever this step skips, fails on or has no time for stays hidden there. Nothing here logs an id or a word.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
import logging
from types import SimpleNamespace
from typing import Any, TypeVar

from google.cloud import firestore

from database._client import get_firestore_client
from database import conversations, conversations_v3_unread_lines as unread_lines, home_visibility_index, rpc_deadline
from database.conversation_disclosure import CLEAN_OF, UNREAD, WAITING_NOTES
from database.conversation_epoch import EpochWriter, bump_conversation_epoch
from database.conversations_v3_row_codec import decode_row
from database.legal_holds import LEGAL_HOLDS_COLLECTION, validate_legal_hold_snapshot
from database.transcript_pointer import run_preloaded_transaction_with_contention_retry
from models.finalization_owner import python_owns_finalization
from utils.conversations.deterministic_minimum import deterministic_minimum_title
from utils.conversations.quality_text import tokens
from utils.conversations.summary_delivery import unmarked_owner_overview
from utils.conversations.v3 import policy
from utils.conversations.v3.word_floor import MIN_TASK_WORDS, has_unspaced_script, text_word_count
from utils.executors import postprocess_executor, submit_with_context
from utils.home_feed import list_transcript
from utils.home_feed.projection import stamp as stamp_home_display
from utils.observability.fallback import record_fallback
from utils.open_loops.extraction import OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD, OPEN_LOOP_EXTRACTIONS_FIELD

logger = logging.getLogger(__name__)

# Read without the transcript, to find the few conversations a deletion concerns.
_WINDOW_FIELDS = ['started_at', 'finished_at', 'deleted', 'structured', 'user_title', 'user_overview']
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
# What the owner may have ticked, edited or exported stays as it is.
_KEPT_LISTS = ('action_items', 'events')
_MIN_LETTERS = 4
# Words of any title or summary. They name nothing that was said.
_EVERYDAY = frozenset(
    'about after again agreed also always another around asked because been before being between both brief chat could '
    'conversation decided discuss discussed discusses discussing discussion does doing done during each even every '
    'everybody everything explained explains first from going good have having here into just know last later like '
    'little long made make many meeting more most mentioned much need needs never next notes only other others over '
    'people planned planning plans points really review right said same says several shared should some someone '
    'something speaker speakers still such summary take talked talking talks than that their them then there these '
    'they thing things think this those three through time today together tomorrow topic topics under until update '
    'user very want wants well went were what when where which while will with without work would yeah year yesterday '
    'your'.split()
)
# Waited for inside the delete request: before the erasure, and after it. A read of a large transcript is waited for no
# longer than that either, so the work runs on a thread of its own.
_SECONDS, _WAKE_SECONDS = 2.0, 1.0

# (deleted conversation, start, end) on a recording
_Cut = tuple[str, datetime, datetime]
_T = TypeVar('_T')


def _within(seconds: float, work: Callable[[], _T]) -> _T:
    """``work`` for at most ``seconds``; no request it sends to Firestore outlives them."""
    end = rpc_deadline.now() + seconds

    def bounded() -> _T:
        with rpc_deadline.rpc_deadline(end):
            return work()

    future = submit_with_context(postprocess_executor, bounded)
    try:
        return future.result(timeout=max(0.0, seconds))
    finally:
        future.cancel()


@dataclass
class Deleted:
    """The conversation a deletion cuts out, as its transaction read it."""

    raw: dict[str, Any]
    row: dict[str, Any] | None  # decoded; None when its words are unknown
    seconds: float  # what is left of ``_SECONDS``
    unmarked: bool = False

    def recordings(self) -> set[str]:
        if self.raw.get('v3_claims_transferred_to'):
            return set()  # Another conversation owns its words now.
        pieces = self.raw.get('recording_pieces') or []
        return {*(self.raw.get('v3_recording_ids') or []), *(piece['recording_id'] for piece in pieces)}

    def marked(self, cid: str, writes: list[tuple[Any, dict[str, Any], Any]]) -> list[tuple[Any, dict[str, Any], Any]]:
        """The writes of ``recording_cuts.plan_cut``, with the deleted lines that no cut covers marked too.

        Such a line is rare and its recording can be long, so only then the whole recording is read. The version of
        the cut still decides: when the recording has changed since, the deletion starts over.
        """
        spans = [s for _, patch, _ in writes for s in patch['deleted_spans'] if s.get('conversation_id') == cid]
        lines = unread_lines.uncovered(self.row or {}, spans)
        self.unmarked = False
        if not lines:
            return writes
        marks = [unread_lines.marked(ref, {**(ref.get().to_dict() or {}), **patch}, lines) for ref, patch, _ in writes]
        self.unmarked = None in marks
        return [(ref, {**patch, **(mark or {})}, version) for (ref, patch, version), mark in zip(writes, marks)]


def read_deleted(client, uid: str, snapshot, earlier: Deleted | None = None) -> Deleted:
    """Never raises: a deletion does not wait for its own words. ``earlier``: from a lost commit of this deletion."""
    raw = snapshot.to_dict() or {}
    if earlier and earlier.raw == raw:
        return earlier
    started, row, seconds = rpc_deadline.now(), None, earlier.seconds if earlier else _SECONDS
    try:
        rpc_deadline.bind_firestore_client(client)
        row = _within(min(_SECONDS / 2, seconds), lambda: decode_row(uid, snapshot))
    except Exception as error:
        logger.warning('event=v3_beside_deletion outcome=unread exception_type=%s', type(error).__name__)
    return Deleted(raw, row, seconds - (rpc_deadline.now() - started))


def _words(texts: Iterable[Any]) -> set[str]:
    found: set[str] = set()
    for word in (word for text in texts for word in tokens(text)):
        if has_unspaced_script(word):  # no spaces to split at: compare pairs of letters
            found.update(word[i : i + 2] for i in range(max(1, len(word) - 1)))
        elif (len(word) >= _MIN_LETTERS or any(map(str.isdigit, word))) and word not in _EVERYDAY:
            found.add(word)
    return found


def _spoken(row: Mapping[str, Any]) -> list[Any]:
    return [segment.get('text') for segment in row.get('transcript_segments') or []]


def _notes(row: Mapping[str, Any], *, without: Iterable[str] = ()) -> list[Any]:
    """The title and every text of the summary."""
    structured = row.get('structured') or {}
    sections = [text for part in structured.get('sections') or [] for text in (part or {}).values()]
    return [*(structured.get(key) for key in ('title', 'overview', 'gist') if key not in without), *sections]


def _owner_overview(row: Mapping[str, Any]) -> str:
    return str(row.get('user_overview') or unmarked_owner_overview(dict(row)) or '')


def _written(row: Mapping[str, Any]) -> list[Any]:
    """What was written about a living conversation; the owner's own words are theirs."""
    owned = {'title': str(row.get('user_title') or '').strip(), 'overview': _owner_overview(row)}
    return _notes(row, without=[key for key, text in owned.items() if text])


def _touching(row: Mapping[str, Any], cuts: list[_Cut]) -> list[_Cut]:
    start, end = row.get('started_at'), row.get('finished_at')
    return [cut for cut in cuts if start and end and cut[1] < end and cut[2] > start]


def _notes_owed(row: Mapping[str, Any], segments: list[dict[str, Any]]) -> bool:
    """The rule of ``service._process``; a hidden card that never had notes does not get any now."""
    if row.get('v3_unopened') or not (
        row.get('v3_notes_written') or row.get('v3_process_pending') or not row.get('home_hidden')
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
    deleted_id: str,
) -> dict[str, Any]:
    """The patch that takes every text of the card away and says who writes it again."""
    title, overview = str(row.get('user_title') or '').strip(), _owner_overview(row)
    held = list(dict.fromkeys([*(raw.get(policy.NOTES_AFTER_ERASURE) or []), deleted_id]))
    patch: dict[str, Any] = {
        'title_locked': bool(title),
        'summary_covers_through': None,
        # A notes pass that read the old transcript can no longer write its result.
        'sync_content_revision': int(raw.get('sync_content_revision') or 0) + 1,
        **({'user_overview': overview} if overview else {}),
        **{key: firestore.DELETE_FIELD for key in _RETOLD if raw.get(key) is not None},
    }
    if not kept:  # its own reader already answers 404: nothing to name, nothing to list
        patch.update(v3_process_pending=False, home_hidden=True, home_hidden_reason='source_unavailable')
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


def _also_heard(tx, ref, row: Mapping[str, Any], touching: list[_Cut]) -> list[tuple[Any, list[dict[str, Any]]]]:
    """(recording, its ``UNREAD`` marks): the deleted time on each recording of the neighbour, less what others own.

    All of it, not only what the neighbour owns by now: the words another device heard may still be on their way.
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
            found.append((recording, [*known, *new]))
    return found


def _clean(tx, uid, ref, marker, hold, deleted_id, cuts, said) -> str:
    """One neighbour, in one transaction. Returns what was done, never what was read."""
    snapshot = ref.get(transaction=tx)
    raw = snapshot.to_dict() or {}
    known = list(raw.get(CLEAN_OF) or [])
    if deleted_id in known:
        return 'known'
    if (
        not raw.get('v3_derived')
        or raw.get('deleted')
        or raw.get('is_locked')
        or raw.get('backfilled')
        or raw.get('data_protection_level') == 'private'
        or not python_owns_finalization(raw)
    ):
        return 'skipped'
    # Not every deletion runs under the gate that keeps a hold out, and this rewrites stored words.
    held = validate_legal_hold_snapshot(hold.get(transaction=tx))
    if held is not None and held['active']:
        return 'skipped'
    row = decode_row(uid, snapshot, data=dict(raw)) or {}
    touching = _touching(row, cuts)
    # A deletion from before this step existed is cleaned up with the new one.
    ids = list(dict.fromkeys([*known, *(cid for cid, _, _ in touching), deleted_id]))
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
    shorter = len(kept) != len(lines)
    if shorter and not inline:
        return 'skipped'
    foreign = said is None or bool(_words(_written(row)) & said - _words(s.get('text') for s in kept))
    if not shorter and not foreign and not touching:
        return 'kept'
    also_heard = _also_heard(tx, ref, row, touching)
    remade = bool(
        set(ids) == {*known, deleted_id}
        and known
        and row.get('v3_notes_written')
        and row.get('summary_covers_through')
        and not row.get('v3_process_pending')
    )
    if not shorter and not foreign and remade:
        for recording, marks in also_heard:
            tx.update(recording, {UNREAD: marks})
        tx.update(ref, {CLEAN_OF: ids})
        return 'kept'
    patch = _rewrite(uid, ref.id, raw, row, kept, shorter, deleted_id)
    waiting = None
    if policy.NOTES_AFTER_ERASURE in patch:
        waiting = (marker.get(field_paths=[WAITING_NOTES], transaction=tx).to_dict() or {}).get(WAITING_NOTES) or []
    for recording, marks in also_heard:
        tx.update(recording, {UNREAD: marks})
    tx.update(ref, {**patch, CLEAN_OF: ids})
    if waiting is not None:
        tx.update(marker, {WAITING_NOTES: list(dict.fromkeys([*waiting, ref.id]))})
    return 'cleared'


def _marker(client, uid: str, deleted_id: str) -> Any:
    return client.collection('users').document(uid).collection('deleted_conversations').document(deleted_id)


def _neighbours(client, collection, uid, deleted_id, recording_ids, said, outcomes: list[str]) -> None:
    cuts: dict[str, list[_Cut]] = {}
    for rid in sorted(recording_ids):
        recording = collection.document(rid).get(field_paths=_CLAIM_FIELDS).to_dict() or {}
        spans = [
            (span['conversation_id'], span['start'], span['end'])
            for span in recording.get('deleted_spans') or []
            if span.get('conversation_id') and span.get('start') and span.get('end')
        ]
        for claim in recording.get('claims') or []:
            if claim.get('conversation_id') not in (None, deleted_id):
                cuts.setdefault(claim['conversation_id'], []).extend(spans)
    if not cuts:
        return
    concerned = []
    for snapshot in client.get_all([collection.document(cid) for cid in cuts], field_paths=_WINDOW_FIELDS):
        row = snapshot.to_dict() or {}
        if row.get('deleted'):
            continue
        touched = any(cut[0] == deleted_id for cut in _touching(row, cuts[snapshot.reference.id]))
        if touched or (said is not None and _words(_written(row)) & said):
            concerned.append((touched, snapshot.reference))
        elif said is None:
            outcomes.append('unchecked')
    # First those the reader would go on showing.
    for _, ref in sorted(concerned, key=lambda item: (item[0], item[1].id)):
        try:
            with bump_conversation_epoch(uid, ref.id, writer=EpochWriter.V3_PROJECTION):
                outcome = run_preloaded_transaction_with_contention_retry(
                    client,
                    firestore.transactional(_clean),
                    uid,
                    ref,
                    _marker(client, uid, deleted_id),
                    client.collection(LEGAL_HOLDS_COLLECTION).document(uid),
                    deleted_id,
                    cuts[ref.id],
                    said,
                )
        except Exception as error:
            outcome = 'error'
            logger.warning('event=v3_beside_deletion outcome=error exception_type=%s', type(error).__name__)
        outcomes.append(outcome)
        if outcome == 'cleared':
            submit_with_context(postprocess_executor, conversations.sync_conversation_search_index_public, uid, ref.id)
    if said is None and set(outcomes) - {'known'}:
        logger.warning('event=v3_beside_deletion outcome=error exception_type=unread')
        outcomes.append('error')


def clean_neighbours(client, uid, deleted_id, gone: Deleted) -> None:
    """After ``deleted_id`` is cut out of its recordings. Never raises: the deletion itself is already durable."""
    recording_ids = gone.recordings()
    if not recording_ids:
        return
    collection = client.collection('users').document(uid).collection('conversations')
    outcomes = ['error'] if gone.unmarked else []
    said = None if gone.row is None else _words([*_spoken(gone.row), *_notes(gone.row)])
    try:
        _within(gone.seconds, lambda: _neighbours(client, collection, uid, deleted_id, recording_ids, said, outcomes))
    except Exception as error:
        outcomes.append('error')
        logger.warning('event=v3_beside_deletion outcome=error exception_type=%s', type(error).__name__)
    _count(outcomes)


def _count(outcomes: list[str]) -> None:
    if 'error' in outcomes:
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


def wake_neighbours(uid: str, deleted_ids: Iterable[str], *, firestore_client=None) -> None:
    """After the erasure of ``deleted_ids``: the conversations beside them get their notes now.

    Called at the end of a deletion and again by its delayed purge, which finds what the first call had no time for.
    Never raises. A conversation that still exists wakes nobody.
    """

    def run() -> None:
        client = rpc_deadline.bind_firestore_client(firestore_client or get_firestore_client())
        collection = client.collection('users').document(uid).collection('conversations')
        due = False
        for deleted_id in deleted_ids:
            marker = _marker(client, uid, deleted_id)
            waiting = (marker.get(field_paths=[WAITING_NOTES]).to_dict() or {}).get(WAITING_NOTES)
            if not waiting or collection.document(deleted_id).get(field_paths=['deleted']).exists:
                continue
            for cid in waiting:
                with bump_conversation_epoch(uid, cid, writer=EpochWriter.V3_PROJECTION):
                    due |= run_preloaded_transaction_with_contention_retry(
                        client, firestore.transactional(_wake), collection.document(cid), marker, deleted_id
                    )
        if due:
            from utils.conversations.v3 import triggers

            triggers.enqueue(uid, source='beside_deletion')

    try:
        _within(_WAKE_SECONDS, run)
    except Exception as error:
        logger.warning('event=v3_beside_deletion outcome=error exception_type=%s', type(error).__name__)
        _count(['error'])

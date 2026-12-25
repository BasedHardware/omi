"""What a deleted conversation leaves in the living ones beside it: their titles and summaries.

One outline names every conversation of a stretch, and nothing stored says which words a name came from. So a
title written while the deleted words were readable is not proof of anything. After ``release_claims`` each living
conversation on the same recordings is looked at once:

- the deletion cuts into its time: lines that touch deleted time leave its transcript, and its title and summary go
  with them and are written again from the lines that remain;
- its time is untouched: it keeps both, unless its title holds a word only the deleted conversation said;
- its notes were already written again after an earlier deletion and it loses no line now: it keeps both.

Another device may have heard the deleted words too. ``UNREAD`` marks that time on the recordings of the neighbour the
deletion did not name, and ``UNREAD_LINES`` the deleted lines inside time a neighbour owns: no outline, line or title
of a later builder pass takes them from there.

``CLEAN_OF`` then names the deletion, and only for a named deletion does ``media_disclosure`` show the title and summary
again. Whatever this step skips or fails on stays hidden there. Nothing here logs an id or a word.
"""

from collections.abc import Iterable, Mapping
from datetime import datetime
import logging
from types import SimpleNamespace
from typing import Any

from google.cloud import firestore

from database import conversations, home_visibility_index
from database.conversation_disclosure import CLEAN_OF, UNREAD, UNREAD_LINES
from database.conversation_epoch import EpochWriter, bump_conversation_epoch
from database.conversations_v3_row_codec import decode_row
from database.transcript_pointer import run_preloaded_transaction_with_contention_retry
from models.finalization_owner import python_owns_finalization
from utils.conversations.deterministic_minimum import deterministic_minimum_title
from utils.conversations.quality_text import tokens
from utils.conversations.v3 import policy
from utils.conversations.v3.word_floor import MIN_TASK_WORDS, has_unspaced_script, text_word_count
from utils.home_feed import list_transcript
from utils.home_feed.projection import stamp as stamp_home_display
from utils.observability.fallback import record_fallback
from utils.open_loops.extraction import OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD, OPEN_LOOP_EXTRACTIONS_FIELD

logger = logging.getLogger(__name__)

# Read without the transcript, to find the few conversations a deletion concerns.
_WINDOW_FIELDS = ['started_at', 'finished_at', 'deleted', 'structured', 'v3_notes_written', 'summary_covers_through']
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
_MIN_LETTERS = 3
# Words of any title. They name nothing that was said.
_EVERYDAY = frozenset(
    'about after and before brief chat conversation discussion for from into meeting notes over planning review the '
    'their this update with your'.split()
)

# (deleted conversation, start, end) on a recording
_Cut = tuple[str, datetime, datetime]


def _words(texts: Iterable[Any]) -> set[str]:
    found: set[str] = set()
    for word in (word for text in texts for word in tokens(text)):
        if has_unspaced_script(word):  # no spaces to split at: compare pairs of letters
            found.update(word[i : i + 2] for i in range(max(1, len(word) - 1)))
        elif len(word) >= _MIN_LETTERS and word not in _EVERYDAY:
            found.add(word)
    return found


def _spoken(row: Mapping[str, Any]) -> list[Any]:
    return [segment.get('text') for segment in row.get('transcript_segments') or []]


def _written(row: Mapping[str, Any]) -> list[Any]:
    """The title, and the summary too while it is not the notes pass's own reading of this conversation."""
    structured = row.get('structured') or {}
    covers, end = row.get('summary_covers_through'), row.get('finished_at')
    if row.get('v3_notes_written') and isinstance(covers, datetime) and isinstance(end, datetime) and covers <= end:
        return [structured.get('title')]
    sections = [text for part in structured.get('sections') or [] for text in (part or {}).values()]
    return [structured.get('title'), structured.get('overview'), structured.get('gist'), *sections]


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


def _rewrite(uid: str, cid: str, raw: dict[str, Any], row: dict[str, Any], kept: list[dict[str, Any]], shorter: bool):
    """The patch that takes every text of the card away and says who writes it again."""
    title = str(row.get('user_title') or '').strip()
    patch: dict[str, Any] = {
        'title_locked': bool(title),
        'summary_covers_through': None,
        # A notes pass that read the old transcript can no longer write its result.
        'sync_content_revision': int(raw.get('sync_content_revision') or 0) + 1,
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
        patch.update(
            v3_process_pending=owed,
            v3_process_attempts=0,
            v3_process_retry_after=None,
            v3_process_failed=False,
            v3_process_failure_reason=None,
            summary_retryable=False,
            tile_state='writing' if owed else 'done',
        )
    content: dict[str, Any] = {'structured': {'title': title, 'overview': row.get('user_overview') or ''}}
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


def _also_heard(tx, ref, row: Mapping[str, Any], touching: list[_Cut]) -> list[tuple[Any, list[dict[str, Any]]]]:
    """(recording, its new ``UNREAD`` marks): the deleted time inside what the neighbour owns of each recording."""
    found = []
    for rid in row.get('v3_recording_ids') or [] if touching else []:
        recording = ref.parent.document(rid)
        stored = recording.get(field_paths=['claims', UNREAD], transaction=tx).to_dict() or {}
        marks = list(stored.get(UNREAD) or [])
        for claim in stored.get('claims') or []:
            if claim.get('conversation_id') != ref.id or not claim.get('start') or not claim.get('end'):
                continue
            for cid, left, right in touching:
                start, end = max(left, claim['start']), min(right, claim['end'])
                mark = {'conversation_id': cid, 'start': start, 'end': end}
                if start < end and mark not in marks:
                    marks.append(mark)
        if len(marks) > len(stored.get(UNREAD) or []):
            found.append((recording, marks))
    return found


def _mark_lines(tx, refs, lines: list[str]) -> None:
    stored = [(ref, ref.get(field_paths=[UNREAD_LINES], transaction=tx)) for ref in refs]
    for ref, snapshot in stored:
        known = list((snapshot.to_dict() or {}).get(UNREAD_LINES) or [])
        if snapshot.exists and not set(lines) <= set(known):
            tx.update(ref, {UNREAD_LINES: list(dict.fromkeys([*known, *lines]))})


def _uncovered(gone: Mapping[str, Any], cuts: Iterable[_Cut]) -> list[str]:
    """Ids of the deleted lines that a surviving claim kept out of every deleted span."""
    origin = gone.get('started_at')
    if origin is None:
        return []
    bounds = [((a - origin).total_seconds(), (b - origin).total_seconds()) for _, a, b in cuts]
    return [
        s['id']
        for s in gone.get('transcript_segments') or []
        if s.get('id') and not any(s['start'] < right and s['end'] > left for left, right in bounds)
    ]


def _clean(tx, uid, ref, deleted_id, cuts, said) -> str:
    """One neighbour, in one transaction. Returns what was done, never what was read."""
    snapshot = ref.get(transaction=tx)
    raw = snapshot.to_dict() or {}
    known = list(raw.get(CLEAN_OF) or [])
    if (
        not raw.get('v3_derived')
        or raw.get('deleted')
        or raw.get('is_locked')
        or raw.get('backfilled')
        or raw.get('data_protection_level') == 'private'
        or not python_owns_finalization(raw)
        or deleted_id in known
    ):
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
    for recording, marks in also_heard:
        tx.update(recording, {UNREAD: marks})
    remade = bool(
        set(ids) == {*known, deleted_id}
        and known
        and row.get('v3_notes_written')
        and row.get('summary_covers_through')
        and not row.get('v3_process_pending')
    )
    if not shorter and not foreign and remade:
        tx.update(ref, {CLEAN_OF: ids})
        return 'kept'
    patch = _rewrite(uid, ref.id, raw, row, kept, shorter)
    tx.update(ref, {**patch, CLEAN_OF: ids})
    return 'owed' if patch.get('v3_process_pending') else 'cleared'


def clean_neighbours(client, collection, uid: str, deleted_id: str, recording_ids: Iterable[str]) -> None:
    """After the claims of ``deleted_id`` are released. Never raises: the deletion itself is already durable."""
    outcomes: list[str] = []
    try:
        cuts: dict[str, list[_Cut]] = {}
        own: list[_Cut] = []
        for rid in sorted(recording_ids):
            recording = collection.document(rid).get(field_paths=_CLAIM_FIELDS).to_dict() or {}
            spans = [
                (span['conversation_id'], span['start'], span['end'])
                for span in recording.get('deleted_spans') or []
                if span.get('conversation_id') and span.get('start') and span.get('end')
            ]
            own += [cut for cut in spans if cut[0] == deleted_id]
            for claim in recording.get('claims') or []:
                if claim.get('conversation_id') not in (None, deleted_id):
                    cuts.setdefault(claim['conversation_id'], []).extend(spans)
        if not cuts:
            return
        said = None
        try:
            gone = decode_row(uid, collection.document(deleted_id).get())
            if gone:
                said = _words([*_spoken(gone), *map(str, (gone.get('structured') or {}).values())])
                if lines := _uncovered(gone, own):
                    refs = [collection.document(rid) for rid in sorted(recording_ids)]
                    run_preloaded_transaction_with_contention_retry(
                        client, firestore.transactional(_mark_lines), refs, lines
                    )
        except Exception as error:  # its words are unknown: nothing beside it counts as proven
            logger.warning('event=v3_beside_deletion outcome=unread exception_type=%s', type(error).__name__)
        found = client.get_all([collection.document(cid) for cid in cuts], field_paths=_WINDOW_FIELDS)
        for snapshot in found:
            row, cid = snapshot.to_dict() or {}, snapshot.reference.id
            if row.get('deleted') or not (
                any(cut[0] == deleted_id for cut in _touching(row, cuts[cid]))
                or (said is not None and _words(_written(row)) & said)
            ):
                continue
            try:
                with bump_conversation_epoch(uid, cid, writer=EpochWriter.V3_PROJECTION):
                    outcome = run_preloaded_transaction_with_contention_retry(
                        client, firestore.transactional(_clean), uid, snapshot.reference, deleted_id, cuts[cid], said
                    )
                outcomes.append(outcome)
                if outcome in ('owed', 'cleared'):
                    conversations.sync_conversation_search_index_public(uid, cid)
            except Exception as error:
                outcomes.append('error')
                logger.warning('event=v3_beside_deletion outcome=error exception_type=%s', type(error).__name__)
        if 'owed' in outcomes:
            from utils.conversations.v3 import triggers

            triggers.enqueue(uid, source='beside_deletion')
    except Exception as error:
        outcomes.append('error')
        logger.warning('event=v3_beside_deletion outcome=error exception_type=%s', type(error).__name__)
    if 'error' in outcomes:
        record_fallback(component='other', from_mode='rewrite', to_mode='hidden', reason='other', outcome='degraded')

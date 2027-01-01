"""Require whole speech for generation. Never reuse a stored derivative of a reduced view."""

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, TypeVar

from database import conversation_markers, conversation_sources
from database.conversation_revisions import SnapshotRow, SyncConversationPersistenceFenced
from utils.conversations import media_disclosure, merge_speech, recording_intervals, search_disclosure

T = TypeVar('T')


def _eligible(row):
    if not isinstance(row, dict) or isinstance(row, media_disclosure.IntervalView):
        return False
    if any(
        row.get(key)
        for key in (
            'is_locked',
            'deleted',
            'is_deleted',
            'v3_owner_deleted',
            'v3_audio_erased',
            'v3_audio_purge_pending',
            'v3_recording_text_erased',
            'v3_text_erased',
            'pre_pairing_quarantined',
            'recording',
        )
    ):
        return False
    if (
        row.get('sync_merged_into')
        or row.get('_v3_unreadable')
        or media_disclosure.has_ranges(row)
        or row.get('_recovery_transcript_decoded') is False
    ):
        return False
    if row.get('structured') is not None and not isinstance(row.get('structured'), dict):
        return False
    if row.get('claims') is not None and (
        not isinstance(row['claims'], list)
        or any(
            not isinstance(c, dict) or not conversation_markers.valid_marker_id(c.get('conversation_id'))
            for c in row['claims']
        )
    ):
        return False
    if row.get('v3_claims_transferred_to'):
        return False
    if merge_speech.typed(row) and not row.get('v3_recording_ids'):
        try:
            if any(kind != 'ordinary' for kind, _, _ in merge_speech.leaves(row)):
                return False
        except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
            return False
    lines = row.get('transcript_segments', [])
    if not isinstance(lines, list) or not all(isinstance(line, dict) for line in lines):
        return False
    ids = row.get('v3_recording_ids')
    if ids is None:
        return True
    return isinstance(ids, list) and all(
        conversation_markers.valid_marker_id(key) and key != row.get('id') for key in ids
    )


def whole(uid, row, *, checked=True, client=None):
    """For decoded rows. List/by-id readers already check markers. Raw readers must pass checked=False."""
    try:
        if not _eligible(row):
            return False
        cid = row.get('id')
        if not checked and conversation_markers.deleted_ids(uid, [cid], client=client):
            return False
        return search_disclosure.whole(uid, cid, row, firestore_client=client, require_sources=True)
    except (
        media_disclosure.CardUnreadable,
        conversation_markers.ConversationMarkersUnavailable,
        *media_disclosure.READ_ERRORS,
        KeyError,
        TypeError,
        ValueError,
        OverflowError,
    ):
        return False


_admitted: ContextVar[dict | None] = ContextVar('admitted_speech', default=None)
_REMOVED = (
    'deleted',
    'is_deleted',
    'v3_owner_deleted',
    'v3_audio_erased',
    'v3_recording_text_erased',
    'v3_text_erased',
)
_CURRENT = [
    *_REMOVED,
    'v3_audio_purge_pending',
    'pre_pairing_quarantined',
    'sync_merged_into',
    'v3_claims_transferred_to',
    'v3_recording_ids',
    'sync_content_revision',
    *recording_intervals.PROBE_FIELDS,
]


@contextmanager
def processing_pass():
    # Keep strong references only for this invocation. Deferred workers must start over.
    cache = {}
    token = _admitted.set(cache)
    try:
        yield
    finally:
        cache.clear()
        _admitted.reset(token)


def _removed(row):
    if any(row.get(k) for k in _REMOVED) or row.get('sync_merged_into'):
        return True
    try:
        return bool(recording_intervals.cut_windows(row))
    except (TypeError, ValueError, OverflowError) as error:
        raise conversation_markers.ConversationMarkersUnavailable('Unreadable recording intervals') from error


def _recordings(uid, cid, evidence, client, *, admission=False):
    client = client if client is not None else media_disclosure.get_firestore_client()
    try:
        row, page = media_disclosure.generation_page(uid, cid, evidence, _CURRENT, client)
        if page is None:
            return False
        if row is None:
            raise media_disclosure.CardUnreadable
        if not _unchanged(row, evidence):
            return False
        card = media_disclosure.read_card(
            uid,
            cid,
            evidence,
            firestore_client=client,
            owner=True,
            page=page,
            for_notes=True,
            for_search=True,
            require_sources=True,
            copy_sources=... if admission else {},
        )
        if card.cut:
            return False
        if card.view is not evidence or card.holds_deleted or card.releasing:
            raise media_disclosure.CardUnreadable
        return True
    except (
        media_disclosure.CardUnreadable,
        *media_disclosure.READ_ERRORS,
        KeyError,
        TypeError,
        ValueError,
        OverflowError,
    ) as error:
        raise conversation_markers.ConversationMarkersUnavailable('Recording evidence unavailable') from error


def _unchanged(row, evidence):
    if _removed(row):
        return False
    if row.get('sync_content_revision') != evidence.get('sync_content_revision'):
        raise SyncConversationPersistenceFenced('Conversation revision changed at dispatch')
    if (
        row.get('v3_audio_purge_pending')
        or row.get('pre_pairing_quarantined')
        or row.get('v3_claims_transferred_to')
        or row.get('v3_recording_ids') != evidence.get('v3_recording_ids')
    ):
        raise conversation_markers.ConversationMarkersUnavailable('Conversation changed at dispatch')
    return True


def _pending_merge(uid, conversation):
    # Only the local job can supply a verifier. Stored metadata alone never grants access.
    check = getattr(conversation, '_pending_merge_check', None)
    return callable(check) and check(uid, conversation.id) is True


def current(uid, conversation, *, client=None, check_marker=True):
    """Refresh mutable refusal fields even when the pass already resolved the backing recordings."""
    if _pending_merge(uid, conversation):
        return True
    cid = conversation.id
    evidence = getattr(conversation, '_speech_evidence', None) or {}
    if isinstance(evidence, dict) and evidence.get('v3_recording_ids'):
        return _recordings(uid, cid, evidence, client)
    if check_marker and conversation_markers.deleted_ids(uid, [cid], client=client):
        return False
    row = search_disclosure.conversations.get_conversation_raw_snapshot(
        uid, cid, field_paths=_CURRENT, firestore_client=client
    )
    if row is None:
        raise conversation_markers.ConversationMarkersUnavailable('Conversation missing at dispatch')
    return _unchanged(row, evidence)


def conversation_allowed(uid, conversation):
    """Owner processing preserves the billing lock on its outputs. Only proven removal is terminal."""
    evidence = getattr(conversation, '_speech_evidence', None)
    if not isinstance(evidence, dict):
        return True
    if _removed(evidence):
        return False
    cache = _admitted.get()
    key = (uid, id(evidence))
    if cache is not None and cache.get(key) is evidence:
        return True
    if _pending_merge(uid, conversation):
        if cache is not None:
            cache[key] = evidence
        return True
    row = evidence
    lines = row.get('transcript_segments')
    if lines and any(not isinstance(line, dict) for line in lines):
        row = SnapshotRow.projected(
            row, {**row, 'transcript_segments': [s.model_dump() for s in conversation.transcript_segments]}
        )
    try:
        if not _eligible(row):
            raise conversation_markers.ConversationMarkersUnavailable('Speech evidence incomplete')
        if row.get('v3_recording_ids'):
            if not media_disclosure.is_visible(uid, row.get('id'), row, marked=False):
                raise conversation_markers.ConversationMarkersUnavailable('Card unavailable')
            if not _recordings(uid, row['id'], row, None, admission=True):
                return False
        elif not search_disclosure.whole(uid, row.get('id'), row, require_sources=True):
            raise conversation_markers.ConversationMarkersUnavailable('Speech evidence incomplete')
    except (
        media_disclosure.CardUnreadable,
        *media_disclosure.READ_ERRORS,
        KeyError,
        TypeError,
        ValueError,
        OverflowError,
    ) as error:
        raise conversation_markers.ConversationMarkersUnavailable('Speech evidence unavailable') from error
    if cache is not None:
        cache[key] = evidence
    return True


def context(uid, rows, *, budget=None, client=None):
    """Batch the backing recordings and copy reads for a page with checked owner markers."""
    eligible = [
        r
        for r in rows
        if _eligible(r) and not r.get('processing_deferred') and conversation_markers.valid_marker_id(r.get('id'))
    ]
    plain, linked = [], []
    for row in eligible:
        if row.get('v3_recording_ids') or row.get('claims') or recording_intervals.needs_evidence(row):
            linked.append(row)
        else:
            plain.append(row)
    visible = {id(row) for row in plain if whole(uid, row)}
    unreadable = set()
    try:
        views = search_disclosure.cards(
            uid,
            linked,
            budget=budget,
            firestore_client=client,
            unreadable=unreadable,
            allow_all_unreadable=True,
            require_sources=True,
        )
        visible.update(id(view) for view in views if not isinstance(view, media_disclosure.IntervalView))
    except (conversation_markers.ConversationMarkersUnavailable, KeyError, TypeError, ValueError, OverflowError):
        pass
    return [row for row in eligible if id(row) in visible]


def sourced(uid: str, rows: list[T], *, tasks=False, budget=None, released=False) -> list[T]:
    """Load each referenced conversation once before stripping provenance for prompt rendering."""
    inputs: list[tuple[T, set[str]]] = []
    ids: set[str] = set()
    for row in rows:
        try:
            data: Any = row if isinstance(row, dict) else vars(row)
            if data.get('is_locked') or data.get('deleted'):
                continue
            if not tasks and data.get('manually_added') is True:
                inputs.append((row, set()))
                continue
            if tasks:
                from utils.action_item_visibility import task_sources

                refs = task_sources(data)
            else:
                refs = conversation_sources.memory_conversation_ids(row)
            keys = {value for value in refs if value is not None}
            if not all(conversation_markers.valid_marker_id(key) for key in keys):
                continue
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        ids.update(keys)
        inputs.append((row, keys))
    allowed = set()
    ordered = sorted(ids)
    if ids and (not tasks or released):
        from utils.conversations import generation_context

        try:
            allowed, sources = generation_context.released(uid, ordered, tasks=tasks, fields=_CURRENT, budget=budget)
            allowed.update(row['id'] for row in context(uid, sources, budget=budget))
        except (conversation_markers.ConversationMarkersUnavailable, *media_disclosure.READ_ERRORS):
            allowed = set()
        return [row for row, refs in inputs if refs <= allowed]
    for start in range(0, len(ordered), 100):
        try:
            sources = search_disclosure.conversations.get_conversations_by_id_without_photos(
                uid, ordered[start : start + 100], include_discarded=True, verify_transcript=True, read_budget=budget
            )
            allowed.update(row['id'] for row in context(uid, sources, budget=budget))
        except (conversation_markers.ConversationMarkersUnavailable, *media_disclosure.READ_ERRORS):
            continue
    return [row for row, refs in inputs if refs <= allowed]


def teachable(uid, row):
    # The teaching reader checks local cuts and claimant markers before each send.
    # A different recording can withdraw the same words without changing this one.
    if row.get('v3_recording_ids') or merge_speech.typed(row):
        return whole(uid, row)
    if not recording_intervals.needs_evidence(row):
        return True
    sources = recording_intervals.evidence(uid, [row])
    _, omitted = recording_intervals.selection(row, sources)
    return not omitted and not recording_intervals.unavailable(sources)


def joinable(uid, row, segments):
    # Legacy absorption has no representation for a bounded speech leaf or a recording claim.
    if merge_speech.typed(row) or row.get('v3_recording_ids') or row.get('v3_derived'):
        return False
    candidate = dict(row, transcript_segments=list(segments))
    # The legacy smart merge schema stores null for absent ranges.
    for field in recording_intervals.PROBE_FIELDS:
        if candidate.get(field) is None:
            candidate.pop(field, None)
    return _eligible(candidate) and media_disclosure.mergeable(uid, candidate)


def redirected_speech(uid, fragment, segments):
    # Caller proved the redirect against both ledgers. Check its speech as part of the live survivor.
    row = dict(fragment)
    row.pop('deleted', None)
    row.pop('sync_merged_into', None)
    return joinable(uid, row, segments)


def capture_visible(uid, row, client):
    if not row:
        return False
    # Capture membership preserves each card's lock, unlike a destructive merge.
    candidate = SnapshotRow.projected(row, dict(row, is_locked=False))
    return whole(uid, candidate, checked=False, client=client)


def capture_joinable(uid, cid, raw, client, transaction):
    # A group preserves both cards and their respective plan entitlements.
    if raw.get('claims') or raw.get('recording'):
        return False
    from database import conversations

    row: dict[str, Any] = dict(raw, id=cid, is_locked=False)
    segments = row.get('transcript_segments', [])
    if not isinstance(segments, list):
        segments = conversations.decode_transcript_segments_verified(
            uid, segments, bool(row.get('transcript_segments_compressed'))
        )
    row['transcript_segments'] = segments
    if not _eligible(row):
        return False
    if row.get('v3_recording_ids') and not whole(uid, row, client=client):
        return False
    return copies_joinable(uid, [row], client, transaction)


def copies_joinable(uid, rows, client, transaction):
    targets = [row for row in rows if recording_intervals.needs_evidence(row)]
    if not targets:
        return True
    sources = recording_intervals.evidence(uid, targets, client=client, transaction=transaction)
    for row in targets:
        _, omitted = recording_intervals.selection(row, sources)
        if omitted:
            return False
    return not recording_intervals.unavailable(sources)


def continuation_safe(uid, row, client, transaction):
    # A live pointer cannot retain bounds from a merge or bind a second recording.
    if merge_speech.typed(row) or row.get('v3_owner_deleted') or media_disclosure.has_ranges(row):
        return False
    if 'transcript_segments' not in row or not recording_intervals.has_sync(row):
        return True
    raw = row['transcript_segments']
    if isinstance(raw, list):
        return copies_joinable(uid, [row], client, transaction)
    if not isinstance(raw, (str, bytes)):
        return False
    from database import conversations, transcript_pointer

    try:
        lines = conversations.decode_transcript_segments_verified(
            uid, raw, bool(row.get('transcript_segments_compressed'))
        )
    except (transcript_pointer.TranscriptSegmentsDecodeError, ValueError, TypeError):
        return False
    return copies_joinable(uid, [dict(row, transcript_segments=lines)], client, transaction)


def can_resume(uid, row):
    if row.get('is_locked') or row.get('v3_recording_ids') or row.get('v3_claims_transferred_to'):
        return False
    if media_disclosure.has_ranges(row) or not media_disclosure.is_visible(uid, row.get('id'), row, marked=False):
        return False
    return teachable(uid, row)

"""Conversation evidence for search, chat and their indexes."""

from typing import Any

from database import conversations, generation_sources
from database.conversation_revisions import SnapshotRow
from database.conversation_markers import ConversationMarkersUnavailable
from utils.conversations import media_disclosure, recording_intervals
from utils.other.list_budget import ListReadBudget


def evidence(view):
    # Finished notes may be admitted for display. A search hit or cached citation
    # cannot prove which version of the lines produced those notes.
    if isinstance(view, media_disclosure.UnreadView):
        raise media_disclosure.CardUnreadable
    if isinstance(view, media_disclosure.IntervalView):
        view['structured'] = {'title': '', 'overview': ''}
        view.pop('user_overview', None)
        view.pop('user_corrections', None)
    return view


def cards(
    uid: str,
    rows: list[dict[str, Any]],
    *,
    budget: ListReadBudget | None = None,
    firestore_client: Any = None,
    checked: bool = True,
    preserve_owner_title: bool = False,
    allow_all_unreadable: bool = False,
    require_sources: bool = False,
    listed_sources: dict | None = None,
    unreadable: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Project decoded owner rows. List and by-id stores already checked the card markers."""
    if not rows:
        return []
    try:
        if checked and not any(
            r.get('v3_recording_ids')
            or r.get('claims')
            or recording_intervals.needs_evidence(r)
            or media_disclosure.has_ranges(r)
            for r in rows
        ):
            anchors = {}
            return [
                view
                for row in rows
                if media_disclosure.is_visible(uid, row.get('id'), row, marked=False, anchors=anchors)
                and (view := row if preserve_owner_title and row.get('is_locked') else single(uid, row, budget=budget))
                is not None
            ]
        # Folder rows already have current markers and decoded content.
        if (
            preserve_owner_title
            and checked
            and len(rows) >= 10
            and generation_sources.clean_account(uid, client=firestore_client, budget=budget, markers_checked=True)
        ):
            return [row for row in rows if media_disclosure.is_visible(uid, row.get('id'), row, marked=False)]
        views = media_disclosure.visible_cards(
            uid,
            rows,
            owner=True,
            allow_claimed_sources=True,
            budget=budget,
            for_search=True,
            require_sources=require_sources,
            firestore_client=firestore_client,
            unreadable=unreadable,
            listed_sources=listed_sources,
            checked_markers={r['id']: False for r in rows} if checked else None,
        )
        if unreadable and not views and checked and not allow_all_unreadable:
            raise media_disclosure.CardUnreadable
        titles = {
            row['id']: (row.get('structured') or {}).get('title', '')
            for row in rows
            if preserve_owner_title and row.get('is_locked')
        }
        result = [evidence(view) for view in views]
        for view in result:
            if view.get('is_locked') and view.get('id') in titles:
                view['structured']['title'] = titles[view['id']]
        return result
    except (media_disclosure.CardUnreadable, *media_disclosure.READ_ERRORS) as exc:
        raise ConversationMarkersUnavailable('Conversation visibility unavailable') from exc


def recovery_candidates(
    uid: str,
    rows: list[dict[str, Any]],
    *,
    budget: ListReadBudget | None,
    firestore_client: Any = None,
    unreadable: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Internal task and speaker selection only. Keep locks pending persisted paid recovery."""
    locked = {row['id'] for row in rows if row.get('is_locked')}
    candidates: list[dict[str, Any]] = [
        SnapshotRow.projected(row, {**row, 'is_locked': False}) if row.get('is_locked') else row for row in rows
    ]
    views = cards(uid, candidates, budget=budget, firestore_client=firestore_client, unreadable=unreadable)
    for view in views:
        if view['id'] in locked:
            view['is_locked'] = True
    return views


def single(uid, row, *, budget=None):
    if row.get('is_locked'):
        return media_disclosure.locked_search_view(row)
    card = media_disclosure.read_card(
        uid, row['id'], row, owner=True, allow_claimed_sources=True, budget=budget, for_search=True
    )
    return evidence(card.view)


def whole(uid, cid, row, *, firestore_client=None, allow_locked=False, require_sources=False):
    """Writers must never build a derivative from a reduced or uncertain view."""
    if not row or row.get('recording') or (row.get('is_locked') and not allow_locked) or row.get('processing_deferred'):
        return False
    if not media_disclosure.is_visible(uid, cid, row, marked=False):
        return False
    card = media_disclosure.read_card(
        uid,
        cid,
        row,
        owner=True,
        for_notes=True,
        for_search=True,
        firestore_client=firestore_client,
        require_sources=require_sources,
    )
    return card.view is row and not card.cut and not card.holds_deleted and not card.releasing


def whole_snapshot(uid, cid, data, snapshot, client, *, allow_locked=False):
    """Verify stored speech without substituting an empty transcript on a decode failure."""
    row = SnapshotRow({**data, 'id': cid}, snapshot)
    row['transcript_segments'] = conversations.decode_transcript_segments_verified(
        uid, data.get('transcript_segments', []), bool(data.get('transcript_segments_compressed'))
    )
    return whole(uid, cid, row, firestore_client=client, allow_locked=allow_locked)


def vector_source(uid, cid):
    rows = conversations.get_conversations_by_id_without_photos(
        uid, [cid], include_discarded=True, verify_transcript=True
    )
    return rows[0] if rows and whole(uid, cid, rows[0], allow_locked=True) else None

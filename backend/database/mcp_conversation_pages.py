"""Transcript-free conversation card reads for the hosted MCP surfaces.

Kept out of ``database/conversations.py`` (line-count ratchet): both the
legacy offset read and the ``(created_at DESC, __name__ DESC)`` keyset page
live here. The optional ``extra_field_paths`` widens the projection for the
REST surface (``apps_results``) without inflating the hosted tool reads.
"""

import logging
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted
from utils.observability.fallback import record_fallback
from utils.conversation_page_cursor import BookmarkDict
from database.released_memory_projection import projected_stream_iter

from google.api_core.exceptions import DeadlineExceeded
from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter
from fastapi import HTTPException

from config.firestore_read_levers import lever_enabled

from ._client import get_firestore_client
from .conversation_markers import BATCH_READ_SECONDS, MarkerReadUnavailable, PartialMarkerCheck, deleted_ids
from .conversations import (
    document_data_with_revision,
    prepare_mcp_card_for_read,
    conversations_collection,
    is_visible_conversation,
)
from .mcp_read_queries import (
    MCP_CONVERSATION_CARD_QUERY_SPECS,
    MCP_CONVERSATION_CARD_FIELD_PATHS,
    MCP_CONVERSATION_INGEST_QUERY,
)
from .helpers import prepare_for_read
from utils.conversations import transcribing_hold

# Upper bound on raw documents a single page may scan while skipping
# soft-deleted tombstones between visible rows (an offset page counts the rows
# past its first window).
MCP_CARD_PAGE_SCAN_BUDGET = 500
# An unfinished card holds the ingest watermark back only while it is alive: written (Firestore
# update_time) or arrived within this window, and arrived within the hard 24h bound. A card stuck
# in processing would otherwise pin every poll for a day behind cards that completed after it.
MCP_INGEST_ACTIVE_WINDOW = timedelta(minutes=30)
MCP_INGEST_MAX_PIN_AGE = timedelta(hours=24)
# Stale unfinished cards are named on the page so a client can re-check them by id.
MCP_INGEST_PENDING_IDS_MAX = 20
_IN_FLIGHT_STATUSES = ('in_progress', 'processing', 'merging')
logger = logging.getLogger(__name__)


def _developer_marker_timeout(budget, error):
    return (
        isinstance(budget, ListReadBudget)
        and budget.route == 'developer-conversations'
        and isinstance(error.__cause__, (DeadlineExceeded, TimeoutError))
    )


def _finish_verified_prefix(budget, error):
    # The normal disclosure pass must still verify the returned cards.
    budget.mark_partial()
    record_fallback(
        component='firestore_read',
        from_mode=f'marker_{error.operation}',
        to_mode='verified_prefix',
        reason='timeout',
        outcome='degraded',
    )


def _checked_cards(
    uid, client, query, budget, window_size, *, offset_reads=0, batch_size=100, marker_timeout_limit=None
):
    """Check in batches while retaining every raw cursor position, even on a truncated read."""
    # The projection materializes its entire query before yielding. Reserve a
    # marker read for every candidate, including rows later hidden by policy.
    capped = None
    if budget is not None:
        remaining = budget.remaining_documents
        if budget.available_scan_rows is not None:
            remaining = min(remaining, budget.available_scan_rows - 1)  # Optional marker probe.
        capacity = (remaining - offset_reads) // 2
        if capacity < 1:
            budget.mark_exhausted('documents')
            raise ListReadBudgetExhausted('documents')
        if capacity < window_size:
            capped = capacity
            query = query.limit(capacity)
        # One call lets deleted_ids account for its optional empty-collection
        # probe once across all batches when the allowance is tight.
        if remaining - offset_reads < 2 * window_size + (window_size - 1) // batch_size:
            batch_size = window_size
    stream = projected_stream_iter(query, budget, surface='mcp_cards', offset_reads=offset_reads)
    pending = []

    def checked():
        marker_options: Dict[str, Any] = {'budget': budget} if budget is not None else {}
        if marker_timeout_limit is not None:
            marker_options['timeout_limit'] = marker_timeout_limit
        elif isinstance(budget, ListReadBudget) and budget.route == 'mcp_conversations':
            marker_options['query_retry_timeout_limit'] = 2 * BATCH_READ_SECONDS
        if (
            isinstance(budget, ListReadBudget)
            and budget.route == 'mcp_conversations'
            and budget.first_primary_group_s == 'unreached'
        ):
            budget.first_primary_group_s = 'pending'
        try:
            removed = deleted_ids(uid, [doc.id for doc in pending], client=client, **marker_options)
        except PartialMarkerCheck as exc:
            if _developer_marker_timeout(budget, exc):
                # Stop at the first unchecked row. Only the page reader knows
                # whether it can issue a cursor for the checked prefix.
                for doc in pending:
                    if doc.id not in exc.checked:
                        break
                    yield doc, doc.id in exc.deleted
            raise
        for doc in pending:
            yield doc, doc.id in removed

    fetched = 0
    try:
        for fetched, doc in enumerate(stream, 1):
            pending.append(doc)
            if len(pending) == batch_size:
                yield from checked()
                pending.clear()
    except ListReadBudgetExhausted:
        if pending:
            yield from checked()
        raise
    if pending:
        yield from checked()
    if fetched == capped:
        budget.mark_partial()
        raise ListReadBudgetExhausted('documents')


def _bounded_read_cap(uid: str) -> Optional[int]:
    # The rollout name is shared with the experiment brief; this lever bounds
    # queries, without caching user data or needing write-side invalidation.
    if not lever_enabled('mcp_conversation_cards_cache', uid):
        return None
    try:
        return max(2, int(os.getenv('FSR_MCP_CARDS_MAX_READS', '1501')))
    except ValueError:
        return 1501


def _require_cursor() -> None:
    # Both hosted surfaces already translate this shared typed error. Never
    # disguise an over-budget offset page as the end of a user's collection.
    logger.warning('mcp_conversation_cards_read_cap: rejected request; use a smaller limit and cursor')
    raise HTTPException(
        status_code=400,
        detail='Conversation read limit exceeded. Use a smaller limit and page with cursor instead of offset.',
    )


def is_listed_card(conversation: Dict[str, Any], *, hide_home: bool = False, kind: Optional[str] = None) -> bool:
    """The list predicate: product visibility, plus the hosted tool's optional Home and kind filters.

    ``hide_home`` drops cards Home hides (``home_hidden``). ``kind`` keeps one card kind; a card
    with no stored kind (written before conversations v3) is a ``conversation``.
    """
    if not is_visible_conversation(conversation, presentation=True, hide_home=hide_home):
        return False
    return kind is None or (conversation.get('kind') or 'conversation') == kind


def _card_field_paths(extra_field_paths: Optional[Sequence[str]]) -> List[str]:
    paths: List[str] = list(MCP_CONVERSATION_CARD_FIELD_PATHS)
    if transcribing_hold.home_transcription_presentation_gate_enabled():
        paths.extend(transcribing_hold.READ_FIELDS)
    if extra_field_paths:
        paths.extend(extra_field_paths)
    # Firestore masks must not contain both a parent and its nested fields.
    return [
        path
        for path in dict.fromkeys(paths)
        if not any(path.startswith(parent + ".") for parent in paths if parent != path)
    ]


@prepare_for_read(decrypt_func=prepare_mcp_card_for_read)
def get_mcp_conversation_cards(
    uid: str,
    limit: int,
    offset: int,
    *,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    categories: Optional[List[str]] = None,
    firestore_client: Any = None,
    extra_field_paths: Optional[Sequence[str]] = None,
    budget: Optional[ListReadBudget] = None,
    marker_timeout_limit: Optional[float] = None,
    hide_home: bool = False,
    kind: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Return the transcript-free Firestore projection used by hosted MCP lists.

    ``offset`` skips stored rows. Tombstones still match the indexed filters
    and are dropped in Python, so a full window that loses rows to them keeps
    reading after its last row in keyset order until ``limit`` visible rows,
    stream exhaustion, or the scan budget. Callers read a short result as the
    end of the list. With the WQ6 lever, billed offset skips count toward a
    hard per-call cap and an incomplete capped window raises instead of
    claiming exhaustion. Refill windows request only the missing slots.
    """
    read_cap = _bounded_read_cap(uid)
    if read_cap is not None and (limit < 1 or offset < 0 or offset + limit > read_cap):
        _require_cursor()
    client = firestore_client if firestore_client is not None else get_firestore_client()
    collection = client.collection('users').document(uid).collection(conversations_collection)
    query_spec = MCP_CONVERSATION_CARD_QUERY_SPECS[(bool(categories), start_date is not None, end_date is not None)]
    query = query_spec.build(
        collection,
        {
            'discarded': False,
            'status': 'completed',
            'categories': categories,
            'start_date': start_date,
            'end_date': end_date,
        },
        field_filter_factory=FieldFilter,
    )
    query = query.order_by('created_at', direction=firestore.Query.DESCENDING).select(
        _card_field_paths(extra_field_paths)
    )
    # Home-hidden rows are dropped in Python, so a raw Firestore offset would skip hidden and
    # visible rows alike and repeat visible cards across offset pages: count the skip in listed rows.
    skip = offset if hide_home else 0
    offset -= skip
    want = limit + skip
    window = query.limit(want).offset(offset)
    conversations: List[Dict[str, Any]] = []
    scanned = 0
    window_size = want
    try:
        while True:
            fetched = 0
            last_doc = None
            for doc, removed in _checked_cards(
                uid,
                client,
                window,
                budget,
                window_size,
                offset_reads=offset if scanned == 0 else 0,
                marker_timeout_limit=marker_timeout_limit,
            ):
                fetched += 1
                last_doc = doc
                if removed:
                    continue
                conversation = document_data_with_revision(doc)
                if conversation is None:
                    continue
                if not is_listed_card(conversation, hide_home=hide_home, kind=kind):
                    continue
                conversation['id'] = doc.id
                conversations.append(conversation)
            scanned += fetched
            if (
                read_cap is not None
                and len(conversations) < want
                and fetched == window_size
                and last_doc is not None
                and scanned >= want + MCP_CARD_PAGE_SCAN_BUDGET
            ):
                _require_cursor()
            if (
                len(conversations) >= want
                or fetched < window_size
                or last_doc is None
                or scanned >= want + MCP_CARD_PAGE_SCAN_BUDGET
            ):
                break
            last_created_at = (last_doc.to_dict() or {}).get('created_at')
            if last_created_at is None:
                # Same stop as the keyset page: no resumable position past this row.
                break
            if read_cap is not None:
                remaining = read_cap - offset - scanned
                if remaining <= 0:
                    _require_cursor()
                # Refill only missing slots, rather than discarding an entire
                # second page's surplus visible cards after paying for them.
                window_size = min(want - len(conversations), remaining)
            window = (
                query.order_by('__name__', direction=firestore.Query.DESCENDING)
                .limit(window_size)
                .start_after({'created_at': last_created_at, '__name__': collection.document(last_doc.id)})
            )
    except MarkerReadUnavailable as exc:
        if not _developer_marker_timeout(budget, exc) or not conversations or not conversations[-1].get('created_at'):
            raise
        _finish_verified_prefix(budget, exc)
    except ListReadBudgetExhausted:
        pass
    return conversations[skip:want]


@prepare_for_read(decrypt_func=prepare_mcp_card_for_read)
def get_mcp_conversation_cards_page(
    uid: str,
    limit: int,
    *,
    after: Optional[Tuple[Any, str]] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    categories: Optional[List[str]] = None,
    firestore_client: Any = None,
    extra_field_paths: Optional[Sequence[str]] = None,
    budget: Optional[ListReadBudget] = None,
    marker_timeout_limit: Optional[float] = None,
    hide_home: bool = False,
    kind: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], Optional[Tuple[Any, str]]]:
    """Keyset page ordered ``(created_at DESC, __name__ DESC)`` for MCP lists.

    Tombstones are dropped in Python, so the query walks raw windows until
    ``limit + 1`` visible rows, stream exhaustion, or the scan budget.
    ``after`` is the ``(created_at, doc id)`` position returned for the prior
    page. The second return value is the resume position for the next page —
    the last emitted row when a visible lookahead row exists (the lookahead
    itself must not be skipped), the last scanned row when the budget stopped
    the scan before the stream did, or ``None`` at the end of the stream.
    With the WQ6 lever, every window fits the remaining raw-read budget and
    requests only the visible slots still missing (including lookahead).
    """
    read_cap = _bounded_read_cap(uid)
    if read_cap is not None and (limit < 1 or limit + 1 > read_cap):
        _require_cursor()
    scan_cap = (
        min(read_cap, max(limit + 1, MCP_CARD_PAGE_SCAN_BUDGET)) if read_cap is not None else MCP_CARD_PAGE_SCAN_BUDGET
    )
    client = firestore_client if firestore_client is not None else get_firestore_client()
    collection = client.collection('users').document(uid).collection(conversations_collection)
    query_spec = MCP_CONVERSATION_CARD_QUERY_SPECS[(bool(categories), start_date is not None, end_date is not None)]
    field_paths = _card_field_paths(extra_field_paths)
    visible: List[Dict[str, Any]] = []
    visible_positions: List[Tuple[Any, str]] = []
    scanned = 0
    last_position = after
    exhausted = False
    while len(visible) < limit + 1 and scanned < scan_cap:
        window_size = min(limit + 1 - len(visible), scan_cap - scanned) if read_cap is not None else limit + 1
        query = query_spec.build(
            collection,
            {
                'discarded': False,
                'status': 'completed',
                'categories': categories,
                'start_date': start_date,
                'end_date': end_date,
            },
            field_filter_factory=FieldFilter,
        )
        query = (
            query.order_by('created_at', direction=firestore.Query.DESCENDING)
            .order_by('__name__', direction=firestore.Query.DESCENDING)
            .select(field_paths)
            .limit(window_size)
        )
        if last_position is not None:
            after_ts, after_id = last_position
            if after_ts is None:
                raise ValueError('conversation keyset timestamp is invalid')
            if not isinstance(after_id, str) or not after_id.strip() or '/' in after_id:
                raise ValueError('conversation keyset doc id is invalid')
            query = query.start_after({'created_at': after_ts, '__name__': collection.document(after_id)})
        fetched = 0
        try:
            for doc, removed in _checked_cards(
                uid, client, query, budget, window_size, marker_timeout_limit=marker_timeout_limit
            ):
                fetched += 1
                scanned += 1
                raw = doc.to_dict() or {}
                doc_created_at = raw.get('created_at')
                if doc_created_at is None:
                    # A tombstoned row with no created_at can't seed a resumable
                    # keyset position (the next start_after would carry a None
                    # timestamp and raise above). Stop the scan here instead of
                    # handing back a cursor the following page would reject.
                    exhausted = True
                    break
                last_position = (doc_created_at, doc.id)
                if removed:
                    continue
                conversation = document_data_with_revision(doc)
                if conversation is None:
                    continue
                if not is_listed_card(conversation, hide_home=hide_home, kind=kind):
                    continue
                conversation['id'] = doc.id
                visible.append(conversation)
                visible_positions.append(last_position)
        except MarkerReadUnavailable as exc:
            if not _developer_marker_timeout(budget, exc) or not visible or last_position == after:
                raise
            _finish_verified_prefix(budget, exc)
            break
        except ListReadBudgetExhausted:
            break
        if exhausted:
            break
        if fetched < window_size:
            exhausted = True
            break
    page = visible[:limit]
    if len(visible) > limit:
        resume = visible_positions[limit - 1]
    elif not exhausted and last_position is not None:
        resume = last_position
    else:
        resume = None
    return page, resume


@prepare_for_read(decrypt_func=prepare_mcp_card_for_read)
def get_mcp_conversation_ingest_page(
    uid: str,
    limit: int,
    *,
    ingested_since: datetime,
    query_started: datetime,
    after: Optional[Tuple[datetime, str]] = None,
    pin: Optional[datetime] = None,
    budget: Optional[ListReadBudget] = None,
    firestore_client: Any = None,
    hide_home: bool = False,
    kind: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], Optional[Tuple[datetime, str]], Optional[datetime], bool, List[str]]:
    """Scan one ascending raw window, keeping the position past filtered rows.

    Returns ``(rows, position, pin, has_more, pending_ids)``. ``pin`` is the earliest arrival of
    an unfinished card that is still active (see ``MCP_INGEST_ACTIVE_WINDOW``); the caller keeps
    its watermark at or before it so the card is redelivered once it completes. ``pending_ids``
    names unfinished cards this scan passed that are stale and do not hold the watermark.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    collection = client.collection('users').document(uid).collection(conversations_collection)
    query = MCP_CONVERSATION_INGEST_QUERY.build(
        collection, {'ingested_since': ingested_since}, field_filter_factory=FieldFilter
    )
    query = (
        query.order_by('arrival_at')
        .order_by('__name__')
        .select(_card_field_paths(None))
        .limit(MCP_CARD_PAGE_SCAN_BUDGET)
    )
    if after is not None:
        query = query.start_after(BookmarkDict(arrival_at=after[0], __name__=collection.document(after[1])))

    rows = []
    pending: List[str] = []
    position = after
    earliest_pin = query_started - MCP_INGEST_MAX_PIN_AGE
    active_since = query_started - MCP_INGEST_ACTIVE_WINDOW
    scanned = 0
    try:
        for doc, removed in _checked_cards(
            uid, client, query, budget, MCP_CARD_PAGE_SCAN_BUDGET, batch_size=min(limit, 100)
        ):
            scanned += 1
            row = document_data_with_revision(doc)
            arrival = row.get('arrival_at') if row is not None else None
            if row is None or not isinstance(arrival, datetime) or arrival.tzinfo is None:
                continue
            if not removed and not row.get('deleted') and not row.get('discarded'):
                status = row.get('status')
                if status in _IN_FLIGHT_STATUSES:
                    written = row.get('updated_at')
                    alive = arrival >= active_since or (isinstance(written, datetime) and written >= active_since)
                    if alive and arrival >= earliest_pin:
                        pin = arrival if pin is None else min(pin, arrival)
                    elif is_listed_card(row, hide_home=hide_home, kind=kind):
                        # Only cards a product read would show; hidden rows (merge sources,
                        # dream duplicates, bridge-pending captures) are never named.
                        if len(pending) == MCP_INGEST_PENDING_IDS_MAX:
                            # Never drop a stale card: end the page before it so the next page names it.
                            return rows, position, pin, True, pending
                        pending.append(doc.id)
                if status == 'completed' and is_listed_card(row, hide_home=hide_home, kind=kind):
                    if len(rows) == limit:
                        return rows, position, pin, True, pending
                    row['id'] = doc.id
                    rows.append(row)
            position = (arrival, doc.id)
    except ListReadBudgetExhausted:
        return rows, position, pin, True, pending
    return rows, position, pin, scanned == MCP_CARD_PAGE_SCAN_BUDGET, pending

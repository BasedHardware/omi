"""Bounded, owner/query-bound pages of authoritative saved transcripts.

No derived index or offset is required. Invisible records still advance the
bookmark, so a page of tombstones cannot hide the rest of a user's history.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
import logging
from typing import Any

from google.api_core.exceptions import DeadlineExceeded
from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database import transcript_multipart
from database._client import get_firestore_client
from database.conversation_markers import ConversationMarkersUnavailable, deleted_ids
from database.conversations import document_data_with_revision, is_visible_conversation, prepare_conversation_for_read
from utils.conversation_page_cursor import BookmarkDict, decode_cursor, encode_cursor, query_scope
from utils.conversations import media_disclosure
from utils.observability.fallback import record_fallback
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted, budgeted_stream_list

logger = logging.getLogger(__name__)
# The search contract allows 50 document reads, including markers, plus at most one first-row manifest.
TRANSCRIPT_PAGE_SIZE = 25


class InvalidTranscriptCursor(ValueError):
    """A bad bookmark must never silently restart or widen a transcript search."""


class TranscriptReadStop(StrEnum):
    TIMEOUT = 'timeout'
    DOCUMENT_LIMIT = 'document_limit'
    READ_ERROR = 'read_error'


def transcript_read_stop(error: Exception) -> TranscriptReadStop:
    """Keep only a bounded reason, including when the marker check wrapped a budget error."""
    cause = error.__cause__ if isinstance(error, ConversationMarkersUnavailable) else error
    if isinstance(cause, ListReadBudgetExhausted):
        if cause.reason == 'deadline':
            return TranscriptReadStop.TIMEOUT
        if cause.reason in ('documents', 'scan_cap'):
            return TranscriptReadStop.DOCUMENT_LIMIT
    if isinstance(cause, (DeadlineExceeded, TimeoutError)):
        return TranscriptReadStop.TIMEOUT
    return TranscriptReadStop.READ_ERROR


@dataclass(frozen=True)
class TranscriptScanRow:
    conversation: dict[str, Any] | None
    cursor: str
    unreadable: bool = False


@dataclass(frozen=True)
class TranscriptScanPage:
    rows: list[TranscriptScanRow]
    exhausted: bool
    unreadable: int = 0
    stop: TranscriptReadStop | None = None


def transcript_bookmark(cursor: str, scope: str) -> BookmarkDict:
    try:
        stamp, doc_id = decode_cursor(cursor, scope)
    except ValueError as error:
        raise InvalidTranscriptCursor('invalid transcript cursor') from error
    return BookmarkDict({'created_at': stamp, '__name__': doc_id})


def transcript_scope(uid: str, query: str, start_date: datetime | None, end_date: datetime | None) -> str:
    return query_scope(dict(surface='transcript-search-v1', uid=uid, query=query, start=start_date, end=end_date))


@transcript_multipart.bounded_read_attempt
def read_transcript_search_page(
    uid: str,
    query: str,
    *,
    cursor: str | None = None,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    not_before: datetime | None = None,
    budget: ListReadBudget,
    firestore_client: Any = None,
    owner_view: bool = False,
) -> TranscriptScanPage:
    """Reserve half the read budget for visibility checks; signing is independent of rollout levers.

    ``not_before`` narrows what the caller may read. It moves with the clock, so the cursor is not bound to it.
    """
    scope = transcript_scope(uid, query, start_date, end_date)
    bookmark = transcript_bookmark(cursor, scope) if cursor is not None else None
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations')
    if not_before is not None and (start_date is None or start_date < not_before):
        start_date = not_before
    if start_date is not None:
        ref = ref.where(filter=FieldFilter('created_at', '>=', start_date))
    if end_date is not None:
        ref = ref.where(filter=FieldFilter('created_at', '<=', end_date))
    ref = ref.order_by('created_at', direction=firestore.Query.DESCENDING).order_by(
        '__name__', direction=firestore.Query.DESCENDING
    )
    if bookmark is not None:
        ref = ref.start_after(bookmark)
    rows: list[TranscriptScanRow] = []
    ordinary_limit = budget.max_documents
    first_cursor = None
    exhausted = False
    stop = None
    batch: list[TranscriptScanRow] = []
    try:
        while len(rows) < TRANSCRIPT_PAGE_SIZE:
            size = TRANSCRIPT_PAGE_SIZE
            if owner_view:
                # Let the first card use the whole allowance, including any merged recordings.
                size = min(4 if rows else 1, TRANSCRIPT_PAGE_SIZE - len(rows), budget.remaining_documents)
                if not size:
                    raise ListReadBudgetExhausted('documents')
            batch = []
            # Charge the whole query, even if a later manifest needs its own page.
            docs = budgeted_stream_list(ref.limit(size), budget)
            for doc in docs:
                raw = document_data_with_revision(doc) or {}
                token = encode_cursor(raw['created_at'], doc.id, scope)
                if first_cursor is None:
                    first_cursor = token
                conversation = None
                unreadable = False
                # Each chat row still owes one deletion-marker read. The owner path checks its own below.
                markers = 0 if owner_view else sum(1 for entry in batch if entry.conversation) + 1
                if is_visible_conversation(raw) and not raw.get('is_locked') and not raw.get('processing_deferred'):
                    try:
                        segments = raw.get('transcript_segments')
                        if transcript_multipart.is_multipart(segments):
                            count = len(transcript_multipart.Manifest.parse(segments).parts)
                            if not rows and not batch:
                                # One validated manifest, at most MAX_PARTS children. Keep the
                                # ordinary allowance for corrections, sources and visibility.
                                budget.set_document_limit(ordinary_limit + count)
                            elif count + len(batch) + 1 > budget.remaining_documents:
                                # Leave the earlier cards' markers payable. Resume before this row.
                                stop = TranscriptReadStop.DOCUMENT_LIMIT
                                break
                        # Once chat has a row to return, keep time as well as reads for its marker.
                        with budget.reserve_time(1 if batch and not owner_view else 0), budget.reserve_documents(
                            markers
                        ):
                            conversation = prepare_conversation_for_read(
                                {**raw, 'id': doc.id}, uid, firestore_client=client, read_budget=budget
                            )
                            unreadable = conversation is None
                            budget.check()
                    except ListReadBudgetExhausted as error:
                        if owner_view or not batch:
                            raise
                        # Keep the rows already read. Resume before this one.
                        stop = transcript_read_stop(error)
                        break
                    except Exception as error:
                        unreadable = True
                        if transcript_read_stop(error) is TranscriptReadStop.TIMEOUT:
                            stop = TranscriptReadStop.TIMEOUT
                        logger.warning('transcript search could not decode a record (%s)', type(error).__name__)
                batch.append(TranscriptScanRow(conversation, token, unreadable))
                bookmark = BookmarkDict({'created_at': raw['created_at'], '__name__': doc.id})
            if owner_view:
                # Only publish a cursor after the card, its sources and neighboring claims were checked.
                candidates = [entry.conversation for entry in batch if entry.conversation]
                visible = media_disclosure.visible_cards(uid, candidates, owner=True, budget=budget)
                budget.check()
                cards = {row['id']: row for row in visible}
                rows.extend(
                    TranscriptScanRow(cards.get((entry.conversation or {}).get('id')), entry.cursor, entry.unreadable)
                    for entry in batch
                )
                if budget.docs_scanned < ordinary_limit:
                    budget.set_document_limit(ordinary_limit)
            else:
                rows.extend(batch)
            exhausted = len(batch) == len(docs) < size
            if not owner_view or len(batch) < size or budget.docs_scanned >= ordinary_limit:
                break
            ref = ref.start_after(bookmark)
    except (ListReadBudgetExhausted, ConversationMarkersUnavailable) as exc:
        cause = exc.__cause__ if isinstance(exc, ConversationMarkersUnavailable) else exc
        if not isinstance(cause, ListReadBudgetExhausted):
            raise
        stop = transcript_read_stop(cause)
        if not rows and first_cursor and cause.reason == 'documents':
            # A first card whose sources alone exceed the cap cannot succeed on retry.
            # Withhold the whole card. A deadline, in contrast, is retryable.
            rows.append(TranscriptScanRow(None, first_cursor, unreadable=True))
        record_fallback(
            component='firestore_read',
            from_mode='transcript_search',
            to_mode='partial_page',
            reason='capacity_full',
            outcome='degraded',
            log=logger,
        )
    unreadable_count = sum(entry.unreadable for entry in rows)
    if owner_view:
        return TranscriptScanPage(rows, exhausted=exhausted, unreadable=unreadable_count, stop=stop)
    # Keep the bookmark for every examined row, including a truncated prefix.
    removed = deleted_ids(
        uid, [entry.conversation['id'] for entry in rows if entry.conversation], client=client, budget=budget
    )
    for index, entry in enumerate(rows):
        if entry.conversation and entry.conversation['id'] in removed:
            rows[index] = TranscriptScanRow(None, entry.cursor)
    return TranscriptScanPage(rows, exhausted=exhausted, unreadable=unreadable_count, stop=stop)

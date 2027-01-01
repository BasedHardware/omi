"""Bounded, owner/query-bound pages of authoritative saved transcripts.

No derived index or offset is required. Invisible records still advance the
bookmark, so a page of tombstones cannot hide the rest of a user's history.
"""

from dataclasses import dataclass
from datetime import datetime
import logging
from typing import Any

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database import transcript_multipart
from database._client import get_firestore_client
from database.conversation_markers import ConversationMarkersUnavailable
from database.conversations import document_data_with_revision, is_visible_conversation, prepare_conversation_for_read
from utils.conversation_page_cursor import BookmarkDict, decode_cursor, encode_cursor, query_scope
from utils.conversations import search_disclosure
from utils.observability.fallback import record_fallback
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted, budgeted_stream_list

logger = logging.getLogger(__name__)
# The search contract allows 50 document reads, including markers, plus at most one first-row manifest.
TRANSCRIPT_PAGE_SIZE = 25


class InvalidTranscriptCursor(ValueError):
    """A bad bookmark must never silently restart or widen a transcript search."""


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


def _claim_ids(row):
    claims = row.get('claims')
    if isinstance(claims, list):
        for claim in claims:
            if isinstance(claim, dict) and isinstance(key := claim.get('conversation_id'), str):
                yield key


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
    scope = query_scope(dict(surface='transcript-search-v1', uid=uid, query=query, start=start_date, end=end_date))
    bookmark = None
    if cursor is not None:
        try:
            stamp, doc_id = decode_cursor(cursor, scope)
        except ValueError as error:
            raise InvalidTranscriptCursor('invalid transcript cursor') from error
        bookmark = BookmarkDict({'created_at': stamp, '__name__': doc_id})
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
    recordings = {}
    exhausted = False
    batch: list[TranscriptScanRow] = []
    try:
        while len(rows) < TRANSCRIPT_PAGE_SIZE:
            # Let the first card use the whole allowance, including any merged recordings.
            size = min(TRANSCRIPT_PAGE_SIZE - len(rows), budget.remaining_documents // 2) if rows else 1
            if not size:
                raise ListReadBudgetExhausted('documents')
            batch = []
            # Charge the whole query, even if a later manifest needs its own page.
            docs = budgeted_stream_list(ref.limit(size), budget)
            snapshots = [(doc, document_data_with_revision(doc) or {}) for doc in docs]
            # Source rows in this query only owe their markers. Unlisted ones
            # still need both reads. Keep a payable prefix of the larger batch.
            for doc, raw in snapshots:
                if raw.get('recording') is True:
                    recordings[doc.id] = {**raw, 'updated_at': getattr(doc, 'update_time', None)}
            sources: set[str] = set()
            markers: set[str] = set()
            for doc, raw in snapshots:
                token = encode_cursor(raw['created_at'], doc.id, scope)
                if first_cursor is None:
                    first_cursor = token
                conversation = None
                unreadable = False
                if is_visible_conversation(raw) and not raw.get('is_locked') and not raw.get('processing_deferred'):
                    ids = raw.get('v3_recording_ids')
                    if isinstance(ids, list):
                        for rid in ids:
                            if isinstance(rid, str) and rid not in sources:
                                sources.add(rid)
                                if rid in recordings:
                                    markers.update(_claim_ids(recordings[rid]))
                    markers.add(doc.id)
                    markers.update(_claim_ids(raw))
                    # A sibling claim needs a marker even if its card is on another page.
                    cost = len(markers | sources) + 2 * len(sources - recordings.keys())
                    if batch and cost > budget.remaining_documents:
                        break
                    try:
                        segments = raw.get('transcript_segments')
                        if transcript_multipart.is_multipart(segments):
                            count = len(transcript_multipart.Manifest.parse(segments).parts)
                            if not rows and not batch:
                                # One validated manifest, at most MAX_PARTS children. Keep the
                                # ordinary allowance for corrections, sources and visibility.
                                budget.set_document_limit(ordinary_limit + count)
                            elif count + cost > budget.remaining_documents:
                                # Leave the earlier cards' markers payable. Resume before this row.
                                break
                        raw['id'] = doc.id
                        with budget.reserve_time(1 if rows and not owner_view else 0):
                            conversation = prepare_conversation_for_read(
                                raw, uid, firestore_client=client, read_budget=budget
                            )
                            unreadable = conversation is None
                            budget.check()
                    except ListReadBudgetExhausted:
                        raise
                    except Exception as error:
                        unreadable = True
                        logger.warning('transcript search could not decode a record (%s)', type(error).__name__)
                batch.append(TranscriptScanRow(conversation, token, unreadable))
                bookmark = BookmarkDict({'created_at': raw['created_at'], '__name__': doc.id})
            # Both callers are owners. Only advance past a batch after checking all its sources.
            candidates = [entry.conversation for entry in batch if entry.conversation]
            incomplete: set[str] = set()
            visible = search_disclosure.cards(
                uid,
                candidates,
                budget=budget,
                firestore_client=client,
                checked=False,
                listed_sources=recordings or None,
                unreadable=incomplete,
            )
            budget.check()
            cards = {row['id']: row for row in visible}
            rows.extend(
                TranscriptScanRow(
                    cards.get((entry.conversation or {}).get('id')),
                    entry.cursor,
                    entry.unreadable or (entry.conversation or {}).get('id') in incomplete,
                )
                for entry in batch
            )
            if budget.docs_scanned < ordinary_limit:
                budget.set_document_limit(ordinary_limit)
            exhausted = len(batch) == len(docs) < size
            if len(batch) < size or budget.docs_scanned >= ordinary_limit:
                break
            ref = ref.start_after(bookmark)
    except (ListReadBudgetExhausted, ConversationMarkersUnavailable) as exc:
        cause = exc.__cause__ if isinstance(exc, ConversationMarkersUnavailable) else exc
        if not isinstance(cause, ListReadBudgetExhausted):
            raise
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
    return TranscriptScanPage(rows, exhausted=exhausted, unreadable=unreadable_count)

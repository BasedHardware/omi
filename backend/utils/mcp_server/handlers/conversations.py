"""Conversation tool handlers for the hosted MCP server."""

import json
import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from typing import Any, Callable, Dict, Iterator, List, Literal, Optional, cast

from fastapi import HTTPException
from google.api_core.exceptions import DeadlineExceeded, FailedPrecondition

from config.lexical_recall import lexical_recall_enabled
from config.llm_spend import pinecone_enabled
from database import conversation_markers, transcript_multipart
import database.conversations as conversations_db
import database.mcp_conversation_pages as mcp_conversation_pages
from database.mcp_read_queries import MCP_DELETION_RULE_FIELD_PATHS
import database.vector_db as vector_db
from models.conversation_enums import CategoryEnum
from utils.conversations.mcp_transcript_search import (
    attach_match_snippets_to_conversations,
    resolve_mcp_conversation_search_ids,
)
from utils.conversations.search import keyword_search_conversation_ids, conversation_matches_date_range
from utils.observability import transcript_omissions
from utils.observability.fallback import record_fallback
from utils.conversations.render import redact_conversation_for_list
from utils.conversations.list_rows import has_transcript_list, readable_list_transcript
from utils.conversations import history_gate, media_disclosure, search_disclosure, home_titles
from utils.external_read_contract import utc_window
from utils.memory.product_authorization import ProductAuthorizationContext
from utils.mcp_dates import local_date_window, localize_timestamps, resolve_timezone
from utils.mcp_memories import parse_mcp_int, parse_mcp_bool
from utils.mcp_server.constants import (
    MCP_CONVERSATION_BATCH_MAX_IDS,
    MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS,
    MCP_CONVERSATION_ID_MAX_BYTES,
    MCP_CONVERSATION_FETCH_DEFAULT_MAX_CHARS,
    conversation_fetch_default_max_segments,
    MCP_CONVERSATION_FETCH_MAX_CHARS,
    MCP_CONVERSATION_FETCH_MAX_SEGMENTS,
    MCP_CONVERSATION_LIST_MAX_LIMIT,
    MCP_CONVERSATION_SEARCH_SNIPPET_CHARS,
)
from utils.mcp_server.cursors import (
    conversation_keyset_position,
    decode_cursor,
    encode_cursor,
    offset_position,
    serialize_timestamp,
)
from utils.mcp_server import search_timing, search_views
from utils.mcp_server.errors import ToolExecutionError, raise_conversation_index_error
from utils.mcp_server.detail_cursors import decode_detail_cursor, encode_detail_cursor, open_mcp_cursor, seal_mcp_cursor
from utils.mcp_server.helpers import (
    CONVERSATION_KINDS,
    transcript_page,
    conversation_card,
    public_transcript_timing,
    select_card_fields,
)
from utils.mcp_server.payloads import admitted_prefix_count, tool_response_serialized_chars
from utils.mcp_server import detail_views, list_failures
from utils.other.list_budget import (
    LIST_READ_DEFAULT_BUDGET_SECONDS,
    LIST_READ_DEFAULT_MAX_DOCUMENTS,
    ListReadBudget,
    ListReadBudgetExhausted,
)
from utils.retrieval.lexical_recall import conversation_missing_words, spoken_phrase

logger = logging.getLogger(__name__)
_MCP_KEYWORD_BUDGET_SECONDS = 5.0

# Reads one page may spend to replace cards it had to hide.
MAX_PAGE_READS = 5
_CUT_REVISION = 'cut:'


def _utc_search_window(start_dt: Any, end_dt: Any) -> tuple:
    try:
        return utc_window(start_dt, end_dt)
    except HTTPException as exc:
        raise ToolExecutionError(str(exc.detail), code=-32602) from exc


@contextmanager
def _retry_if_unreadable() -> Iterator[None]:
    try:
        yield
    except (
        transcript_multipart.MultipartReadExpired,
        conversation_markers.ConversationMarkersUnavailable,
        media_disclosure.CardUnreadable,
    ) as exc:
        raise ToolExecutionError(
            'Conversation list temporarily unavailable. Retry shortly.', code=-32009, http_status=503
        ) from exc


def _visible_cards(
    uid: str,
    rows: List[Dict[str, Any]],
    *,
    listed: bool = False,
    for_search: bool = False,
    budget: Optional[ListReadBudget] = None,
    extra_field_paths: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """Apply the rule of the conversation page in the app, for its owner. ``listed`` rows were read without lines."""
    # Paging state of a read, not content: a cut card keeps it.
    paging = {r.get('id'): {k: v for k, v in r.items() if k == 'arrival_at' or k.startswith('_mcp_')} for r in rows}

    def load(ids: List[str]) -> List[Dict[str, Any]]:
        with transcript_multipart.use_document_budget(budget):
            full = conversations_db.get_mcp_conversations_by_id(
                uid, ids, include_transcript=True, budget=budget, extra_field_paths=extra_field_paths
            )
            if for_search and any(
                not row.get('is_locked') and not isinstance(row.get('transcript_segments'), list) for row in full
            ):
                raise media_disclosure.CardUnreadable
            return full

    # Standalone tool reads by id have no surrounding page to handle exhaustion.
    standalone = budget is None
    if standalone:
        budget = ListReadBudget.for_request(None, route='mcp_conversation_detail', owner_uid=uid)
    try:
        with _retry_if_unreadable(), search_timing.step('privacy_disclosure'):
            cards = media_disclosure.visible_cards(
                uid,
                rows,
                owner=True,
                load=load if listed else None,
                budget=budget,
                allow_claimed_sources=True,
                for_search=for_search,
                keep_cut_notes=False,
            )
            if for_search:
                cards = [search_disclosure.evidence(card) for card in cards]
    except ListReadBudgetExhausted as exc:
        if not standalone:
            raise
        raise ToolExecutionError('Conversation temporarily unavailable.', code=-32009, http_status=503) from exc
    for card in cards:
        card.update(paging[card['id']])
        if isinstance(card, media_disclosure.IntervalView) and card.get('transcript_segments'):
            # A page of the lines that are left does not follow one of all lines.
            card['_mcp_multipart_revision'] = _CUT_REVISION + _lines_digest(card['transcript_segments'])
        external = card.get('external_data')
        if isinstance(external, dict) and 'merge_metadata' in external:
            card['external_data'] = {k: v for k, v in external.items() if k != 'merge_metadata'}
        for key in (*MCP_DELETION_RULE_FIELD_PATHS, *(['transcript_segments'] if listed else [])):
            card.pop(key, None)
    return cards


def _lines_digest(lines: List[Dict[str, Any]]) -> str:
    return sha256(json.dumps(lines, sort_keys=True, default=str).encode()).hexdigest()[:32]


@dataclass
class _ListVerification:
    """Isolate one unreadable card in a tool page without retrying an entire outage per row."""

    budget: ListReadBudget
    failure: Optional[ToolExecutionError] = None
    splits: int = (MCP_CONVERSATION_LIST_MAX_LIMIT - 1).bit_length()

    def read(self, rows, verify):
        self.budget.check()
        try:
            return verify(rows)
        except ToolExecutionError as exc:
            if exc.http_status != 503:
                raise
            self.budget.check()
            if len(rows) <= 1 or not self.splits:
                self.failure = exc
                return []
            self.splits -= 1
        middle = len(rows) // 2
        return self.read(rows[:middle], verify) + self.read(rows[middle:], verify)


def conversation_cards_page_core(
    uid: str,
    *,
    limit: int,
    offset: int = 0,
    cursor_token: Optional[str] = None,
    start_dt: Optional[Any] = None,
    end_dt: Optional[Any] = None,
    categories: Optional[List[str]] = None,
    cursor_kind: str,
    verification: Optional[_ListVerification] = None,
    extra_field_paths: Optional[List[str]] = None,
    budget: Optional[ListReadBudget] = None,
    marker_timeout_limit: Optional[float] = None,
    hide_home: bool = False,
    kind: Optional[str] = None,
) -> tuple[List[Dict[str, Any]], Optional[str]]:
    """Shared card page for the MCP ``get_conversations`` tool and REST list.

    ``cursor_kind`` binds the opaque cursor to the calling surface (tool name
    or REST route) so tokens minted on one surface cannot resume the other.
    Returns ``(card dicts, next_cursor)``; the cursor is opaque and carries
    the validated filter fingerprint.
    """
    start_dt, end_dt = _utc_search_window(start_dt, end_dt)
    valid_categories = list(categories or [])
    filters = _card_page_filters(start_dt, end_dt, valid_categories, hide_home=hide_home, kind=kind)
    after = None
    if cursor_token is not None:
        if offset != 0:
            raise ToolExecutionError("cursor and offset are mutually exclusive.", code=-32602)
        position = decode_cursor(cursor_token, kind=cursor_kind, uid=uid, filters=filters)
        if cursor_kind == 'rest_get_conversations' and 'offset' in position:
            offset = offset_position(position)
        else:
            after = conversation_keyset_position(position)

    marker_timeout_options = {'marker_timeout_limit': marker_timeout_limit} if marker_timeout_limit is not None else {}
    options: Dict[str, Any] = {
        'start_date': start_dt,
        'end_date': end_dt,
        'categories': valid_categories,
        'extra_field_paths': extra_field_paths,
        **({'budget': budget} if budget is not None else {}),
        **marker_timeout_options,
        **_listing_options(hide_home, kind),
    }

    def read(count: int, position: Any) -> tuple[List[Dict[str, Any]], Any]:
        if offset == 0 or position is not None:
            return mcp_conversation_pages.get_mcp_conversation_cards_page(uid, count, after=position, **options)
        fetched = mcp_conversation_pages.get_mcp_conversation_cards(uid, count + 1, offset, **options)
        rows = fetched[:count]
        more = rows and (len(fetched) > count or (budget is not None and budget.truncated))
        return rows, (rows[-1].get('created_at'), rows[-1].get('id')) if more else None

    page: List[Dict[str, Any]] = []
    resume = after
    verification_budget = budget or ListReadBudget.for_request(None, route=cursor_kind, owner_uid=uid)

    def verify(batch):
        return _visible_cards(uid, batch, listed=True, budget=verification_budget, extra_field_paths=extra_field_paths)

    try:
        for _ in range(MAX_PAGE_READS):
            with _retry_if_unreadable():
                rows, resume = read(limit - len(page), resume)
            cards = verification.read(rows, verify) if verification else verify(rows)
            page += cards
            if verification and verification.failure:
                break
            # A caller may take a short page for the last one, so fill the places of hidden cards.
            if len(cards) == len(rows) or resume is None or (budget is not None and budget.truncated):
                break
    except FailedPrecondition as e:
        raise_conversation_index_error(e)

    next_cursor = None
    if budget is not None and budget.truncated and resume == after:
        if cursor_token is not None:
            next_cursor = cursor_token
        elif cursor_kind == 'rest_get_conversations':
            next_cursor = rest_conversation_retry_cursor(uid, offset, start_dt, end_dt, valid_categories)
    elif resume is not None:
        next_cursor = encode_cursor(
            kind=cursor_kind,
            uid=uid,
            position={"ts": serialize_timestamp(resume[0]), "id": resume[1]},
            filters=filters,
        )
    return history_gate.apply(uid, [home_titles.placeholder_title_wire(row) for row in page]), next_cursor


def _card_page_filters(
    start_dt: Any, end_dt: Any, categories: List[str], *, hide_home: bool = False, kind: Optional[str] = None
) -> Dict[str, Any]:
    """The filter fingerprint a conversation list cursor is bound to (UTC window).

    The Home and kind filters join it only when set, so REST cursors keep their fingerprint.
    """
    return {
        "categories": sorted(categories),
        "start": start_dt.isoformat() if start_dt else None,
        "end": end_dt.isoformat() if end_dt else None,
        **({"shown_only": True} if hide_home else {}),
        **({"kind": kind} if kind is not None else {}),
    }


def _listing_options(hide_home: bool, kind: Optional[str]) -> Dict[str, Any]:
    # Passed only when set, so readers (and fakes) that predate the filters keep their signature.
    return {**({'hide_home': True} if hide_home else {}), **({'kind': kind} if kind is not None else {})}


def conversation_list_cursor_after(
    uid: str,
    row: Dict[str, Any],
    *,
    cursor_kind: str,
    start_dt: Optional[Any] = None,
    end_dt: Optional[Any] = None,
    categories: Optional[List[str]] = None,
    hide_home: bool = False,
    kind: Optional[str] = None,
) -> Optional[str]:
    """A list cursor that resumes right after ``row`` with the same filters.

    Used when a result stops before the end of its card page because of the
    response budget: the next call starts at the first card that was not returned.
    """
    if row.get("created_at") is None or row.get("id") is None:
        return None
    start_dt, end_dt = _utc_search_window(start_dt, end_dt)
    return encode_cursor(
        kind=cursor_kind,
        uid=uid,
        position={"ts": serialize_timestamp(row["created_at"]), "id": row["id"]},
        filters=_card_page_filters(start_dt, end_dt, list(categories or []), hide_home=hide_home, kind=kind),
    )


def rest_conversation_retry_cursor(uid: str, offset: int, start_dt: Any, end_dt: Any, categories: List[str]) -> str:
    start_dt, end_dt = _utc_search_window(start_dt, end_dt)
    return encode_cursor(
        kind='rest_get_conversations',
        uid=uid,
        position={'offset': offset},
        filters=_card_page_filters(start_dt, end_dt, categories),
    )


def _read_conversations_by_id(uid: str, ids: List[str], **options: Any) -> List[Dict[str, Any]]:
    try:
        for_search = options.pop('for_search', False)
        rows = conversations_db.get_mcp_conversations_by_id(uid, ids, **options)
    except (transcript_multipart.MultipartReadExpired, conversation_markers.ConversationMarkersUnavailable) as exc:
        raise ToolExecutionError(
            'Transcript revision is temporarily unavailable.', code=-32603, http_status=503
        ) from exc
    cards = _visible_cards(
        uid,
        rows,
        listed=not options['include_transcript'],
        for_search=for_search,
        budget=options.get('budget'),
        extra_field_paths=options.get('extra_field_paths'),
    )
    return history_gate.apply(uid, cards)


class CardTranscripts:
    """Transcript documents for a page of list cards, read in small batches as cards are admitted.

    A transcript page usually admits only the first few cards of a card page (the response
    budget fills), so reading ahead in chunks keeps document reads close to the cards returned
    instead of the whole page. Rows missing from a batch read are cached as absent.
    """

    def __init__(
        self,
        uid: str,
        cards: List[Dict[str, Any]],
        chunk: int,
        on_batch: Optional[Callable[[List[Dict[str, Any]]], None]] = None,
        budget: Optional[ListReadBudget] = None,
        extra_field_paths: Optional[List[str]] = None,
        verification: Optional[_ListVerification] = None,
        site: transcript_omissions.Site = 'mcp_list',
    ):
        self._site: transcript_omissions.Site = site
        self._verification = verification
        self._extra_field_paths = extra_field_paths
        self._uid = uid
        self._on_batch = on_batch
        self._budget = budget
        self._ids = [str(card.get("id")) for card in cards]
        self._chunk = max(1, chunk)
        self._rows: Dict[str, Optional[Dict[str, Any]]] = {}

    def get(self, index: int) -> Optional[Dict[str, Any]]:
        cid = self._ids[index]
        if cid not in self._rows:
            batch = [i for i in self._ids[index : index + self._chunk] if i not in self._rows]
            if self._budget is not None:
                self._budget.check()
                # Hydration reads each conversation and rechecks its deletion
                # marker. Leave the rest for the cursor after the last full row.
                batch = batch[: self._budget.remaining_documents // 2]
                if not batch:
                    self._budget.mark_exhausted('documents')
                    raise ListReadBudgetExhausted('documents')
            budget_options: Dict[str, Any] = {'budget': self._budget} if self._budget is not None else {}
            if self._extra_field_paths:
                budget_options['extra_field_paths'] = self._extra_field_paths

            def hydrate(ids):
                return _read_conversations_by_id(
                    self._uid,
                    ids,
                    include_transcript=True,
                    include_discarded=False,
                    **budget_options,
                )

            with transcript_multipart.use_document_budget(self._budget):
                rows = self._verification.read(batch, hydrate) if self._verification else hydrate(batch)
            found = {
                str(row.get("id")): home_titles.placeholder_title_wire(row)
                for row in rows
                if readable_list_transcript(row, self._site)
            }
            if self._on_batch is not None and found:
                self._on_batch(list(found.values()))
            if self._budget is not None:
                self._budget.check()
            for i in batch:
                self._rows[i] = found.get(i)
        row = self._rows[cid]
        if row is not None and not row.get('is_locked'):
            require_available_transcript(row)
        return row


def is_safe_conversation_id(raw_id: Any) -> bool:
    """Reject ids Firestore itself refuses — ``.``, ``..``, ``__*__``
    reserved ids and any ``/`` — before they reach a document read."""
    return (
        isinstance(raw_id, str)
        and bool(raw_id)
        and len(raw_id.encode("utf-8")) <= MCP_CONVERSATION_ID_MAX_BYTES
        and "/" not in raw_id
        and raw_id not in {".", ".."}
        and not (raw_id.startswith("__") and raw_id.endswith("__"))
    )


def fetch_conversation_for_detail(
    uid: str,
    conversation_id: Any,
    *,
    extra_field_paths: Optional[List[str]] = None,
    expected_transcript_revision: Optional[str] = None,
    budget: Optional[ListReadBudget] = None,
    for_search: bool = False,
) -> Optional[Dict[str, Any]]:
    """Shared bounded detail read (card+transcript projection, no photos)."""
    if not is_safe_conversation_id(conversation_id):
        return None
    revision_options: Dict[str, Any] = (
        {'expected_transcript_revision': expected_transcript_revision}
        if expected_transcript_revision is not None
        else {}
    )
    budget_options: Dict[str, Any] = {'budget': budget} if budget is not None else {}
    with transcript_multipart.use_document_budget(budget):
        conversations = _read_conversations_by_id(
            uid,
            [str(conversation_id)],
            include_transcript=True,
            include_discarded=False,
            extra_field_paths=extra_field_paths,
            for_search=for_search,
            **revision_options,
            **budget_options,
        )
    return home_titles.placeholder_title_wire(conversations[0]) if conversations else None


def require_available_transcript(conversation: Dict[str, Any]) -> None:
    deadline = conversation.get('_mcp_multipart_read_deadline')
    if (
        conversation.get('_mcp_transcript_unavailable')
        or (deadline is not None and deadline.expired())
        or not has_transcript_list(conversation)
    ):
        raise ToolExecutionError('Transcript revision is temporarily unavailable.', code=-32603, http_status=503)


def get_conversations(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    deadline = time.monotonic() + LIST_READ_DEFAULT_BUDGET_SECONDS
    try:
        limit = parse_mcp_int(
            arguments.get("limit"),
            "limit",
            default=20,
            minimum=1,
            maximum=MCP_CONVERSATION_LIST_MAX_LIMIT,
        )
        offset = parse_mcp_int(arguments.get("offset"), "offset", default=0, minimum=0, maximum=100000)
    except ValueError as e:
        raise ToolExecutionError(str(e), code=-32602)

    # A listed offset can require reading both the skipped cards and their
    # markers. Keep the released offset range under the same wall deadline.
    budget = ListReadBudget(deadline_monotonic=deadline, max_documents=LIST_READ_DEFAULT_MAX_DOCUMENTS + 2 * offset)
    try:
        return _list_conversations(uid, arguments, limit, offset, budget)
    except ToolExecutionError as exc:
        # Transcript hydration already translates failed rechecks to a 503.
        if exc.http_status != 503:
            raise
        list_failures.observe(exc)
        raise ToolExecutionError(exc.message, code=-32009, http_status=503) from exc
    except (conversation_markers.ConversationMarkersUnavailable, ListReadBudgetExhausted, DeadlineExceeded) as exc:
        list_failures.observe(exc)
        raise ToolExecutionError(
            'Conversation list temporarily unavailable. Retry shortly.', code=-32009, http_status=503
        ) from exc
    except HTTPException:
        raise
    except Exception as exc:
        list_failures.observe(exc)
        raise


def _list_conversations(
    uid: str, arguments: Dict[str, Any], limit: int, offset: int, budget: ListReadBudget
) -> Dict[str, Any]:
    start_date = arguments.get("start_date")
    end_date = arguments.get("end_date")
    raw_categories = arguments.get("categories", [])
    categories_list: List[Any] = cast(List[Any], raw_categories) if isinstance(raw_categories, list) else []
    if arguments.get('updated_since') is not None:
        raise ToolExecutionError('updated_since is unsupported for conversations.', code=-32602, http_status=400)
    hide_home, kind = _listing_filters(arguments)
    if kind is not None and offset:
        # A rare kind can sit beyond one bounded scan; only the keyset cursor resumes past it.
        raise ToolExecutionError('kind cannot be combined with offset; page with cursor.', code=-32602)
    if arguments.get('ingested_since') is not None:
        if start_date is not None or end_date is not None or categories_list or offset:
            raise ToolExecutionError(
                'ingested_since cannot be combined with start_date, end_date, categories, or offset.', code=-32602
            )
        return _ingested_conversations(uid, arguments, limit, budget, hide_home=hide_home, kind=kind)

    start_dt, end_dt, zone = local_date_window(
        uid, start_date, end_date, arguments.get('timezone'), allow_datetime=True
    )

    valid_categories: List[str] = []
    for cat in categories_list:
        try:
            valid_categories.append(CategoryEnum(cat).value)
        except ValueError:
            pass

    try:
        include_transcript = parse_mcp_bool(arguments.get("include_transcript"), "include_transcript", default=False)
    except ValueError as exc:
        raise ToolExecutionError(str(exc), code=-32602) from exc
    transcript_filters = _list_transcript_filters(arguments) if include_transcript else None

    verification = _ListVerification(budget)
    page, next_cursor = conversation_cards_page_core(
        uid,
        limit=limit,
        offset=offset,
        cursor_token=arguments.get("cursor"),
        start_dt=start_dt,
        end_dt=end_dt,
        categories=valid_categories,
        cursor_kind="get_conversations",
        verification=verification,
        budget=budget,
        hide_home=hide_home,
        kind=kind,
    )

    cards, stopped_after = _render_conversation_cards(uid, page, arguments, zone, transcript_filters, verification)
    if stopped_after is not None:
        next_cursor = conversation_list_cursor_after(
            uid,
            page[stopped_after],
            cursor_kind="get_conversations",
            start_dt=start_dt,
            end_dt=end_dt,
            categories=valid_categories,
            hide_home=hide_home,
            kind=kind,
        )
        if next_cursor is None:
            raise ToolExecutionError(
                "The bounded conversation page cannot be resumed. Retry with a smaller limit or fewer fields.",
                code=-32602,
            )

    return _conversation_list_result(
        cards, limit, next_cursor, zone, verification, budget_capped=stopped_after is not None
    )


def _listing_filters(arguments: Dict[str, Any]) -> tuple[bool, Optional[str]]:
    """``(hide_home, kind)`` for get_conversations.

    Cards Home hides (junk, fragments, media, background) are left out unless ``include_hidden``.
    Home hides every media and background card, so asking for those kinds includes hidden cards
    unless ``include_hidden`` is passed as false.
    """
    kind = arguments.get('kind')
    if kind is not None and kind not in CONVERSATION_KINDS:
        raise ToolExecutionError('kind must be one of: ' + ', '.join(CONVERSATION_KINDS), code=-32602)
    try:
        include_hidden = parse_mcp_bool(
            arguments.get('include_hidden'), 'include_hidden', default=kind in ('media', 'background')
        )
    except ValueError as exc:
        raise ToolExecutionError(str(exc), code=-32602) from exc
    return not include_hidden, kind


def _render_conversation_cards(uid, page, arguments, zone, transcript_filters, verification: _ListVerification):
    budget = verification.budget
    # The shared readers can return a truncated page for REST. Retry the
    # entire tool call instead of publishing a REST cursor or advancing sync.
    budget.check()
    if budget.truncated:
        raise ListReadBudgetExhausted('documents')
    if transcript_filters is not None:
        return _attach_list_transcripts(
            uid, page, transcript_filters, zone, verification, fields=arguments.get("fields")
        )
    cards = [select_card_fields(conversation_card(conversation), arguments.get("fields")) for conversation in page]
    return _admit_list_cards(cards, zone)


def _ingest_timestamp(raw: Any) -> datetime:
    if isinstance(raw, str):
        try:
            value, _ = conversation_keyset_position({'ts': raw, 'id': 'timestamp'})
            if value.utcoffset() is not None:
                return value if value.utcoffset() == timedelta(0) else value.astimezone(timezone.utc)
        except (ToolExecutionError, OverflowError, ValueError):
            pass
    raise ToolExecutionError('ingested_since must be an ISO-8601 timestamp with an offset.', code=-32602)


def _ingested_conversations(
    uid: str, arguments: Dict[str, Any], limit: int, budget: ListReadBudget, *, hide_home: bool, kind: Optional[str]
) -> Dict[str, Any]:
    since = _ingest_timestamp(arguments['ingested_since'])
    _, _, zone = local_date_window(uid, None, None, arguments.get('timezone'))
    filters = {
        'ingested_since': serialize_timestamp(since),
        **({'shown_only': True} if hide_home else {}),
        **({'kind': kind} if kind is not None else {}),
    }
    query_started = datetime.now(timezone.utc)
    after = pin = None
    token = arguments.get('cursor')
    if token is not None:
        invalid = ToolExecutionError('Invalid ingest cursor. Restart without cursor.', code=-32602)
        position = open_mcp_cursor(token, uid=uid, filters=filters, invalid=invalid)
        if position.get('v') != 1:
            raise invalid
        query_started = _ingest_timestamp(position.get('query_started'))
        after = conversation_keyset_position(position) if 'ts' in position else None
        pin = _ingest_timestamp(position['pin']) if position.get('pin') is not None else None

    try:
        include_transcript = parse_mcp_bool(arguments.get("include_transcript"), "include_transcript", default=False)
    except ValueError as exc:
        raise ToolExecutionError(str(exc), code=-32602) from exc
    transcript_filters = _list_transcript_filters(arguments) if include_transcript else None

    try:
        page, resume, pin, has_more, pending_ids = mcp_conversation_pages.get_mcp_conversation_ingest_page(
            uid,
            limit,
            ingested_since=since,
            query_started=query_started,
            after=after,
            pin=pin,
            budget=budget,
            **_listing_options(hide_home, kind),
        )
    except FailedPrecondition as exc:
        raise_conversation_index_error(exc)
    verification = _ListVerification(budget)
    page = verification.read(page, lambda batch: _visible_cards(uid, batch, listed=True, budget=budget))
    cards, stopped_after = _render_conversation_cards(
        uid,
        history_gate.apply(uid, [home_titles.placeholder_title_wire(row) for row in page]),
        arguments,
        zone,
        transcript_filters,
        verification,
    )
    if stopped_after is not None:
        row = page[stopped_after]
        resume, has_more = (row['arrival_at'], row['id']), True
    next_cursor = None
    if has_more:
        position = {'v': 1, 'query_started': serialize_timestamp(query_started)}
        if resume is not None:
            position.update(ts=serialize_timestamp(resume[0]), id=resume[1])
        if pin is not None:
            position['pin'] = serialize_timestamp(pin)
        next_cursor = seal_mcp_cursor(uid=uid, filters=filters, content=position)
    result = _conversation_list_result(
        cards, limit, next_cursor, zone, verification, budget_capped=stopped_after is not None
    )
    if verification.failure:
        return result
    if pending_ids:
        # Unfinished cards this page passed that no longer hold the watermark (no write for
        # MCP_INGEST_ACTIVE_WINDOW): the feed will not redeliver them, so name them for a by-id re-check.
        result['pending_ids'] = pending_ids
    if not has_more:
        watermark = query_started - timedelta(seconds=60)
        if pin is not None:
            watermark = min(watermark, pin)
        result['next_ingested_since'] = serialize_timestamp(max(since, watermark))
    return result


def _conversation_list_result(
    cards, limit, next_cursor, zone, verification: _ListVerification, *, budget_capped: bool = False
) -> Dict[str, Any]:
    if verification.failure:
        if not cards:
            raise verification.failure
        # A later cursor or watermark would skip the unchecked row permanently.
        next_cursor = None
        record_fallback(
            component='other', from_mode='none', to_mode='none', reason='other', outcome='degraded', log=logger
        )
    # effective_limit is the page size actually served: the admitted card count when the
    # serialized response budget stopped the page before limit.
    result: Dict[str, Any] = {
        "conversations": cards,
        "has_more": next_cursor is not None,
        "effective_limit": len(cards) if budget_capped else limit,
    }
    if verification.failure:
        result.update(partial=True, warning="Incomplete list. Retry this page before advancing.")
    if budget_capped:
        result["truncated_by"] = "response_budget"
    if next_cursor is not None:
        result["next_cursor"] = next_cursor
    result["timezone"] = str(zone)
    localized = localize_timestamps(result, zone)
    if tool_response_serialized_chars(localized) > MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS:
        raise ToolExecutionError(
            "Conversation page exceeds the serialized response budget. Retry with a smaller limit or fewer fields.",
            code=-32602,
        )
    if verification.failure:
        list_failures.observe(verification.failure, partial=True)
    return localized


# Room for the list envelope (has_more, effective_limit, next_cursor, timezone) around the cards.
_LIST_ENVELOPE_RESERVE = 2048
# Transcript documents read per batch while admitting cards (default bounds admit about 4 per page).
_LIST_TRANSCRIPT_READ_CHUNK = 5


def _admit_list_cards(cards: List[Dict[str, Any]], zone: Any) -> tuple[List[Dict[str, Any]], Optional[int]]:
    """Fit a prefix without serializing the whole requested page at once."""
    empty_chars = tool_response_serialized_chars({"conversations": []})
    remaining = MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS - _LIST_ENVELOPE_RESERVE - empty_chars
    for index, card in enumerate(cards):
        card_chars = tool_response_serialized_chars({"conversations": [localize_timestamps(card, zone)]}) - empty_chars
        # Each extra item adds a comma in text and a comma plus space in structuredContent.
        separator_chars = 3 if index else 0
        remaining -= card_chars + separator_chars
        if remaining < 0:
            if index == 0:
                raise ToolExecutionError(
                    "Conversation card exceeds the 120000-character serialized response budget. "
                    "Retry with fewer fields.",
                    code=-32602,
                )
            return cards[:index], index - 1
    return cards, None


def _list_transcript_filters(arguments: Dict[str, Any]) -> Dict[str, Any]:
    """Detail-cursor filters for list transcripts: exactly what get_conversation_by_id derives
    from the same format/max_segments/max_chars, so ``transcript_next_cursor`` resumes there."""
    detail_arguments = {key: arguments[key] for key in ("format", "max_segments", "max_chars") if key in arguments}
    max_segments, max_chars = _conversation_fetch_bounds(detail_arguments)
    return _detail_filters(detail_arguments, "", max_segments, max_chars)


def _attach_list_transcripts(
    uid: str,
    cards: List[Dict[str, Any]],
    filters: Dict[str, Any],
    zone: Any,
    verification: _ListVerification,
    *,
    fields: Any = None,
) -> tuple[List[Dict[str, Any]], Optional[int]]:
    """Add each card's bounded transcript page, admitting cards in order under the response budget.

    Returns the admitted cards and, when the budget stopped the page early, the index of the
    last admitted card (the caller re-cursors after it); otherwise ``None``. A first card too
    large for the budget on its own gets a smaller transcript page, as get_conversation_by_id
    does, and its transcript_next_cursor still carries the requested bounds.
    """
    transcripts = CardTranscripts(
        uid, cards, chunk=_LIST_TRANSCRIPT_READ_CHUNK, budget=verification.budget, verification=verification
    )
    fmt = filters.get("format", "segments")
    budget = MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS - _LIST_ENVELOPE_RESERVE

    def build(
        card: Dict[str, Any],
        conversation: Dict[str, Any],
        page_segments: Optional[int] = None,
        page_chars: Optional[int] = None,
    ) -> tuple[Dict[str, Any], Optional[bool]]:
        cid = str(card.get("id"))
        if conversation.get("is_locked", False):
            error = {"code": "paid_plan_required", "message": "A paid plan is required to access this conversation."}
            return {**card, "transcript_error": error}, None
        detail = _conversation_detail_page(
            uid,
            detail_views.rendered_segments(conversation, fmt),
            {**filters, "conversation_id": cid},
            page_segments=page_segments,
            page_chars=page_chars,
            card=card,
        )
        item = {
            **detail["conversation"],
            "total_segments": detail["total_segments"],
            "transcript_truncated": detail["truncated"],
            "transcript_next_cursor": detail["next_cursor"],
        }
        return item, detail["truncated"]

    def fits(items: List[Dict[str, Any]]) -> bool:
        return tool_response_serialized_chars(localize_timestamps({"conversations": items}, zone)) <= budget

    admitted: List[Dict[str, Any]] = []
    counted: List[bool] = []
    stopped_after: Optional[int] = None
    for index in range(len(cards)):
        try:
            conversation = transcripts.get(index)
        except ToolExecutionError as exc:
            if exc.http_status != 503:
                raise
            verification.budget.check()
            verification.failure = exc
            continue
        if conversation is None:
            continue
        # A deletion between the list and this read can also revoke the title and overview.
        card = select_card_fields(conversation_card(conversation), fields)
        item, truncated = build(card, conversation)
        if not fits(admitted + [item]):
            if admitted:
                stopped_after = index - 1
                break
            page_segments, page_chars = filters["max_segments"], filters["max_chars"]
            while not fits([item]) and truncated is not None and (page_segments > 1 or page_chars > 1):
                page_segments, page_chars = max(1, page_segments // 2), max(1, page_chars // 2)
                require_available_transcript(conversation)
                item, truncated = build(card, conversation, page_segments, page_chars)
            if not fits([item]):
                raise ToolExecutionError(
                    "Conversation card exceeds the 120000-character serialized response budget. "
                    "Retry with fewer fields.",
                    code=-32602,
                )
        admitted.append(item)
        if truncated is not None:
            counted.append(truncated)
    for was_truncated in counted:
        detail_views.count_page("get_conversations", "transcript", fmt, True, was_truncated)
    return admitted, stopped_after


def get_conversation_by_id(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    conversation_id = arguments.get("conversation_id")
    if not conversation_id:
        raise ToolExecutionError("conversation_id is required")
    if not is_safe_conversation_id(conversation_id):
        raise ToolExecutionError("conversation_id is not a valid document id", code=-32602)

    timezone_name = arguments.get("timezone")
    zone = resolve_timezone(uid, timezone_name) if timezone_name is not None else None
    max_segments, max_chars = _conversation_fetch_bounds(arguments)
    filters = _detail_filters(arguments, conversation_id, max_segments, max_chars)
    view = detail_views.parse_choice(arguments, 'view', detail_views.VIEWS)
    offset = detail_views.start_offset(arguments)
    position = (
        decode_detail_cursor(arguments['cursor'], uid=uid, filters=filters)
        if arguments.get('cursor') is not None
        else {'offset': offset or 0, 'char_offset': 0}
    )

    revision = cast(str | None, position.pop('revision', None))
    has_cursor = arguments.get('cursor') is not None
    conversation = fetch_conversation_for_detail(
        uid,
        conversation_id,
        extra_field_paths=['structured.sections'] if view == 'outline' else None,
        # The store knows no revision of a cut card. The comparison below does.
        expected_transcript_revision=(
            (revision or '') if has_cursor and not (revision or '').startswith(_CUT_REVISION) else None
        ),
    )
    if conversation is None:
        raise ToolExecutionError(
            "Conversation not found. Use the full id from get_conversations; shortened id prefixes are not document ids.",
            code=-32001,
        )

    if conversation.get('is_locked', False):
        raise ToolExecutionError("A paid plan is required to access this conversation.", code=-32002)

    if (
        has_cursor
        and revision != conversation.get('_mcp_multipart_revision')
        and ('_mcp_multipart_revision' in conversation or not conversation.get('_mcp_transcript_unavailable'))
    ):
        raise ToolExecutionError('Transcript changed. Discard previous pages and restart without cursor.', code=-32602)
    if view == 'outline' or not filters['summary_only']:
        require_available_transcript(conversation)

    total = len(detail_views.readable_segments(conversation.get('transcript_segments')))
    fmt = filters.get('format', 'segments')
    first_page = not has_cursor
    # One card per request: the budget loop below only re-slices the transcript.
    card = conversation_card(conversation, include_participants=filters['include_participants'])
    if view == 'outline':
        sections = detail_views.outline_sections(conversation)
        result = {
            'conversation': select_card_fields(card, filters['fields']),
            'sections': sections[: detail_views.OUTLINE_MAX_SECTIONS],
            'sections_truncated': len(sections) > detail_views.OUTLINE_MAX_SECTIONS,
            'total_segments': total,
            'truncated': False,
            'next_cursor': None,
        }
        if zone is not None:
            result = localize_timestamps(result, zone)
        if tool_response_serialized_chars(result) > MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS:
            raise ToolExecutionError(
                'Outline exceeds the 120000-character serialized response budget. '
                'Retry with include_participants=false or fewer fields.',
                code=-32602,
            )
        detail_views.count_page('get_conversation_by_id', view, fmt, True, False)
        return result
    if offset is not None and offset > total:
        raise ToolExecutionError(
            f'offset {offset} is past the end of the transcript (total_segments={total}).', code=-32602
        )

    conversation = detail_views.rendered_segments(conversation, fmt)

    def build_page(segments: int, chars: int) -> Dict[str, Any]:
        page = _conversation_detail_page(
            uid, conversation, filters, position=position, page_segments=segments, page_chars=chars, card=card
        )
        return localize_timestamps(page, zone) if zone is not None else page

    result = _fit_detail_page(
        filters,
        build_page,
        lambda candidate: tool_response_serialized_chars(candidate) <= MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS,
    )
    if result is None:
        raise _detail_budget_error()
    if not filters['summary_only']:
        detail_views.count_page('get_conversation_by_id', view, fmt, first_page, result['truncated'])
    return result


def _fit_detail_page(
    filters: Dict[str, Any],
    build: Callable[[int, int], Dict[str, Any]],
    fits: Callable[[Dict[str, Any]], bool],
    *,
    allow_shrink: bool = True,
) -> Optional[Dict[str, Any]]:
    # Keep the requested bounds in filters for the detail cursor. Only the size
    # of this response shrinks when JSON-RPC duplication and escaping add bytes.
    segments, chars = filters['max_segments'], filters['max_chars']
    while True:
        candidate = build(segments, chars)
        if fits(candidate):
            return candidate
        if not allow_shrink or filters['summary_only'] or (segments == 1 and chars == 1):
            return None
        segments, chars = max(1, segments // 2), max(1, chars // 2)


def _detail_budget_error() -> ToolExecutionError:
    return ToolExecutionError(
        'Conversation exceeds the 120000-character serialized response budget. '
        'Retry with format=lines, include_participants=false, fewer fields, or smaller max_segments/max_chars.',
        code=-32602,
    )


def _detail_filters(
    arguments: Dict[str, Any], conversation_id: str, max_segments: int, max_chars: int
) -> Dict[str, Any]:
    try:
        include_participants = parse_mcp_bool(
            arguments.get("include_participants"), "include_participants", default=True
        )
        summary_only = parse_mcp_bool(arguments.get("summary_only"), "summary_only", default=False)
    except ValueError as exc:
        raise ToolExecutionError(str(exc), code=-32602) from exc
    return {
        'conversation_id': conversation_id,
        'max_segments': max_segments,
        'max_chars': max_chars,
        'fields': arguments.get('fields'),
        'summary_only': summary_only,
        'include_participants': include_participants,
    } | _format_filter(arguments)


def _format_filter(arguments: Dict[str, Any]) -> Dict[str, Any]:
    """The cursor filters name the format only when it is not the default.

    Detail cursors authenticate their filters, so a default read keeps the same
    fingerprint as before ``format`` existed and in-flight cursors still decode.
    """
    fmt = detail_views.parse_choice(arguments, 'format', detail_views.FORMATS)
    return {} if fmt == 'segments' else {'format': fmt}


def _conversation_detail_page(
    uid: str,
    conversation: Dict[str, Any],
    filters: Dict[str, Any],
    *,
    position: Optional[Dict[str, int]] = None,
    page_segments: Optional[int] = None,
    page_chars: Optional[int] = None,
    card: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    summary_only = filters['summary_only']
    if not summary_only:
        require_available_transcript(conversation)
    revision = conversation.get('_mcp_multipart_revision')
    page = transcript_page(
        conversation.get('transcript_segments'),
        max_segments=page_segments or filters['max_segments'],
        max_chars=page_chars or filters['max_chars'],
        **(position or {}),
    )
    result = (
        dict(card)
        if card is not None
        else conversation_card(conversation, include_participants=filters['include_participants'])
    )
    if not summary_only and filters.get('format') == 'lines':
        result.update(detail_views.lines_fields(page.segments))
    elif not summary_only:
        result['transcript_segments'] = page.segments
    next_cursor = (
        encode_detail_cursor(
            uid=uid,
            filters=filters,
            position=page.next_position,
            revision=revision,
        )
        if page.next_position is not None and not summary_only
        else None
    )
    return {
        'conversation': select_card_fields(result, filters['fields']),
        'total_segments': page.total_segments,
        'truncated': next_cursor is not None,
        'next_cursor': next_cursor,
    }


def _conversation_fetch_bounds(arguments: Dict[str, Any]) -> tuple[int, int]:
    """Parse the shared max_segments/max_chars bounds used by transcript reads."""
    try:
        max_segments = parse_mcp_int(
            arguments.get("max_segments"),
            "max_segments",
            default=conversation_fetch_default_max_segments(),
            minimum=1,
            maximum=MCP_CONVERSATION_FETCH_MAX_SEGMENTS,
        )
        max_chars = parse_mcp_int(
            arguments.get("max_chars"),
            "max_chars",
            default=MCP_CONVERSATION_FETCH_DEFAULT_MAX_CHARS,
            minimum=1,
            maximum=MCP_CONVERSATION_FETCH_MAX_CHARS,
        )
    except ValueError as e:
        raise ToolExecutionError(str(e), code=-32602)
    return max_segments, max_chars


def get_conversations_by_ids(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    """Fetch up to twenty details with per-item bounds and explicit omissions.

    Each item contains one nested detail, plus its stable id.
    Missing, locked, clipped and omitted records are accounted independently.
    """
    raw_ids = arguments.get("conversation_ids")
    if not isinstance(raw_ids, list):
        raise ToolExecutionError("conversation_ids must be an array of strings", code=-32602)
    if not 1 <= len(raw_ids) <= MCP_CONVERSATION_BATCH_MAX_IDS:
        raise ToolExecutionError(
            f"conversation_ids must contain between 1 and {MCP_CONVERSATION_BATCH_MAX_IDS} ids",
            code=-32602,
        )
    conversation_ids: List[str] = []
    seen: set[str] = set()
    for raw_id in raw_ids:
        if not is_safe_conversation_id(raw_id):
            raise ToolExecutionError(
                "conversation_ids entries must be valid Firestore document ids "
                f"(non-empty, <= {MCP_CONVERSATION_ID_MAX_BYTES} UTF-8 bytes, no '/', "
                "not '.', '..', or a reserved '__*__' id)",
                code=-32602,
            )
        if raw_id not in seen:
            seen.add(raw_id)
            conversation_ids.append(raw_id)

    timezone_name = arguments.get("timezone")
    zone = resolve_timezone(uid, timezone_name) if timezone_name is not None else None
    max_segments, max_chars = _conversation_fetch_bounds(arguments)

    # Exactly one batch document read for the whole id list.
    conversations = _read_conversations_by_id(
        uid,
        conversation_ids,
        include_transcript=True,
        include_discarded=False,
    )
    by_id = {
        str(conversation.get("id")): home_titles.placeholder_title_wire(conversation) for conversation in conversations
    }
    not_found = [conversation_id for conversation_id in conversation_ids if conversation_id not in by_id]

    filters = {
        'ids': conversation_ids,
        'max_segments': max_segments,
        'max_chars': max_chars,
        'fields': arguments.get('fields'),
        'summary_only': arguments.get('summary_only', False),
        'include_participants': arguments.get('include_participants', True),
        **({'format': arguments['format']} if arguments.get('format') not in (None, 'segments') else {}),
    }
    offset = 0
    if arguments.get('cursor') is not None:
        offset = offset_position(
            decode_cursor(arguments['cursor'], kind='get_conversations_by_ids', uid=uid, filters=filters)
        )
    detail_filters = _detail_filters(arguments, '', max_segments, max_chars)
    found_positions = [(pos, cid) for pos, cid in enumerate(conversation_ids) if pos >= offset and cid in by_id]
    found_ids = [cid for _pos, cid in found_positions]

    def build_item(conversation: Dict[str, Any], cid: str, segments: int, chars: int) -> Dict[str, Any]:
        if conversation.get('is_locked', False):
            return {
                'id': cid,
                'error': {
                    'code': 'paid_plan_required',
                    'message': 'A paid plan is required to access this conversation.',
                },
            }
        if not has_transcript_list(conversation):
            return {'id': cid, 'error': {'code': 'transcript_unavailable', 'message': 'Transcript unavailable.'}}
        item: Dict[str, Any] = {
            'id': cid,
            **_conversation_detail_page(
                uid,
                conversation,
                {**detail_filters, 'conversation_id': cid},
                page_segments=segments,
                page_chars=chars,
            ),
            'truncated_fields': [],
        }
        conv_card = item.get('conversation')
        if isinstance(conv_card, dict) and (
            detail_filters['fields'] is None or 'transcript_truncated' in detail_filters['fields']
        ):
            conv_card['transcript_truncated'] = item['truncated']
        return localize_timestamps(item, zone) if zone is not None else item

    def envelope(items: List[Dict[str, Any]]) -> Dict[str, Any]:
        remaining = found_positions[len(items) :]
        omitted = [cid for _pos, cid in remaining]
        result: Dict[str, Any] = {
            'conversations': items,
            'not_found': not_found,
            'omitted_ids': omitted,
            'next_ids': omitted,
            'truncated': bool(omitted) or any(item.get('truncated', False) for item in items),
        }
        if any(len(cid) == 8 for cid in not_found):
            result['not_found_hint'] = (
                'Use the full id from get_conversations; shortened id prefixes are not document ids.'
            )
        if omitted:
            result['next_cursor'] = encode_cursor(
                kind='get_conversations_by_ids',
                uid=uid,
                position={'offset': remaining[0][0]},
                filters=filters,
            )
        return result

    # Admit complete per-item projections in request order. Never spend the
    # response budget by silently shrinking every transcript to a few characters.
    items: List[Dict[str, Any]] = []
    for cid in found_ids:
        conversation = detail_views.rendered_segments(by_id[cid], detail_filters.get('format', 'segments'))
        candidate = _fit_detail_page(
            detail_filters,
            lambda segments, chars: build_item(conversation, cid, segments, chars),
            lambda item: tool_response_serialized_chars(envelope(items + [item]))
            <= MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS,
            allow_shrink=not items and not conversation.get('is_locked', False),
        )
        if candidate is None:
            if not items:
                raise _detail_budget_error()
            break
        items.append(candidate)
    for item in items:
        if item.get('error', {}).get('code') == 'transcript_unavailable':
            transcript_omissions.record_undecodable('mcp_batch')
        if 'total_segments' in item and not detail_filters['summary_only']:
            detail_views.count_page(
                'get_conversations_by_ids',
                'transcript',
                detail_filters.get('format', 'segments'),
                True,
                item['truncated'],
            )
    return envelope(items)


@transcript_omissions.reader('mcp_rest_search')
def search_conversations_core(
    uid: str,
    query: Any,
    *,
    limit: int,
    start_dt: Optional[Any],
    end_dt: Optional[Any],
    extra_field_paths: Optional[List[str]] = None,
    include_transcript: bool = True,
) -> List[Dict[str, Any]]:
    """Shared hybrid search + batch-read for MCP ``search_conversations`` and REST search.

    Dates arrive already parsed; the caller applies its own input convention
    (date-only end-of-day for the tool, exact instants for REST).
    """
    return search_conversation_hits(
        uid,
        query,
        limit=limit,
        start_dt=start_dt,
        end_dt=end_dt,
        extra_field_paths=extra_field_paths,
        include_transcript=include_transcript,
        mcp_search='rest',
    ).conversations


@dataclass(frozen=True)
class ConversationSearchHits:
    conversations: List[Dict[str, Any]]
    vector_ids: List[str]
    keyword_ids: List[str]
    vectors_ok: bool
    keyword_ok: bool
    history_cutoff: Optional[datetime] = None


class _VectorIndexUnconfigured(RuntimeError):
    pass


def _query_configured_vectors(*args: Any, **kwargs: Any) -> List[str]:
    # An unconfigured index makes query_vectors return [] instead of raising: that is no semantic
    # search at all, so report the index as unavailable rather than as an empty semantic result.
    if getattr(vector_db, 'index', None) is None:
        raise _VectorIndexUnconfigured()
    return vector_db.query_vectors(*args, **kwargs)


def search_conversation_hits(
    uid: str,
    query: Any,
    *,
    limit: int,
    start_dt: Optional[Any],
    end_dt: Optional[Any],
    extra_field_paths: Optional[List[str]] = None,
    include_transcript: bool = True,
    mcp_search: Literal['tool', 'rest'] | None = None,
) -> ConversationSearchHits:
    """Merge both indexes and hydrate. Keyword search gets one five-second attempt, without retries."""
    start_dt, end_dt = _utc_search_window(start_dt, end_dt)
    history_cutoff = history_gate.HistoryGate(uid).cutoff()
    if history_cutoff is not None and (start_dt is None or start_dt < history_cutoff):
        start_dt = history_cutoff
    starts_at = int(start_dt.timestamp()) if start_dt is not None else None
    ends_at = int(end_dt.timestamp()) if end_dt is not None else None

    started = time.monotonic()
    vectors_ok = keyword_ok = True
    index_error: Optional[FailedPrecondition] = None
    semantic_on = pinecone_enabled()
    if not semantic_on:
        # Pinecone Exit: keyword-only by policy (no embedding); coverage reports summary_vectors unavailable.
        vector_ids, vectors_ok = [], False
    else:
        try:
            vector_ids = resolve_mcp_conversation_search_ids(
                uid,
                query,
                limit=limit,
                starts_at=starts_at,
                ends_at=ends_at,
                query_vectors=_query_configured_vectors,
                embed_query=vector_db.embeddings.embed_query,
            )
        except FailedPrecondition as exc:
            # An index still building is one index down: the keyword index may still answer.
            logger.warning("MCP summary vector index not ready")
            vector_ids, vectors_ok, index_error = [], False, exc
        except Exception:
            logger.warning("MCP summary vector search unavailable")
            vector_ids, vectors_ok = [], False
    keyword_error_type = None
    try:
        with search_timing.phase('search_service'):
            keyword_ids = keyword_search_conversation_ids(
                uid,
                query,
                limit=limit,
                start_date=starts_at,
                end_date=ends_at,
                raise_on_error=True,
                read_budget=(
                    ListReadBudget(deadline_monotonic=time.monotonic() + _MCP_KEYWORD_BUDGET_SECONDS)
                    if mcp_search
                    else None
                ),
            )
    except Exception as exc:
        cause: BaseException = exc
        while cause.__cause__ is not None:
            cause = cause.__cause__
        keyword_error_type = type(cause).__name__
        keyword_ids, keyword_ok = [], False
    vector_ids = [str(cid) for cid in vector_ids or []]
    keyword_ids = [str(cid) for cid in keyword_ids or []]
    route = 'mcp-search-conversations' if mcp_search == 'tool' else ''
    budget = ListReadBudget(route=route, deadline_monotonic=started + LIST_READ_DEFAULT_BUDGET_SECONDS)

    # Recheck hydrated dates so stale indexes cannot widen the authorized window.
    @search_timing.timed_hydration
    def hydrate(ids: List[str]) -> List[Dict[str, Any]]:
        if not ids:
            return []
        try:
            with search_timing.phase('firestore_read'), transcript_multipart.use_document_budget(budget):
                rows = _read_conversations_by_id(
                    uid,
                    ids,
                    include_transcript=include_transcript,
                    extra_field_paths=extra_field_paths,
                    budget=budget,
                    for_search=True,
                )
        except ListReadBudgetExhausted as exc:
            raise ToolExecutionError('Search temporarily unavailable.', code=-32009, http_status=503) from exc
        with _retry_if_unreadable(), search_timing.step('privacy_disclosure'):
            # Both indexes rank titles and overviews, and a cut card has neither.
            rows = media_disclosure.uncut(rows)
        return [
            c
            for c in rows
            if readable_list_transcript(c)
            and conversation_matches_date_range(
                c, start_dt.timestamp() if start_dt else None, end_dt.timestamp() if end_dt else None
            )
        ]

    ranked = search_views.merge_search_ids(vector_ids, keyword_ids, len(vector_ids) + len(keyword_ids))
    conversations = hydrate(ranked[:limit])
    if len(conversations) < limit and len(ranked) > limit:
        # Backfill stale index hits from at most another limit ids.
        conversations += hydrate(ranked[limit:])
    # Degraded when either index could not be asked, or no semantic hit survived hydration.
    if not keyword_ok or (
        semantic_on and (not vectors_ok or not any(str(c.get('id')) in set(vector_ids) for c in conversations))
    ):
        record_fallback(
            component='other', from_mode='none', to_mode='none', reason='other', outcome='degraded', log=logger
        )
    if not conversations and not keyword_ok and index_error is not None:
        raise_conversation_index_error(index_error)
    if not conversations and not keyword_ok:
        if mcp_search:
            fields = {
                'event': 'mcp_conversation_search_503',
                'raise_site': 'search_conversation_hits.keyword_unavailable',
                'error_type': keyword_error_type,
                'elapsed_ms': round((time.monotonic() - started) * 1000, 2),
            }
            logger.warning('%s %s', fields['event'], json.dumps(fields, sort_keys=True), extra=fields)
        raise ToolExecutionError(
            "No hydrated semantic matches and keyword search is unavailable. "
            "Use get_conversations with a date window; this does not establish that the topic is absent.",
            code=-32009,
            http_status=503,
        )
    return ConversationSearchHits(
        conversations[:limit], vector_ids, keyword_ids, vectors_ok, keyword_ok, history_cutoff
    )


@transcript_omissions.reader('mcp_search')
def search_conversations(
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    query = arguments.get("query")
    if not query:
        raise ToolExecutionError("query is required")

    try:
        limit = parse_mcp_int(arguments.get("limit"), "limit", default=10, minimum=1, maximum=100)
    except ValueError as e:
        raise ToolExecutionError(str(e), code=-32602)
    start_date = arguments.get("start_date")
    end_date = arguments.get("end_date")

    start_dt, end_dt, zone = local_date_window(
        uid, start_date, end_date, arguments.get('timezone'), allow_datetime=True
    )

    hits = search_conversation_hits(uid, query, limit=limit, start_dt=start_dt, end_dt=end_dt, mcp_search='tool')
    with search_timing.phase('result_work'):
        return _search_result(hits, arguments, query, zone)


def _search_result(hits: ConversationSearchHits, arguments: Dict[str, Any], query: Any, zone: Any) -> Dict[str, Any]:
    coverage, unavailable = search_views.search_coverage(vectors_ok=hits.vectors_ok, keyword_ok=hits.keyword_ok)
    envelope: Dict[str, Any] = {"search_coverage": coverage, "unavailable_indexes": unavailable}
    history_note = history_gate.search_note(hits.history_cutoff)
    if history_note:
        envelope["message"] = history_note
    if not hits.conversations:
        return {
            "conversations": [],
            **envelope,
            "message": (f"{history_note} " if history_note else "")
            + "No title or summary matches enough of this query. Search again with other words for the same "
            "thing, a name, or the language it was spoken in; try search_transcripts with the words as spoken; or "
            "browse a date window.",
        }

    recall_on = lexical_recall_enabled()
    if recall_on:
        readable = [
            c for c in map(home_titles.placeholder_title_wire, hits.conversations) if not c.get("is_locked", False)
        ]
        if missing := conversation_missing_words(str(query), readable):
            envelope["unmatched_query_words"] = missing
    results: List[Dict[str, Any]] = []
    for conv in hits.conversations:
        conv = home_titles.placeholder_title_wire(conv)
        redact_conversation_for_list(conv)
        snippets: List[Dict[str, Any]] = []
        # As typed first; then the words one transcript line really holds.
        for attempt in range(0 if conv.get("is_locked", False) else 1 + recall_on):
            phrase = spoken_phrase(str(query), conv.get("transcript_segments")) if attempt else query
            if not phrase:
                break
            snippets = (
                attach_match_snippets_to_conversations(
                    [conv],
                    phrase,
                    max_chars=MCP_CONVERSATION_SEARCH_SNIPPET_CHARS,
                    with_position=True,
                )[0].get("match_snippets")
                or []
            )
            if snippets:
                break
        search_views.add_segment_indexes(snippets, conv.get("transcript_segments"))
        card = conversation_card(conv)
        card["match_snippets"] = [public_transcript_timing(snippet) for snippet in snippets]
        card["match_basis"] = search_views.match_basis(
            str(conv.get("id")), hits.vector_ids, hits.keyword_ids, bool(snippets)
        )
        results.append(select_card_fields(card, arguments.get("fields")) | {"match_basis": card["match_basis"]})

    results = localize_timestamps(results, zone)
    admitted = admitted_prefix_count(
        results, "conversations", MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS - _LIST_ENVELOPE_RESERVE
    )
    if admitted < len(results):
        # Ranked hits past the response budget are named, not dropped: read them by id.
        envelope["truncated_by"] = "response_budget"
        envelope["omitted_ids"] = [str(card.get("id")) for card in results[admitted:]]
    return {"conversations": results[:admitted], **envelope, "timezone": str(zone)}

import logging
import os
import re
import time
from datetime import datetime, timezone
from itertools import islice
from typing import Any, Callable, Dict, Iterable, List, Literal, Optional, cast
from urllib.parse import urlsplit
from uuid import UUID

import typesense

from config.lexical_recall import lexical_recall_enabled
from config.long_plain_search_guard import long_plain_search_guard_enabled
from database import conversations as conversations_db
from utils.conversations import search_disclosure
from database.conversation_scan import SPEAKER_BROWSE_BATCH, SPEAKER_BROWSE_SCAN_CAP
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.metrics import OMI_CONVERSATION_PLAIN_SEARCH_TOTAL
from utils.observability.fallback import record_fallback
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted
from utils.retrieval.lexical_recall import (
    PLAIN_SEARCH_CUTOFF_MS,
    Document,
    LexicalRecallTimeout,
    QueryPlan,
    plan_query,
    rank_documents,
    recall_documents,
)
from utils.share_links import accepted_share_hosts, share_base_url

logger = logging.getLogger(__name__)


_SearchErrorClass = Literal['search_cutoff', 'http_408', 'timeout', 'connection', 'other']


class ConversationSearchUnavailableError(Exception):
    """Raised when Typesense is unreachable or times out (transient upstream failure)."""

    def __init__(self, *args: object, error_class: _SearchErrorClass = 'other'):
        super().__init__(*args)
        self.error_class = error_class


def _search_error_class(error: BaseException) -> _SearchErrorClass:
    """Classify SDK and transport failures without inspecting their messages."""
    seen: set[int] = set()
    exc: Optional[BaseException] = error
    result: _SearchErrorClass = 'other'
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, LexicalRecallTimeout):
            return 'search_cutoff'
        if isinstance(exc, ConversationSearchUnavailableError) and exc.error_class in (
            'search_cutoff',
            'http_408',
            'timeout',
            'connection',
        ):
            return exc.error_class
        # Typesense 0.21 passes (http_code, message) to TypesenseClientError.
        if type(exc).__module__ == 'typesense.exceptions' and exc.args and exc.args[0] in (408, '408'):
            return 'http_408'
        if any(
            getattr(obj, key, None) in (408, '408')
            for obj, key in ((exc, 'status_code'), (exc, 'status'), (getattr(exc, 'response', None), 'status_code'))
        ):
            return 'http_408'
        name = type(exc).__name__
        if isinstance(exc, ListReadBudgetExhausted) and exc.reason == 'deadline':
            return 'timeout'
        if isinstance(exc, TimeoutError) or name in {
            'Timeout',
            'ReadTimeout',
            'ConnectTimeout',
            'ReadTimeoutError',
            'ConnectTimeoutError',
            'TimeoutError',
        }:
            return 'timeout'
        if isinstance(exc, ConnectionError) or name in {
            'ConnectionError',
            'SSLError',
            'NewConnectionError',
            'ProtocolError',
            'RemoteDisconnected',
            'NameResolutionError',
        }:
            result = 'connection'
        # urllib3 can store the underlying timeout or connection failure only in reason.
        reason = getattr(exc, 'reason', None)
        exc = reason if isinstance(reason, BaseException) else exc.__cause__ or exc.__context__
    return result


_EXACT_CONVERSATION_PATH_PREFIX = '/conversations/'
_OWNER_SCOPED_CONVERSATION_REFERENCE = re.compile(r'conversation:([A-Za-z0-9][A-Za-z0-9._~-]{0,95})\Z')


def _canonical_conversation_uuid(value: str) -> Optional[str]:
    """Return a normalized UUID only when ``value`` is a complete canonical UUID."""
    if len(value) != 36:
        return None
    try:
        parsed = UUID(value)
    except ValueError:
        return None
    if str(parsed) != value.lower():
        return None
    return str(parsed)


def parse_exact_conversation_reference(query: str) -> Optional[str]:
    """Extract a conversation ID from an owner-scoped reference, UUID, or Omi share URL.

    ``conversation:<id>`` is the machine-readable reference emitted by conversation result cards.
    Callers hydrate the returned ID beneath the authenticated user's conversation collection, so
    the reference does not grant cross-owner access. Its restricted ID alphabet keeps evidence refs,
    paths, and natural-language lookalikes out of the exact-lookup path.

    Bare IDs and share URLs intentionally remain UUID-only for backwards compatibility. Anything
    else remains a natural-language query so partial IDs and lookalike URLs cannot turn search into
    document probing.
    """
    raw_value = query if query else ''
    if owner_scoped_reference := _OWNER_SCOPED_CONVERSATION_REFERENCE.fullmatch(raw_value):
        return owner_scoped_reference.group(1)
    value = raw_value.strip()
    if exact_id := _canonical_conversation_uuid(value):
        return exact_id

    try:
        parsed = urlsplit(value)
    except ValueError:
        return None

    host = (parsed.hostname or '').lower()
    try:
        configured = urlsplit(share_base_url())
        port = parsed.port
        configured_port = configured.port
    except ValueError:
        return None
    configured_host = (configured.hostname or '').lower()
    if host == configured_host:
        expected_port = configured_port
        expected_path_prefix = f'{configured.path.rstrip("/")}{_EXACT_CONVERSATION_PATH_PREFIX}'
    elif host == 'h.omi.me':
        expected_port = None
        expected_path_prefix = _EXACT_CONVERSATION_PATH_PREFIX
    else:
        return None
    if (
        parsed.scheme.lower() != 'https'
        or host not in accepted_share_hosts()
        or parsed.username is not None
        or parsed.password is not None
        or port != expected_port
        or parsed.query
        or parsed.fragment
        or not parsed.path.startswith(expected_path_prefix)
    ):
        return None

    return _canonical_conversation_uuid(parsed.path[len(expected_path_prefix) :])


def clamp_conversation_search_pagination(page: Optional[int], per_page: Optional[int]) -> tuple[int, int]:
    """Clamp the unbounded search request pagination at the shared search boundary."""
    return max(1, page or 1), max(1, min(per_page or 10, 250))


def parse_search_date_range(start_date: Optional[str], end_date: Optional[str]) -> tuple[Optional[int], Optional[int]]:
    # Convert ISO datetime strings to Unix timestamps if provided
    start_timestamp = None
    end_timestamp = None
    if start_date:
        try:
            start_timestamp = int(datetime.fromisoformat(start_date).timestamp())
        except ValueError:
            raise ValueError("Invalid start_date; expected an ISO 8601 datetime string")
    if end_date:
        try:
            end_timestamp = int(datetime.fromisoformat(end_date).timestamp())
        except ValueError:
            raise ValueError("Invalid end_date; expected an ISO 8601 datetime string")
    return start_timestamp, end_timestamp


def conversation_matches_date_range(
    conversation: Dict[str, Any], start_date: Optional[float] = None, end_date: Optional[float] = None
) -> bool:
    """Apply the same ``created_at`` timestamp filters to an exact hydrated conversation."""
    if start_date is None and end_date is None:
        return True

    created_at = conversation.get('created_at')
    if isinstance(created_at, datetime):
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        timestamp = created_at.timestamp()
    elif isinstance(created_at, (int, float)):
        timestamp = float(created_at)
    elif isinstance(created_at, str):
        try:
            parsed = datetime.fromisoformat(created_at.replace('Z', '+00:00'))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            timestamp = parsed.timestamp()
        except ValueError:
            return False
    else:
        return False

    return (start_date is None or timestamp >= start_date) and (end_date is None or timestamp <= end_date)


from utils.retrieval.lexical_recall import is_typesense_transient_error as _is_typesense_transient_error

# Client creation must remain lazy: retrieval helpers import this module in
# offline tests and unrelated request paths where Typesense is intentionally
# unconfigured. Tests can still inject a fake through the legacy ``client``
# seam without causing a real client to be constructed.
_typesense_client: Any | None = None


def _typesense_connection_timeout_seconds() -> int:
    # Lazy env resolution, like CONVERSATION_INDEX_WRITES_ENV. Bound request wait to 1–30s.
    try:
        value = int(os.getenv('TYPESENSE_CONNECTION_TIMEOUT_SECONDS', '5'))
    except (TypeError, ValueError):
        return 5
    return value if 1 <= value <= 30 else 5


def _get_typesense_client() -> Any:
    global _typesense_client
    if _typesense_client is None:
        _typesense_client = typesense.Client(
            {
                'nodes': [
                    {
                        'host': os.getenv('TYPESENSE_HOST'),
                        'port': os.getenv('TYPESENSE_HOST_PORT'),
                        'protocol': os.getenv('TYPESENSE_PROTOCOL', 'https'),
                    }
                ],
                'api_key': os.getenv('TYPESENSE_API_KEY'),
                # TYPESENSE_CONNECTION_TIMEOUT_SECONDS defaults to 5; invalid/out-of-bounds values use 5.
                'connection_timeout_seconds': _typesense_connection_timeout_seconds(),
            }
        )
    return _typesense_client


def _get_typesense_search_client(read_budget: ListReadBudget) -> Any:
    """Build a read-only client whose one request fits the caller's remaining budget.

    Writes keep using ``_get_typesense_client`` and its SDK retry defaults. The
    Typesense SDK also sleeps after its last failed attempt, so the interactive
    reader explicitly sets both retries and retry delay to zero.
    """
    timeout_seconds = min(_typesense_connection_timeout_seconds(), read_budget.rpc_timeout())
    return typesense.Client(
        {
            'nodes': [
                {
                    'host': os.getenv('TYPESENSE_HOST'),
                    'port': os.getenv('TYPESENSE_HOST_PORT'),
                    'protocol': os.getenv('TYPESENSE_PROTOCOL', 'https'),
                }
            ],
            'api_key': os.getenv('TYPESENSE_API_KEY'),
            'connection_timeout_seconds': timeout_seconds,
            'num_retries': 0,
            'retry_interval_seconds': 0,
        }
    )


def _lazy_getattr(target: Any, name: str) -> Any:
    # Dunders stay unresolved so introspection (copy, pickle, mock) cannot
    # construct a real client and defeat the laziness this shim exists for.
    if name.startswith('__') and name.endswith('__'):
        raise AttributeError(name)
    return getattr(target(), name)


class _LazyCollections:
    def __getitem__(self, name: str) -> Any:
        return _get_typesense_client().collections[name]

    def __getattr__(self, name: str) -> Any:
        return _lazy_getattr(lambda: _get_typesense_client().collections, name)


class _LazyTypesenseClient:
    def __init__(self) -> None:
        self.collections: Any = _LazyCollections()

    def __getattr__(self, name: str) -> Any:
        return _lazy_getattr(_get_typesense_client, name)


client: Any = _LazyTypesenseClient()


def _utc_iso(ts: int) -> str:
    """Convert a stored unix timestamp to a timezone-aware UTC ISO 8601 string (with a +00:00 offset).

    Typesense stores created_at/started_at/finished_at as unix timestamps. Rendering them with
    ``datetime.utcfromtimestamp(ts).isoformat()`` produced a NAIVE string with no offset, so the chat
    model and clients could read a UTC time as local time and show conversation times hours off
    (issue #4643). Anchoring to UTC keeps the offset explicit so consumers interpret it correctly.
    """
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def conversation_matches_speaker(conversation: Dict[str, Any], speaker_id: Optional[str]) -> bool:
    """Whether a hydrated Firestore conversation has at least one segment from the requested speaker.

    speaker_id == 'user' means the account owner (segment.is_user), any other value is a person id
    (segment.person_id). Falsy speaker_id means "no speaker filter" and matches everything.
    """
    if not speaker_id:
        return True
    segments = conversation.get('transcript_segments') or []
    if not isinstance(segments, list):
        return False
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        if speaker_id == 'user':
            if segment.get('is_user'):
                return True
        elif segment.get('person_id') == speaker_id:
            return True
    return False


# Speaker-filtered browsing cannot be answered by Typesense (the index carries no transcript_segments),
# so it walks the newest Firestore conversations instead. The walk is bounded: one request never reads
# more than this many conversations, and reports has_more when it stopped early. The constants live
# with the reader in database.conversation_scan.


def browse_conversations_by_speaker(
    conversations: Iterable[Dict[str, Any]],
    speaker_id: str,
    *,
    page: int,
    per_page: int,
    scan_cap: int = SPEAKER_BROWSE_SCAN_CAP,
    batch: int = SPEAKER_BROWSE_BATCH,
    include_discarded: bool = False,
    budget: Optional[ListReadBudget] = None,
    can_recover_locked: Optional[Callable[[Dict[str, Any]], bool]] = None,
    on_first_match: Optional[Callable[[], None]] = None,
) -> Dict[str, Any]:
    """Return one page of the newest conversations that contain ``speaker_id``.

    ``conversations`` is one newest-first iterator — production wires
    ``database.conversation_scan.iter_conversations``, which pages by snapshot
    cursor under a ``ListReadBudget`` (never ``offset``), so invisible rows
    advance the cursor and cannot end the scan early (#19908). Filtering the
    first ``per_page`` rows (what the Typesense browse did) only finds a
    speaker who appears in the very latest conversations; this keeps reading
    until the requested page is full, ``scan_cap`` is hit, or the reader's
    budget truncates the stream.

    The iterator ends the scan when it runs out — a short pull is real
    exhaustion. Locked matches are dropped unless a caller-owned recovery
    policy admits them. That caller must persist recovery on the selected page
    before returning content; skipped pages and lookahead need no writes.
    """
    wanted = page * per_page
    matches: List[Dict[str, Any]] = []
    scanned = 0
    exhausted = False
    iterator = iter(conversations)
    try:
        while scanned < scan_cap and len(matches) <= wanted:
            request_size = min(batch, scan_cap - scanned, wanted + 1 - len(matches))
            rows = list(islice(iterator, request_size))
            scanned += len(rows)
            for row in rows:
                if is_pre_pairing_quarantined(row):
                    continue
                if row.get('discarded') and not include_discarded:
                    continue
                if not conversation_matches_speaker(row, speaker_id):
                    continue
                if row.get('is_locked') and not (can_recover_locked and can_recover_locked(row)):
                    continue
                if not matches and on_first_match is not None:
                    on_first_match()
                matches.append(row)
            if len(rows) < request_size:
                exhausted = True
                break
    finally:
        close = getattr(iterator, 'close', None)
        if callable(close):
            close()
    start = (page - 1) * per_page
    items = matches[start : start + per_page]
    # A budget cut advertises another page only when this one returned rows. The
    # next page re-runs the same scan under the same budget, so after an empty
    # truncated page it could only be empty again, and a client that pages on
    # total_pages would repeat a full-budget scan on every scroll.
    has_more = (
        len(matches) > wanted
        or (not exhausted and scanned >= scan_cap)
        or bool(budget is not None and budget.truncated and items)
    )
    return {
        'items': items,
        'total_pages': page + 1 if has_more else page,
        'current_page': page,
        'per_page': per_page,
    }


def _long_plain_search_params(stripped_query: str) -> tuple[str, Dict[str, Any]]:
    if len(stripped_query.split()) < 6:
        return 'not_applicable', {}
    if not long_plain_search_guard_enabled():
        return 'disabled', {}
    return 'applied', {'num_typos': 1, 'min_len_1typo': 7, 'prefix': False}


def _verified_hits(uid, ids, include_discarded, budget):
    try:
        rows = conversations_db.get_conversations_by_id_without_photos(
            uid, ids, include_discarded=include_discarded, read_budget=budget
        )
        unreadable: set[str] = set()
        cards = search_disclosure.cards(
            uid, [r for r in rows if not r.get('is_locked')], budget=budget, unreadable=unreadable
        )
        if unreadable and budget is not None:
            budget.mark_partial()
        return cards
    except Exception as exc:
        raise ConversationSearchUnavailableError('Conversation visibility unavailable') from exc


def search_conversations(
    uid: str,
    query: str,
    page: int = 1,
    per_page: int = 10,
    include_discarded: bool = True,
    start_date: Optional[int] = None,
    end_date: Optional[int] = None,
    speaker_id: Optional[str] = None,
    *,
    include_locked: bool = False,
    read_budget: Optional[ListReadBudget] = None,
) -> Dict[str, Any]:
    # page/per_page arrive from SearchRequest where both are Optional and unbounded, so None, 0,
    # negative, or a huge value would otherwise TypeError here (len(...) >= per_page / page + 1) or trip
    # Typesense RequestMalformed and 500 the request. Clamp at this shared boundary, mirroring the
    # clamps in routers/memories.py and routers/mcp.py. Typesense caps a single page at 250 hits.
    page, per_page = clamp_conversation_search_pagination(page, per_page)
    try:
        stripped_query = query.strip() if query else ''
        has_filter_only_browse = bool(speaker_id) or start_date is not None or end_date is not None
        if not stripped_query and not has_filter_only_browse:
            return {
                'items': [],
                'total_pages': page,
                'current_page': page,
                'per_page': per_page,
            }

        filter_by = f'userId:={uid}'
        if not include_discarded:
            filter_by = filter_by + ' && discarded:=false'

        # Add date range filters if provided
        if start_date is not None:
            filter_by = filter_by + f' && created_at:>={start_date}'
        if end_date is not None:
            filter_by = filter_by + f' && created_at:<={end_date}'

        # No speaker clause is added to filter_by on purpose. transcript_segments is not part of the
        # Typesense `conversations` schema (the Firestore -> Typesense sync only carries
        # userId/created_at/discarded/started_at/finished_at/structured.*), so
        # `transcript_segments.is_user` / `.person_id` made Typesense reject the whole query with
        # 400 "Could not find a filter field named ... in the schema" and 500 every speaker-filtered
        # search. The filter is applied by conversation_matches_speaker after the router hydrates the
        # Firestore documents, which do carry transcript_segments; here speaker_id only widens the
        # browse (see has_filter_only_browse above).

        guard, guard_params = _long_plain_search_params(stripped_query)
        search_parameters = {
            'q': stripped_query or '*',
            'query_by': 'structured.overview, structured.title',
            'filter_by': filter_by,
            'sort_by': 'created_at:desc',
            'per_page': per_page,
            'page': page,
            'search_cutoff_ms': PLAIN_SEARCH_CUTOFF_MS,
            **guard_params,
        }

        search_client = _get_typesense_search_client(read_budget) if read_budget is not None else client
        started = time.monotonic()
        try:
            results: Dict[str, Any] = cast(
                Dict[str, Any],
                search_client.collections['conversations'].documents.search(search_parameters),
            )  # type: ignore[reportUnknownMemberType]  # typesense client untyped
        finally:
            elapsed = time.monotonic() - started
            OMI_CONVERSATION_PLAIN_SEARCH_TOTAL.labels(
                long_query_guard=guard, over_4s='true' if elapsed >= 4.0 else 'false'
            ).inc()
        if results.get('search_cutoff') is True:
            raise ConversationSearchUnavailableError(
                'Typesense search timed out in the index', error_class='search_cutoff'
            )
        memories: List[Dict[str, Any]] = []
        hits = results.get('hits', [])
        for item in hits:
            doc: Dict[str, Any] = item.get('document', {})
            if is_pre_pairing_quarantined(doc):
                continue
            # Exclude locked conversations entirely to prevent inference leaks
            if doc.get('is_locked', False) and not include_locked:
                continue
            try:
                # Convert all three into locals first, then assign, so a hit that fails partway is
                # never left half-converted.
                _utc_iso(int(doc['created_at']))
                _utc_iso(int(doc['started_at']))
                _utc_iso(int(doc['finished_at']))
            except (KeyError, TypeError, ValueError, OverflowError, OSError) as e:
                # One malformed/legacy indexed doc (missing, null, or out-of-range timestamp) must not
                # 500 the whole search page; skip just this hit (mirrors the per-record tolerance in
                # routers/memories.py get_memories).
                logger.warning("search_conversations skipping malformed hit uid=%s id=%s: %s", uid, doc.get('id'), e)
                continue
            if doc.get('id'):
                memories.append({'id': doc['id']})
        # The owner endpoint combines pointer-only candidates with chunk hits
        # before one hydration pass. Never return index text or highlights.
        if memories and not include_locked:
            memories = _verified_hits(uid, [item['id'] for item in memories], include_discarded, read_budget)
        # Internal discovery advances over raw hits, even if hydration or a
        # malformed index record removes every candidate. Public metadata uses
        # only visible results.
        has_more = len(hits if include_locked else memories) >= per_page
        return {
            'items': memories,
            'total_pages': page + 1 if has_more else page,
            'current_page': page,
            'per_page': per_page,
        }
    except ConversationSearchUnavailableError:
        raise
    except ListReadBudgetExhausted as e:
        raise ConversationSearchUnavailableError(
            'Typesense search temporarily unavailable', error_class=_search_error_class(e)
        ) from e
    except Exception as e:
        if _is_typesense_transient_error(e):
            # The HTTP route emits its single structured 503 attribution line.
            logger.debug('search_conversations upstream timeout/unavailable')
            raise ConversationSearchUnavailableError(
                'Typesense search temporarily unavailable', error_class=_search_error_class(e)
            ) from e
        logger.error("search_conversations unexpected error error_class=%s", _search_error_class(e))
        raise Exception("Failed to search conversations") from e


# One keyword lookup's time in the index, whoever asks. A retry would put the same work on a
# node that is already behind.
KEYWORD_READ_SECONDS = 5.0


def keyword_read_budget() -> ListReadBudget:
    return ListReadBudget(deadline_monotonic=time.monotonic() + KEYWORD_READ_SECONDS)


def keyword_search_client() -> Any:
    """A read client for one keyword lookup outside this module."""
    return _get_typesense_search_client(keyword_read_budget())


_RECALL_FIELDS = (
    'id,created_at,is_locked,pre_pairing_quarantined,home_hidden_reason,structured.title,structured.overview'
)


def _index_field(document: Dict[str, Any], name: str) -> str:
    structured = document.get('structured')
    value = structured.get(name) if isinstance(structured, dict) else document.get(f'structured.{name}')
    return value if isinstance(value, str) else ''


def _recall_conversation_ids(
    uid: str,
    plan: QueryPlan,
    *,
    limit: int,
    page: int,
    start_date: Optional[int],
    end_date: Optional[int],
    read_budget: ListReadBudget,
) -> List[str]:
    """Relevance-ranked ids; the same owner, date, lock and quarantine rules as ``search_conversations``."""
    filter_by = f'userId:={uid} && discarded:=false'
    if start_date is not None:
        filter_by += f' && created_at:>={start_date}'
    if end_date is not None:
        filter_by += f' && created_at:<={end_date}'
    page, limit = clamp_conversation_search_pagination(page, limit)
    rows = recall_documents(
        _get_typesense_search_client(read_budget),
        'conversations',
        plan,
        query_by='structured.title,structured.overview',
        filter_by=filter_by,
        include_fields=_RECALL_FIELDS,
    )
    documents = [
        Document(
            str(row['id']),
            _index_field(row, 'title'),
            _index_field(row, 'overview'),
            float(row['created_at']) if isinstance(row.get('created_at'), (int, float)) else 0.0,
        )
        for row in rows
        if not row.get('is_locked', False) and not is_pre_pairing_quarantined(row)
    ]
    ids = [hit.id for hit in rank_documents(plan, documents)[(page - 1) * limit : page * limit]]
    return [row['id'] for row in _verified_hits(uid, ids, False, read_budget)] if ids else []


def keyword_search_conversation_ids(
    uid: str,
    query: str,
    limit: int = 5,
    start_date: Optional[int] = None,
    end_date: Optional[int] = None,
    *,
    page: int = 1,
    raise_on_error: bool = False,
    read_budget: Optional[ListReadBudget] = None,
) -> List[str]:
    """Typesense keyword search returning only conversation ids, for hybrid (keyword + vector) retrieval.

    Ranked by relevance; an empty list means no title or overview covers enough of the query.
    OMI_LEXICAL_RECALL_ENABLED=false restores one newest-first search.
    Fail-open by default; raise_on_error lets chat disclose keyword degradation.
    One budget bounds ranked and plain searches together, without SDK retries.
    """
    if not query.strip():
        return []
    read_budget = read_budget or keyword_read_budget()

    plan = plan_query(query) if lexical_recall_enabled() else None
    if plan:
        try:
            return _recall_conversation_ids(
                uid, plan, limit=limit, page=page, start_date=start_date, end_date=end_date, read_budget=read_budget
            )
        except Exception as e:
            error_class = _search_error_class(e)
            logger.warning("ranked conversation keyword search failed error_class=%s", error_class)
            if isinstance(
                e, (ListReadBudgetExhausted, ConversationSearchUnavailableError)
            ) or _is_typesense_transient_error(e):
                # The index is down, so a second search would only double the wait.
                if raise_on_error:
                    raise ConversationSearchUnavailableError(
                        "Keyword index unavailable", error_class=error_class
                    ) from e
                return []
            record_fallback(
                component='other', from_mode='none', to_mode='none', reason='other', outcome='degraded', log=logger
            )

    try:
        results = search_conversations(
            uid=uid,
            query=query,
            per_page=limit,
            page=page,
            include_discarded=False,
            start_date=start_date,
            end_date=end_date,
            read_budget=read_budget,
        )
        items: List[Dict[str, Any]] = results.get('items', [])
        return [str(item['id']) for item in items if item.get('id')]
    except Exception as e:
        error_class = _search_error_class(e)
        logger.warning(
            "keyword_search_conversation_ids failed, falling back to vector-only: error_class=%s", error_class
        )
        if raise_on_error:
            raise ConversationSearchUnavailableError("Keyword index unavailable", error_class=error_class) from e
        return []


def merge_conversation_search_ids(keyword_ids: List[str], vector_ids: List[str]) -> List[str]:
    """Merge keyword and vector search results, keyword hits first (exact text matches), deduplicated."""
    return list(keyword_ids) + [cid for cid in vector_ids if cid not in keyword_ids]

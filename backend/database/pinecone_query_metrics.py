"""Best-effort, process-local Pinecone query accounting with closed label sets.

Kept independent of utils.metrics so the provider boundary does not import the
application metrics graph. All application exporters use the default registry.
"""

from collections import deque
from collections.abc import Iterator, Mapping
import re
from typing import Any

from prometheus_client import Counter

FAMILIES = frozenset({'ns1', 'ns2', 'ns3', 'ns4', 'ns_x', 'ns_tchunks', 'workstream-association-v1'})
CALLERS = frozenset(
    {
        'query_vectors',
        'query_vectors_by_metadata',
        'query_workstream_association_candidates',
        'find_similar_memories',
        'query_memory_vector_candidates',
        'find_similar_x_posts',
        'search_screen_activity_vectors',
        'search_action_items_by_vector',
        'find_similar_action_items',
        'search_transcript_chunks',
        'account_purge_verify',
        'new_owner_route_probe',
    }
)
STATUS_CLASSES = frozenset({'429', '4xx', '5xx', 'timeout', 'other'})
_TIMEOUT_MRO_BASES = frozenset(
    {
        ('urllib3.exceptions', 'TimeoutError'),
        ('httpx', 'TimeoutException'),
        ('requests.exceptions', 'Timeout'),
    }
)
# urllib3==2.8 subclasses NewConnectionError (and NameResolutionError) from ConnectTimeoutError;
# connection refused and DNS failures are transport errors, not timeouts.
_NON_TIMEOUT_MRO_BASES = frozenset({('urllib3.exceptions', 'NewConnectionError')})
# urllib3 Retry(..., raise_on_status=True) formats ResponseError.SPECIFIC_ERROR from integer response.status.
_URLLIB3_RESPONSE_ERROR_STATUS_RE = re.compile(r'too many ([45]\d\d) error responses')

QUERIES = Counter(
    'omi_pinecone_queries_total',
    'Pinecone provider query attempts by shared namespace family, routed mode and bounded caller',
    ['family', 'route_mode', 'caller'],
)
QUERY_ERRORS = Counter(
    'omi_pinecone_query_errors_total',
    'Failed Pinecone provider queries by shared namespace family, routed mode, bounded caller and status class',
    ['family', 'route_mode', 'caller', 'status_class'],
)
READ_UNITS = Counter(
    'omi_pinecone_read_units_total',
    'Pinecone read units reported on successful query responses',
    ['family', 'route_mode', 'caller'],
)
MISSING_USAGE = Counter(
    'omi_pinecone_query_missing_usage_total',
    'Successful Pinecone queries without read-unit usage; no units are inferred',
    ['family', 'route_mode', 'caller'],
)
HISTORICAL_KEYWORD_SEARCHES = Counter(
    'omi_pinecone_historical_keyword_searches_total',
    'Historical keyword searches replacing the mixed-search Pinecone query',
    ['outcome', 'window_full'],
)
METERING_ERRORS = Counter('omi_pinecone_query_metering_errors_total', 'Swallowed Pinecone query metering errors')


def record_metering_error() -> None:
    try:
        METERING_ERRORS.inc()
    except Exception:
        pass


def _field(value: Any, name: str) -> Any:
    return value.get(name) if isinstance(value, Mapping) else getattr(value, name, None)


def _iter_error_chain(error: BaseException | None) -> Iterator[BaseException]:
    if error is None:
        return
    queue: deque[BaseException] = deque([error])
    seen: set[int] = set()
    while queue and len(seen) < 16:
        current = queue.popleft()
        identity = id(current)
        if identity in seen:
            continue
        seen.add(identity)
        yield current
        cause = current.__cause__
        if isinstance(cause, BaseException) and id(cause) not in seen:
            queue.append(cause)
        # urllib3 MaxRetryError attaches the underlying ReadTimeoutError/ConnectTimeoutError to .reason.
        reason = getattr(current, 'reason', None)
        if isinstance(reason, BaseException) and id(reason) not in seen:
            queue.append(reason)


def _valid_error_http_status(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 400 <= value <= 599 else None


def _urllib3_response_error_status(error: BaseException) -> int | None:
    if not any(
        (cls.__module__, cls.__name__) == ('urllib3.exceptions', 'ResponseError') for cls in type(error).__mro__
    ):
        return None
    if not error.args or not isinstance(error.args[0], str):
        return None
    match = _URLLIB3_RESPONSE_ERROR_STATUS_RE.fullmatch(error.args[0])
    if match is None:
        return None
    return _valid_error_http_status(int(match.group(1)))


def _http_status_from_error(error: BaseException) -> int | None:
    for attr in ('status', 'status_code'):
        code = _valid_error_http_status(getattr(error, attr, None))
        if code is not None:
            return code
    response = getattr(error, 'response', None)
    if response is not None:
        for attr in ('status_code', 'status'):
            code = _valid_error_http_status(getattr(response, attr, None))
            if code is not None:
                return code
    http_resp = getattr(error, 'http_resp', None)
    if http_resp is not None:
        code = _valid_error_http_status(getattr(http_resp, 'status', None))
        if code is not None:
            return code
    return _urllib3_response_error_status(error)


def _is_timeout_error(error: BaseException) -> bool:
    if isinstance(error, TimeoutError):
        return True
    mro = {(cls.__module__, cls.__name__) for cls in type(error).__mro__}
    if mro & _NON_TIMEOUT_MRO_BASES:
        return False
    return bool(mro & _TIMEOUT_MRO_BASES)


def classify_query_error(error: BaseException | None) -> str:
    """Classify a failed provider query into a closed, PII-free status class.

    Inspects only typed status attributes and exception classes; never parses
    provider response bodies or exception message text.
    """
    chain = list(_iter_error_chain(error))
    for current in chain:
        status = _http_status_from_error(current)
        if status is None:
            continue
        if status == 429:
            return '429'
        if 400 <= status < 500:
            return '4xx'
        if 500 <= status < 600:
            return '5xx'
    if any(_is_timeout_error(current) for current in chain):
        return 'timeout'
    return 'other'


def record_query(
    family: str,
    routed_namespace: str,
    caller: str,
    response: Any,
    *,
    succeeded: bool,
    error: BaseException | None = None,
) -> None:
    """No network, logs, retries or owner labels; never affect provider outcomes."""
    try:
        labels = (
            family if family in FAMILIES else 'other',
            'legacy' if routed_namespace == family else 'partitioned',
            caller if caller in CALLERS else 'other',
        )
        QUERIES.labels(*labels).inc()
        if not succeeded:
            status_class = classify_query_error(error)
            QUERY_ERRORS.labels(*labels, status_class).inc()
            return
        units = _field(_field(response, 'usage'), 'read_units')
        if units is None:
            MISSING_USAGE.labels(*labels).inc()
            return
        # The pinned 7.3.0 SDK's Usage.read_units schema is integer-only.
        if isinstance(units, bool) or not isinstance(units, int) or units < 0:
            raise ValueError('Invalid Pinecone read-unit usage')
        READ_UNITS.labels(*labels).inc(units)
    except Exception:
        record_metering_error()

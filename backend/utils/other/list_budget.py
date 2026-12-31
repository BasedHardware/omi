"""Request-scoped budget for bounded list GET reads.

GET /v1/action-items, GET /v1/conversations, and GET /v3/memories can each
drive aggregate Firestore work that outlives the edge request budget
(``HTTP_GET_TIMEOUT``, 30s in prod) and come back as a bare middleware 504
(#11831). A :class:`ListReadBudget` is created once per request at the route
and threaded through the route's read path. It owns:

* a monotonic wall-clock deadline derived from the request start (leaving
  headroom under the middleware cutoff for response serialization),
* a remaining document allowance charged with every row that actually
  crosses the wire (including rows a Firestore ``offset()`` skips and rows a
  scan walks past without emitting),
* aggregate counters for telemetry (route, documents scanned, elapsed), and
* a typed exhaustion outcome (:class:`ListReadBudgetExhausted`).

Route adapters keep their query/pagination semantics; this module never
builds queries or response shapes. Exhaustion must map to the route's
explicit truncated outcome (``X-Omi-List-Truncated`` response header, plus
the optional ``truncated`` field on ``ActionItemsResponse``) — never to a
silent partial page that looks complete, and never to a catch-all handler
for unrelated exceptions. Only deadline exceptions raised by calls that were
given a budget-derived timeout are converted here; every other error keeps
its existing status.
"""

from __future__ import annotations

import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Iterable, Iterator, List, Optional

try:  # google-api_core ships with google-cloud-firestore
    from google.api_core.exceptions import DeadlineExceeded as _FirestoreDeadlineExceeded  # type: ignore[assignment]
except ImportError:  # pragma: no cover - defensive, the dependency is pinned

    class _FirestoreDeadlineExceeded(Exception):  # type: ignore[no-redef]
        """Fallback when google-api-core is unavailable."""


from database.firestore_retry import FIRESTORE_NO_RETRY

# Response header set on the three list routes when the read was cut short by
# the budget. Conversations and memories return bare arrays — the wire body
# cannot grow an envelope without breaking released clients — so the header is
# the truncation surface for those routes.
OMI_LIST_TRUNCATED_HEADER = 'X-Omi-List-Truncated'
# Response-header value. String (not bool) so intermediate proxies keep it verbatim.
OMI_LIST_TRUNCATED_VALUE = 'true'

# Middleware state key stamped by TimeoutMiddleware at request start so the
# internal deadline accounts for time spent before the route handler ran
# (auth, middleware chain) instead of restarting the clock mid-request.
REQUEST_STARTED_MONOTONIC_STATE_KEY = 'omi_request_started_monotonic'

# Serialization headroom kept between the internal read deadline and the
# middleware's hard cutoff: the response for a full 500–1000 item page must
# still serialize and flush after the last Firestore RPC returns.
LIST_READ_SERIALIZATION_HEADROOM_SECONDS = 6.0
# Internal read deadline used when HTTP_GET_TIMEOUT is not configured (the
# middleware then falls back to a 120s default; 24s stays safely inside it).
LIST_READ_DEFAULT_BUDGET_SECONDS = 24.0
# Aggregate document allowance across every query, window, and fallback in one
# request. Primary bound is the deadline; this stops pathological doc churn
# (re-scanned expansion windows, huge offsets) from billing unbounded reads.
LIST_READ_DEFAULT_MAX_DOCUMENTS = 25_000
# Do not start an RPC that cannot possibly finish before the deadline.
LIST_READ_MIN_RPC_SECONDS = 0.05
# Do not start a list page at all with less than this left: the read could only
# exhaust mid-RPC, so the route answers its empty truncated page instead.
LIST_READ_MIN_PAGE_SECONDS = 1.0
CONVERSATION_SEARCH_READ_BUDGET_SECONDS = 5.75

BudgetExhaustionReason = str  # 'deadline' | 'documents'

# Set by a dispatcher before it queues a request's work on an executor. Every budget built
# under it ends no later than one list-read allowance after that moment, so queue delay is
# charged even where a handler starts its own clock. Shorter stage budgets are unchanged.
dispatched_monotonic: ContextVar[Optional[float]] = ContextVar('omi_dispatched_monotonic', default=None)


def indexed_list_reads_enabled() -> bool:
    """Dark rollout of index-gated memory and slim conversation list reads."""
    return os.getenv('OMI_INDEXED_LIST_READS_ENABLED', '').strip().lower() in {'1', 'true', 'on', 'yes'}


def canonical_demand_window_enabled() -> bool:
    """Size raw canonical reads to page demand without changing candidate policy."""
    return os.getenv('OMI_CANONICAL_DEMAND_WINDOW_ENABLED', '').strip().lower() != 'false'


def canonical_scan_window_size(demand: int, raw_chunk: int, *, indexed: bool, filtered: bool = False) -> int:
    """Keep indexed batching unchanged; remove only surplus raw candidates."""
    if indexed:
        return min(500, demand)
    return min(raw_chunk, demand) if canonical_demand_window_enabled() and not filtered else raw_chunk


def _env_float(name: str) -> Optional[float]:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _env_int(name: str) -> Optional[int]:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def resolve_list_read_budget_seconds() -> float:
    """Internal read deadline for one list request.

    ``OMI_LIST_READ_BUDGET_SECONDS`` wins outright (tests and operators).
    Otherwise derive from the middleware's GET cutoff minus the serialization
    headroom, capped at the default.
    """
    override = _env_float('OMI_LIST_READ_BUDGET_SECONDS')
    if override is not None:
        return max(0.0, override)
    http_get = _env_float('HTTP_GET_TIMEOUT')
    if http_get is not None and http_get > 0:
        return min(LIST_READ_DEFAULT_BUDGET_SECONDS, max(1.0, http_get - LIST_READ_SERIALIZATION_HEADROOM_SECONDS))
    return LIST_READ_DEFAULT_BUDGET_SECONDS


def resolve_list_read_max_documents(*, owner_uid: Optional[str] = None, context: Any = None) -> int:
    """Single injectable document-limit authority for request budgets.

    API routes supply the authenticated owner and authorization context, never
    a client header/query identity. A future api_max_reads_per_request entitlement
    belongs here; no plan lookup or extra read is performed today. Existing env
    overrides and the 25,000-document fallback keep their released semantics.
    """
    override = _env_int('OMI_LIST_READ_MAX_DOCUMENTS')
    if override is not None and override > 0:
        return override
    return LIST_READ_DEFAULT_MAX_DOCUMENTS


class ListReadBudgetExhausted(Exception):
    """The request's list-read budget ran out; the read must return truncated.

    Distinct from every other exception on purpose: only deadline exceptions
    raised by RPCs that were given a budget-derived timeout (and document
    allowances charged here) produce it. Firestore/auth/validation failures
    never become truncation.
    """

    def __init__(self, reason: BudgetExhaustionReason):
        super().__init__(f"list read budget exhausted: {reason}")
        self.reason = reason


class ListReadBudget:
    """One request's wall-clock and document allowance for list reads."""

    def __init__(
        self,
        *,
        deadline_monotonic: float,
        max_documents: int = LIST_READ_DEFAULT_MAX_DOCUMENTS,
        route: str = '',
        clock: Callable[[], float] = time.monotonic,
        started_monotonic: Optional[float] = None,
        strict_documents: bool = False,
    ) -> None:
        self.route = route
        dispatched = dispatched_monotonic.get()
        if dispatched is not None:
            deadline_monotonic = min(deadline_monotonic, dispatched + resolve_list_read_budget_seconds())
        self._deadline = float(deadline_monotonic)
        self._started = float(started_monotonic if started_monotonic is not None else deadline_monotonic)
        self._remaining_documents = int(max_documents)
        self._max_documents = int(max_documents)
        self._clock = clock
        self._scan_cap: Optional[int] = None
        self._scan_rows = 0
        self._scan_reserve = 0
        self._scan_cap_reached = False
        self._scan_truncated = False
        # First exhaustion reason wins; a read that already reported truncation
        # stays truncated.
        self._exhaustion: Optional[BudgetExhaustionReason] = None
        # Aggregate counters (telemetry only — never user-identifying).
        self.docs_scanned = 0
        # A page reader may consume the exception and return a truncated page.
        # Keep the underlying SDK deadline distinct from our own clock expiring.
        self.firestore_deadline_operation: str | None = None
        # Request-relative observations only. No stage affects read admission.
        self.first_candidate_s: float | str = 'unreached'
        self.first_primary_group_s: float | str = 'unreached'
        self.first_resumable_prefix_s: float | str = 'unreached'
        self._list_scan: tuple[int, int | None] = (0, None)
        self._list_markers: tuple[int, int | None] = (0, None)
        self.visibility_pending = False
        self.visibility_incomplete = False
        self.visibility_checked_rows = 0
        self.large_conversation_page = False
        self.require_full_conversation_page = False
        self.standard_conversation_page = False
        self.used_deadline_queries = False
        # Sticky across Home branches and replays, even if no row reaches the router.
        self.home_v1_projection = False
        self.home_v1_refill_rows = 0
        self.home_v1_replay = False
        self.strict_documents = strict_documents
        # Opt in only for routes whose nested SDK queries all have known bounds.
        self.require_bounded_queries = False

    def begin_list_markers(self, now_ns: int) -> None:
        self._list_markers = (self._list_markers[0], now_ns)

    def end_list_markers(self, now_ns: int) -> None:
        self._list_markers = (self.list_markers_at(now_ns), None)

    def list_markers_at(self, now_ns: int) -> int:
        elapsed, started = self._list_markers
        return elapsed if started is None else elapsed + now_ns - started

    @property
    def list_markers_ns(self) -> int:
        return self.list_markers_at(time.perf_counter_ns())

    def begin_list_scan(self, now_ns: int) -> None:
        self._list_scan = (self._list_scan[0], now_ns)

    def end_list_scan(self, now_ns: int) -> None:
        elapsed, started = self._list_scan
        if started is not None:
            self._list_scan = (elapsed + now_ns - started, None)

    @property
    def list_scan_ns(self) -> int:
        # One reader worker publishes both values together. A deadline can
        # sample its open interval without waiting for it or committing time twice.
        elapsed, started = self._list_scan
        return elapsed if started is None else elapsed + time.perf_counter_ns() - started

    @classmethod
    def for_request(
        cls,
        request: Any,
        *,
        route: str,
        seconds: Optional[float] = None,
        max_documents: Optional[int] = None,
        owner_uid: Optional[str] = None,
        context: Any = None,
        clock: Callable[[], float] = time.monotonic,
        strict_documents: bool = False,
    ) -> "ListReadBudget":
        """Build the route's budget from the middleware-stamped request start."""
        started = None
        state = getattr(request, 'state', None)
        if state is not None:
            started = getattr(state, REQUEST_STARTED_MONOTONIC_STATE_KEY, None)
        now = clock()
        if started is None or float(started) > now:
            # Direct handler calls (tests) have no middleware stamp.
            started = now
        budget_seconds = resolve_list_read_budget_seconds() if seconds is None else max(0.0, float(seconds))
        docs = (
            resolve_list_read_max_documents(owner_uid=owner_uid, context=context)
            if max_documents is None
            else int(max_documents)
        )
        return cls(
            deadline_monotonic=float(started) + budget_seconds,
            max_documents=docs,
            route=route,
            clock=clock,
            started_monotonic=float(started),
            strict_documents=strict_documents,
        )

    # -- inspection ---------------------------------------------------------

    @property
    def truncated(self) -> bool:
        """True once any charge or deadline check exhausted this budget."""
        return self._exhaustion is not None or self._scan_cap_reached or self._scan_truncated

    @property
    def scan_cap_enabled(self) -> bool:
        return self._scan_cap is not None

    @property
    def scan_cap_reached(self) -> bool:
        return self._scan_cap_reached

    @property
    def remaining_scan_rows(self) -> Optional[int]:
        if self._scan_cap is None:
            return None
        return max(0, self._scan_cap - self._scan_rows)

    @property
    def available_scan_rows(self) -> Optional[int]:
        remaining = self.remaining_scan_rows
        if remaining is None:
            return None
        return max(0, remaining - self._scan_reserve)

    def enable_scan_cap(self, max_scan_rows: int) -> None:
        """Bound subsequent data reads without counting earlier authorization reads."""
        bounded = int(max_scan_rows)
        if bounded < 1:
            raise ValueError('max_scan_rows must be positive')
        self._scan_cap = bounded

    def reserve_scan_rows(self, documents: int) -> None:
        """Keep part of the search allowance for a later read stage."""
        self._scan_reserve = max(0, int(documents))

    def mark_partial(self) -> None:
        """A bounded source has more candidates. Other stages can still read."""
        self._scan_truncated = True

    def mark_scan_truncated(self) -> None:
        """Record a partial search page when a stage uses its reserved allowance."""
        if self._scan_cap is not None:
            self._scan_truncated = True

    @property
    def exhaustion_reason(self) -> Optional[BudgetExhaustionReason]:
        return self._exhaustion

    @property
    def elapsed_seconds(self) -> float:
        return max(0.0, self._clock() - self._started)

    @property
    def remaining_seconds(self) -> float:
        return self._deadline - self._clock()

    @property
    def remaining_documents(self) -> int:
        return max(0, self._remaining_documents)

    @property
    def max_documents(self) -> int:
        return self._max_documents

    # -- accounting ---------------------------------------------------------

    @contextmanager
    def reserve_time(self, seconds: float) -> Iterator[None]:
        """Stop a scan early enough to verify its rows under the original deadline."""
        deadline = self._deadline
        previous = self._exhaustion
        self._deadline -= max(0.0, min(seconds, self.remaining_seconds / 2))
        try:
            yield
        finally:
            self._deadline = deadline
            if previous is None and self._exhaustion == 'deadline' and self.remaining_seconds > 0:
                # Only the scan ran out of time. Keep truncation sticky while
                # allowing the verification reads to charge the same budget.
                self._exhaustion = None
                self.mark_partial()

    @contextmanager
    def reserve_documents(self, documents: int) -> Iterator[None]:
        """Hold back reads for a later check. They stay payable even if this stage overshoots."""
        previous = self._exhaustion
        self._remaining_documents -= documents
        try:
            yield
        finally:
            self._remaining_documents += documents
            if documents and previous is None and self._exhaustion in (None, 'documents'):
                self._remaining_documents = max(self._remaining_documents, documents)
                if self._exhaustion:
                    self._exhaustion = None
                    self.mark_partial()

    def set_document_limit(self, limit: int) -> None:
        """Change the ceiling without resetting charges, deadlines or exhaustion."""
        self._remaining_documents += limit - self._max_documents
        self._max_documents = limit

    def mark_exhausted(self, reason: BudgetExhaustionReason) -> None:
        """Flag truncation without raising; partial results still ship."""
        if self._exhaustion is None:
            self._exhaustion = reason

    def resume_after_query_deadline(self, *, partial: bool, can_retry: bool) -> bool:
        """Return whether the caller must replay a scan after an early SDK deadline.

        Keep all charges and the original clock. Only a full replay can discard
        the failed scan's truncation, never a page with a consumed checkpoint.
        """
        if self._exhaustion != 'deadline' or self.firestore_deadline_operation != 'query_stream':
            return False
        if self.remaining_seconds <= LIST_READ_MIN_RPC_SECONDS or not (partial or can_retry):
            raise ListReadBudgetExhausted('deadline')
        self._exhaustion = None
        self.firestore_deadline_operation = None
        if partial:
            self.mark_partial()
        return not partial

    def check(self) -> None:
        """Raise :class:`ListReadBudgetExhausted` if the budget is spent."""
        if self._exhaustion is not None:
            raise ListReadBudgetExhausted(self._exhaustion)
        if self._remaining_documents < 0:
            self._exhaustion = 'documents'
            raise ListReadBudgetExhausted('documents')
        # Once the scan ceiling has been charged, callers still need to filter
        # and serialize the rows already fetched. The budgeted read helpers
        # enforce the zero remaining scan allowance before starting another RPC.
        if not self._scan_cap_reached and self._clock() >= self._deadline:
            self._exhaustion = 'deadline'
            raise ListReadBudgetExhausted('deadline')

    def charge(self, documents: int = 1) -> None:
        """Charge rows that crossed the wire (emitted, suppressed, or skipped)."""
        if documents <= 0:
            self.check()
            return
        self.docs_scanned += int(documents)
        self._remaining_documents -= int(documents)
        if self._scan_cap is not None:
            self._scan_rows += int(documents)
            if self._scan_rows >= self._scan_cap:
                self._scan_cap_reached = True
        self.check()

    def charge_scan_rows(self, documents: int) -> None:
        """Count billed point reads that returned no document snapshot."""
        if documents <= 0 or self._scan_cap is None:
            return
        self._scan_rows += int(documents)
        if self._scan_rows >= self._scan_cap:
            self._scan_cap_reached = True

    def mark_scan_cap_reached(self) -> None:
        """Record that the search stopped at its configured row ceiling."""
        if self._scan_cap is not None:
            self._scan_cap_reached = True

    # -- Firestore plumbing --------------------------------------------------

    def rpc_timeout(self) -> float:
        """Per-RPC timeout so a blocked call surfaces at the internal deadline.

        The middleware's hard cutoff stays the outer bound; this value makes
        the Firestore client itself raise ``DeadlineExceeded`` a headroom
        before that, which callers map to the truncated outcome.
        """
        if _strict_document_budget(self):
            self.check()
            if self.remaining_documents == 0:
                self.mark_exhausted('documents')
                raise ListReadBudgetExhausted('documents')
        remaining = self.remaining_seconds
        if remaining <= LIST_READ_MIN_RPC_SECONDS:
            self._exhaustion = 'deadline'
            raise ListReadBudgetExhausted('deadline')
        return remaining

    # -- telemetry -----------------------------------------------------------

    def observe(self, outcome: str) -> None:
        """Record route, documents scanned, and elapsed for this read.

        Labels carry only the route and outcome — never uid, query, payload,
        or raw URL fragments.
        """
        from utils.metrics import LIST_READ_DOCUMENTS_TOTAL, LIST_READ_REQUEST_TOTAL, LIST_READ_SECONDS

        if not self.route:
            return
        elapsed = self.elapsed_seconds
        LIST_READ_REQUEST_TOTAL.labels(route=self.route, outcome=outcome).inc()
        LIST_READ_DOCUMENTS_TOTAL.labels(route=self.route).inc(self.docs_scanned)
        LIST_READ_SECONDS.labels(route=self.route).observe(elapsed)


def list_read_budget_for_request(
    request: Any,
    *,
    route: str,
    seconds: Optional[float] = None,
    max_documents: Optional[int] = None,
    owner_uid: Optional[str] = None,
    context: Any = None,
    clock: Callable[[], float] = time.monotonic,
    strict_documents: bool = False,
) -> ListReadBudget:
    """Route-facing factory: the one budget shared by a list GET's reads."""
    return ListReadBudget.for_request(
        request,
        route=route,
        seconds=seconds,
        max_documents=max_documents,
        owner_uid=owner_uid,
        context=context,
        clock=clock,
        strict_documents=strict_documents,
    )


def _strict_document_budget(budget: Any) -> bool:
    return getattr(budget, 'strict_documents', False) is True


def _strict_query_window(query: Any, budget: ListReadBudget) -> Any:
    if not _strict_document_budget(budget):
        return query
    existing = getattr(query, '_limit', None)
    allowed = min(existing, budget.remaining_documents) if isinstance(existing, int) else budget.remaining_documents
    return query.limit(allowed)


def _scan_limited_query(query: Any, budget: ListReadBudget) -> Any:
    """Apply the remaining search row allowance to a Firestore query."""
    remaining = budget.available_scan_rows
    if remaining is None:
        return query
    if remaining <= 0:
        if budget.remaining_scan_rows == 0:
            budget.mark_scan_cap_reached()
        else:
            budget.mark_scan_truncated()
        return None
    existing = getattr(query, '_limit', None)
    allowed = min(existing, remaining) if isinstance(existing, int) else remaining
    limit = getattr(query, 'limit', None)
    return limit(allowed) if callable(limit) else query


def budgeted_stream_list(query: Any, budget: Optional[ListReadBudget]) -> List[Any]:
    """Materialize ``query.stream()`` under the budget.

    With a budget the stream gets the derived per-RPC timeout, its documents
    are charged, and a deadline exception from that call becomes the typed
    exhaustion. Without a budget the call is unchanged (legacy callers and
    pre-budget test fakes).
    """
    if budget is None:
        return list(query.stream())
    timeout = budget.rpc_timeout()
    query = _strict_query_window(query, budget)
    query = _scan_limited_query(query, budget)
    if query is None:
        return []
    try:
        iterator = query.stream(timeout=timeout, retry=FIRESTORE_NO_RETRY)
    except TypeError:
        # Test fakes predating the budget seam do not accept a timeout kwarg;
        # the deadline still bites on the next charge/check.
        iterator = query.stream()
    except _FirestoreDeadlineExceeded as exc:
        # A client that starts the RPC eagerly raises here instead of mid-iteration.
        budget.firestore_deadline_operation = 'query_stream'
        budget.mark_exhausted('deadline')
        raise ListReadBudgetExhausted('deadline') from exc
    docs: List[Any] = []
    exhausted: Optional[_FirestoreDeadlineExceeded] = None
    scan_capped = budget.scan_cap_enabled
    try:
        try:
            # Accumulate the full bounded page so the charge equals the rows
            # the RPC physically fetched; a streaming loop abandoned at the
            # allowance would under-count them (budget == physical reads).
            stream = iter(iterator)
            while True:
                if budget.available_scan_rows == 0:
                    if budget.remaining_scan_rows == 0:
                        budget.mark_scan_cap_reached()
                    else:
                        budget.mark_scan_truncated()
                    break
                try:
                    doc = next(stream)
                except StopIteration:
                    break
                docs.append(doc)
                if scan_capped:
                    budget.charge(1)
        except _FirestoreDeadlineExceeded as exc:
            exhausted = exc
            budget.firestore_deadline_operation = 'query_stream'
            budget.mark_exhausted('deadline')
        finally:
            close = getattr(iterator, 'close', None)
            if callable(close):
                close()
        if not scan_capped and (docs or _strict_document_budget(budget)):
            budget.charge(max(1, len(docs)) if _strict_document_budget(budget) else len(docs))
        elif not docs and not scan_capped:
            budget.check()
    except ListReadBudgetExhausted as exc:
        setattr(exc, 'partial_snapshots', docs)
        raise
    if exhausted is not None:
        failure = ListReadBudgetExhausted('deadline')
        setattr(failure, 'partial_snapshots', docs)
        raise failure from exhausted
    return docs


def budgeted_get_all(
    client: Any, refs: Iterable[Any], budget: Optional[ListReadBudget], *, field_paths: Optional[List[str]] = None
) -> List[Any]:
    """Materialize ``client.get_all(refs)`` under the budget.

    ``field_paths`` (when given) is the read's projection, as on a query's ``select``.
    """
    ref_list = list(refs)
    projection = {'field_paths': field_paths} if field_paths else {}
    if budget is None:
        return list(client.get_all(ref_list, **projection))
    original_ref_count = len(ref_list)
    remaining_scan_rows = budget.available_scan_rows
    if remaining_scan_rows is not None:
        if remaining_scan_rows <= 0:
            if budget.remaining_scan_rows == 0:
                budget.mark_scan_cap_reached()
            else:
                budget.mark_scan_truncated()
            return []
        if len(ref_list) > remaining_scan_rows:
            ref_list = ref_list[:remaining_scan_rows]
    timeout = budget.rpc_timeout()
    if _strict_document_budget(budget) and len(ref_list) > budget.remaining_documents:
        budget.mark_exhausted('documents')
        raise ListReadBudgetExhausted('documents')
    try:
        snapshots = list(client.get_all(ref_list, timeout=timeout, retry=FIRESTORE_NO_RETRY, **projection))
    except TypeError:
        snapshots = list(client.get_all(ref_list, **projection))
    except _FirestoreDeadlineExceeded as exc:
        budget.firestore_deadline_operation = 'batch_get'
        budget.mark_exhausted('deadline')
        raise ListReadBudgetExhausted('deadline') from exc
    try:
        budget.charge(len(snapshots))
        budget.charge_scan_rows(len(ref_list) - len(snapshots))
    except ListReadBudgetExhausted as exc:
        # The documents already crossed the wire. Historical hydration reads
        # them back off the exception so a charge that lands on the last
        # document still ships that prefix instead of dropping the fetch.
        setattr(exc, 'partial_snapshots', snapshots)
        raise
    if original_ref_count > len(ref_list):
        if budget.remaining_scan_rows == 0:
            budget.mark_scan_cap_reached()
        else:
            budget.mark_scan_truncated()
    return snapshots


def budgeted_document_get(
    reference: Any,
    budget: Optional[ListReadBudget],
    *,
    transaction: Any = None,
    field_paths: Optional[List[str]] = None,
    max_timeout: Optional[float] = None,
) -> Any:
    """``reference.get()`` under the budget."""
    read_options: dict[str, Any] = {'transaction': transaction} if transaction is not None else {}
    if field_paths is not None:
        read_options['field_paths'] = field_paths
    if budget is None:
        return reference.get(**read_options)
    if budget.available_scan_rows == 0:
        if budget.remaining_scan_rows == 0:
            budget.mark_scan_cap_reached()
        else:
            budget.mark_scan_truncated()
        raise ListReadBudgetExhausted('scan_cap')
    timeout = budget.rpc_timeout()
    if max_timeout is not None:
        timeout = min(timeout, max_timeout)
    try:
        snapshot = reference.get(**read_options, timeout=timeout, retry=FIRESTORE_NO_RETRY)
    except TypeError:
        snapshot = reference.get(**read_options)
    except _FirestoreDeadlineExceeded as exc:
        budget.firestore_deadline_operation = 'document_get'
        budget.mark_exhausted('deadline')
        raise ListReadBudgetExhausted('deadline') from exc
    if _strict_document_budget(budget) or getattr(snapshot, 'exists', False):
        budget.charge(1)
    else:
        budget.charge_scan_rows(1)
    return snapshot


_STREAM_RETRY_UNSET = object()


def budgeted_stream_iter(
    query: Any, budget: Optional[ListReadBudget], *, retry: Any = _STREAM_RETRY_UNSET, transaction: Any = None
) -> Iterable[Any]:
    """Iterate ``query.stream()`` lazily under the budget, charging per row.

    Unlike :func:`budgeted_stream_list` the rows fetched before exhaustion are
    still yielded to the caller, so a page cut mid-stream can keep its honest
    prefix. Deadline exceptions from the budget-derived RPC timeout become the
    typed exhaustion after the partial rows have been produced.

    ``retry`` is forwarded to ``query.stream`` only when given; an omitted
    retry means the shared no-retry policy (:data:`FIRESTORE_NO_RETRY`) for
    budgeted streams, since Firestore's default query retry also retries
    ``DeadlineExceeded`` and would restart the derived timeout. A bounded
    scan may still pass an explicit retry that excludes it.

    ``transaction`` (when given) reads at that transaction's snapshot.
    """
    in_transaction = {} if transaction is None else {'transaction': transaction}
    if budget is None:
        yield from query.stream(**in_transaction)
        return
    timeout = budget.rpc_timeout()
    query = _strict_query_window(query, budget)
    query = _scan_limited_query(query, budget)
    if query is None:
        return
    stream_kwargs = {'timeout': timeout, 'retry': FIRESTORE_NO_RETRY, **in_transaction}
    if retry is not _STREAM_RETRY_UNSET:
        stream_kwargs['retry'] = retry
    try:
        iterator = query.stream(**stream_kwargs)
    except TypeError:
        if in_transaction:
            raise
        try:
            # Test fakes predating the retry seam accept timeout only.
            iterator = query.stream(timeout=timeout)
        except TypeError:
            # Test fakes predating the budget seam do not accept a timeout kwarg.
            iterator = query.stream()
    except _FirestoreDeadlineExceeded as exc:
        budget.firestore_deadline_operation = 'query_stream'
        budget.mark_exhausted('deadline')
        raise ListReadBudgetExhausted('deadline') from exc
    iterator = iter(iterator)
    emitted = False
    try:
        while True:
            if budget.available_scan_rows == 0:
                if budget.remaining_scan_rows == 0:
                    budget.mark_scan_cap_reached()
                else:
                    budget.mark_scan_truncated()
                return
            try:
                doc = next(iterator)
            except StopIteration:
                if not emitted and _strict_document_budget(budget):
                    budget.charge(1)
                return
            except _FirestoreDeadlineExceeded as exc:
                budget.firestore_deadline_operation = 'query_stream'
                budget.mark_exhausted('deadline')
                raise ListReadBudgetExhausted('deadline') from exc
            budget.charge(1)
            emitted = True
            yield doc
    finally:
        close = getattr(iterator, 'close', None)
        if callable(close):
            close()


def apply_truncation_header(headers: Any, budget: Optional[ListReadBudget]) -> None:
    """Set the documented truncation header on a mutable header mapping."""
    if budget is not None and budget.truncated:
        headers[OMI_LIST_TRUNCATED_HEADER] = OMI_LIST_TRUNCATED_VALUE


def finish_list_budget(response: Any, budget: ListReadBudget) -> None:
    """Stamp the truncation header on the response (when one exists) and record the outcome."""
    if response is not None:
        apply_truncation_header(response.headers, budget)
    budget.observe('truncated' if budget.truncated else 'complete')

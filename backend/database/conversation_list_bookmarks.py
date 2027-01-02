"""Count-verified server bookmarks for offset conversation-list pages (SCA-6364).

An offset page bills every skipped row. After a page is served, the ordered
``(sort value, doc id)`` of every storage row it scanned is kept in Redis under
the page's start offset. A later request at offset ``o`` inside that range has a
*candidate* anchor: the stored row at position ``o - 1``. The candidate is never
trusted. One ``count()`` of the rows at or before the anchor, read in the same
read-only transaction as the first window, proves the anchor sits exactly at
``o``; only then does ``start_after(anchor)`` replace ``offset(o)``. At one
snapshot both queries yield the same rows, so page content never changes.

``conversation_list_bookmark_shadow`` keeps serving offset pages and measures
the proof and the first-window parity; ``conversation_list_bookmark`` serves
proven pages. Both are per-uid Firestore read levers; 0 restores the offset path
on the next request, and nothing persists past the 15-minute key TTL.

A proof that outruns the page's remaining budget is a degradation, not an
error: the offset page is served instead (at the same snapshot when the count
times out, so the rows, their order and ``has_more`` are the plain offset page's).
A bookmark deadline is never logged at WARNING or above with a traceback, because
a cloud text handler splits one and Cloud Error Reporting groups the traceback
line as an outage (SCA-6888).

Implicit state: ``clbm:{uid}:{scope}`` holds the last four scanned pages. It is
keyed by owner and the full query scope, last write wins, and it is never
authoritative: a stale, crossed or lost entry can only cause an offset fallback.
"""

# LIFECYCLE: permanent

import json
import logging
import math
import random
import zlib
from datetime import datetime, timezone
from typing import Any, Callable, List, Optional, Sequence, Tuple

from google.api_core.datetime_helpers import DatetimeWithNanoseconds
from google.api_core.exceptions import DeadlineExceeded, GoogleAPICallError
from google.cloud import firestore
from prometheus_client import REGISTRY, Counter

from config.firestore_read_levers import lever_enabled
from database.conversation_markers import ConversationMarkersUnavailable
from database.firestore_retry import FIRESTORE_NO_RETRY
from database.redis_connection import create_bounded_redis_client
from utils.conversation_page_cursor import BookmarkDict, query_scope

logger = logging.getLogger(__name__)

SHADOW_LEVER = 'conversation_list_bookmark_shadow'
SERVE_LEVER = 'conversation_list_bookmark'
# Offset list routes this applies to; any other caller keeps the plain offset query.
ROUTES = frozenset({'conversations', 'developer-conversations'})

_KEY_PREFIX = 'clbm'
_TTL_SECONDS = 900
_MAX_PAGES = 4
_FORMAT = 1
# Share of proven shadow (or served, with shadow on) requests that compare the whole first window.
_FULL_COMPARE_RATE = 0.05
# Bookmark RPCs never take more than this, so a slow proof cannot eat the page's deadline.
_RPC_TIMEOUT_CAP_SECONDS = 1.0
# Shadow reads only run while the request keeps at least this much of its wall budget.
_SHADOW_MIN_REMAINING_SECONDS = 2.0
# Page-map GET/SET wait at most this long; a stalled Redis falls back to the offset page.
_REDIS_TIMEOUT_SECONDS = 0.5
# An RPC that outran the page budget. ``rpc_timeout`` raises builtin ``TimeoutError``
# when no time is left; Firestore answers the un-retried call with ``DeadlineExceeded``.
_BOOKMARK_DEADLINE = (DeadlineExceeded, TimeoutError)
_redis_client: Any = None


def _counter(name: str, doc: str, labels: Tuple[str, ...]) -> Counter:
    # A module loaded twice (tests that reload database.conversations) reuses its series.
    return getattr(REGISTRY, '_names_to_collectors', {}).get(name) or Counter(name, doc, list(labels))


# Every outcome Plan.outcome and Plan.compared record; the label vocabulary is closed.
OUTCOMES = frozenset(
    {
        'match',
        'shift_behind',
        'shift_ahead',
        'shift_behind_far',
        'divergent',
        'deadline_only',
        'deadline_skip',
        'count_deadline',
        'deadline_fallback',
        'budget_skip',
        'no_candidate',
        'expired',
        'redis_error',
        'error',
        'live_match',
        'live_divergent',
        'live_error',
    }
)


def bounded_outcome(outcome: str) -> str:
    return outcome if outcome in OUTCOMES else 'other'


SHADOW = _counter(
    'omi_conversation_list_bookmark_shadow_total',
    'Shadow and live-compare outcomes of count-verified list bookmarks',
    ('route', 'outcome'),
)
SERVE = _counter(
    'omi_conversation_list_bookmark_serve_total',
    'Which first window an in-scope offset list page used',
    ('route', 'outcome'),
)
# Net saving (DESIGN: OK on SCA-6364) = saved - spent for the same route and mode.
READS_SAVED = _counter(
    'omi_conversation_list_bookmark_reads_saved_total',
    'Offset skip reads avoided (served) or that serving would avoid (shadow_projected), gross',
    ('route', 'mode'),
)
READS_SPENT = _counter(
    'omi_conversation_list_bookmark_reads_spent_total',
    'Reads the bookmark path adds: proof counts (served, shadow_projected), compare and fallback reads (served, shadow)',
    ('route', 'mode', 'kind'),
)


def _stamp(value: Any) -> Optional[str]:
    if isinstance(value, DatetimeWithNanoseconds):
        return value.rfc3339()
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    return None


def _unstamp(text: str) -> DatetimeWithNanoseconds:
    return DatetimeWithNanoseconds.from_rfc3339(text)


def scan_row(sort_field: str) -> Callable[[Any], Tuple[Optional[str], str]]:
    """What the page fill keeps per scanned row: its sort stamp (None when unorderable) and doc id."""

    def row(doc: Any) -> Tuple[Optional[str], str]:
        try:
            stamp = _stamp(doc.get(sort_field))
        except Exception:
            stamp = None
        return stamp, doc.id

    return row


def count_reads(count: int) -> int:
    """Firestore bills an aggregation one read per 1,000 index entries, minimum one."""
    return max(1, math.ceil(count / 1000))


def worth_skipping(offset: int, count: int) -> bool:
    """``count < offset``: rows ahead of the anchor left. Skip the gap only while it is under half."""
    return count < offset and 2 * (offset - count) < offset


class Plan:
    """One request's bookmark decisions for one ``(uid, scope)``."""

    def __init__(self, *, uid: str, scope: str, route: str, shadow: bool, serve: bool):
        self.key = f'{_KEY_PREFIX}:{uid}:{scope}'
        self.route = route
        self.shadow = shadow
        self.serve = serve
        self._pages: Optional[List[list]] = None

    # -- telemetry ------------------------------------------------------------

    def outcome(self, outcome: str) -> None:
        """Count where this request's proof landed, on the shadow or the serve series."""
        (SERVE if self.serve else SHADOW).labels(route=self.route, outcome=bounded_outcome(outcome)).inc()

    def compared(self, outcome: str) -> None:
        SHADOW.labels(route=self.route, outcome=bounded_outcome(outcome)).inc()

    def saved(self, mode: str, reads: int) -> None:
        if reads > 0:
            READS_SAVED.labels(route=self.route, mode=mode).inc(reads)

    def spent(self, mode: str, kind: str, reads: int) -> None:
        if reads > 0:
            READS_SPENT.labels(route=self.route, mode=mode, kind=kind).inc(reads)

    # -- Redis page map -------------------------------------------------------

    @staticmethod
    def _redis():
        # Its own bounded client: list routes set no request-deadline context, and an
        # abandoned list future must never hang on a stalled Redis socket.
        global _redis_client
        if _redis_client is None:
            _redis_client = create_bounded_redis_client(_REDIS_TIMEOUT_SECONDS)
        return _redis_client

    def _load(self) -> Optional[str]:
        """Read the page map; return a failure outcome or None."""
        try:
            raw = self._redis().get(self.key)
        except Exception:
            self._pages = []
            return 'redis_error'
        if raw is None:
            self._pages = []
            return 'expired'
        try:
            data = json.loads(zlib.decompress(raw))
            if not isinstance(data, dict) or data.get('v') != _FORMAT or not isinstance(data.get('pages'), list):
                raise ValueError('unknown bookmark format')
            self._pages = [page for page in data['pages'] if _valid_page(page)]
        except Exception:
            self._pages = []
            return 'redis_error'
        return None

    def candidate(self, offset: int) -> Optional[Tuple[DatetimeWithNanoseconds, str]]:
        """The stored row an offset query put at position ``offset - 1``, newest page first."""
        failure = self._load()
        if failure is not None:
            self.outcome(failure)
            return None
        for start, rows in reversed(self._pages or []):
            if start < offset <= start + len(rows):
                stamp, doc_id = rows[offset - start - 1]
                try:
                    return _unstamp(stamp), doc_id
                except (ValueError, TypeError):
                    continue  # An older page may still hold this offset.
        self.outcome('no_candidate')
        return None

    def record(self, start: int, scanned: Sequence[Tuple[Optional[str], Any]], has_more: bool) -> None:
        """Keep the rows this page scanned (:func:`scan_row`), in order, under its start offset."""
        if start == 0 and not has_more:
            return  # A one-page list has no next page to serve.
        rows = []
        for stamp, doc_id in scanned:
            if stamp is None or not isinstance(doc_id, str):
                break  # A position past an unorderable row cannot be named; keep the prefix.
            rows.append([stamp, doc_id])
        if not rows:
            return
        try:
            if self._pages is None:
                self._load()
            pages = [page for page in self._pages or [] if page[0] != start]
            pages.append([start, rows])
            payload = zlib.compress(json.dumps({'v': _FORMAT, 'pages': pages[-_MAX_PAGES:]}).encode())
            self._redis().set(self.key, payload, ex=_TTL_SECONDS)
        except Exception:
            logger.debug('conversation_list_bookmark: record failed', exc_info=True)


def _valid_page(page: Any) -> bool:
    return (
        isinstance(page, list)
        and len(page) == 2
        and type(page[0]) is int
        and page[0] >= 0
        and isinstance(page[1], list)
        and all(isinstance(row, list) and len(row) == 2 and all(isinstance(v, str) for v in row) for row in page[1])
    )


def plan_for(*, uid: Optional[str], list_route: Optional[str], scope_fields: dict) -> Optional[Plan]:
    """A plan for an indexed offset page (``include_discarded=False``, no positioned first page)
    on a listed route when either lever is on for ``uid``; otherwise None. Never raises."""
    if not uid or list_route not in ROUTES:
        return None
    try:
        shadow = lever_enabled(SHADOW_LEVER, uid)
        serve = lever_enabled(SERVE_LEVER, uid)
        if not (shadow or serve):
            return None
        dated = scope_fields.get('start_date') is not None or scope_fields.get('end_date') is not None
        scope = query_scope(dict(scope_fields, uid=uid, list_route=list_route, bookmark=_FORMAT))
    except Exception:
        logger.warning('conversation_list_bookmark: plan failed; offset page', exc_info=True)
        return None
    return Plan(uid=uid, scope=scope, route=f'{list_route}_dated' if dated else list_route, shadow=shadow, serve=serve)


def rpc_timeout(budget: Any) -> float:
    """A capped timeout that never touches the budget.

    ``ListReadBudget.rpc_timeout`` marks the budget exhausted near its deadline;
    a bookmark RPC doing that would change the page's truncation, so this only
    reads the remaining time. A timed-out proof falls back to the offset path,
    and a budget with no time left raises before any RPC is sent.
    """
    if budget is None:
        return _RPC_TIMEOUT_CAP_SECONDS
    remaining = budget.remaining_seconds
    if remaining <= 0:
        raise TimeoutError('list read budget has no time left for a bookmark RPC')
    return min(_RPC_TIMEOUT_CAP_SECONDS, remaining)


def shadow_has_time(budget: Any) -> bool:
    return budget is None or budget.remaining_seconds >= _SHADOW_MIN_REMAINING_SECONDS


def full_compare_sampled() -> bool:
    return random.random() < _FULL_COMPARE_RATE


def begin_snapshot(conversations_ref: Any, budget: Any) -> Any:
    """A begun read-only transaction: every read through it sees one snapshot.

    The pinned SDK (google-cloud-firestore 2.20.0) takes no ``read_time`` on
    queries, aggregations or transactions, so the count and the first window
    share a snapshot by reading inside one read-only transaction instead.
    ``Transaction._begin`` takes no timeout or retry (the SDK default retries
    for up to 60 s), so the RPC is issued here under the capped timeout, once.
    """
    # A query without a client raises here, and the caller reads the offset page instead.
    client = conversations_ref._client
    transaction = client.transaction(read_only=True, max_attempts=1)
    response = client._firestore_api.begin_transaction(
        request={'database': client._database_string, 'options': transaction._options_protobuf(None)},
        metadata=client._rpc_metadata,
        retry=FIRESTORE_NO_RETRY,
        timeout=rpc_timeout(budget),
    )
    transaction._id = response.transaction
    return transaction


def end_snapshot(transaction: Any, budget: Any) -> None:
    """Release the read-only transaction once, under the capped timeout; failure only logs."""
    client = transaction._client
    try:
        client._firestore_api.rollback(
            request={'database': client._database_string, 'transaction': transaction._id},
            metadata=client._rpc_metadata,
            retry=FIRESTORE_NO_RETRY,
            timeout=rpc_timeout(budget),
        )
    except Exception:
        logger.debug('conversation_list_bookmark: read-only rollback failed', exc_info=True)
    finally:
        transaction._clean_up()


def count_through(query: Any, transaction: Any, budget: Any) -> int:
    """Rows of ``query`` (already ended at the anchor) at the transaction's snapshot."""
    result = query.count().get(transaction=transaction, timeout=rpc_timeout(budget), retry=FIRESTORE_NO_RETRY)
    return int(result[0][0].value)


def ids_through(query: Any, transaction: Any, budget: Any) -> List[str]:
    return [
        doc.id for doc in query.stream(transaction=transaction, timeout=rpc_timeout(budget), retry=FIRESTORE_NO_RETRY)
    ]


def same_window(expected: Sequence[str], scanned: Sequence[str], *, complete: bool) -> bool:
    """``scanned`` is the live first window's ids; ``complete`` when nothing cut it short."""
    if complete:
        return list(expected) == list(scanned)
    return list(expected[: len(scanned)]) == list(scanned)


def fill_offset_page(conversations_ref, page_fill, bookmarks, *, offset, limit, sort_field, budget):
    """Fill an indexed offset page (``offset > 0``); with a proven bookmark its first window starts after the anchor.

    ``page_fill`` builds the collector's ``_PageFill``; the page fill itself is unchanged.

    Proof (SCA-6364): ``n`` = rows at or before the anchor in ``(sort DESC, __name__ DESC)`` order,
    counted in the same read-only snapshot as the first window. ``n == offset`` makes
    ``start_after(anchor)`` and ``offset(offset)`` the same result index, so the same rows.
    A count that outruns the page budget serves the offset window at that same snapshot
    (SCA-6888); anything else unproven, and any error before a row reached the caller, reads
    the offset query outside the snapshot exactly as before.
    """
    offset_query = conversations_ref.limit(limit).offset(offset)
    anchor = bookmarks.candidate(offset)
    if anchor is None:
        return page_fill().run(offset_query, limit)
    ordered = conversations_ref.order_by('__name__', direction=firestore.Query.DESCENDING)
    position = BookmarkDict({sort_field: anchor[0], '__name__': anchor[1]})
    try:
        snapshot = begin_snapshot(conversations_ref, budget)
    except Exception:
        bookmarks.outcome('error')
        return page_fill().run(offset_query, limit)
    fill = page_fill()
    try:
        _fill_in_snapshot(fill, bookmarks, snapshot, offset_query, ordered, position, offset, limit, budget)
        return fill
    except ConversationMarkersUnavailable:
        raise
    except Exception as error:
        if fill.consume is not None and fill.rows:
            # Rows already reached on_prepared, and the route returns them at its deadline. A re-read
            # would publish them twice, so the error stands, exactly as it does on the offset query.
            raise
        if isinstance(error, _BOOKMARK_DEADLINE):
            # Expected: a bookmark RPC outran the page budget. The offset page below covers it, and a
            # traceback here would be grouped by Cloud Error Reporting as an outage (SCA-6888).
            logger.info('conversation_list_bookmark: bookmark RPC hit the page budget; offset page')
            bookmarks.outcome('deadline_fallback')
        else:
            if isinstance(error, GoogleAPICallError):
                logger.info('conversation_list_bookmark: snapshot failed; offset page error=%s', type(error).__name__)
            else:
                logger.warning('conversation_list_bookmark: snapshot read failed; offset page', exc_info=True)
            bookmarks.outcome('error')
        # The failed snapshot read is wasted; the offset page below is read again in full.
        bookmarks.spent('served' if bookmarks.serve else 'shadow', 'fallback', max(fill.consumed, 1))
    finally:
        end_snapshot(snapshot, budget)
    return page_fill().run(offset_query, limit)


def _fill_in_snapshot(fill, bookmarks, snapshot, offset_query, ordered, position, offset, limit, budget):
    if not bookmarks.serve:
        fill.run(offset_query, limit, transaction=snapshot)
        _shadow(bookmarks, fill, ordered, position, snapshot, offset=offset, limit=limit, budget=budget)
        return
    try:
        count = count_through(ordered.end_at(position), snapshot, budget)
    except _BOOKMARK_DEADLINE:
        # The proof outran the page budget. Serve the offset window from the snapshot that is
        # already open: the rows, their order and ``has_more`` are the plain offset page's, and no
        # second read or transaction is added (SCA-6888). No traceback here: this is degradation.
        bookmarks.outcome('count_deadline')
        bookmarks.spent('served', 'count', 1)
        logger.info('conversation_list_bookmark: count hit the page budget; offset page at the same snapshot')
        fill.run(offset_query, limit, transaction=snapshot)
        return
    except GoogleAPICallError:
        # Keep proof failures visible separately from recoverable page stream resets.
        logger.warning('conversation_list_bookmark: count failed; offset page', exc_info=True)
        raise
    bookmarks.spent('served', 'count', count_reads(count))
    if count == offset:
        outcome, gap, first = 'match', 0, ordered.start_after(position).limit(limit)
    elif worth_skipping(offset, count):
        gap = offset - count
        outcome, first = 'shift_behind', ordered.start_after(position).offset(gap).limit(limit)
    else:
        bookmarks.outcome('shift_ahead' if count > offset else 'shift_behind_far')
        fill.run(offset_query, limit, transaction=snapshot)
        return
    bookmarks.outcome(outcome)
    fill.run(first, limit, transaction=snapshot)
    bookmarks.saved('served', offset - gap)
    if bookmarks.shadow and full_compare_sampled() and shadow_has_time(budget):
        # Live compare: the offset window at the same snapshot must be the served window.
        try:
            expected = ids_through(offset_query, snapshot, budget)
            bookmarks.spent('served', 'compare', offset + max(len(expected), 1))
            same = _same_first_window(expected, fill, width=limit, budget=budget)
            bookmarks.compared('live_match' if same else 'live_divergent')
        except Exception:
            bookmarks.compared('live_error')


def _same_first_window(expected, fill, *, width, budget):
    scanned = [doc_id for _, doc_id in fill.scanned()[:width]]
    # The page scanned the whole window, or reached the query's end without being cut short.
    complete = len(scanned) >= width or not (fill.has_more or (budget is not None and budget.truncated))
    return same_window(expected[:width], scanned, complete=complete)


def _shadow(bookmarks, fill, ordered, position, snapshot, *, offset, limit, budget):
    """Prove the candidate against the offset page just read, at its snapshot. Never alters the page."""
    try:
        if not shadow_has_time(budget):
            bookmarks.outcome('deadline_skip')
            return
        count = count_through(ordered.end_at(position), snapshot, budget)
        bookmarks.spent('shadow_projected', 'count', count_reads(count))
        if count > offset:
            bookmarks.outcome('shift_ahead')
            return
        if count < offset:
            bookmarks.outcome('shift_behind')
            if worth_skipping(offset, count):
                bookmarks.saved('shadow_projected', count)
            return
        width = limit if full_compare_sampled() else 1
        expected = ids_through(ordered.start_after(position).limit(width), snapshot, budget)
        bookmarks.spent('shadow', 'compare', max(len(expected), 1))
        if not _same_first_window(expected, fill, width=width, budget=budget):
            bookmarks.outcome('divergent')
            return
        cut_by_deadline = budget is not None and budget.exhaustion_reason == 'deadline'
        bookmarks.outcome('deadline_only' if cut_by_deadline and len(fill.scanned()) < width else 'match')
        bookmarks.saved('shadow_projected', offset)
    except Exception:
        logger.debug('conversation_list_bookmark: shadow failed', exc_info=True)
        bookmarks.outcome('error')

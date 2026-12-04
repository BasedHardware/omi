"""A2 shadow: Firestore stays the primary and the only authority; Postgres is a best-effort mirror.

After a primary transaction commits, the batch documents it wrote are copied into Postgres (doc mode, the
same rows ``PostgresStore`` reads) by one background thread per store. The copy is the primary's current
state, re-read under a per-key Postgres advisory lock, never the commit's snapshot, so mirrors that arrive out
of commit order cannot regress a row (one extra primary read per mirrored document; shadow never runs in
prod). The caller never waits for the
mirror and nothing on the mirror path raises into it: the queue is bounded (a full queue drops the copy),
the pool wait and every statement are bounded by ``budget_s`` (200 ms), and any failure is counted.

Parity is measured on reads, not timings (plan A risk 7). In the same Postgres transaction, before the
writes are applied, the mirror reads its own copy of every batch document the primary transaction read
and compares it with what Firestore returned. A complete mirror holds the same pre-image.

``omi_jobstore_shadow_parity_total{table,op,outcome}``:
- ``op=read``: ``match``; ``mismatch``; ``missing`` (Firestore has the document, Postgres has no copy:
  written before the shadow started, until the A6 backfill, or a lost mirror write); ``extra`` (Postgres
  has a document Firestore lacks); ``uncomparable`` (a value the job store cannot encode).
- ``op=write``: ``mirrored``; ``error``; ``timeout``; ``dropped`` (queue full); ``skipped`` (kill switch).
- ``op=refresh``: the same outcomes, for documents re-copied after a writer outside ``Store.run``.

Writers that commit outside ``Store.run`` (the projection apply transaction, purge) call
``mirror_refresh(namespace, keys)`` after their commit: the mirror thread re-reads those documents from the
primary and copies them to Postgres, or deletes the copy when the primary no longer has the document. It
returns at once, without constructing anything, unless this process runs ``BATCH_JOBSTORE_MODE=shadow``.

Customer documents (``conversations``, ``content``) are never mirrored. The selector is
``BATCH_JOBSTORE_MODE=shadow`` (default ``firestore``: no shadow, no Postgres connection), and the live
stop lever is the ops kill switch ``JOBSTORE_SHADOW_WRITES`` (on unless set off; cross-plan L3/X3).
Every namespace requires explicit ``JOBSTORE_SHADOW_NAMESPACES`` admission (default empty).
The ``batch_pipeline_prod`` namespace is additionally refused outside a staging deployment
on the staging Firestore database, which keeps that worker namespace
(``utils.staging_fence.jobstore_shadow_admits``, ruling L02-2).
"""

from __future__ import annotations

import contextvars
import heapq
import hashlib
import importlib.util
import logging
import os
import queue
import re
import threading
import time
from copy import deepcopy
from contextlib import contextmanager
from enum import StrEnum
from typing import Any, Callable, TypeVar

from prometheus_client import Counter, Histogram

import database.jobstore.codec as codec
from database import rpc_deadline
from utils.conversations import deletion_batch_purge_budget as purge_budget
from database.jobstore.connection import sql
from utils.observability.reasons import ReasonFamily, reason_label
from utils.staging_fence import jobstore_mirror_factory_admits
from database.jobstore.cohort import production_policy_applies, project_document
from database.jobstore.copy_connections import copy_pools

logger = logging.getLogger(__name__)

T = TypeVar('T')

BUDGET_S = 0.2
QUEUE_LIMIT = 1000
# A5 owner purge: deletion-flow work, so a real budget instead of the mirror's 200 ms, in bounded chunks.
PURGE_TIMEOUT_S = 30.0
PURGE_CHUNK = 200
# Second-scan delay: longer than a mirror copy's pool wait plus one primary get_all in practice.
PURGE_SETTLE_S = 2.0
MIRRORED_TABLES = frozenset(
    {
        'jobs',
        'queues',
        'owners',
        'control',
        'results',
        'gpus',
        'intakes',
        'artifacts',
        'allowance_holds',
        'pull_claims',
        'merge_holds',
    }
)


@contextmanager
def _purge_page_transaction(conn: Any, seconds: Callable[[], float]):
    # A statement timeout alone cannot bound a sequence of statements or a
    # blocked commit. Cancel the in-flight operation and discard that connection.
    timed_out = threading.Event()

    def cancel() -> None:
        timed_out.set()
        try:
            conn.cancel_safe(timeout=0.5)
        except Exception:
            logger.warning('conversation purge could not cancel its Postgres operation')

    timer = threading.Timer(seconds(), cancel)
    timer.start()
    try:
        with conn.transaction():
            yield
        if timed_out.is_set():
            raise TimeoutError('conversation purge Postgres page outcome is unknown')
    finally:
        timer.cancel()
        timer.join()


def _statement_timeout(seconds: float):
    """A bounded ``SET LOCAL statement_timeout``; the value is a literal, never interpolated text."""
    return sql().SQL('SET LOCAL statement_timeout = {}').format(sql().Literal(int(seconds * 1000)))


# The original-capture lineage a missing-input repair restages with (geolocation, capture claims) stays
# Firestore-only: the mirror does not follow the intake receipt TTL (Luna #24366 r3), and a repair that
# finds no record holds rather than guessing.
UNMIRRORED_FIELDS = frozenset({'repair_lineage'})
# A GPU reservation names the leased segment, and purge deliberately leaves the reservation in the primary: the
# lease and its release both keep ``segment_id``. The mirror is best effort, so a copy could keep the id of an
# erased segment for as long as the row is not rewritten. The copy therefore never holds it; nothing reads a
# reservation's segment from Postgres while Firestore is the authority.
UNMIRRORED_TABLE_FIELDS = {'gpus': frozenset({'segment_id'})}
_OFF = {'0', 'false', 'off', 'no'}
_QUERY_CANCELED = '57014'


class ShadowParityOutcome(StrEnum):
    UNKNOWN = 'unknown'
    MATCH = 'match'
    MISMATCH = 'mismatch'
    MISSING = 'missing'
    EXTRA = 'extra'
    UNCOMPARABLE = 'uncomparable'
    MIRRORED = 'mirrored'
    ERROR = 'error'
    TIMEOUT = 'timeout'
    DROPPED = 'dropped'
    SKIPPED = 'skipped'


SHADOW_PARITY_TOTAL = Counter(
    'omi_jobstore_shadow_parity_total',
    'A2 job-store shadow: Postgres mirror writes and read-parity comparisons against Firestore.',
    ['table', 'op', 'outcome'],
)


class ShadowConvergenceOutcome(StrEnum):
    """``omi_jobstore_shadow_convergence_total{outcome}``: what became of a non-matching read (lead ruling a2d720)."""

    UNKNOWN = 'unknown'
    CONVERGED = 'converged'  # Postgres equalled Firestore's current state within the window: mirror lag
    DIVERGED = 'diverged'  # still different after the window: a real divergence
    DROPPED = 'dropped'  # tracker queue full: unknown, gated as diverged (fail closed)
    ERROR = 'error'  # a check failed: unknown, gated as diverged (fail closed)


# Non-matching reads are re-checked (Postgres copy vs the primary's current state, lock-free) at these offsets
# from the comparison; the first match records its lag. No match by the last offset is a divergence.
CONVERGENCE_DELAYS_S = (0.0, 0.5, 1.0, 2.0, 5.0, 10.0)
CONVERGENCE_QUEUE_LIMIT = 1000

SHADOW_CONVERGENCE_TOTAL = Counter(
    'omi_jobstore_shadow_convergence_total',
    'A2 job-store shadow: non-matching reads re-checked until Postgres equals the primary (lag) or the window ends.',
    ['table', 'outcome'],
)
SHADOW_CONVERGENCE_SECONDS = Histogram(
    'omi_jobstore_shadow_convergence_seconds',
    'A2 job-store shadow: seconds from a non-matching read comparison until Postgres equalled the primary.',
    ['table'],
    buckets=(0.05, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 10.5),  # the last legal observation ends <= 10 s + budget_s
)


def _table_label(table: str) -> str:
    return table if table in MIRRORED_TABLES else 'other'


def _converge_count(table: str, outcome: ShadowConvergenceOutcome) -> None:
    SHADOW_CONVERGENCE_TOTAL.labels(
        table=_table_label(table), outcome=reason_label(ReasonFamily.PARITY, outcome, ShadowConvergenceOutcome)
    ).inc()


def _count(table: str, op: str, outcome: ShadowParityOutcome, n: int = 1) -> None:
    SHADOW_PARITY_TOTAL.labels(
        table=table if table in MIRRORED_TABLES else 'other',
        op=op,
        outcome=reason_label(ReasonFamily.PARITY, outcome, ShadowParityOutcome),
    ).inc(n)


def shadow_writes_enabled() -> bool:
    return os.getenv('JOBSTORE_SHADOW_WRITES', '').strip().lower() not in _OFF


def mirrored(doc: dict, table: str | None = None) -> dict:
    """``doc`` without the fields that stay Firestore-only (``UNMIRRORED_FIELDS``, plus its table's own)."""
    dropped = UNMIRRORED_FIELDS | UNMIRRORED_TABLE_FIELDS.get(table or '', frozenset())
    return {name: value for name, value in doc.items() if name not in dropped} if doc else doc


def compare(primary_doc: dict, shadow_doc: dict, table: str | None = None) -> ShadowParityOutcome:
    # Only the primary side: a shadow copy that still holds an unmirrored field must read as stale, so backfill
    # recopies it without the field (Luna #24366 r4).
    primary_doc = mirrored(primary_doc, table)
    if not primary_doc and not shadow_doc:
        return ShadowParityOutcome.MATCH
    if not shadow_doc:
        return ShadowParityOutcome.MISSING
    if not primary_doc:
        return ShadowParityOutcome.EXTRA
    try:
        same = codec.canonical(primary_doc) == codec.canonical(shadow_doc)
    except (TypeError, ValueError):
        return ShadowParityOutcome.UNCOMPARABLE
    return ShadowParityOutcome.MATCH if same else ShadowParityOutcome.MISMATCH


# -- parity diagnostics ---------------------------------------------------------------------------
# A non-matching read is logged (rate-limited) with the namespace, table, a hashed key and the NAMES of the
# top-level fields that differ: never a raw key, id or value. ``current`` says whether the Postgres copy
# equals the primary's state now: ``shadow_current`` means the mirror already holds a newer state than the
# pre-image the transaction read (lag between the read and its comparison), ``shadow_differs`` means
# Postgres disagrees with the primary's current state as well.
DIAG_LINES_PER_MINUTE = 120
DIAG_MAX_FIELDS = 8
_FIELD_NAME = re.compile(r'[a-z][a-z0-9_]{0,47}')
_diag_window = [0.0, 0]
_diag_lock = threading.Lock()


def key_hash(namespace: str, table: str, key: str) -> str:
    return hashlib.sha256(f'{namespace}/{table}/{key}'.encode()).hexdigest()[:12]


def differing_fields(primary_doc: dict, shadow_doc: dict) -> str:
    """Comma-separated schema names of the top-level fields that differ; dynamic names collapse to ``other``."""
    names: set[str] = set()
    for name in set(primary_doc or {}) | set(shadow_doc or {}):
        try:
            same = codec.canonical((primary_doc or {}).get(name)) == codec.canonical((shadow_doc or {}).get(name))
        except (TypeError, ValueError):
            same = False
        if not same:
            names.add(name if isinstance(name, str) and _FIELD_NAME.fullmatch(name) else 'other')
    ordered = sorted(names)
    extra = len(ordered) - DIAG_MAX_FIELDS
    return ','.join(ordered[:DIAG_MAX_FIELDS]) + (f',+{extra}' if extra > 0 else '') if ordered else '-'


def _diag_allowed() -> bool:
    now = time.monotonic()
    with _diag_lock:
        if now - _diag_window[0] >= 60:
            _diag_window[0], _diag_window[1] = now, 0
        if _diag_window[1] >= DIAG_LINES_PER_MINUTE:
            return False
        _diag_window[1] += 1
        return True


def _error_class(exc: BaseException) -> str:
    text = str(exc).lower()
    if 'contention' in text:
        return 'contention'
    if 'expired' in text:
        return 'expired'
    if 'deadline' in text or _is_timeout(exc):
        return 'deadline'
    return 'other'


def read_current(primary: Any, keys: list[tuple[str, str]]) -> dict[tuple[str, str], dict]:
    """The primary's current state of ``keys`` (``{}`` when absent).

    On Firestore this is one strongly consistent ``get_all`` outside any transaction, so it takes no locks
    and cannot abort a writer's transaction. Other primaries (the simulator) read through ``run``.
    """
    from database.batch_pipeline_store import FirestoreStore

    if not isinstance(primary, (FirestoreStore, _ErasurePrimary)):
        return primary.run(lambda tx: {address: tx.get(*address) for address in keys})
    client = primary.client
    if purge_budget.current() is not None:
        rpc_deadline.bind_firestore_client(client)
    refs = [client.collection(f'{primary.namespace}_{table}').document(key) for table, key in keys]
    found = {snap.reference.path: (snap.to_dict() or {}) for snap in client.get_all(refs) if snap.exists}
    return {address: found.get(ref.path, {}) for address, ref in zip(keys, refs)}


def _is_timeout(exc: BaseException) -> bool:
    return isinstance(exc, TimeoutError) or getattr(exc, 'sqlstate', None) == _QUERY_CANCELED


class _Recorder:
    """The primary's transaction view, recording the pre-image of each batch document the body reads."""

    def __init__(self, inner: Any):
        self._inner = inner
        self.reads: dict[tuple[str, str], dict] = {}
        self.patched: set[tuple[str, str]] = set()

    def get(self, table: str, key: str) -> dict:
        value = self._inner.get(table, key)
        address = (table, key)
        if (
            table in MIRRORED_TABLES
            and address not in self.reads
            and address not in self._inner.writes
            and address not in self.patched
        ):
            self.reads[address] = deepcopy(value)
        return value

    def patch(self, table: str, key: str, fields: dict) -> None:
        self._inner.patch(table, key, fields)
        self.patched.add((table, key))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class DualStore:
    """``Store`` protocol: every call is the primary's; committed batch writes are mirrored to ``shadow``."""

    def __init__(
        self,
        primary: Any,
        shadow: Any,
        *,
        budget_s: float = BUDGET_S,
        queue_limit: int = QUEUE_LIMIT,
        inline: bool = False,
        erasure_pool: Any = None,
    ):
        if getattr(primary, 'namespace', None) != getattr(shadow, 'namespace', None):
            raise ValueError('primary and shadow must share one namespace')
        self.primary = primary
        self.shadow = shadow
        self.erasure_pool = erasure_pool
        self.budget_s = budget_s
        self.inline = inline  # single-threaded harnesses mirror in the caller, deterministically
        self._queue: queue.Queue = queue.Queue(maxsize=queue_limit)
        self._query_queue: queue.Queue = queue.Queue(maxsize=queue_limit)
        self._query_worker: threading.Thread | None = None
        self._worker: threading.Thread | None = None
        self._lock = threading.Lock()
        # Convergence tracker (lead ruling a2d720): its own thread and heap, so re-checks never delay the mirror.
        self.convergence_delays: tuple[float, ...] = CONVERGENCE_DELAYS_S
        self._pending: list[tuple[float, int, str, str, float, int]] = []
        self._pending_cv = threading.Condition()
        self._pending_seq = 0
        self._in_flight = 0
        self._tracker: threading.Thread | None = None

    def __getattr__(self, name: str) -> Any:
        from database.jobstore.serving_parity import STORE_QUERIES

        method = getattr(self.primary, name)
        if name not in STORE_QUERIES:
            return method

        def observed(*args, **kwargs):
            result = method(*args, **kwargs)
            self.observe_discovery(name, args, kwargs)
            return result

        return observed

    def packing_candidates(self, owner_key: str) -> list[dict]:
        # This call is itself sampled telemetry. Keep it to one attributed read
        # even when automatic serving-query parity is enabled.
        return self.primary.packing_candidates(owner_key)

    def observe_discovery(self, name: str, args: tuple, kwargs: dict) -> None:
        """Keep optional parity on its bounded queue when an index supplies the discovery answer."""
        from database.jobstore.serving_parity import STORE_QUERIES

        if name in STORE_QUERIES and os.getenv('JOBSTORE_SHADOW_QUERY_PARITY', '').strip().lower() == 'on':
            self._observe_query(name, args, kwargs)

    def _observe_query(self, name, args, kwargs):
        from database.jobstore.serving_parity import SERVING_PARITY_TOTAL

        if not shadow_writes_enabled():
            return
        try:
            self._query_queue.put_nowait((name, deepcopy(args), deepcopy(kwargs)))
            with self._lock:
                if self._query_worker is None or not self._query_worker.is_alive():
                    self._query_worker = threading.Thread(
                        target=contextvars.Context().run,
                        args=(self._drain_queries,),
                        name='jobstore-query-parity',
                        daemon=True,
                    )
                    self._query_worker.start()
        except Exception:
            SERVING_PARITY_TOTAL.labels(query=name, outcome='unknown').inc()

    def _drain_queries(self):
        from database.jobstore.serving_parity import SERVING_PARITY_TOTAL, compare_serving_query

        while True:
            name, args, kwargs = self._query_queue.get()
            try:
                if shadow_writes_enabled() and os.getenv('JOBSTORE_SHADOW_QUERY_PARITY', '').strip().lower() == 'on':
                    compare_serving_query(self.primary, self.shadow, name, *args, budget_s=self.budget_s, **kwargs)
                else:
                    SERVING_PARITY_TOTAL.labels(query=name, outcome='unknown').inc()
            except Exception:
                SERVING_PARITY_TOTAL.labels(query=name, outcome='error').inc()
            finally:
                self._query_queue.task_done()

    def acquire_pull_claim(self, shard: str, token: str, now: float, ttl: float) -> bool:
        # Only Firestore claims. Its CAS bypasses run(), so refresh the cold copy after success.
        acquired = self.primary.acquire_pull_claim(shard, token, now, ttl)
        if acquired:
            self.refresh([('pull_claims', shard)])
        return acquired

    def run(self, body: Callable[[Any], T]) -> T:
        attempt: dict[str, _Recorder] = {}

        def recorded(view: Any) -> T:
            # The primary may retry the body; only the attempt that committed is kept.
            attempt['view'] = _Recorder(view)
            return body(attempt['view'])

        result = self.primary.run(recorded)
        try:
            self._after_commit(attempt['view'])
        except Exception:  # never let the shadow reach the caller
            logger.warning('event=jobstore_shadow outcome=capture_error', exc_info=True)
        return result

    # -- mirror -----------------------------------------------------------------------------------
    def _after_commit(self, view: _Recorder) -> None:
        # Only the written addresses travel: the mirror copies the primary's current state, never this
        # commit's snapshot (see ``copy_current``).
        writes = sorted(address for address in set(view.writes) | view.patched if address[0] in MIRRORED_TABLES)
        if not writes and not view.reads:
            return
        if not shadow_writes_enabled():
            for table, _ in writes:
                _count(table, 'write', ShadowParityOutcome.SKIPPED)
            return
        reads = {
            address: projected
            for address, doc in view.reads.items()
            if (
                projected := (
                    project_document(self.namespace, *address, doc)
                    if doc or production_policy_applies(self.namespace)
                    else {}
                )
            )
            is not None
        }
        if self.inline:
            self.mirror(reads, writes)
            return
        try:
            self._queue.put_nowait(('txn', reads, writes))
        except queue.Full:
            for table, _ in writes:
                _count(table, 'write', ShadowParityOutcome.DROPPED)
            return
        self._ensure_worker()

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                # A fresh, empty context: the mirror thread never sees request state.
                self._worker = threading.Thread(
                    target=contextvars.Context().run, args=(self._drain_forever,), name='jobstore-shadow', daemon=True
                )
                self._worker.start()

    def _drain_forever(self) -> None:
        while True:
            kind, first, second = self._queue.get()
            try:
                if kind == 'refresh':
                    if second is None:
                        self.refresh_now(first)
                    else:
                        with purge_budget.activate(second):
                            self.refresh_now(first)
                else:
                    self.mirror(first, second)
            finally:
                self._queue.task_done()

    def refresh(self, keys) -> None:
        """Queue a re-copy of ``keys`` from the primary (after a commit outside ``Store.run``). Never raises."""
        keys = sorted({(table, key) for table, key in keys if table in MIRRORED_TABLES})
        if not keys:
            return
        if not shadow_writes_enabled():
            for table, _ in keys:
                _count(table, 'refresh', ShadowParityOutcome.SKIPPED)
            return
        if self.inline:
            self.refresh_now(keys)
            return
        try:
            parent = purge_budget.current()
            permit = None
            if parent is not None:
                parent.charge(len(keys))
                permit = purge_budget.Dispatch(started=parent.started, reads=len(keys), reserve=0, units=0)
            self._queue.put_nowait(('refresh', keys, permit))
        except queue.Full:
            for table, _ in keys:
                _count(table, 'refresh', ShadowParityOutcome.DROPPED)
            return
        self._ensure_worker()

    def copy_current(
        self,
        conn: Any,
        keys: list[tuple[str, str]],
        phase: list[str] | None = None,
        reader: Callable[[Any, list[tuple[str, str]]], dict] | None = None,
        deadline: Callable[[], float] | None = None,
    ) -> None:
        """Copy the primary's CURRENT state of ``keys`` into Postgres and delete retired GPU rows.

        Commits reach the mirror out of order: two threads can queue in the reverse of Firestore's commit
        order, and every instance runs its own mirror thread. Applying a commit's captured snapshot could
        therefore land an older write after a newer one (or undo a purge). Instead each key is locked with a
        transaction advisory lock, then re-read from the primary and copied. Firestore reads are strongly
        consistent, so whichever mirror takes a key's lock later also reads a state at least as new, and the
        last copy applied is the current one. ``keys`` is sorted, so the lock order cannot deadlock.

        The re-read is ``read_current``: one lock-free ``get_all``, never a read-write transaction. A
        transactional read takes Firestore locks that contend with the pipeline's own writers while the
        Postgres locks are held, and the SDK does not retry an ``Aborted`` raised on a transaction's read
        path (staging 10-20: every ``op=refresh outcome=error`` was ``Aborted``).

        Every copy first takes the namespace's purge barrier SHARED, before it reads the primary, and holds it
        to commit. An owner purge takes it exclusively while it scans (``purge_owner_now``), so a copy that read
        the primary before the purge has committed by then and is visible to the scan, and any later copy
        reads the already-purged primary.
        """
        conn.execute('SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))', (self._purge_barrier(),))
        for table, key in keys:
            if deadline is not None:
                conn.execute(_statement_timeout(deadline()))
            conn.execute(
                'SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))', (f'{self.shadow.namespace}/{table}/{key}',)
            )
        phase = phase if phase is not None else ['']
        phase[0] = 'primary_read'
        active_keys = [(table, key) for table, key in keys if table != 'gpus']
        docs = (reader or read_current)(self.primary, active_keys) if active_keys else {}
        phase[0] = 'postgres_write'
        for table, key in keys:
            if table == 'gpus':
                self.shadow.delete_doc(conn, table, key)
        for (table, key), doc in docs.items():
            if deadline is not None:
                conn.execute(_statement_timeout(deadline()))
            projected = project_document(self.namespace, table, key, doc)
            if projected:
                self.shadow.write_doc(conn, table, key, mirrored(projected, table))
            else:
                self.shadow.delete_doc(conn, table, key)

    def _purge_barrier(self) -> str:
        return f'{self.shadow.namespace}/__purge_barrier__'

    def reconcile_owner_page(self, owner_id: str, after: list[str] | None) -> tuple[list[str] | None, int]:
        """Return the next keyset and count of reconciled addresses, capped at 32 per page."""
        from config.batch_pipeline import scheduler_control_key
        from database.batch_pipeline_privacy import privacy_owner_key

        lanes = ('fixed', 'jobs', 'results', 'docs')
        lane, table, key = after or ('fixed', '', '')
        if lane not in lanes:
            raise ValueError('invalid conversation purge shadow lane')
        namespace, owner_key = self.namespace, privacy_owner_key(owner_id)
        shard = scheduler_control_key(owner_key)
        fixed = {
            ('control', shard),
            ('pull_claims', shard),
            ('owners', owner_key),
            ('merge_holds', owner_key),
            ('allowance_holds', owner_key),
            *(('queues', f'{priority}_{owner_key}') for priority in range(3)),
        }
        pool = self.shadow.pool if self.erasure_pool is None else self.erasure_pool

        def limit_seconds() -> float:
            left = rpc_deadline.remaining()
            dispatch_left = purge_budget.timeout()
            if left is not None and dispatch_left is not None:
                left = min(left, dispatch_left)
            if left is None or left <= 0:
                raise rpc_deadline.RpcDeadlineExceeded('conversation purge shadow page expired')
            return left

        with pool.connection(timeout=limit_seconds()) as conn:
            with _purge_page_transaction(conn, limit_seconds):
                conn.execute(_statement_timeout(limit_seconds()))
                conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))', (self._purge_barrier(),))
                conn.execute(_statement_timeout(limit_seconds()))
                if lane == 'fixed':
                    raw = [(t, k, True) for t, k in sorted(fixed) if (t, k) > (table, key)]
                elif lane in ('jobs', 'results'):
                    raw = [
                        (lane, k, selected)
                        for k, selected in conn.execute(
                            sql()
                            .SQL("""SELECT key, (doc->>'owner_key' = %s OR doc->>'owner_id' = %s)
                                FROM {} WHERE namespace = %s AND key > %s ORDER BY key LIMIT 128""")
                            .format(sql().Identifier(lane)),
                            (owner_key, owner_id, namespace, key),
                        ).fetchall()
                    ]
                else:
                    raw = conn.execute(
                        """SELECT tbl, key, tbl = 'gpus' OR (tbl = ANY(%s)
                            AND (doc->>'owner_key' = %s OR doc->>'owner_id' = %s))
                        FROM docs WHERE namespace = %s AND (tbl, key) > (%s, %s)
                        ORDER BY tbl, key LIMIT 128""",
                        (
                            sorted(MIRRORED_TABLES - {'jobs', 'results', 'control'}),
                            owner_key,
                            owner_id,
                            namespace,
                            table,
                            key,
                        ),
                    ).fetchall()

        if not raw:
            lane_index = lanes.index(lane) + 1
            return ([lanes[lane_index], '', ''] if lane_index < len(lanes) else None), 0

        keys = []
        for table, key, selected in raw:
            if selected and (lane == 'fixed' or (table, key) not in fixed):
                keys.append((table, key))
                if len(keys) == 32:
                    break

        if keys:
            with pool.connection(timeout=limit_seconds()) as conn:
                with _purge_page_transaction(conn, limit_seconds):
                    conn.execute(_statement_timeout(limit_seconds()))
                    # Keep the copy's shared barrier, sorted per-key locks and current reads.
                    self.copy_current(conn, sorted(keys), deadline=limit_seconds)
                    conn.execute(_statement_timeout(limit_seconds()))

        limit_seconds()
        return [lane, table, key], len(keys)

    def owner_rows(self, conn: Any, owner_id: str) -> list[tuple[str, str]]:
        """Every mirrored Postgres row that belongs to ``owner_id``, plus its scheduler shard (sorted)."""
        from config.batch_pipeline import scheduler_control_key
        from database.batch_pipeline_privacy import privacy_owner_key

        namespace, key = self.shadow.namespace, privacy_owner_key(owner_id)
        shard = scheduler_control_key(key)
        rows = {
            ('control', shard),
            ('pull_claims', shard),
            ('owners', key),
            ('merge_holds', key),
            ('allowance_holds', key),
        }
        rows.update(('queues', f'{priority}_{key}') for priority in range(3))
        owner_match = sql().SQL("(doc->>'owner_key' = %s OR doc->>'owner_id' = %s)")
        jobs = conn.execute(
            sql().SQL('SELECT key FROM jobs WHERE namespace = %s AND {}').format(owner_match),
            (namespace, key, owner_id),
        ).fetchall()
        rows.update(('jobs', row[0]) for row in jobs)
        found = conn.execute(
            sql().SQL('SELECT key FROM results WHERE namespace = %s AND {}').format(owner_match),
            (namespace, key, owner_id),
        ).fetchall()
        rows.update(('results', row[0]) for row in found)
        found = conn.execute(
            sql().SQL('SELECT tbl, key FROM docs WHERE namespace = %s AND tbl = ANY(%s) AND {}').format(owner_match),
            (namespace, sorted(MIRRORED_TABLES - {'jobs', 'results', 'control', 'gpus'}), key, owner_id),
        ).fetchall()
        rows.update((row[0], row[1]) for row in found)
        # Legacy reservations are keyed by GPU and can outlive their owner and job links.
        found = conn.execute("SELECT key FROM docs WHERE namespace = %s AND tbl = 'gpus'", (namespace,)).fetchall()
        rows.update(('gpus', row[0]) for row in found)
        return sorted(rows)

    def _reconcile_owner(self, owner_id: str) -> list[tuple[str, str]]:
        pool = self.shadow.pool if self.erasure_pool is None else self.erasure_pool
        with pool.connection(timeout=PURGE_TIMEOUT_S) as conn:
            with conn.transaction():
                conn.execute(_statement_timeout(PURGE_TIMEOUT_S))
                # Exclusive barrier: in-flight copies that read the pre-purge primary commit first.
                conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))', (self._purge_barrier(),))
                rows = self.owner_rows(conn, owner_id)
        for start in range(0, len(rows), PURGE_CHUNK):
            with pool.connection(timeout=PURGE_TIMEOUT_S) as conn:
                with conn.transaction():
                    conn.execute(_statement_timeout(PURGE_TIMEOUT_S))
                    self.copy_current(conn, rows[start : start + PURGE_CHUNK])
        return rows

    def purge_owner_now(self, owner_id: str) -> int:
        """A5: after the primary's purge, make Postgres hold exactly the primary's state for one owner.

        Account and conversation deletion must not depend on the best-effort mirror (a full queue or the
        200 ms budget drops a refresh), so this runs in the deletion flow, synchronously, and RAISES on any
        failure: the caller's purge is already bounded and retryable. Every Postgres row of the owner is
        re-copied from the primary under its key lock (deleted when the primary no longer has it, or
        overwritten with the erased form a conversation purge keeps), in bounded chunks. Returns the rows
        reconciled.

        A second scan after ``PURGE_SETTLE_S`` covers copies from mirror workers that predate the purge
        barrier (a rolling deploy): such a copy that read the pre-purge primary and committed after the first
        scan is found and erased, provided it finishes within the settle window.
        """
        try:
            rows = set(self._reconcile_owner(owner_id))
            time.sleep(PURGE_SETTLE_S)
            rows.update(self._reconcile_owner(owner_id))
        except Exception:
            _count('other', 'purge', ShadowParityOutcome.ERROR)
            raise
        for table, _ in rows:
            _count(table, 'purge', ShadowParityOutcome.MIRRORED)
        return len(rows)

    def refresh_now(self, keys: list[tuple[str, str]]) -> None:
        """Re-copy ``keys`` from the primary into Postgres (upsert, or delete when gone). Never raises."""
        phase = ['postgres_connect']
        try:
            with self.shadow.pool.connection(timeout=self.budget_s) as conn:
                with conn.transaction():
                    conn.execute(_statement_timeout(self.budget_s))
                    self.copy_current(conn, keys, phase)
        except Exception as exc:
            outcome = ShadowParityOutcome.TIMEOUT if _is_timeout(exc) else ShadowParityOutcome.ERROR
            for table, _ in keys:
                _count(table, 'refresh', outcome)
            self._log_failure('refresh', outcome, exc, phase[0], keys)
            return
        for table, _ in keys:
            _count(table, 'refresh', ShadowParityOutcome.MIRRORED)

    def mirror(self, reads: dict[tuple[str, str], dict], writes: list[tuple[str, str]]) -> None:
        """One Postgres transaction: compare the read pre-images, then copy the written keys. Never raises."""
        phase = ['postgres_connect']
        differing: list[tuple[str, str, ShadowParityOutcome, dict, dict]] = []
        try:
            with self.shadow.pool.connection(timeout=self.budget_s) as conn:
                with conn.transaction():
                    conn.execute(_statement_timeout(self.budget_s))
                    phase[0] = 'postgres_read'
                    for (table, key), primary_doc in reads.items():
                        primary_doc = (
                            project_document(self.namespace, table, key, primary_doc)
                            if primary_doc or production_policy_applies(self.namespace)
                            else {}
                        )
                        if primary_doc is None:
                            _count(table, 'read', ShadowParityOutcome.SKIPPED)
                            continue
                        shadow_doc = self.shadow.read_doc(conn, table, key)
                        outcome = compare(primary_doc, shadow_doc, table)
                        _count(table, 'read', outcome)
                        if outcome is not ShadowParityOutcome.MATCH:
                            differing.append((table, key, outcome, primary_doc, shadow_doc))
                    if writes:
                        self.copy_current(conn, writes, phase)
        except Exception as exc:
            outcome = ShadowParityOutcome.TIMEOUT if _is_timeout(exc) else ShadowParityOutcome.ERROR
            for table, _ in writes:
                _count(table, 'write', outcome)
            self._log_failure('write', outcome, exc, phase[0], writes)
            return
        finally:
            self._track_convergence(differing)
            self._log_differing(differing)
        for table, _ in writes:
            _count(table, 'write', ShadowParityOutcome.MIRRORED)

    # -- convergence (lead ruling a2d720) ----------------------------------------------------------
    def _track_convergence(self, differing: list[tuple[str, str, ShadowParityOutcome, dict, dict]]) -> None:
        """Re-check every mismatch / missing / extra read until Postgres equals the primary or the window ends.

        A read that converges is mirror lag (``converged``, with its lag in seconds); one that does not is a
        divergence. The parity counter itself is unchanged: this is a second, separately gated signal.
        Never raises.
        """
        tracked = {ShadowParityOutcome.MISMATCH, ShadowParityOutcome.MISSING, ShadowParityOutcome.EXTRA}
        try:
            entries = [(table, key) for table, key, outcome, *_ in differing if outcome in tracked]
            if not entries:
                return
            if self.inline:  # deterministic harnesses: one check, no waiting
                for table, key in entries:
                    self._check_convergence((0.0, 0, table, key, time.monotonic(), len(self.convergence_delays)))
                return
            with self._pending_cv:
                for table, key in entries:
                    if len(self._pending) >= CONVERGENCE_QUEUE_LIMIT:
                        _converge_count(table, ShadowConvergenceOutcome.DROPPED)
                        continue
                    started = time.monotonic()
                    self._pending_seq += 1
                    heapq.heappush(self._pending, (started, self._pending_seq, table, key, started, 0))
                self._pending_cv.notify()
                if self._tracker is None or not self._tracker.is_alive():
                    self._tracker = threading.Thread(
                        target=contextvars.Context().run,
                        args=(self._converge_forever,),
                        name='jobstore-shadow-converge',
                        daemon=True,
                    )
                    self._tracker.start()
        except Exception:
            logger.warning('event=jobstore_shadow op=converge outcome=track_error', exc_info=True)

    def _converge_forever(self) -> None:
        while True:
            with self._pending_cv:
                while not self._pending or self._pending[0][0] > time.monotonic():
                    wait = (self._pending[0][0] - time.monotonic()) if self._pending else None
                    self._pending_cv.wait(wait)
                item = heapq.heappop(self._pending)
                self._in_flight += 1
            try:
                self._check_convergence(item)
            finally:
                with self._pending_cv:
                    self._in_flight -= 1
                    self._pending_cv.notify_all()

    def _read_shadow(self, table: str, key: str) -> dict:
        with self.shadow.pool.connection(timeout=self.budget_s) as conn:
            with conn.transaction():
                conn.execute(_statement_timeout(self.budget_s))
                return self.shadow.read_doc(conn, table, key)

    def _check_convergence(self, item: tuple[float, int, str, str, float, int]) -> None:
        """One observation. ``converged`` needs a STABLE pair inside the window (Grok #22965 B1).

        Postgres is read, then the primary (lock-free), then Postgres again: a mirror committing between the
        reads (a torn pair) cannot count. And the observation must finish within the last re-check offset
        plus one ``budget_s`` of slop, so a late check after a backlog cannot turn a stuck row into lag.
        Anything else re-schedules, and the last step counts ``diverged``. Never raises; any failure counts
        ``error`` (fail closed).
        """
        _, seq, table, key, started, step = item
        try:
            shadow_before = self._read_shadow(table, key)
            primary_doc = read_current(self.primary, [(table, key)]).get((table, key), {})
            primary_doc = (
                project_document(self.namespace, table, key, primary_doc)
                if primary_doc or production_policy_applies(self.namespace)
                else {}
            )
            if primary_doc is None:
                _converge_count(table, ShadowConvergenceOutcome.UNKNOWN)
                return
            shadow_after = self._read_shadow(table, key)
            elapsed = time.monotonic() - started
            in_window = elapsed <= self.convergence_delays[-1] + self.budget_s
            stable = compare(shadow_before, shadow_after) is ShadowParityOutcome.MATCH
            if in_window and stable and compare(primary_doc, shadow_after, table) is ShadowParityOutcome.MATCH:
                _converge_count(table, ShadowConvergenceOutcome.CONVERGED)
                SHADOW_CONVERGENCE_SECONDS.labels(table=_table_label(table)).observe(elapsed)
                return
            step += 1
            if step >= len(self.convergence_delays) or not in_window:
                _converge_count(table, ShadowConvergenceOutcome.DIVERGED)
                namespace = getattr(self.shadow, 'namespace', '?')
                logger.warning(
                    'event=jobstore_shadow op=converge outcome=diverged namespace=%s table=%s key=%s fields=%s late=%s',
                    namespace,
                    table,
                    key_hash(namespace, table, key),
                    differing_fields(primary_doc, shadow_after),
                    not in_window,
                )
                return
            with self._pending_cv:
                heapq.heappush(self._pending, (started + self.convergence_delays[step], seq, table, key, started, step))
                self._pending_cv.notify()
        except Exception as exc:
            _converge_count(table, ShadowConvergenceOutcome.ERROR)
            logger.warning(
                'event=jobstore_shadow op=converge outcome=error error=%s error_class=%s table=%s',
                type(exc).__name__,
                _error_class(exc),
                table,
            )

    def drain_convergence(self, timeout: float = 15.0) -> bool:
        """Wait until every tracked read has converged or diverged (tests). True when drained."""
        deadline = time.monotonic() + timeout
        with self._pending_cv:
            while self._pending or self._in_flight:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._pending_cv.wait(remaining)
        return True

    def _log_failure(
        self, op: str, outcome: ShadowParityOutcome, exc: BaseException, phase: str, keys: list[tuple[str, str]]
    ) -> None:
        logger.warning(
            'event=jobstore_shadow op=%s outcome=%s error=%s error_class=%s phase=%s namespace=%s tables=%s',
            op,
            outcome.value,
            type(exc).__name__,
            _error_class(exc),
            phase,
            getattr(self.shadow, 'namespace', '?'),
            ','.join(sorted({table for table, _ in keys})) or '-',
        )

    def _log_differing(self, differing: list[tuple[str, str, ShadowParityOutcome, dict, dict]]) -> None:
        """Rate-limited diagnostics for non-matching reads. Never raises; never logs a raw key or value."""
        try:
            allowed = [entry for entry in differing if _diag_allowed()]
            if not allowed:
                return
            try:
                now = read_current(self.primary, sorted({(table, key) for table, key, *_ in allowed}))
            except Exception:
                now = None
            namespace = getattr(self.shadow, 'namespace', '?')
            for table, key, outcome, primary_doc, shadow_doc in allowed:
                if now is None:
                    current = 'unread'
                elif project_document(namespace, table, key, now.get((table, key), {})) is None:
                    current = 'excluded'
                elif compare(now.get((table, key), {}), shadow_doc, table) is ShadowParityOutcome.MATCH:
                    current = 'shadow_current'
                else:
                    current = 'shadow_differs'
                logger.warning(
                    'event=jobstore_shadow_parity outcome=%s namespace=%s table=%s key=%s fields=%s current=%s',
                    outcome.value,
                    namespace,
                    table,
                    key_hash(namespace, table, key),
                    differing_fields(primary_doc, shadow_doc),
                    current,
                )
        except Exception:
            logger.warning('event=jobstore_shadow_parity outcome=diag_error', exc_info=True)

    def drain(self, timeout: float = 10.0) -> bool:
        """Wait until every queued mirror has been applied (tests and shutdown). True when drained."""
        done = threading.Event()

        def wait() -> None:
            self._queue.join()
            self._query_queue.join()
            done.set()

        threading.Thread(target=wait, daemon=True).start()
        return done.wait(timeout)


_SHADOWED: dict[str, DualStore] = {}
_SHADOWED_LOCK = threading.Lock()


class _ErasurePrimary:
    """Read-only erasure view across both stage namespaces on the customer data plane.

    Purge intentionally visits prod and dev irrespective of runtime stage. It
    cannot use the stage-qualified serving factory or grant a write transaction.
    """

    def __init__(self, namespace: str):
        if namespace not in {'batch_pipeline_prod', 'batch_pipeline_dev'}:
            raise ValueError('erasure view requires an explicit stage namespace')
        self.namespace = namespace

    @property
    def client(self):
        from database._client import get_data_plane_firestore_client

        return get_data_plane_firestore_client()


def shadow_from_env(primary: Any) -> Any:
    """``primary`` unchanged unless shadow/index mode and an explicit mirror target are configured.

    Falls back to ``primary`` if mode, namespace/context, target or driver is unavailable.
    One ``DualStore`` (one mirror thread) serves each namespace per process.
    All namespaces and cold erasure calls share the process's fixed target pools: two normal connections
    and one reserved for erasure. No Postgres connection is opened here (the pools dial lazily).
    """
    mode = os.getenv('BATCH_JOBSTORE_MODE', 'firestore').strip().lower()
    if mode not in {'shadow', 'index'}:
        return primary
    namespace = getattr(primary, 'namespace', '')
    if not jobstore_mirror_factory_admits(namespace):
        logger.warning('event=jobstore_shadow outcome=refused reason=namespace_admission')
        return primary
    with _SHADOWED_LOCK:
        store = _SHADOWED.get(namespace)
        if store is None:
            try:
                store = _configured_copy(primary)
            except RuntimeError:
                logger.warning('event=jobstore_shadow outcome=refused reason=configuration')
                return primary
            if store is None:
                return primary
            _SHADOWED[namespace] = store
    if mode == 'index':
        from database.jobstore.index_config import index_from_env

        return index_from_env(store)
    return store


def _configured_copy(primary: Any) -> DualStore | None:
    """Build a lazy copy handle, independently of writer mode/admission. Also used by erasure."""
    target = [os.getenv(name, '').strip() for name in ('JOBSTORE_PG_HOST', 'JOBSTORE_PG_DATABASE', 'JOBSTORE_PG_USER')]
    if not any(target):
        return None
    if not all(target):
        raise RuntimeError('incomplete jobstore purge target configuration')
    if importlib.util.find_spec('psycopg') is None:
        raise RuntimeError('jobstore purge target configured without Postgres driver')
    from database.jobstore.postgres_store import PostgresStore

    pools = copy_pools(*target)
    shadow = PostgresStore(primary.namespace, pool=pools.normal, customer_client=None)
    return DualStore(primary, shadow, erasure_pool=pools.erasure)


def _owner_copy_store(namespace: str) -> DualStore | None:
    store = _SHADOWED.get(namespace)
    if store is not None:
        return store
    if not any(
        os.getenv(name, '').strip() for name in ('JOBSTORE_PG_HOST', 'JOBSTORE_PG_DATABASE', 'JOBSTORE_PG_USER')
    ):
        return None
    from database.batch_pipeline_store import FirestoreStore

    primary = FirestoreStore(namespace) if namespace.startswith('batch_pipeline_test_') else _ErasurePrimary(namespace)
    # The pools are process-owned, including cold/mode-off erasure calls.
    return _configured_copy(primary)


def purge_owner(namespace: str, owner_id: str) -> int:
    """Erase retained copies independently of mirror admission or writer mode."""
    store = _owner_copy_store(namespace)
    return store.purge_owner_now(owner_id) if store is not None else 0


def purge_owner_page(namespace: str, owner_id: str, after: list[str] | None) -> tuple[bool, list[str] | None, int]:
    store = _owner_copy_store(namespace)
    if store is None:
        return False, None, 0
    next_keyset, reconciled = store.reconcile_owner_page(owner_id, after)
    return True, next_keyset, reconciled


def mirror_refresh(namespace: str, keys) -> None:
    """Post-commit hook for batch writers outside ``Store.run``: re-copy ``keys`` [(table, key)] to the shadow.

    A strict no-op (nothing constructed, nothing read) unless this process runs ``BATCH_JOBSTORE_MODE=shadow``;
    otherwise queued for the mirror thread. Never raises into the caller.
    """
    if os.getenv('BATCH_JOBSTORE_MODE', 'firestore').strip().lower() not in {
        'shadow',
        'index',
    } or not jobstore_mirror_factory_admits(namespace):
        return
    try:
        store = _SHADOWED.get(namespace)
        if store is None:
            from database.batch_pipeline_store import FirestoreStore

            store = shadow_from_env(FirestoreStore(namespace))
            # Index mode returns a discovery wrapper; the cached DualStore owns mirror refreshes.
            store = _SHADOWED.get(namespace, store)
        if isinstance(store, DualStore):
            store.refresh(keys)
    except Exception:
        logger.warning('event=jobstore_shadow op=refresh outcome=hook_error', exc_info=True)

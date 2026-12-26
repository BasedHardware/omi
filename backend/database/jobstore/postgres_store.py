"""A1 doc mode: the batch ``Store`` / ``Transaction`` protocol over Postgres.

Same contract as ``database.batch_pipeline_store.FirestoreStore``: reads inside a transaction see its
own buffered writes, writes are applied when the body returns, the body must be pure (it is retried
on a serialization failure, exactly as Firestore retries on contention), a transaction is bounded to
450 writes, and every written ``jobs`` / ``results`` row re-runs the privacy fence for its owner and
conversation before anything is applied.

Isolation matches Firestore's server-side transactions: per-document pessimistic locks held to commit,
on READ COMMITTED. ``get`` locks the row it reads (``FOR UPDATE``, which also returns the newest committed
version), and a document read as missing is locked by key with a transaction advisory lock, the same key
the A2 mirror locks; a write to a key not read first takes that lock before it is applied. Strict
two-phase locking on documents makes ported check-then-act code serializable without SERIALIZABLE's
page-granular predicate locks, whose false conflicts between unrelated owners exhausted retries and
stranded shard pull claims under concurrent pullers (A3 contention bench, 2026-11-01). A transactional
query locks the rows it returns and restarts the transaction if one changed in between; per-owner
queries are phantom-safe because admission and merge serialize on the owner document (scheduler.py).
Deadlocks and lock timeouts retry the body; exhausted retries raise the scheduler's typed contention
error so it backs off exactly as it does on Firestore.

The privacy authority is still the customer-data Firestore (A5 mirrors it into Postgres later), so
``customer_client`` is required. ``conversations`` / ``content`` documents belong to Firestore; they
reach Postgres only under ``harness_customer_tables=True`` (hermetic goldens), never in production:
moving them is the A4 outbox + receipt-fence seam, not this PR.
"""

from __future__ import annotations

from config.batch_pipeline import control_candidate_fanout
from config.batch_ready_count_cap import effective as ready_count_cap

import re
import hashlib
import random
import time
from contextlib import contextmanager
from copy import deepcopy
from typing import Any, Callable, Iterator, TypeVar

from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
from database.batch_pipeline_policy import unit_privacy_ids
from database.batch_privacy_write_authority import job_privacy_conversation_ids
from database import batch_pipeline_projection_outbox as outbox
from database.batch_pipeline_projection_finish_backfill import BACKFILL_KEY, backfill_marker_complete
from database.batch_pipeline_projection_followup_backfill import (
    BACKFILL_KEY as FOLLOWUP_BACKFILL_KEY,
    backfill_marker_complete as followup_backfill_marker_complete,
)
from database.batch_pipeline_store import (
    ADMISSIBLE_READY_SCAN_LIMIT,
    AGED_READY_SCAN_LIMIT,
    OLDEST_POLICY_HOLD_SCAN_LIMIT,
    PROJECTION_DISCOVERY_STATES,
    PROJECTION_OBLIGATION_STATES,
    is_admissible_ready,
    is_policy_hold,
    is_queue_dispositioned,
)
from database.firestore_transaction_retry import FirestoreContentionExhausted
from config import batch_pipeline_packing as batch_packing
from config import batch_pipeline_protected_share as protected_share

import database.jobstore.codec as codec
from database.jobstore.connection import Pool, sql
from utils.batch_pipeline.held_terminal import HELD_FIELDS, HELD_STATES, MAX_HELD, may_come_back
from utils.batch_pipeline.input_retention import sync_input_age_deleted

# Mirrors the recovery protocol's state names without binding to its enum.
# Shared queue predicates above already load Firestore types, but create no client.
PROVIDER_STATES = frozenset({'provider_pending', 'provider_running', 'vendor_held'})

T = TypeVar('T')

WRITE_BUDGET = 450
MAX_SERIALIZATION_RETRIES = 8
# Above Postgres' default deadlock_timeout (1s), so a deadlock is detected before a wait times out.
LOCK_TIMEOUT = '2s'
_TYPED = {'jobs', 'results', 'control'}
_CUSTOMER_TABLES = {'conversations', 'content'}
_DUE_FIELDS = {
    'leased': 'lease_until',
    'retry': 'available_at',
    'result_ready': 'enqueued_at',
    'record_pending': 'available_at',
}
_NAMESPACE = re.compile(r'batch_pipeline_(prod|dev|test_[a-z0-9_]{1,40})')
_SERIALIZATION_FAILURE = '40001'
_DEADLOCK = '40P01'
_LOCK_NOT_AVAILABLE = '55P03'


class DocumentChanged(Exception):
    """A row a transactional query returned changed before it was locked; the body restarts."""


class JobStoreContentionExhausted(FirestoreContentionExhausted):
    """Every bounded attempt met a conflict. The scheduler's contention backoff catches the base type."""


def jsonb(value: dict):
    # psycopg joins the lockfile separately; until then pyright cannot resolve it.
    from psycopg.types.json import Jsonb  # pyright: ignore[reportMissingImports]

    return Jsonb(value, dumps=codec.dumps)


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, DocumentChanged):
        return True
    return getattr(exc, 'sqlstate', None) in {_SERIALIZATION_FAILURE, _DEADLOCK, _LOCK_NOT_AVAILABLE}


def lock_key(namespace: str, table: str, key: str) -> str:
    """The advisory-lock name of one document; DualStore's mirror locks the same name."""
    return f'{namespace}/{table}/{key}'


class PostgresTransaction:
    def __init__(self, store: 'PostgresStore', conn: Any):
        self.store = store
        self.conn = conn
        self.cache: dict[tuple[str, str], dict] = {}
        self.exists: dict[tuple[str, str], bool] = {}
        self.writes: dict[tuple[str, str], dict] = {}
        self.patches: dict[tuple[str, str], dict] = {}
        # Documents this transaction holds a lock on (row lock or, when missing, the key's advisory lock).
        self.locked: set[tuple[str, str]] = set()

    # -- locking --------------------------------------------------------------------------
    def _lock_read(self, table: str, key: str) -> dict:
        """The newest committed document, locked until this transaction ends ({} if missing, key locked)."""
        found = self.store.read_existing_doc(self.conn, table, key, lock=True)
        if found is None:
            self.store.lock_name(self.conn, table, key)
            # Re-read under the key lock: an insert that committed before we took it is visible now.
            found = self.store.read_existing_doc(self.conn, table, key, lock=True)
        self.locked.add((table, key))
        self.exists[(table, key)] = found is not None
        return found if found is not None else {}

    def _locked_query_row(self, key: str, doc: dict) -> dict:
        """Lock a job row a transactional query returned; restart if it changed before the lock."""
        address = ('jobs', key)
        if address in self.locked:
            return doc  # held since an earlier read: the query saw the locked version
        current = self._lock_read(*address)
        self.cache.setdefault(address, current)
        if current != doc:
            raise DocumentChanged('a queried job changed before it was locked')
        return doc

    # -- Transaction protocol -------------------------------------------------------------
    def get(self, table: str, key: str) -> dict:
        address = (table, key)
        self.store.require_table(table)
        if address not in self.cache:
            self.cache[address] = self._lock_read(table, key)
        return deepcopy({**self.writes.get(address, self.cache[address]), **self.patches.get(address, {})})

    def get_existing(self, table: str, key: str) -> dict | None:
        row = self.get(table, key)
        address = (table, key)
        return row if address in self.writes or address in self.patches or self.exists[address] else None

    def put(self, table: str, key: str, value: dict) -> None:
        if table == 'conversations':
            raise ValueError('conversation admission requires a field patch, never a document set')
        self.store.require_table(table)
        copied = deepcopy(value)
        if table == 'jobs':
            sync_input_age_deleted(copied)
        self.writes[(table, key)] = copied

    def patch(self, table: str, key: str, fields: dict) -> None:
        outbox.validate_batch_patch(table, fields)
        self.store.require_table(table)
        self.patches.setdefault((table, key), {}).update(deepcopy(fields))

    def defer_set(self, ref: Any, value: dict) -> None:
        # A joining Firestore document (the provider-STT outbox row) commits only inside a Firestore
        # admission transaction; this backend has none to make it atomic with.
        raise NotImplementedError('joining Firestore documents need the Firestore transaction')

    def first_pending(self, owner_key: str) -> dict | None:
        row = self.store.first_pending_in(self.conn, owner_key)
        return self._locked_query_row(*row) if row else None

    def pending_page(self, owner_key: str, limit: int, *, after=None) -> list[dict]:
        return [
            self._locked_query_row(*row) for row in self.store.pending_page_in(self.conn, owner_key, limit, after=after)
        ]

    def first_ready_pending(self, owner_key: str) -> dict | None:
        """The owner's earliest-captured pending row that already has a result (bounded head wait)."""
        row = self.store.first_pending_in(self.conn, owner_key, result_ready=True)
        return self._locked_query_row(*row) if row else None

    def fresh_first_pending(self, owner_key: str, *, after=None) -> dict | None:
        return self._fresh_first(owner_key, ready=False, after=after)

    def fresh_first_ready_pending(self, owner_key: str) -> dict | None:
        return self._fresh_first(owner_key, ready=True)

    def _fresh_first(self, owner_key: str, *, ready: bool, after=None) -> dict | None:
        state = "AND state = 'result_ready' " if ready else ''
        cursor = 'AND (capture_at, key COLLATE "C") > (%s, %s) ' if after is not None else ''
        params = (self.store.namespace, owner_key, *after) if after is not None else (self.store.namespace, owner_key)
        row = self.conn.execute(
            sql()
            .SQL(
                "SELECT key, doc FROM jobs WHERE namespace = %s AND owner_key = %s AND merge_pending "
                "AND doc->'fresh_capture' = 'true'::jsonb {}{}ORDER BY capture_at, key COLLATE \"C\" LIMIT 1"
            )
            .format(sql().SQL(state), sql().SQL(cursor)),
            params,
        ).fetchone()
        return self._locked_query_row(*row) if row else None

    def ready_predecessor(self, owner_key: str, priority: int, segment_id: str) -> dict | None:
        # Two matches fail closed, exactly like the Firestore query.
        rows = self.conn.execute(
            "SELECT key, doc FROM jobs WHERE namespace = %s AND owner_key = %s AND priority = %s AND state = 'ready' "
            'AND next_id = %s ORDER BY key COLLATE "C" LIMIT 2',
            (self.store.namespace, owner_key, priority, segment_id),
        ).fetchall()
        return self._locked_query_row(*rows[0]) if len(rows) == 1 else None

    def protected_ready(self, owner_key, priority, now, *, after=None):
        rows = self.store.protected_page_in(
            self.conn, 'ready', now, 8, owner_key=owner_key, priority=priority, after=after
        )
        return [self._locked_query_row(*row) for row in rows]

    def service_frontier(self, priority: int) -> float:
        return self.store.service_frontier_in(self.conn, priority)

    def check_privacy(self, uid: str, conversation_ids=(), expected_generation: int | None = None) -> int:
        return self.store.check_privacy_for(uid, conversation_ids, expected_generation)

    # -- commit -----------------------------------------------------------------------------
    def flush(self) -> None:
        if len(self.writes) + len(self.patches) > WRITE_BUDGET:
            raise RuntimeError('batch transaction write budget exceeded')
        guarded = set()
        for (table, key), value in self.writes.items():
            if table not in {'jobs', 'results'}:
                continue
            job = value if table == 'jobs' else self.get('jobs', key)
            identity = (
                job['owner_id'],
                job.get('conversation_id'),
                job.get('capture_source_conversation_id'),
                job.get('privacy_generation'),
            )
            if identity in guarded:
                continue
            guarded.add(identity)
            generation = self.check_privacy(
                job['owner_id'], job_privacy_conversation_ids(job), job.get('privacy_generation')
            )
            if table == 'jobs' and value.get('privacy_generation') is None:
                value['privacy_generation'] = generation
        # Blind writes take the document lock first, in one order, so they fence readers of a missing key.
        for address in sorted(set(self.writes) | set(self.patches)):
            if address not in self.locked:
                self.cache.setdefault(address, self._lock_read(*address))
        for (table, key), value in self.writes.items():
            self.store.write_doc(self.conn, table, key, value)
        for (table, key), fields in self.patches.items():
            current = self.cache[(table, key)]
            if not current and (table, key) not in self.writes:
                # Firestore `update` on a missing document fails; keep that contract.
                raise LookupError(f'cannot patch missing document {table}/{key}')
            self.store.write_doc(self.conn, table, key, {**self.writes.get((table, key), current), **fields})


class PostgresStore:
    def packing_candidates(self, owner_key: str) -> list[dict]:
        # The observer never waits for pool capacity or opens a new connection.
        with self.pool.connection(timeout=0, existing_only=True) as conn, conn.transaction():
            conn.execute('SET LOCAL statement_timeout = 1000')
            rows = conn.execute(
                "SELECT (SELECT COALESCE(jsonb_object_agg(field, jobs.doc -> field), '{}'::jsonb) "
                'FROM unnest(%s::text[]) AS requested(field) WHERE jobs.doc ? field) FROM jobs '
                'WHERE namespace = %s AND owner_key = %s AND merge_pending '
                'ORDER BY capture_at, key COLLATE "C" LIMIT %s',
                (list(batch_packing.JOB_FIELDS), self.namespace, owner_key, batch_packing.PAGE_ROWS),
            ).fetchall()
        return [row[0] for row in rows]

    def allowance_owners(self, now: float, limit: int) -> list[str]:
        with self._read_conn() as conn:
            rows = conn.execute(
                "SELECT key FROM docs WHERE namespace=%s AND tbl='allowance_holds' "
                "AND doc->'active'='true'::jsonb AND (doc->>'check_at')::float8 <= %s "
                "ORDER BY (doc->>'check_at')::float8, key COLLATE \"C\" LIMIT %s",
                (self.namespace, now, max(1, min(limit, 100))),
            ).fetchall()
        return [row[0] for row in rows]

    def allowance_page(self, owner_key: str | None, after, limit: int, *, before=None) -> list[str]:
        with self._read_conn() as conn:
            rows = conn.execute(
                "SELECT key FROM jobs WHERE namespace=%s AND state='allowance_held' "
                "AND (%s::float8 IS NULL OR capture_at < %s) "
                "AND (%s::text IS NULL OR owner_key=%s) "
                "AND (%s::float8 IS NULL OR (capture_at, key COLLATE \"C\") > (%s, %s)) "
                'ORDER BY capture_at, key COLLATE "C" LIMIT %s',
                (
                    self.namespace,
                    before,
                    before,
                    owner_key,
                    owner_key,
                    after[0] if after else None,
                    after[0] if after else None,
                    after[1] if after else None,
                    max(1, min(limit, 100)),
                ),
            ).fetchall()
        return [row[0] for row in rows]

    def unsettled_pieces(self, owner_key: str, limit: int) -> list[str]:
        size = max(1, min(limit, 2000))
        with self._read_conn() as conn:
            published = conn.execute(
                "SELECT key FROM results WHERE namespace=%s AND doc->>'owner_key'=%s AND projection_state = ANY(%s) "
                'ORDER BY key COLLATE "C" LIMIT %s',
                (self.namespace, owner_key, list(PROJECTION_OBLIGATION_STATES), size),
            ).fetchall()
            held = conn.execute(
                "SELECT key, (SELECT COALESCE(jsonb_object_agg(field, jobs.doc -> field), '{}'::jsonb) "
                'FROM unnest(%s::text[]) AS requested(field) WHERE jobs.doc ? field) FROM jobs '
                "WHERE namespace=%s AND state = ANY(%s) AND owner_key=%s "
                'ORDER BY capture_at, key COLLATE "C" LIMIT %s',
                (list(HELD_FIELDS), self.namespace, list(HELD_STATES), owner_key, MAX_HELD),
            ).fetchall()
        return [*(row[0] for row in published), *may_come_back(held)]

    def __init__(
        self,
        namespace: str,
        *,
        pool: Pool,
        customer_client: Any,
        harness_customer_tables: bool = False,
    ):
        if not _NAMESPACE.fullmatch(namespace):
            raise ValueError('explicit batch_pipeline_{prod,dev,test_<id>} namespace required')
        self.namespace = namespace
        self.pool = pool
        self.customer_client = customer_client
        self.harness_customer_tables = harness_customer_tables

    # -- Store protocol -----------------------------------------------------------------------
    def run(self, body: Callable[[PostgresTransaction], T]) -> T:
        last: BaseException | None = None
        for attempt in range(MAX_SERIALIZATION_RETRIES):
            if attempt:
                # Jittered, bounded: two bodies that deadlocked must not collide again in lockstep.
                time.sleep(random.uniform(0, min(0.2, 0.005 * 2**attempt)))
            with self.pool.connection() as conn:
                try:
                    with conn.transaction():
                        conn.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
                        conn.execute(sql().SQL('SET LOCAL lock_timeout = {}').format(sql().Literal(LOCK_TIMEOUT)))
                        view = PostgresTransaction(self, conn)
                        result = body(view)
                        view.flush()
                        return result
                except Exception as exc:
                    if not _is_retryable(exc):
                        raise
                    last = exc
        raise JobStoreContentionExhausted('job store transaction kept conflicting') from last

    def due(self, state: str, now: float, limit: int = 100) -> list[str]:
        if state not in _DUE_FIELDS:
            raise ValueError('only recoverable states may be scanned')
        field = _DUE_FIELDS[state]  # a fixed column name, never caller text
        with self._read_conn() as conn:
            psycopg_sql = sql()
            query = psycopg_sql.SQL(
                'SELECT key FROM jobs WHERE namespace = %s AND state = %s AND {} <= %s '
                'ORDER BY {}, key COLLATE "C" LIMIT %s'
            ).format(psycopg_sql.Identifier(field), psycopg_sql.Identifier(field))
            rows = conn.execute(
                query,
                (self.namespace, state, now, max(1, min(limit, 100))),
            ).fetchall()
        return [row[0] for row in rows]

    def due_records(self, now: float, limit: int = 100, *, above: float | None = None) -> list[tuple[str, float]]:
        with self._read_conn() as conn:
            rows = conn.execute(
                'SELECT key, available_at FROM jobs WHERE namespace = %s AND state = %s AND available_at <= %s '
                'AND available_at > %s ORDER BY available_at, key COLLATE "C" LIMIT %s',
                (
                    self.namespace,
                    'record_pending',
                    now,
                    float('-inf') if above is None else above,
                    max(1, min(limit, 500)),
                ),
            ).fetchall()
        return [(row[0], float(row[1])) for row in rows]

    def due_page(self, state: str, now: float, limit: int = 100, after=None) -> list[tuple[str, Any]]:
        """``due`` with a cursor: ``(key, due value)`` oldest first, after ``after`` (SCA-7909)."""
        if state not in _DUE_FIELDS:
            raise ValueError('only recoverable states may be scanned')
        bounded = max(1, min(limit, 100))
        with self._read_conn() as conn:
            psycopg_sql = sql()
            column = psycopg_sql.Identifier(_DUE_FIELDS[state])  # a fixed column name, never caller text
            if after is None:
                query = psycopg_sql.SQL(
                    'SELECT key, {} FROM jobs WHERE namespace = %s AND state = %s AND {} <= %s '
                    'ORDER BY {}, key COLLATE "C" LIMIT %s'
                ).format(column, column, column)
                params = (self.namespace, state, now, bounded)
            else:
                query = psycopg_sql.SQL(
                    'SELECT key, {} FROM jobs WHERE namespace = %s AND state = %s AND {} <= %s '
                    'AND ({}, key COLLATE "C") > (%s, %s COLLATE "C") ORDER BY {}, key COLLATE "C" LIMIT %s'
                ).format(column, column, column, column)
                params = (self.namespace, state, now, after[0], after[1], bounded)
            rows = conn.execute(query, params).fetchall()
        return [(row[0], row[1]) for row in rows]

    def protected_retries(self, now, limit, *, after=None):
        with self._read_conn() as conn:
            return [row[1] for row in self.protected_page_in(conn, 'retry', now, min(100, limit), after=after)]

    def protected_page_in(self, conn, state, now, limit, *, owner_key=None, priority=None, after=None):
        predicates = [
            "namespace = %s",
            "state = %s",
            "capture_at >= %s",
            "capture_at <= %s",
            "doc->'compute_decision'->>'outcome' IN ('unattempted', 'allowed')",
        ]
        capture_start_floor = protected_share.lower_bound(now) - protected_share.MAX_DURATION_SECONDS
        params = [self.namespace, state, capture_start_floor, now]
        if owner_key is not None:
            predicates.extend(["owner_key = %s", "priority = %s"])
            params.extend([owner_key, priority])
        if after is not None:
            predicates.append('(capture_at, key COLLATE "C") < (%s, %s)')
            params.extend(after)
        params.append(max(1, min(limit, 8 if state == 'ready' else 100)))
        return conn.execute(
            'SELECT key, doc FROM jobs WHERE '
            + ' AND '.join(predicates)
            + ' ORDER BY capture_at DESC, key COLLATE "C" DESC LIMIT %s',
            params,
        ).fetchall()

    def oldest(self, priority: int, *, ready_only: bool = False) -> float | None:
        if ready_only:
            with self._read_conn() as conn:
                row = conn.execute(
                    "SELECT min(enqueued_at) FROM jobs WHERE namespace = %s AND priority = %s AND state = 'ready'",
                    (self.namespace, priority),
                ).fetchone()
            return row[0]
        # The uncommitted-age proxy walks a bounded FIFO prefix past policy holds, as on Firestore.
        with self._read_conn() as conn:
            rows = conn.execute(
                'SELECT enqueued_at, doc FROM jobs WHERE namespace = %s AND priority = %s AND merge_pending '
                'ORDER BY enqueued_at, key COLLATE "C" LIMIT %s',
                (self.namespace, priority, OLDEST_POLICY_HOLD_SCAN_LIMIT + 1),
            ).fetchall()
        for enqueued_at, doc in rows[:OLDEST_POLICY_HOLD_SCAN_LIMIT]:
            if not is_queue_dispositioned(doc) and not is_policy_hold(doc):
                return enqueued_at
        return float('nan') if len(rows) > OLDEST_POLICY_HOLD_SCAN_LIMIT else None

    def ready_for_capacity(
        self, priority: int, now: float, *, cap: int | None = None, since: float | None = None
    ) -> int:
        """Due ready work awaiting a first or re-authorized attempt; held and decisionless rows never count.

        ``cap`` counts at most that many rows, as the Firestore limited aggregation does (LIMIT NULL is none).
        ``since`` counts only rows that came due after it.
        """
        with self._read_conn() as conn:
            row = conn.execute(
                "SELECT count(*) FROM (SELECT 1 FROM jobs WHERE namespace = %s AND priority = %s AND state = 'ready' "
                "AND merge_pending AND available_at <= %s AND available_at > COALESCE(%s::float8, '-infinity') "
                "AND doc->'compute_decision'->>'outcome' IN ('unattempted', 'allowed') LIMIT %s) AS capped",
                (self.namespace, priority, now, since, ready_count_cap(cap)),
            ).fetchone()
        return int(row[0])

    def oldest_admissible_ready(self, priority: int, now: float) -> float | None:
        """A bounded ready prefix walked past holds and deferred rows, as on Firestore."""
        with self._read_conn() as conn:
            rows = conn.execute(
                "SELECT enqueued_at, doc FROM jobs WHERE namespace = %s AND priority = %s AND state = 'ready' "
                'ORDER BY enqueued_at, key COLLATE "C" LIMIT %s',
                (self.namespace, priority, ADMISSIBLE_READY_SCAN_LIMIT),
            ).fetchall()
        return next((enqueued_at for enqueued_at, doc in rows if is_admissible_ready(doc, now)), None)

    def aged_ready(self, now: float, limit: int, *, after=None) -> list[dict]:
        """Overflow-stamped unattempted ready jobs with ``overflow_due_at`` <= ``now``, oldest first, as on Firestore."""
        cursor = 'AND ((doc->>\'overflow_due_at\')::float8, key COLLATE "C") > (%s, %s) ' if after is not None else ''
        params = (self.namespace, now, *after) if after is not None else (self.namespace, now)
        with self._read_conn() as conn:
            rows = conn.execute(
                sql()
                .SQL(
                    "SELECT doc FROM jobs WHERE namespace = %s AND state = 'ready' "
                    "AND doc->'compute_decision'->>'outcome' = 'unattempted' "
                    "AND jsonb_typeof(doc->'overflow_due_at') = 'number' AND (doc->>'overflow_due_at')::float8 <= %s "
                    "{}ORDER BY (doc->>'overflow_due_at')::float8, key COLLATE \"C\" LIMIT %s"
                )
                .format(sql().SQL(cursor)),
                (*params, max(1, min(limit, AGED_READY_SCAN_LIMIT))),
            ).fetchall()
        return [row[0] for row in rows]

    def longest_ready_pending(self, owner_key: str) -> dict | None:
        # A hint read outside any transaction; rows without ready_at never match (Firestore order_by semantics).
        with self._read_conn() as conn:
            row = conn.execute(
                "SELECT doc FROM jobs WHERE namespace = %s AND owner_key = %s AND merge_pending "
                "AND state = 'result_ready' AND doc ? 'ready_at' ORDER BY doc->'ready_at', key COLLATE \"C\" LIMIT 1",
                (self.namespace, owner_key),
            ).fetchone()
        return row[0] if row else None

    def fresh_pending(self, owner_key: str, limit: int) -> list[dict]:
        # A hint read outside any transaction; the fresh-first transaction re-verifies it.
        with self._read_conn() as conn:
            rows = conn.execute(
                "SELECT doc FROM jobs WHERE namespace = %s AND owner_key = %s AND merge_pending "
                "AND doc->'fresh_capture' = 'true'::jsonb ORDER BY capture_at, key COLLATE \"C\" LIMIT %s",
                (self.namespace, owner_key, max(1, min(limit, 32))),
            ).fetchall()
        return [row[0] for row in rows]

    def ready_pending(self, owner_key: str, limit: int, *, after=None) -> list[dict]:
        cursor = 'AND (capture_at, key COLLATE "C") > (%s, %s) ' if after is not None else ''
        params = (self.namespace, owner_key, *after) if after is not None else (self.namespace, owner_key)
        with self._read_conn() as conn:
            rows = conn.execute(
                sql()
                .SQL(
                    "SELECT doc FROM jobs WHERE namespace = %s AND owner_key = %s AND merge_pending "
                    "AND state = 'result_ready' {}ORDER BY capture_at, key COLLATE \"C\" LIMIT %s"
                )
                .format(sql().SQL(cursor)),
                (*params, max(1, min(limit, 160))),
            ).fetchall()
        return [row[0] for row in rows]

    def ready_owners(
        self, after_owner_key: str | None, limit: int, *, ceiling_owner_key: str | None = None, descending: bool = False
    ) -> list[tuple[str, str | None]]:
        owners = []
        with self._read_conn() as conn:
            for _ in range(max(1, min(limit, 100))):
                bound = 'AND owner_key COLLATE "C" > %s ' if after_owner_key is not None else ''
                params = (self.namespace, after_owner_key) if bound else (self.namespace,)
                if ceiling_owner_key is not None:
                    bound += 'AND owner_key COLLATE "C" <= %s '
                    params += (ceiling_owner_key,)
                row = conn.execute(
                    sql()
                    .SQL(
                        "SELECT owner_key, doc->>'owner_id' FROM jobs "
                        "WHERE namespace = %s AND state = 'result_ready' AND merge_pending "
                        '{}ORDER BY owner_key COLLATE "C" {} LIMIT 1'
                    )
                    .format(sql().SQL(bound), sql().SQL('DESC' if descending else 'ASC')),
                    params,
                ).fetchone()
                if row is None:
                    break
                owners.append(tuple(row))
                after_owner_key = row[0]
        return owners

    def held_merge_owners(self, limit: int, *, after: str | None = None) -> list[tuple[str, str | None]]:
        """Owners whose catch-up commits are held: (owner key, owner id from the earliest pending job, or None)."""
        with self._read_conn() as conn:
            marks = conn.execute(
                # COLLATE "C": Firestore orders document names bytewise, whatever the database's collation.
                "SELECT key FROM docs WHERE namespace = %s AND tbl = 'merge_holds' AND doc->'held' = 'true'::jsonb "
                'AND (%s::text IS NULL OR key COLLATE "C" > %s) ORDER BY key COLLATE "C" LIMIT %s',
                (self.namespace, after, after, max(1, min(limit, 100))),
            ).fetchall()
            owners = []
            for (key,) in marks:
                job = self.first_pending_in(conn, key)
                owners.append((key, job[1].get('owner_id') if job else None))
        return owners

    def projection_successor(self, owner_key: str, previous: str | None) -> str | None:
        """The owner's result committed directly after ``previous``; two matches fail closed (a hint)."""
        # Firestore equality on None matches an explicit null only, never a missing field.
        previous_match = (
            sql().SQL("doc->'previous_segment_id' = 'null'::jsonb")
            if previous is None
            else sql().SQL(
                "doc->>'previous_segment_id' = %(previous)s AND jsonb_typeof(doc->'previous_segment_id') = 'string'"
            )
        )
        with self._read_conn() as conn:
            rows = conn.execute(
                sql()
                .SQL(
                    "SELECT key FROM results WHERE namespace = %(ns)s AND doc->>'owner_key' = %(owner)s "
                    'AND {} ORDER BY key COLLATE "C" LIMIT 2'
                )
                .format(previous_match),
                {'ns': self.namespace, 'owner': owner_key, 'previous': previous},
            ).fetchall()
        return rows[0][0] if len(rows) == 1 else None

    def oldest_retry(self, priority: int) -> float | None:
        with self._read_conn() as conn:
            rows = conn.execute(
                'SELECT retry_started_at, doc FROM jobs WHERE namespace = %s AND priority = %s '
                'AND retry_started_at >= 0 ORDER BY retry_started_at, key COLLATE "C" LIMIT %s',
                (self.namespace, priority, OLDEST_POLICY_HOLD_SCAN_LIMIT + 1),
            ).fetchall()
        for started, doc in rows[:OLDEST_POLICY_HOLD_SCAN_LIMIT]:
            if not is_queue_dispositioned(doc) and not is_policy_hold(doc):
                return started
        return float('nan') if len(rows) > OLDEST_POLICY_HOLD_SCAN_LIMIT else None

    def acquire_pull_claim(self, shard: str, token: str, now: float, ttl: float) -> bool:
        def acquire(tx):
            if tx.get('pull_claims', shard).get('expires_at', 0) > now:
                return False
            tx.put('pull_claims', shard, {'token': token, 'expires_at': now + ttl})
            return True

        return self.run(acquire)

    def control_candidate(self, priority: int, pool: str, now: float, *, worker_id: str = '', exclude=()) -> str | None:
        return next(
            (key for key in self.control_candidates(priority, pool, now, worker_id=worker_id) if key not in exclude),
            None,
        )

    def control_candidates(
        self, priority: int, pool: str, now: float, *, worker_id: str = '', fanout: int | None = None
    ) -> list[str]:
        if priority not in (0, 1, 2, 3) or pool not in {'batch', 'live'}:
            raise ValueError('bounded priority and pool required')
        p, at = f'p{priority}', f'p{priority}_{pool}_at'
        with self._read_conn() as conn:
            psycopg_sql = sql()
            service, active = psycopg_sql.Identifier(f'{p}_service'), psycopg_sql.Identifier(f'{p}_active')
            available_at = psycopg_sql.Identifier(at)
            query = psycopg_sql.SQL(
                'SELECT key, {} FROM control WHERE namespace = %s AND {} AND {} >= 0 '
                'AND {} <= %s ORDER BY {}, {}, key COLLATE "C" LIMIT %s'
            ).format(service, active, service, available_at, service, available_at)
            rows = conn.execute(
                query,
                (self.namespace, now, control_candidate_fanout(fanout) if worker_id else 1),
            ).fetchall()
        if worker_id:
            rows.sort(key=lambda row: (row[1], hashlib.sha256(f'{worker_id}:{row[0]}'.encode()).digest()))
        return [row[0] for row in rows]

    def quarantine_fenced(self, segment_id: str, now: float) -> bool:
        """Revoke a fenced detached lease/retry; same fence recheck and revoke-only write as Firestore."""
        from database.batch_pipeline_recovery import awaits_link

        def revoke(tx: PostgresTransaction) -> bool:
            job = tx.get('jobs', segment_id)
            if job.get('state') not in {'leased', 'retry', 'allowance_held'} | PROVIDER_STATES:
                return False
            try:
                tx.check_privacy(job['owner_id'], unit_privacy_ids(job), job.get('privacy_generation'))
            except BatchPrivacyBlocked as error:
                if awaits_link(job, error):
                    return False
                # A shallow field update, not a put: flush must not re-run the (failing) fence.
                revoked = {
                    **job,
                    'state': 'privacy_blocked',
                    'token': '',
                    'lease_until': 0.0,
                    'privacy_blocked_at': now,
                    # Terminal: every fenced unit leaves the owner's merge (Firestore parity).
                    'merge_pending': False,
                }
                tx.store.write_doc(tx.conn, 'jobs', segment_id, revoked)
                return True
            return False

        return self.run(revoke)

    def retire_deleted_head(self, segment_id: str, now: float) -> str | None:
        """Same preconditions, fence recheck and terminal write as Firestore's dead-head retirement."""
        from database.batch_pipeline_recovery import deleted_head_update, retirable_head_reason
        from utils.batch_pipeline.queue_transaction import unlink_ready_in_transaction

        def retire(tx: PostgresTransaction) -> str | None:
            job = tx.get('jobs', segment_id)
            if job.get('state') != 'ready' or job.get('token'):
                return None
            if tx.get('queues', f"{job['priority']}_{job['owner_key']}").get('head') != segment_id:
                return None
            # The privacy authority is still Firestore (check_privacy_for).
            reason = retirable_head_reason(self.customer_client, self.customer_client.transaction(), job)
            if reason is None:
                return None
            unlink_ready_in_transaction(tx, job)
            # A shallow field update, not a put: flush must not re-run the (failing) fence.
            tx.store.write_doc(tx.conn, 'jobs', segment_id, {**job, **deleted_head_update(now, reason)})
            return reason.value

        return self.run(retire)

    def cancel_fenced_recovery(self, segment_id: str) -> bool:
        """Revoke a prepared/running recovery when privacy blocks; same fence recheck and revoke-only write as Firestore."""
        from database.batch_pipeline_privacy import STRUCTURAL_REASONS, BatchPrivacyBlocked
        from database.batch_pipeline_projection_protocol import normalized_binding

        def cancel(tx: PostgresTransaction) -> bool:
            job = tx.get('jobs', segment_id)
            if not job or not job.get('recovery'):
                return False
            binding = normalized_binding(job['projection_binding'])
            ids = list(job_privacy_conversation_ids(job))
            if binding.target_conversation_id:
                ids.append(binding.target_conversation_id)
            ids.extend(job.get('conversation_ids') or [])
            try:
                tx.check_privacy(
                    binding.owner_id,
                    conversation_ids=ids,
                    expected_generation=binding.privacy_generation,
                )
            except BatchPrivacyBlocked as error:
                if error.reason in STRUCTURAL_REASONS:
                    return False
                cancelled = {**job, 'recovery_state': 'cancelled'}
                tx.store.write_doc(tx.conn, 'jobs', segment_id, cancelled)
                return True
            return False

        return self.run(cancel)

    def defer_privacy_blocked_record(self, segment_id: str, until: float, now: float) -> bool:
        """Same fence recheck and available_at-only change as the Firestore privacy defer."""
        from database.batch_pipeline_recovery import privacy_defer_update

        def defer(tx: PostgresTransaction) -> bool:
            job = tx.get('jobs', segment_id)
            if not job or job.get('state') != 'record_pending' or job.get('available_at', 0) > now:
                return False
            try:
                tx.check_privacy(job['owner_id'], job_privacy_conversation_ids(job), job.get('privacy_generation'))
            except BatchPrivacyBlocked:
                # A shallow field update, not a put: flush must not re-run the (failing) fence.
                tx.store.write_doc(tx.conn, 'jobs', segment_id, {**job, **privacy_defer_update(until)})
                return True
            return False

        return self.run(defer)

    def defer_privacy_blocked_overflow(self, segment_id: str, until: float, now: float) -> bool:
        """Same fence recheck and overflow_due_at-only change as the Firestore overflow privacy defer."""
        from database.batch_pipeline_recovery import overflow_defer_due, overflow_privacy_defer_update

        def defer(tx: PostgresTransaction) -> bool:
            job = tx.get('jobs', segment_id)
            if not job or not overflow_defer_due(job, now):
                return False
            try:
                tx.check_privacy(job['owner_id'], job_privacy_conversation_ids(job), job.get('privacy_generation'))
            except BatchPrivacyBlocked:
                # A shallow field update, not a put: flush must not re-run the (failing) fence.
                tx.store.write_doc(tx.conn, 'jobs', segment_id, {**job, **overflow_privacy_defer_update(until)})
                return True
            return False

        return self.run(defer)

    def projection_pending(self, limit: int = 100, *, snapshots: dict | None = None) -> list[str]:
        # ``snapshots`` matches the Firestore surface. This backend leaves it
        # empty, so follow-up attempts keep their own ``store.read``.
        return self.projection_page(limit)[0]

    def projection_finish_backfill_complete(self) -> bool:
        # A Firestore marker cannot certify this store's population. Missing
        # native maintenance evidence keeps the legacy page active.
        return backfill_marker_complete(self.run(lambda tx: tx.get('control', BACKFILL_KEY)))

    def projection_followup_backfill_complete(self) -> bool:
        # Only this backend's native control marker can certify its population.
        return followup_backfill_marker_complete(self.run(lambda tx: tx.get('control', FOLLOWUP_BACKFILL_KEY)))

    def projection_page(
        self,
        limit: int = 100,
        *,
        after: tuple | None = None,
        states: tuple[str, ...] = PROJECTION_DISCOVERY_STATES,
        due_before: float | None = None,
        exclude_async: bool = False,
        followup_due_before: float | None = None,
        snapshots: dict | None = None,
    ) -> tuple[list[str], Any]:
        page = self._projection_page(
            limit,
            after=after,
            states=states,
            due_before=due_before,
            exclude_async=exclude_async,
            followup_due_before=followup_due_before,
        )
        return page[0], page[1]

    def _projection_page(
        self,
        limit: int = 100,
        *,
        after: tuple | None = None,
        states: tuple[str, ...] = PROJECTION_DISCOVERY_STATES,
        due_before: float | None = None,
        exclude_async: bool = False,
        followup_due_before: float | None = None,
        include_outbox: bool = False,
    ):
        if not states or not set(states) <= set(PROJECTION_OBLIGATION_STATES):
            raise ValueError('projection discovery states must be drain states')
        if due_before is not None and followup_due_before is not None:
            raise ValueError('finish and follow-up discovery clocks cannot be combined')
        cutoff = followup_due_before if followup_due_before is not None else due_before
        clock_field = 'projection_followup_due_at' if followup_due_before is not None else 'projection_finish_due_at'
        size = max(1, min(limit, 200))
        psycopg_sql = sql()
        columns = [psycopg_sql.Identifier('committed_at'), psycopg_sql.SQL('key COLLATE "C"')]
        fields = [psycopg_sql.Identifier('key'), psycopg_sql.Identifier('committed_at')]
        clauses = [psycopg_sql.SQL('committed_at IS NOT NULL')]
        params: list[Any] = [self.namespace, list(states)]
        if cutoff is not None:
            due = psycopg_sql.SQL('(doc->>{})::float8').format(psycopg_sql.Literal(clock_field))
            columns.insert(0, due)
            fields.append(due)
            clauses.append(psycopg_sql.SQL('{} <= %s').format(due))
            params.append(float(cutoff))
            if exclude_async and due_before is not None:
                clauses.append(psycopg_sql.SQL('{} >= 0').format(due))
        if after is not None:
            if cutoff is not None and len(after) != 3 or cutoff is None and after[1] == '':
                clauses.append(psycopg_sql.SQL('{} >= %s').format(columns[0]))
                params.append(after[0])
            else:
                clauses.append(
                    psycopg_sql.SQL('({}) > ({})').format(
                        psycopg_sql.SQL(', ').join(columns),
                        psycopg_sql.SQL(', ').join([psycopg_sql.Placeholder()] * len(columns)),
                    )
                )
                params.extend(after)
        if include_outbox:
            fields.append(psycopg_sql.Identifier('doc'))
        with self._read_conn() as conn:
            rows = conn.execute(
                psycopg_sql.SQL(
                    'SELECT {} FROM results WHERE namespace = %s AND projection_state = ANY(%s) '
                    'AND {} ORDER BY {} LIMIT %s'
                ).format(
                    psycopg_sql.SQL(', ').join(fields),
                    psycopg_sql.SQL(' AND ').join(clauses),
                    psycopg_sql.SQL(', ').join(columns),
                ),
                (*params, size),
            ).fetchall()
        ids = [row[0] for row in rows]
        cursor = None
        if rows and len(rows) == size:
            last = rows[-1][:-1] if include_outbox else rows[-1]
            cursor = (*reversed(last[1:]), last[0])
        if include_outbox:
            return ids, cursor, {row[0] for row in rows if outbox.covered(row[0], row[-1])}
        return ids, cursor

    def projection_page_with_outbox(self, **scope):
        scope.pop('snapshots', None)  # Firestore-only hint output; this backend has none.
        return self._projection_page(include_outbox=True, **scope)

    def projection_outbox_page(
        self, now: float, limit: int, *, due_after: float | None = None
    ) -> list[outbox.DueObligation]:
        psycopg_sql = sql()
        lower = psycopg_sql.SQL('')
        params = [self.namespace, now]
        if due_after is not None:
            lower = psycopg_sql.SQL("AND (doc->>'projection_outbox_due_at')::float8 > %s")
            params.append(due_after)
        params.append(max(1, min(limit, 200)))
        query = psycopg_sql.SQL("""
            SELECT key, doc->'log_sequence', (doc->>'projection_outbox_due_at')::float8 AS due_at
            FROM results
            WHERE namespace = %s AND doc->>'projection_outbox_kind' = 'project_conversation_v1'
              AND jsonb_typeof(doc->'projection_outbox_due_at') = 'number'
              AND (doc->>'projection_outbox_due_at')::float8 <= %s {}
            ORDER BY due_at, key COLLATE "C" LIMIT %s
            """).format(lower)
        with self._read_conn() as conn:
            rows = conn.execute(query, params).fetchall()
        return [
            due
            for segment, revision, at in rows
            if (
                due := outbox.due_obligation(
                    segment, {outbox.KIND_FIELD: outbox.KIND, outbox.DUE_FIELD: at, 'log_sequence': revision}
                )
            )
            is not None
        ]

    # -- internals ---------------------------------------------------------------------------
    @contextmanager
    def _read_conn(self) -> Iterator[Any]:
        with self.pool.connection() as conn:
            yield conn

    def require_table(self, table: str) -> None:
        if table in _CUSTOMER_TABLES and not self.harness_customer_tables:
            raise RuntimeError(f'{table} documents live in Firestore; Postgres holds them only in harness mode (A4)')

    def read_doc(self, conn: Any, table: str, key: str, *, lock: bool = False) -> dict:
        found = self.read_existing_doc(conn, table, key, lock=lock)
        return found if found is not None else {}

    def read_existing_doc(self, conn: Any, table: str, key: str, *, lock: bool = False) -> dict | None:
        if table in _TYPED:
            query = sql().SQL('SELECT doc FROM {} WHERE namespace = %s AND key = %s').format(sql().Identifier(table))
            if lock:
                query = query + sql().SQL(' FOR UPDATE')
            row = conn.execute(query, (self.namespace, key))
        else:
            query = sql().SQL('SELECT doc FROM docs WHERE namespace = %s AND tbl = %s AND key = %s')
            if lock:
                query = query + sql().SQL(' FOR UPDATE')
            row = conn.execute(query, (self.namespace, table, key))
        found = row.fetchone()
        return found[0] if found else None

    def lock_name(self, conn: Any, table: str, key: str) -> None:
        """Hold one document's advisory lock until the transaction ends (the key may not exist yet)."""
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))', (lock_key(self.namespace, table, key),))

    def first_pending_in(self, conn: Any, owner_key: str, *, result_ready: bool = False) -> tuple[str, dict] | None:
        state = "AND state = 'result_ready' " if result_ready else ''
        return conn.execute(
            sql()
            .SQL(
                'SELECT key, doc FROM jobs WHERE namespace = %s AND owner_key = %s AND merge_pending {}'
                'ORDER BY capture_at, key COLLATE "C" LIMIT 1'
            )
            .format(sql().SQL(state)),
            (self.namespace, owner_key),
        ).fetchone()

    def pending_page_in(self, conn: Any, owner_key: str, limit: int, *, after=None) -> list[tuple[str, dict]]:
        """Capture-ordered pending rows strictly after the cursor, at most 160."""
        cursor = 'AND (capture_at, key COLLATE "C") > (%s, %s) ' if after is not None else ''
        params = (self.namespace, owner_key, *after) if after is not None else (self.namespace, owner_key)
        return conn.execute(
            sql()
            .SQL(
                'SELECT key, doc FROM jobs WHERE namespace = %s AND owner_key = %s AND merge_pending {}'
                'ORDER BY capture_at, key COLLATE "C" LIMIT %s'
            )
            .format(sql().SQL(cursor)),
            (*params, max(1, min(limit, 160))),
        ).fetchall()

    def write_doc(self, conn: Any, table: str, key: str, value: dict) -> None:
        if table in _TYPED:
            psycopg_sql = sql()
            query = psycopg_sql.SQL(
                'INSERT INTO {} (namespace, key, doc) VALUES (%s, %s, %s) '
                'ON CONFLICT (namespace, key) DO UPDATE SET doc = EXCLUDED.doc'
            ).format(psycopg_sql.Identifier(table))
            conn.execute(query, (self.namespace, key, jsonb(value)))
        else:
            conn.execute(
                'INSERT INTO docs (namespace, tbl, key, doc) VALUES (%s, %s, %s, %s) '
                'ON CONFLICT (namespace, tbl, key) DO UPDATE SET doc = EXCLUDED.doc',
                (self.namespace, table, key, jsonb(value)),
            )

    def delete_doc(self, conn: Any, table: str, key: str) -> None:
        if table in _TYPED:
            psycopg_sql = sql()
            query = psycopg_sql.SQL('DELETE FROM {} WHERE namespace = %s AND key = %s').format(
                psycopg_sql.Identifier(table)
            )
            conn.execute(query, (self.namespace, key))
        else:
            conn.execute(
                'DELETE FROM docs WHERE namespace = %s AND tbl = %s AND key = %s', (self.namespace, table, key)
            )

    def service_frontier_in(self, conn: Any, priority: int) -> float:
        if priority not in (0, 1, 2, 3):
            raise ValueError('bounded priority required')
        psycopg_sql = sql()
        query = psycopg_sql.SQL('SELECT max({}) FROM control WHERE namespace = %s').format(
            psycopg_sql.Identifier(f'p{priority}_service')
        )
        row = conn.execute(query, (self.namespace,)).fetchone()
        return row[0] if row[0] is not None else 0.0

    def check_privacy_for(self, uid: str, conversation_ids, expected_generation: int | None) -> int:
        # Each check is its own read-only customer-data transaction (the privacy authority is
        # still Firestore until A5), as in the pipeline simulator.
        return assert_batch_write_allowed(
            self.customer_client,
            self.customer_client.transaction(),
            uid,
            conversation_ids=tuple(conversation_ids),
            expected_generation=expected_generation,
        )

    def purge_namespace(self) -> None:
        """Test-only cleanup of this namespace (conformance fixtures own throwaway namespaces)."""
        if not self.namespace.startswith('batch_pipeline_test_'):
            raise RuntimeError('only test namespaces may be purged')
        with self._read_conn() as conn:
            psycopg_sql = sql()
            for table in ('jobs', 'results', 'control', 'docs', 'outbox'):
                query = psycopg_sql.SQL('DELETE FROM {} WHERE namespace = %s').format(psycopg_sql.Identifier(table))
                conn.execute(query, (self.namespace,))

"""The pipeline simulator's store, backed by the REAL ``PostgresStore`` (A1 gate).

``SimStore`` is an in-memory model; this subclass keeps its public surface (``rows``, ``jobs()``, ``mutate``,
``purge``, ``observers`` ...) but sends every transaction through ``database.jobstore.PostgresStore.run``,
so the characterization goldens are produced by the production doc-mode code: its SQL, its jsonb round
trip, its document locks and conflict retry, and its privacy flush. The privacy authority is the same real
fence over ``CustomerData``. Only the harness's out-of-band edits (``apply`` / ``delete`` / ``mutate`` /
``purge``, models of non-simulated writers) bypass transactions, as they do in ``SimStore``.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any, Callable, Iterator, TypeVar

from database.batch_pipeline_store import PROJECTION_DISCOVERY_STATES
from database.jobstore.connection import Pool, sql
from database.jobstore.postgres_store import PostgresStore, PostgresTransaction
from testing.pipeline_sim.store import CustomerData, SimStore

T = TypeVar('T')
_TYPED = ('jobs', 'results', 'control')


class PgRows(Mapping):
    """Read-only ``{(table, key): document}`` view over the namespace; mutation goes through the store."""

    def __init__(self, store: 'PgSimStore'):
        self._store = store

    def _all(self) -> dict[tuple[str, str], dict]:
        namespace = self._store.pg.namespace
        psycopg_sql = sql()
        queries = [
            psycopg_sql.SQL('SELECT {t_literal}, key, doc FROM {t_ident} WHERE namespace = %s').format(
                t_literal=psycopg_sql.Literal(table), t_ident=psycopg_sql.Identifier(table)
            )
            for table in _TYPED
        ]
        query = psycopg_sql.SQL(' UNION ALL ').join(
            [*queries, psycopg_sql.SQL('SELECT tbl, key, doc FROM docs WHERE namespace = %s')]
        )
        with self._store.pg.pool.connection() as conn:
            rows = conn.execute(query, (namespace,) * (len(_TYPED) + 1)).fetchall()
        return {(table, key): doc for table, key, doc in rows}

    def __getitem__(self, address: tuple[str, str]) -> dict:
        document = self._store.read(*address)
        if not document:
            raise KeyError(address)
        return document

    def get(self, address, default=None):  # type: ignore[override]
        return self._store.read(*address) or default

    def __contains__(self, address: object) -> bool:
        return isinstance(address, tuple) and bool(self._store.read(*address))

    def __iter__(self) -> Iterator[tuple[str, str]]:
        return iter(self._all())

    def __len__(self) -> int:
        return len(self._all())

    def items(self):  # type: ignore[override]
        return self._all().items()


class _Recording:
    """Delegates to the PostgresTransaction; remembers each written row's committed predecessor."""

    def __init__(self, tx: PostgresTransaction):
        self._tx = tx

    def get(self, table: str, key: str) -> dict:
        return self._tx.get(table, key)

    def get_existing(self, table: str, key: str) -> dict | None:
        return self._tx.get_existing(table, key)

    def put(self, table: str, key: str, value: dict) -> None:
        self._tx.get(table, key)  # first touch caches the committed row (the observers' "previous")
        self._tx.put(table, key, value)

    def patch(self, table: str, key: str, fields: dict) -> None:
        self._tx.get(table, key)
        self._tx.patch(table, key, fields)

    def first_pending(self, owner_key: str) -> dict | None:
        return self._tx.first_pending(owner_key)

    def pending_page(self, owner_key: str, limit: int, *, after=None) -> list[dict]:
        return self._tx.pending_page(owner_key, limit, after=after)

    def fresh_first_pending(self, owner_key: str, *, after=None) -> dict | None:
        return self._tx.fresh_first_pending(owner_key, after=after)

    def fresh_first_ready_pending(self, owner_key: str) -> dict | None:
        return self._tx.fresh_first_ready_pending(owner_key)

    def ready_predecessor(self, owner_key: str, priority: int, segment_id: str) -> dict | None:
        return self._tx.ready_predecessor(owner_key, priority, segment_id)

    def protected_ready(self, owner_key, priority, now, *, after=None):
        return self._tx.protected_ready(owner_key, priority, now, after=after)

    def service_frontier(self, priority: int) -> float:
        return self._tx.service_frontier(priority)

    def check_privacy(self, uid: str, conversation_ids=(), expected_generation: int | None = None) -> int:
        return self._tx.check_privacy(uid, conversation_ids, expected_generation)


class PgSimStore(SimStore):
    def packing_candidates(self, owner_key: str) -> list[dict]:
        return self.pg.packing_candidates(owner_key)

    def projection_finish_backfill_complete(self) -> bool:
        return self.pg.projection_finish_backfill_complete()

    def projection_followup_backfill_complete(self) -> bool:
        return self.pg.projection_followup_backfill_complete()

    def __init__(self, customer: CustomerData, *, namespace: str, pool: Pool):
        super().__init__(customer, namespace=namespace)
        self.pg = PostgresStore(namespace, pool=pool, customer_client=customer.client, harness_customer_tables=True)
        self.rows = PgRows(self)  # type: ignore[assignment]

    # -- reads ------------------------------------------------------------------------------------------
    def read(self, table: str, key: str) -> dict:
        with self.pg.pool.connection() as conn:
            return self.pg.read_doc(conn, table, key)

    def get(self, table: str, key: str) -> dict:
        return deepcopy(self.read(table, key))

    def jobs(self) -> list[dict]:
        with self.pg.pool.connection() as conn:
            return [row[0] for row in conn.execute('SELECT doc FROM jobs WHERE namespace = %s', (self.pg.namespace,))]

    def jobs_in_state(self, state: str) -> list[str]:
        with self.pg.pool.connection() as conn:
            rows = conn.execute(
                'SELECT key FROM jobs WHERE namespace = %s AND state = %s ORDER BY key COLLATE "C"',
                (self.pg.namespace, state),
            ).fetchall()
        return [row[0] for row in rows]

    def due(self, state: str, now: float, limit: int = 100) -> list[str]:
        return self.pg.due(state, now, limit)

    def due_records(self, now: float, limit: int = 100, *, above: float | None = None) -> list[tuple[str, float]]:
        return self.pg.due_records(now, limit, above=above)

    def due_page(self, state: str, now: float, limit: int = 100, after=None) -> list[tuple[str, Any]]:
        return self.pg.due_page(state, now, limit, after)

    def protected_retries(self, now, limit, *, after=None):
        return self.pg.protected_retries(now, limit, after=after)

    def oldest(self, priority: int, *, ready_only: bool = False) -> float | None:
        return self.pg.oldest(priority, ready_only=ready_only)

    def oldest_admissible_ready(self, priority: int, now: float) -> float | None:
        return self.pg.oldest_admissible_ready(priority, now)

    def aged_ready(self, now: float, limit: int, *, after=None) -> list[dict]:
        return self.pg.aged_ready(now, limit, after=after)

    def oldest_retry(self, priority: int) -> float | None:
        return self.pg.oldest_retry(priority)

    def acquire_pull_claim(self, shard: str, token: str, now: float, ttl: float) -> bool:
        return self.pg.acquire_pull_claim(shard, token, now, ttl)

    def control_candidate(self, priority: int, pool: str, now: float, *, worker_id: str = '', exclude=()) -> str | None:
        return self.pg.control_candidate(priority, pool, now, worker_id=worker_id, exclude=exclude)

    def control_candidates(
        self, priority: int, pool: str, now: float, *, worker_id: str = '', fanout: int | None = None
    ) -> list[str]:
        return self.pg.control_candidates(priority, pool, now, worker_id=worker_id, fanout=fanout)

    def first_pending(self, owner_key: str) -> dict | None:
        return self.pg.run(lambda tx: tx.first_pending(owner_key))

    def service_frontier(self, priority: int) -> float:
        return self.pg.run(lambda tx: tx.service_frontier(priority))

    def ready_predecessor(self, owner_key: str, priority: int, segment_id: str) -> dict | None:
        return self.pg.run(lambda tx: tx.ready_predecessor(owner_key, priority, segment_id))

    def ready_for_capacity(
        self, priority: int, now: float, *, cap: int | None = None, since: float | None = None
    ) -> int:
        return self.pg.ready_for_capacity(priority, now, cap=cap, since=since)

    def longest_ready_pending(self, owner_key: str) -> dict | None:
        return self.pg.longest_ready_pending(owner_key)

    def fresh_pending(self, owner_key: str, limit: int) -> list[dict]:
        return self.pg.fresh_pending(owner_key, limit)

    def ready_pending(self, owner_key: str, limit: int, *, after=None) -> list[dict]:
        return self.pg.ready_pending(owner_key, limit, after=after)

    def ready_owners(
        self, after_owner_key: str | None, limit: int, *, ceiling_owner_key: str | None = None, descending: bool = False
    ) -> list[tuple[str, str | None]]:
        return self.pg.ready_owners(after_owner_key, limit, ceiling_owner_key=ceiling_owner_key, descending=descending)

    def held_merge_owners(self, limit: int, *, after: str | None = None) -> list[tuple[str, str | None]]:
        return self.pg.held_merge_owners(limit, after=after)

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
        return self.pg.projection_page(
            limit,
            after=after,
            states=states,
            due_before=due_before,
            exclude_async=exclude_async,
            followup_due_before=followup_due_before,
        )

    def projection_outbox_page(self, now: float, limit: int, *, due_after: float | None = None):
        return self.pg.projection_outbox_page(now, limit, due_after=due_after)

    def projection_page_with_outbox(self, **scope):
        return self.pg.projection_page_with_outbox(**scope)

    def projection_successor(self, owner_key: str, previous: str | None) -> str | None:
        return self.pg.projection_successor(owner_key, previous)

    # -- transactions -----------------------------------------------------------------------------------
    def run(self, body: Callable[[Any], T]) -> T:  # type: ignore[override]
        self.transactions += 1
        holder: dict[str, PostgresTransaction] = {}

        def wrapped(tx: PostgresTransaction) -> T:
            holder['tx'] = tx  # a serialization retry replaces it: the last attempt is the committed one
            return body(_Recording(tx))

        result = self.pg.run(wrapped)
        tx = holder['tx']
        for address, value in tx.writes.items():
            self._notify(address, tx.cache.get(address, {}), value)
        for address, fields in tx.patches.items():
            base = tx.writes.get(address, tx.cache.get(address, {}))
            self._notify(address, base, {**base, **fields})
        return result

    def _notify(self, address: tuple[str, str], previous: dict, value: dict) -> None:
        for observer in self.observers:
            observer(address, previous or {}, value)

    # -- harness edits (models of writers the simulation does not run) ----------------------------------
    def apply(self, address: tuple[str, str], value: dict) -> None:
        previous = self.read(*address)
        with self.pg.pool.connection() as conn:
            self.pg.write_doc(conn, address[0], address[1], deepcopy(value))
        self._notify(address, previous, value)

    def delete(self, table: str, key: str) -> None:
        with self.pg.pool.connection() as conn:
            if table in _TYPED:
                psycopg_sql = sql()
                query = psycopg_sql.SQL('DELETE FROM {} WHERE namespace = %s AND key = %s').format(
                    psycopg_sql.Identifier(table)
                )
                conn.execute(query, (self.pg.namespace, key))
            else:
                conn.execute(
                    'DELETE FROM docs WHERE namespace = %s AND tbl = %s AND key = %s', (self.pg.namespace, table, key)
                )

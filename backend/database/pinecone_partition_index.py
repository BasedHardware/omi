"""Owner-scoped Pinecone calls with durable admission before provider mutations.

Each request uses one primary. A failed or ambiguous mutation keeps its pending
marker, preventing migration; searches never fall back to a stale old copy.
"""

from __future__ import annotations

from hashlib import sha256
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Iterator, Mapping, Sequence, cast
from urllib.parse import quote

from database import pinecone_partition_state as state
from database import pinecone_query_metrics
from database.legal_holds import external_write_fence
from database.pinecone_provider_errors import barrier_record, is_missing_namespace

logger = logging.getLogger(__name__)

# Pinecone fetch is a GET with every id in the query string. 1,000 production
# ids (~69 KB) get HTTP 413 while 800 pass (measured 2026-11-14).
_FETCH_QUERY_BUDGET_BYTES = 16_000

# Families whose first-seen owners start in their partition when the shared
# namespace holds nothing of theirs (1 RU/q instead of ~76 RU/q on omi-uc1).
# Off unless explicitly opted in (e.g. "ns2,ns4"); "off" or empty disables it.
# Owners already registered keep their committed route either way.
NEW_OWNER_PARTITION_FAMILIES_ENV = 'PINECONE_NEW_OWNER_PARTITION_FAMILIES'
DEFAULT_NEW_OWNER_PARTITION_FAMILIES: frozenset[str] = frozenset()
# Only accounts created at or after this instant may start partitioned. Every
# serving writer registered a route row before provider IO long before it, so
# such an owner cannot hold shared-namespace vectors without a route row. Older,
# dormant or unreadable accounts always register legacy without any provider IO.
NEW_OWNER_CUTOFF_ENV = 'PINECONE_NEW_OWNER_CUTOFF_ISO'
DEFAULT_NEW_OWNER_CUTOFF_ISO = '2026-12-17T00:00:00Z'
# One filtered top-1 query, run once per first-seen post-cutoff owner and family.
_NEW_OWNER_PROBE_TIMEOUT_SECONDS = 2.0


def new_owner_partition_families() -> frozenset[str]:
    raw = os.getenv(NEW_OWNER_PARTITION_FAMILIES_ENV)
    if raw is None:
        return DEFAULT_NEW_OWNER_PARTITION_FAMILIES
    names = {part.strip() for part in raw.split(',')} - {''}
    if names & {'off', 'none', 'false', '0'}:
        return frozenset()
    return frozenset(names & state.FAMILIES)


def aware_utc(value: Any) -> datetime | None:
    """An aware datetime from a Firestore timestamp or an ISO string with an offset; else None."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
        except ValueError:
            return None
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        return None
    return value.astimezone(timezone.utc)


def new_owner_cutoff() -> datetime | None:
    """The account-creation cutoff, or None (nobody qualifies) when it is unparseable."""
    return aware_utc(os.getenv(NEW_OWNER_CUTOFF_ENV) or DEFAULT_NEW_OWNER_CUTOFF_ISO)


def account_created_at(firestore_client: Any, uid: str) -> datetime | None:
    """``users/<uid>.created_at`` as aware UTC, or None when missing or unusable."""
    snapshot = firestore_client.collection('users').document(uid).get()
    if not snapshot.exists:
        return None
    row = snapshot.to_dict()
    return aware_utc(row.get('created_at')) if isinstance(row, dict) else None


def created_after_cutoff(firestore_client: Any, uid: str) -> bool:
    cutoff = new_owner_cutoff()
    created = account_created_at(firestore_client, uid) if cutoff is not None else None
    return cutoff is not None and created is not None and created >= cutoff


def _fetch_batches(ids: list[str]) -> Iterator[list[str]]:
    batch: list[str] = []
    size = 0
    for vector_id in ids:
        cost = len('&ids=') + len(quote(vector_id, safe=''))
        if batch and size + cost > _FETCH_QUERY_BUDGET_BYTES:
            yield batch
            batch, size = [], 0
        batch.append(vector_id)
        size += cost
    if batch:
        yield batch


def _field(value: Any, name: str) -> Any:
    return value[name] if isinstance(value, dict) else getattr(value, name)


def _owner_filter(value: Any, uid: str) -> bool:
    if not isinstance(value, dict):
        return False
    if value.get('uid') == uid or value.get('uid') == {'$eq': uid}:
        return True
    return any(_owner_filter(part, uid) for part in value.get('$and', []))


def _body_and_lsn(response: Any) -> tuple[Any, int | None]:
    if isinstance(response, tuple) and len(response) == 3:
        body, status, headers = response
        if not 200 <= status < 300:
            raise RuntimeError('Pinecone mutation was not acknowledged')
        headers = {str(k).lower(): v for k, v in headers.items()}
        raw = headers.get('x-pinecone-request-lsn')
        return body, int(raw) if raw is not None else None
    return response, None


def _provider_mutation(index: Any, method: str, args: tuple, namespace: str, kwargs: dict) -> tuple[Any, int | None]:
    try:
        return _body_and_lsn(getattr(index, method)(*args, namespace=namespace, _return_http_data_only=False, **kwargs))
    except Exception as error:
        if method == 'delete' and is_missing_namespace(error):
            # Zero denotes proven namespace absence, not an acknowledged LSN.
            return {}, 0
        raise


class OwnerIndex:
    def __init__(self, index: Any, uid: str, *, index_name: str | None = None, firestore_client: Any = None):
        if not isinstance(cast(object, uid), str) or not uid.strip():
            raise ValueError('Pinecone owner is required')
        self.index = index
        self.uid = uid
        self.index_name = index_name or os.getenv('PINECONE_INDEX_NAME', '')
        if not self.index_name:
            raise ValueError('Pinecone index identity is required for owner routing')
        self.firestore_client = firestore_client
        self._deletion_lsns: dict[str, dict[str, int]] = {}
        self._deletion_revisions: dict[str, int] = {}

    def _key(self, family: str) -> state.PartitionKey:
        return state.PartitionKey(self.index_name, family, self.uid)

    def _route(self, family: str) -> str:
        return state.get_route(
            self._key(family),
            firestore_client=self.firestore_client,
            new_owner_probe=self._new_owner_probe(family),
        ).primary_namespace

    def _new_owner_probe(self, family: str) -> state.NewOwnerProbe | None:
        if family not in new_owner_partition_families():
            return None

        def shared_namespace_is_empty() -> bool:
            # Authoritative account age first: a pre-cutoff, dormant or unreadable
            # account stays legacy with no provider IO, so an eventually consistent
            # empty probe can never strand its shared-namespace vectors.
            if not created_after_cutoff(state.route_authority_client(self.firestore_client), self.uid):
                logger.info('event=pinecone_new_owner_probe outcome=skipped reason=account_not_after_cutoff')
                return False
            dimension = _field(self.index.describe_index_stats(), 'dimension')
            response: Any = None
            error: BaseException | None = None
            succeeded = False
            try:
                response = self.index.query(
                    namespace=family,
                    vector=[1.0] + [0.0] * (dimension - 1),
                    filter={'uid': {'$eq': self.uid}},
                    top_k=1,
                    include_values=False,
                    include_metadata=False,
                    _request_timeout=_NEW_OWNER_PROBE_TIMEOUT_SECONDS,
                )
                succeeded = True
            except BaseException as exc:
                error = exc
                raise
            finally:
                try:
                    self._meter_query(
                        family, family, 'new_owner_route_probe', response, succeeded=succeeded, error=error
                    )
                finally:
                    error = None
            # Any match, or a response without a matches list, keeps the owner legacy.
            return list(_field(response, 'matches')) == []

        return shared_namespace_is_empty

    def _check_filter(self, value: Any) -> None:
        if not _owner_filter(value, self.uid):
            raise ValueError('Pinecone filter must constrain the authenticated owner')

    def query(
        self, *, namespace: str, caller: str = 'other', deadline_monotonic: float | None = None, **kwargs: Any
    ) -> Any:
        self._check_filter(kwargs.get('filter'))
        routed_namespace = self._route(namespace)
        if deadline_monotonic is not None:
            remaining = deadline_monotonic - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('owner routing exceeded query deadline')
            kwargs['_request_timeout'] = remaining
        response: Any = None
        error: BaseException | None = None
        succeeded = False
        try:
            response = self.index.query(namespace=routed_namespace, **kwargs)
            succeeded = True
            return response
        except BaseException as exc:
            error = exc
            raise
        finally:
            try:
                self._meter_query(namespace, routed_namespace, caller, response, succeeded=succeeded, error=error)
            finally:
                error = None

    @staticmethod
    def _meter_query(
        family: str,
        routed_namespace: str,
        caller: str,
        response: Any,
        *,
        succeeded: bool,
        error: BaseException | None = None,
    ) -> None:
        try:
            pinecone_query_metrics.record_query(
                family, routed_namespace, caller, response, succeeded=succeeded, error=error
            )
        except Exception:
            pinecone_query_metrics.record_metering_error()

    def fetch(self, *, ids: list[str], namespace: str, **kwargs: Any) -> Any:
        result = self.index.fetch(ids=ids, namespace=self._route(namespace), **kwargs)
        self._check_records(_field(result, 'vectors').values())
        return result

    def list(self, *, prefix: str, namespace: str, **kwargs: Any) -> Any:
        if not prefix.startswith(self.uid + '-'):
            raise ValueError('Pinecone listing requires an owner-scoped prefix')
        return self.index.list(prefix=prefix, namespace=self._route(namespace), **kwargs)

    def _check_records(self, records: Any) -> None:
        for record in records:
            if _field(record, 'metadata').get('uid') != self.uid:
                raise ValueError('Pinecone record owner does not match routing owner')

    def _mutate(self, method: str, args: tuple, family: str, kwargs: dict, ids: list[str]) -> Any:
        if any(
            name in kwargs
            for name in ('async_req', 'async_threadpool_executor', 'batch_size', '_return_http_data_only')
        ):
            raise ValueError('Partition writes require a single synchronous provider acknowledgement')
        key = self._key(family)
        filter_digest = (
            sha256(json.dumps(kwargs['filter'], sort_keys=True).encode()).hexdigest() if 'filter' in kwargs else None
        )
        ticket = state.begin_mutation(
            key,
            affected_ids=ids,
            full_owner=not ids,
            operation_kind=method,
            attempted_namespaces=[key.family, key.partition_namespace] if method == 'delete' else None,
            filter_digest=filter_digest,
            firestore_client=self.firestore_client,
            new_owner_probe=self._new_owner_probe(family),
        )
        other = key.partition_namespace if ticket.primary_namespace == key.family else key.family
        try:
            if method in {'upsert', 'update'}:
                # Admission makes an in-flight write visible to purge verification;
                # the fresh fence rejects writers that resumed after the purge.
                with external_write_fence(self.uid, firestore_client=self.firestore_client):
                    pass
            if ids and method in {'update', 'delete'}:
                targets = (ticket.primary_namespace, other) if method == 'delete' else (ticket.primary_namespace,)
                for target in targets:
                    for batch in _fetch_batches(ids):
                        existing = self.index.fetch(ids=batch, namespace=target)
                        self._check_records(_field(existing, 'vectors').values())
        except BaseException:
            # Only reads/validation have occurred, so this is a known no-op.
            state.finish_mutation(key, ticket, firestore_client=self.firestore_client)
            raise
        try:
            body, lsn = _provider_mutation(self.index, method, args, ticket.primary_namespace, kwargs)
            if method == 'delete':
                # Privacy deletion also covers the unserved rollback copy.
                _provider_mutation(self.index, method, args, other, kwargs)
        except BaseException:
            self._uncertain(key, ticket)
            raise
        state.finish_mutation(key, ticket, write_lsn=lsn, firestore_client=self.firestore_client)
        return body

    def _uncertain(self, key: state.PartitionKey, ticket: state.MutationTicket) -> None:
        try:
            state.mark_mutation_uncertain(key, ticket, firestore_client=self.firestore_client)
        except BaseException:
            # A failed state write leaves the original durable pending marker.
            logger.error('event=pinecone_mutation outcome=uncertain_settlement_failed')

    def upsert(self, *, vectors: Sequence[Mapping[str, Any]], namespace: str, **kwargs: Any) -> Any:
        self._check_records(vectors)
        return self._mutate('upsert', (), namespace, {'vectors': vectors, **kwargs}, [v['id'] for v in vectors])

    def update(self, id: str, *, namespace: str, **kwargs: Any) -> Any:
        metadata = kwargs.get('set_metadata', {})
        if 'uid' in metadata and metadata['uid'] != self.uid:
            raise ValueError('Pinecone updates cannot change record ownership')
        return self._mutate('update', (id,), namespace, kwargs, [id])

    def delete(self, *, namespace: str, **kwargs: Any) -> Any:
        if kwargs.get('delete_all'):
            raise ValueError('A bucket may contain other owners; delete_all is forbidden')
        if 'filter' in kwargs:
            self._check_filter(kwargs['filter'])
        elif not kwargs.get('ids'):
            raise ValueError('Pinecone delete requires scoped IDs or filter')
        return self._mutate('delete', (), namespace, kwargs, list(kwargs.get('ids', [])))

    def delete_all_copies(self, *, namespace: str, filter: dict) -> None:
        self._deletion_lsns.pop(namespace, None)
        self._deletion_revisions.pop(namespace, None)
        self._check_filter(filter)
        key = self._key(namespace)
        route = state.get_route(key, firestore_client=self.firestore_client)
        if route.mode == 'copying':
            if route.migration_token is None:
                raise state.PartitionStateError('Copying route lacks its migration token')
            if not route.pending_count:
                state.cancel_migration(key, route.migration_token, firestore_client=self.firestore_client)
        # Erase known copies even if earlier provider work is unresolved. Final
        # verification still refuses completion until those operations settle.
        dimension = _field(self.index.describe_index_stats(), 'dimension')
        ticket = state.begin_mutation(
            key,
            full_owner=True,
            operation_kind='delete',
            attempted_namespaces=[key.family, key.partition_namespace],
            filter_digest=sha256(json.dumps(filter, sort_keys=True).encode()).hexdigest(),
            firestore_client=self.firestore_client,
        )
        primary_lsn = None
        lsns = {}
        try:
            for target in (key.family, key.partition_namespace):
                _, lsn = _provider_mutation(self.index, 'delete', (), target, {'filter': filter})
                if lsn is None:
                    raise state.PartitionStateError('Pinecone delete did not provide a freshness receipt')
                if target == ticket.primary_namespace:
                    primary_lsn = lsn
        except BaseException:
            self._uncertain(key, ticket)
            raise
        finished = state.finish_mutation(key, ticket, write_lsn=primary_lsn, firestore_client=self.firestore_client)
        # These records have no UID and cannot resurrect customer data. If a
        # barrier request fails, retry verification without poisoning the
        # already-acknowledged customer deletion with unrelated uncertainty.
        for target in (key.family, key.partition_namespace):
            _, lsn = _provider_mutation(self.index, 'upsert', (), target, {'vectors': [barrier_record(dimension)]})
            if lsn is None:
                raise state.PartitionStateError('Pinecone barrier did not provide a freshness receipt')
            lsns[target] = lsn
        self._deletion_lsns[namespace] = lsns
        self._deletion_revisions[namespace] = finished.revision

    def verify_empty_all_copies(self, *, namespace: str, filter: dict) -> None:
        self._check_filter(filter)
        key = self._key(namespace)
        route = state.get_route(key, firestore_client=self.firestore_client)
        # A late uncertain delete cannot resurrect data, and a write admitted
        # before the deletion request cannot still be in flight a day later, so
        # only other unresolved provider work blocks completion. The emptiness
        # proof below still runs. Migration stays blocked.
        if (
            route.pending_count
            or route.mode == 'copying'
            or (
                route.uncertain_count
                and not state.uncertain_mutations_allow_account_purge(
                    key, route.revision, firestore_client=self.firestore_client
                )
            )
        ):
            raise state.PartitionBusy('Account purge must wait for outstanding vector work')
        lsns = self._deletion_lsns.get(namespace)
        if lsns is None or self._deletion_revisions.get(namespace) != route.revision:
            raise state.PartitionStateError('Account purge lacks deletion freshness receipts')
        dimension = _field(self.index.describe_index_stats(), 'dimension')
        for target in (key.family, key.partition_namespace):
            for attempt in range(6):
                response: Any = None
                error: BaseException | None = None
                succeeded = False
                try:
                    response = self.index._query(
                        namespace=target,
                        vector=[1.0] + [0.0] * (dimension - 1),
                        filter=filter,
                        top_k=1,
                        _return_http_data_only=False,
                    )
                    succeeded = True
                except BaseException as exc:
                    error = exc
                    raise
                finally:
                    try:
                        self._meter_query(
                            namespace,
                            target,
                            'account_purge_verify',
                            response[0] if succeeded else None,
                            succeeded=succeeded,
                            error=error,
                        )
                    finally:
                        error = None
                result, _, headers = response
                indexed = int(headers.get('x-pinecone-max-indexed-lsn', 0 if lsns[target] == 0 else -1))
                if indexed >= lsns[target] and not _field(result, 'matches'):
                    break
                if attempt == 5:
                    raise state.PartitionBusy('Pinecone account purge is not yet visible')
                time.sleep(1)
        after = state.get_route(key, firestore_client=self.firestore_client)
        if after.revision != route.revision or after.pending_count or after.uncertain_count != route.uncertain_count:
            raise state.PartitionBusy('Vector activity changed during purge verification')


def owner_index(index: Any, uid: str, *, index_name: str | None = None, firestore_client: Any = None) -> OwnerIndex:
    return OwnerIndex(index, uid, index_name=index_name, firestore_client=firestore_client)

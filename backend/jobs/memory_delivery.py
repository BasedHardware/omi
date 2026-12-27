"""One serial backlog pass. See docs/runbooks/canonical-memory-outbox-drain.md."""

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
import time
from uuid import uuid4

if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    if os.environ.get("OMI_PINECONE_ENABLED", "false").strip().lower() in ("true", "1", "yes", "on"):
        raise SystemExit(1)

from google.cloud.firestore_v1 import FieldFilter, transactional

from config.llm_spend import pinecone_enabled
from database.legal_holds import DestructiveOperationInProgress, external_write_fence
from database.conversation_sources import memory_conversation_ids
from database import knowledge_graph as kg_db
from database.review_queue import purge_stale_review_conflicts_for_memories
from database.memory_collections import MemoryCollections
from database import memory_outbox_worker as worker
from models.memory_apply import MemoryControlState, MemoryOutboxEvent, MemoryOutboxEventType
from models.product_memory import MemoryItem
from utils.memory import atom_keyword_index as keyword

CONTROL = "memory_outbox_drain/backlog"
PAGE = 32
FIRST = 10000
BACKLOG = 5_000_000  # Planning ceiling, not a measurement.
DAY_READS = 10_000_000
# Nanodollars. Pricing assumptions and sources in the runbook.
READ, WRITE, REQUEST = 600, 1800, 1000
TOTAL, DAILY = 60000000000, 15000000000
ROW_READS, ROW_WRITES, CALLS = 128, 12, 3
LEASE = timedelta(minutes=5)


class Stop(Exception):
    pass


class Deferred(Exception):
    pass


def now():
    return datetime.now(timezone.utc)


def cost(counts):
    return sum(counts.get(k, 0) * v for k, v in [('reads', READ), ('writes', WRITE), ('requests', REQUEST)])


def projection(counts, rows):
    amount = (cost(counts) * BACKLOG + rows - 1) // rows
    receipt = dict(counts=counts, rows=rows, backlog=BACKLOG, nanodollars=amount)
    return dict(receipt, digest=hashlib.sha256(json.dumps(receipt, sort_keys=True).encode()).hexdigest())


def reserve(state, size, stamp):
    day = stamp.date().isoformat()
    if day < state.get('day', ''):
        raise Stop
    if state.get('day') != day:
        state.update(day=day, daily_reads=0, daily_cost=0)
    if state.get('reserved'):
        state['unknown'] = dict(Counter(state.get('unknown', {})) + Counter(state['reserved']))
    hold = dict(reads=size * (ROW_READS + 1) + 4, writes=size * ROW_WRITES + 2, requests=size * CALLS)
    state['daily_reads'] += hold['reads']
    state['daily_cost'] += cost(hold)
    state['total_cost'] = state.get('total_cost', 0) + cost(hold)
    if state['daily_reads'] > DAY_READS or state['daily_cost'] > DAILY or state['total_cost'] > TOTAL:
        raise Stop
    state['reserved'] = hold


def discover(client, *, after=None, limit=PAGE):
    query = (
        client.collection_group("memory_outbox")
        .where(filter=FieldFilter("status", "in", ["pending", "retryable_failure", "processing"]))
        .order_by("__name__")
        .limit(limit)
    )
    if after:
        query = query.start_after({"__name__": client.document(after)})
    return list(query.stream(retry=None, timeout=5))


def siblings(client, *, uid, memory_id, transaction):
    # Never infer the newest event from a partial group.
    outbox = client.collection("users").document(uid).collection("memory_outbox")
    query = outbox.where(filter=FieldFilter("memory_id", "==", memory_id))
    rows = list(query.limit(17).stream(transaction=transaction, retry=None, timeout=5))
    if len(rows) >= 17:
        raise Deferred
    return rows


class Meter:
    """Private synchronous client only. Clamp even nested canonical cleanup RPCs.

    Materialize a bounded stream before exposing any results. A clipped scan
    raises instead of allowing a partial cleanup to report success.
    """

    def __init__(self, api):
        self.api = api
        self.confirmed = Counter()
        self.unknown = Counter()
        self.remaining = Counter()
        self.slow = False
        self.clipped = False
        self.deadline = now() + LEASE

    def take(self, key, n):
        if n > self.remaining[key]:
            self.clipped = True
            raise Deferred
        self.remaining[key] -= n
        self.unknown[key] += n

    def finish(self, key, bound, actual):
        self.unknown[key] -= bound
        self.confirmed[key] += actual
        self.remaining[key] += bound - actual

    def __getattr__(self, name):
        if name not in ('batch_get_documents', 'run_query', 'commit', 'begin_transaction', 'rollback'):
            raise AttributeError(name)

        def rpc(request, **kwargs):
            if name != "rollback" and (self.slow or now() >= self.deadline):
                raise Stop
            kwargs.update(retry=None, timeout=5)
            key = 'reads'
            bound = 0
            clipped = False
            if name == 'run_query':
                query = request['structured_query']
                maximum = min(PAGE, self.remaining[key])
                if maximum <= 0 or query.offset:
                    raise Deferred
                if not query.limit or query.limit > maximum:
                    clipped = True
                    query.limit = maximum
                bound = query.limit
            elif name == 'batch_get_documents':
                bound = len(request['documents'])
            elif name == 'commit':
                key = 'writes'
                bound = len(request['writes'])
            self.take(key, bound)
            start = time.monotonic()
            try:
                result = getattr(self.api, name)(request=request, **kwargs)
                if name in ('run_query', 'batch_get_documents'):
                    records = list(result)
                    actual = max(1, sum(bool(r.document.name) for r in records)) if name == 'run_query' else bound
                    self.finish(key, bound, actual)
                    if clipped and actual >= bound:
                        self.clipped = True
                        raise Deferred
                    return iter(records)
                self.finish(key, bound, bound)
                return result
            finally:
                self.slow |= time.monotonic() - start > 2

        return rpc


def read(ref, tx):
    return ref.get(transaction=tx, retry=None, timeout=5)


def enabled(state):
    if os.environ.get("CANONICAL_MEMORY_OUTBOX_DRAIN_ENABLED") != "1" or state.get("enabled") is not True:
        raise Stop


def delivered(stamp):
    return dict(
        status="delivered",
        delivered_at=stamp,
        updated_at=stamp,
        expires_at=stamp + timedelta(days=7),
        lease_owner=None,
        lease_expires_at=None,
        repair_required=False,
        last_error_code=None,
    )


def repair(row):
    return (
        row.get("repair_required")
        or row["status"] == "processing"
        or row.get("last_error_code") in worker._PROVIDER_REPAIR_REQUIRED_ERROR_CODES
    )


def event_for(snap):
    root, uid, collection, key = snap.reference.path.split('/')
    event = MemoryOutboxEvent.model_validate(snap.to_dict())
    if (
        root != "users"
        or collection != "memory_outbox"
        or event.uid != uid
        or event.event_id != key
        or event.event_type not in worker._SUPPORTED_EVENT_TYPES
    ):
        raise Deferred
    if event.payload.get("action") == "barrier":
        if event.memory_id is not None:
            raise Deferred
    elif (
        event.payload.get("action") not in ("upsert", "delete")
        or not event.memory_id
        or "/" in event.memory_id
        or event.memory_id != event.payload.get("memory_id")
        or not event.payload.get("item_revision")
    ):
        raise Deferred
    return event


def authority(client, tx, event):
    uid = event.uid
    with external_write_fence(uid, firestore_client=client, transaction=tx):
        pass
    paths = MemoryCollections(uid=uid)
    control = MemoryControlState.model_validate(read(client.document(paths.memory_apply_control_state), tx).to_dict())
    if control.uid != uid:
        raise Deferred
    if not event.memory_id:
        return None
    snap = read(client.document(f"{paths.memory_items}/{event.memory_id}"), tx)
    item = MemoryItem.model_validate(snap.to_dict()) if snap.exists else None
    user = read(client.document(f"users/{uid}"), tx)
    blocked = not user.exists or (user.to_dict() or {}).get("data_protection_level") == "e2ee"
    versions = [snap.update_time]
    if item:
        if item.uid != uid or item.memory_id != event.memory_id:
            raise Deferred
        blocked |= bool(item.superseded_by or (item.expires_at and item.expires_at <= now()))
        blocked |= item.account_generation != control.account_generation or not worker._is_search_projection_indexable(
            item
        )
    if item and not blocked:
        if len(item.evidence) > 4:
            raise Deferred
        for evidence in item.evidence:
            blocked |= (
                evidence.source_state != "active"
                or evidence.redaction_status != "active"
                or evidence.encryption_or_redaction_status != "active"
            )
            if evidence.source_type == "conversation" and not (evidence.conversation_id or evidence.source_id):
                raise Deferred
        # visible_records uses nontransactional reads. Keep the same references
        # and read both authorities under the lease transaction.
        sources = sorted({key for key in memory_conversation_ids(item) if key})
        if len(sources) > 4:
            raise Deferred
        for source in sources:
            if '/' in source:
                raise Deferred
            marker = read(client.document(f"users/{uid}/deleted_conversations/{source}"), tx)
            conversation = read(client.document(f"users/{uid}/conversations/{source}"), tx)
            versions.extend([marker.update_time, conversation.update_time])
            blocked |= marker.exists or bool((conversation.to_dict() or {}).get("deleted"))
    state = worker._AuthoritativeProjectionState(control.account_generation, item, blocked)
    return state, versions, control.source_generation


class Run:
    def __init__(self, client):
        self.client = client
        self.ref = client.document(CONTROL)
        self.owner = uuid4().hex
        self.counts = Counter()

    def atomic(self, fn, *args):
        try:
            return transactional(fn)(self.client.transaction(max_attempts=1), *args)
        except ValueError as error:
            # A failed begin leaves no transaction for the SDK to roll back.
            if error.__context__ is not None and error.__cause__ is None:
                raise error.__context__ from None
            raise

    def owned(self, tx):
        state = read(self.ref, tx).to_dict() or {}
        enabled(state)
        stamp = now()
        if (
            state.get("owner") != self.owner
            or stamp >= state["until"]
            or stamp.date().isoformat() != state["day"]
            or self.meter.slow
        ):
            raise Stop
        return state

    def begin(self, tx, first):
        state = read(self.ref, tx).to_dict() or {}
        enabled(state)
        stamp = now()
        if state.get("owner") and state["until"] > stamp:
            raise Stop
        if (stamp + LEASE).date() != stamp.date():
            raise Stop
        rows = state.get("rows", 0)
        if not first and rows < FIRST:
            raise Stop
        if rows == FIRST and not state.get("projection") and state.get("reserved"):
            # A lost final sample page consumes its entire allocation.
            state['unknown'] = dict(Counter(state.get('unknown', {})) + Counter(state.pop('reserved')))
            state['projection'] = projection(Counter(state.get('confirmed', {})) + Counter(state['unknown']), FIRST)
            state['owner'] = None
            tx.set(self.ref, state)
            return 0, state["projection"]
        if rows >= FIRST:
            proof = state.get("projection", {})
            if (
                first
                or not proof
                or proof != projection(proof["counts"], FIRST)
                or proof["nanodollars"] > TOTAL
                or state.get("approved") != proof["digest"]
            ):
                raise Stop
        size = min(PAGE, FIRST - rows) if rows < FIRST else PAGE
        reserve(state, size, stamp)
        state.update(owner=self.owner, until=stamp + LEASE, rows=rows + size)
        tx.set(self.ref, state)
        return size, state.get("cursor")

    def claim(self, tx, snap):
        self.owned(tx)
        current = read(snap.reference, tx)
        # CollectionGroup returns a protobuf Timestamp while BatchGet
        # returns DatetimeWithNanoseconds. Compare the wire values.
        if not current.exists or current.update_time.timestamp_pb() != snap.update_time:
            raise Deferred
        row = current.to_dict()
        event = event_for(current)
        stamp = now()
        vector = event.event_type == MemoryOutboxEventType.vector_sync
        claimable = worker._is_claimable(row, now=stamp)
        if vector and (row["status"] != "processing" or not claimable):
            return "vector_left"
        if not claimable:
            raise Deferred
        if row.get("lease_expires_at") and row["lease_expires_at"] > stamp:
            raise Deferred
        epoch = row.get("lease_epoch", 0) + 1
        if row["status"] == "processing":
            try:
                with external_write_fence(event.uid, firestore_client=self.client, transaction=tx):
                    pass
            except DestructiveOperationInProgress:
                # Account purge waits for every processing lease to drain.
                tx.update(
                    snap.reference,
                    dict(
                        status="retryable_failure",
                        repair_required=True,
                        lease_epoch=epoch,
                        lease_owner=None,
                        lease_expires_at=None,
                        available_at=stamp + timedelta(seconds=30),
                        updated_at=stamp,
                    ),
                )
                return "vector_left" if vector else "released"
        if vector:
            return "vector_left"
        if not event.memory_id:
            if row.get("repair_required") or row.get("last_error_code") in worker._PROVIDER_REPAIR_REQUIRED_ERROR_CODES:
                raise Deferred
            authority(self.client, tx, event)
            tx.update(snap.reference, delivered(stamp))
            return "barrier"
        if not repair(row):
            superseded = False
            for other in siblings(self.client, uid=event.uid, memory_id=event.memory_id, transaction=tx):
                raw = other.to_dict()
                if raw.get('event_type') != event.event_type:
                    continue
                newer = event_for(other)
                if newer.memory_id != event.memory_id:
                    raise Deferred
                if raw["status"] == "processing" and not worker._is_claimable(raw, now=stamp):
                    raise Deferred
                if (
                    newer.commit_sequence > event.commit_sequence
                    and (worker._is_claimable(raw, now=stamp) or raw["status"] == "delivered")
                    and not repair(raw)
                ):
                    superseded = True
            if superseded:
                with external_write_fence(event.uid, firestore_client=self.client, transaction=tx):
                    pass
                tx.update(snap.reference, delivered(stamp))
                return "superseded"
        initial = authority(self.client, tx, event)
        tx.update(
            snap.reference,
            dict(
                status="processing",
                lease_epoch=epoch,
                lease_owner=self.owner,
                lease_expires_at=stamp + LEASE,
                leased_at=stamp,
                repair_required=True,
            ),
        )
        return event, initial, epoch

    def deliver(self, snap, claim):
        event, initial, epoch = claim
        ref = snap.reference
        pending = None
        sent = False

        def check(tx, operation, cleanup=False):
            if operation != "retry":
                self.owned(tx)
            row = read(ref, tx).to_dict() or {}
            if (
                row.get("lease_owner") != self.owner
                or row.get("lease_epoch") != epoch
                or row.get("status") != "processing"
                or row["lease_expires_at"] <= now()
            ):
                raise Deferred
            if operation == "retry":
                tx.update(
                    ref,
                    dict(
                        status="retryable_failure",
                        repair_required=True,
                        lease_owner=None,
                        lease_expires_at=None,
                        available_at=now() + timedelta(seconds=60),
                    ),
                )
                return
            if any(
                row.get(k) != v
                for k, v in snap.to_dict().items()
                if k
                in (
                    "event_id",
                    "event_type",
                    "uid",
                    "commit_id",
                    "commit_sequence",
                    "payload",
                    "memory_id",
                    "account_generation",
                    "source_generation",
                )
            ):
                raise Deferred
            current = authority(self.client, tx, event)
            if current != initial and not cleanup:
                raise Deferred
            if operation == "ack":
                tx.update(ref, delivered(now()))
            else:
                # Allocate one of the page's prepaid calls in the same
                # transaction as all authority reads.
                tx.update(self.ref, dict(last_attempt=uuid4().hex))

        def complete():
            nonlocal pending
            if pending:
                self.meter.finish("requests", 1, 1)
                pending = None

        def admit(operation, cleanup=False):
            nonlocal pending, sent
            complete()
            if operation not in ("upsert", "delete"):
                raise Deferred
            if self.meter.remaining["requests"] <= 0:
                raise Deferred
            self.atomic(check, operation, cleanup)
            self.meter.take("requests", 1)
            pending = operation
            sent |= operation == "upsert"

        def remove(cleanup=False):
            documents = keyword._typesense_search_client().collections[keyword.memories_collection_name()].documents
            where = keyword._provider_identity_delete_filter(event.uid, event.memory_id)
            admit("delete", cleanup)
            documents.delete({"filter_by": where})
            return documents

        try:
            state = initial[0]
            item = state.item
            if item and not state.projection_writes_blocked:
                document = keyword.build_atom_keyword_document(item)
                documents = remove()
                admit("upsert")
                documents.upsert(document)
            else:
                remove()
                complete()
                kg_db.prune_memory_citations_from_kg(event.uid, [event.memory_id], db_client=self.client)
                purge_stale_review_conflicts_for_memories(
                    event.uid,
                    [event.memory_id],
                    reason="memory_outbox_projection_deleted",
                    db_client=self.client,
                    keep_live=True,
                )
            complete()
            self.atomic(check, "ack")
            return "delivered"
        except Exception:
            # A timeout may also have applied. Never clear the repair bit
            # based on the response to a compensating delete alone.
            if sent:
                pending = None
                try:
                    remove(cleanup=True)
                    complete()
                except Exception:
                    self.counts["unconfirmed_cleanup"] += 1
            self.atomic(check, "retry")
            if self.meter.clipped:
                raise Deferred from None
            raise

    def checkpoint(self, tx, size, page):
        state = self.owned(tx)
        state['rows'] -= size - len(page)
        state['cursor'] = page[-1].reference.path if len(page) == size or self.counts["failed"] else None
        state['owner'] = None
        confirmed = self.meter.confirmed + Counter(reads=1, writes=2)
        used = confirmed + self.meter.unknown
        hold = state.pop("reserved")
        state["daily_reads"] -= hold["reads"] - used["reads"]
        state["daily_cost"] -= cost(hold) - cost(used)
        state["total_cost"] -= cost(hold) - cost(used)
        state['confirmed'] = dict(Counter(state.get("confirmed", {})) + confirmed)
        state['unknown'] = dict(Counter(state.get("unknown", {})) + self.meter.unknown)
        state['counts'] = dict(Counter(state.get("counts", {})) + self.counts)
        if state["rows"] == FIRST and not state.get("projection"):
            state["projection"] = projection(Counter(state["confirmed"]) + Counter(state["unknown"]), FIRST)
        tx.set(self.ref, state)
        return {
            k: state[k]
            for k in ("rows", "confirmed", "unknown", "total_cost", "daily_reads", "counts", "projection")
            if k in state
        }

    def page(self, first):
        if pinecone_enabled() or not keyword.typesense_configured():
            raise Stop
        started = now()
        size, after = self.atomic(self.begin, first)
        if now() - started > timedelta(seconds=2):
            raise Stop
        if not size:
            return dict(rows=FIRST, projection=after), True
        self.counts.clear()
        self.meter = Meter(self.client._firestore_api)
        self.meter.deadline = started + LEASE
        self.client._firestore_api_internal = self.meter
        try:
            self.meter.remaining = Counter(reads=size)
            page = discover(self.client, after=after, limit=size)
            for position, snap in enumerate(page, 1):
                self.meter.clipped = False
                self.meter.remaining = Counter(reads=ROW_READS, writes=ROW_WRITES, requests=CALLS)
                try:
                    claim = self.atomic(self.claim, snap)
                    outcome = claim if isinstance(claim, str) else self.deliver(snap, claim)
                    self.counts[outcome] += 1
                except Stop:
                    raise
                except (Deferred, ValueError, DestructiveOperationInProgress):
                    self.counts['skipped'] += 1
                except Exception:
                    self.counts['failed'] += 1
                    # Includes throttling and service-unavailable responses
                    # normalized to canonical delivery failures.
                    time.sleep(5)
                    page = page[:position]
                    break
            self.meter.remaining = Counter(reads=2, writes=1)
            return self.atomic(self.checkpoint, size, page), len(page) < size or bool(self.counts["failed"])
        finally:
            self.client._firestore_api_internal = self.meter.api


def dry(client, limit):
    reads = rows = 0
    after = None
    while limit - reads >= 2:
        start = time.monotonic()
        enabled(client.document(CONTROL).get(retry=None, timeout=5).to_dict() or {})
        reads += 1
        size = min(PAGE, limit - reads)
        page = discover(client, after=after, limit=size)
        reads += max(1, len(page))
        rows += len(page)
        if len(page) < size or time.monotonic() - start > 2:
            break
        after = page[-1].reference.path
    return dict(reads=reads, rows=rows)


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--first", type=int, choices=[FIRST])
    mode.add_argument("--continue", dest="resume", action="store_true")
    parser.add_argument("--max-reads", type=int, default=1000)
    args = parser.parse_args()
    if os.environ.get("CANONICAL_MEMORY_OUTBOX_DRAIN_ENABLED") != "1":
        raise Stop
    from database._client import get_data_plane_firestore_client

    client = get_data_plane_firestore_client()
    if not (args.first or args.resume):
        print(json.dumps(dry(client, args.max_reads)))
        return
    run = Run(client)
    while True:
        result, done = run.page(bool(args.first))
        print(json.dumps(result), flush=True)
        if done or result["rows"] == FIRST:
            break


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print('{"stopped":1}')
        raise SystemExit(1) from None

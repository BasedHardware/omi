# pyright: reportPrivateUsage=false
"""One serial backlog pass. See docs/runbooks/canonical-memory-outbox-drain.md."""

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
import time
from typing import Any, Optional
from uuid import uuid4

if __name__ == "__main__":
    logging.disable(logging.CRITICAL)

from google.cloud.firestore_v1 import FieldFilter, transactional

from config.llm_spend import pinecone_enabled
from database._client import get_data_plane_firestore_client
from database.legal_holds import DestructiveOperationInProgress, external_write_fence
from database.conversation_sources import memory_conversation_ids
from database import knowledge_graph as kg_db
from database.review_queue import purge_stale_review_conflicts_for_memories
from database.memory_collections import MemoryCollections
from database import memory_outbox_worker as worker
from models.memory_apply import MemoryControlState, MemoryOutboxEvent, MemoryOutboxEventType, MemoryOutboxStatus
from models.product_memory import MemoryAccessPolicy, MemoryItem, is_default_access_eligible
from utils.memory import atom_keyword_index as keyword

CONTROL = "memory_outbox_drain/backlog"
PAGE = 32
FIRST = 10000
BACKLOG = 5_000_000  # Planning ceiling, not a measurement.
# Leave headroom for one read-only preflight (25 capped counts), refused
# launches, recovery and operator readback outside metered pages.
ADMIN_READS = 130_000
DAY_READS = 10_000_000 - ADMIN_READS
# Nanodollars. Pricing assumptions and sources in the runbook.
READ, WRITE, REQUEST = 600, 1800, 1000
TOTAL, DAILY = 60000000000 - ADMIN_READS * READ, 15000000000 - ADMIN_READS * READ
ROW_READS, ROW_WRITES, CALLS = 128, 12, 3
SOURCES = 5  # Conversations read per memory, with the ones they were merged into.
LEASE = timedelta(minutes=5)
WAITING = ("pending", "retryable_failure", "processing")
# Disjoint name ranges, rotated only for the sample.
PIVOTS = ["", "8", "G", "O", "W", "e", "m", "u", ""]
COUNT_READS = BACKLOG // 1000 + 1


class Stop(Exception):
    pass


class Deferred(Exception):
    pass


class MergeMarker(Deferred):
    """A merge wrote the mark on a source. Its words live on, so the row waits."""


def now():
    return datetime.now(timezone.utc)


def cost(counts):
    return sum(counts.get(k, 0) * v for k, v in [('reads', READ), ('writes', WRITE), ('requests', REQUEST)])


def projection(counts, rows, backlog=BACKLOG, elapsed_ms=0):
    scale = max(rows, backlog)
    amount = (cost(counts) * scale + rows - 1) // rows
    receipt = dict(
        counts=counts,
        rows=rows,
        backlog=backlog,
        nanodollars=amount,
        elapsed_ms=elapsed_ms,
        projected_ms=elapsed_ms * scale // rows,
    )
    return dict(receipt, digest=hashlib.sha256(json.dumps(receipt, sort_keys=True).encode()).hexdigest())


def seal(state):
    counts = Counter(state.get('confirmed', {})) + Counter(state.get('unknown', {}))
    state["sample_ms"] = state.get("elapsed_ms", 0)
    state['projection'] = projection(counts, FIRST, state.get('target', BACKLOG), state.get('elapsed_ms', 0))


def reserve(state, size, stamp, extra_reads=0):
    day = stamp.date().isoformat()
    if day < state.get('day', ''):
        raise Stop('clock_reversed')
    if state.get('day') != day:
        state.update(day=day, daily_reads=0, daily_cost=0)
    if state.get('reserved'):
        state['unknown'] = dict(Counter(state.get('unknown', {})) + Counter(state['reserved']))
    hold = dict(
        reads=size * (ROW_READS + 1) + 4 + extra_reads,
        writes=size * ROW_WRITES + 2 + (PAGE if extra_reads else 0),
        requests=size * CALLS,
    )
    state['daily_reads'] += hold['reads']
    state['daily_cost'] += cost(hold)
    state['total_cost'] = state.get('total_cost', 0) + cost(hold)
    if state['daily_reads'] > DAY_READS:
        raise Stop("daily_reads")
    if state['daily_cost'] > DAILY:
        raise Stop("daily_cost")
    if state['total_cost'] > TOTAL:
        raise Stop("total_cost")
    state['reserved'] = hold


def discover(
    client,
    *,
    status: Any = WAITING,
    kind: Optional[str] = "projection_sync",
    count: bool = False,
    after: Any = None,
    before: Any = None,
    limit: int = PAGE,
) -> Any:
    # Bound the group to the users namespace, including missing parent docs.
    query = (
        client.collection_group("memory_outbox")
        .where(filter=FieldFilter("__name__", ">", client.document("user/_/memory_outbox/_")))
        .where(filter=FieldFilter("__name__", "<", client.document("usert/_/memory_outbox/_")))
        .where(filter=FieldFilter("status", "in", status))
    )
    if kind:
        query = query.where(filter=FieldFilter("event_type", "==", kind))
    if count:
        return query.limit(BACKLOG + 1).count().get(retry=None, timeout=60)[0][0].value
    query = query.order_by("__name__").limit(limit)
    if after:
        query = query.start_after({"__name__": client.document(after)})
    if before:
        query = query.end_before({"__name__": client.document(before)})
    return list(query.stream(retry=None, timeout=5))


def dry(client):
    enabled(client.document(CONTROL).get(retry=None, timeout=5).to_dict() or {})
    totals = {}
    reads = 1
    waiting = 0
    for status in MemoryOutboxStatus:
        by_type = {}
        for kind in [None, *MemoryOutboxEventType]:
            n = discover(client, status=[status.value], kind=kind.value if kind else None, count=True)
            reads += max(1, (n + 999) // 1000)
            by_type[kind.value if kind else "all"] = n
        totals[status.value] = by_type
        if status.value in WAITING:
            waiting += by_type["all"]
    return dict(rows=waiting, by_status=totals, reads=reads, count_limit=BACKLOG + 1)


def siblings(client, *, uid, memory_id, transaction):
    # Never infer the newest event from a partial group.
    outbox = client.collection("users").document(uid).collection("memory_outbox")
    query = outbox.where(filter=FieldFilter("memory_id", "==", memory_id)).where(
        filter=FieldFilter("event_type", "==", "projection_sync")
    )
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
                raise Stop("slow_rpc" if self.slow else "lease_expired")
            kwargs.update(retry=None, timeout=5)
            key = 'reads'
            bound = 0
            clipped = False
            if name == 'run_query':
                query = request['structured_query']
                maximum = self.remaining[key]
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
        raise Stop("disabled")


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


def batch(tx, refs):
    found = {snap.reference.path: snap for snap in tx.get_all(refs, retry=None, timeout=5)}
    return [found[ref.path] for ref in refs]


def authority(client, tx, event):
    uid = event.uid
    with external_write_fence(uid, firestore_client=client, transaction=tx):
        pass
    paths = MemoryCollections(uid=uid)
    refs = [client.document(paths.memory_apply_control_state)]
    if event.memory_id:
        refs.extend([client.document(f"{paths.memory_items}/{event.memory_id}"), client.document(f"users/{uid}")])
    control_snap, *rest = batch(tx, refs)
    control = MemoryControlState.model_validate(control_snap.to_dict())
    if control.uid != uid:
        raise Deferred
    if not event.memory_id:
        return None
    snap, user = rest
    item = MemoryItem.model_validate(snap.to_dict()) if snap.exists else None
    blocked = (user.to_dict() or {}).get("data_protection_level") == "e2ee"
    versions = [snap.update_time]
    if item:
        if item.uid != uid or item.memory_id != event.memory_id:
            raise Deferred
        blocked |= bool(item.superseded_by)
        blocked |= not is_default_access_eligible(item, MemoryAccessPolicy.for_omi_chat()).allowed
        blocked |= item.account_generation != control.account_generation or not worker._is_search_projection_indexable(
            item
        )
    if item and not blocked:
        if len(item.evidence) > 4:
            raise Deferred
        if item.evidence and not any(e.source_state == "active" for e in item.evidence):
            blocked = True
        for evidence in item.evidence:
            blocked |= (
                evidence.source_state not in ("active", "tombstoned")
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
        # A merged conversation's words live on in the one it joined. Follow at most four such steps.
        steps, seen, into, kept, undecided = sources, set(), {}, False, False
        while steps:
            if any('/' in source for source in steps):
                raise Deferred
            refs = [
                client.document(f"users/{uid}/{kind}/{source}")
                for source in steps
                for kind in ("deleted_conversations", "conversations")
            ]
            snapshots = iter(batch(tx, refs))
            for source, marker, conversation in zip(steps, snapshots, snapshots):
                versions.extend([marker.update_time, conversation.update_time])
                mark, row = marker.to_dict() or {}, conversation.to_dict() or {}
                target = row.get("sync_merged_into") or mark.get("sync_merged_into")
                by_merge = bool(mark.get("kept_by_merge") or mark.get("sync_merged_into"))
                kept |= by_merge
                blocked |= marker.exists and not by_merge
                blocked |= bool(row.get("deleted") and not target and not by_merge)
                # A source without a row proves nothing. A target without one leaves the merge unexplained.
                undecided |= bool(seen) and not (marker.exists or conversation.exists)
                if target:
                    into[source] = target
            seen.update(steps)
            steps = sorted(set(into.values()) - seen)
            if blocked or len(seen) + len(steps) > SOURCES:
                undecided = True
                break
        for source in list(into):
            for _ in range(SOURCES):
                source = into.get(source)
            undecided |= source is not None  # The merges go around in a circle.
        if kept and not blocked:
            raise MergeMarker
        if undecided and not blocked:
            raise Deferred
    state = worker._AuthoritativeProjectionState(control.account_generation, item, blocked)
    return state, versions, control.source_generation


def release(stamp, epoch):
    return dict(
        status="retryable_failure",
        repair_required=True,
        lease_epoch=epoch,
        lease_owner=None,
        lease_expires_at=None,
        available_at=stamp,
        updated_at=stamp,
    )


def report(state):
    keys = (
        "rows",
        "accounts",
        "elapsed_ms",
        "confirmed",
        "unknown",
        "total_cost",
        "daily_reads",
        "counts",
        "projection",
        "vector_left",
    )
    return {k: state[k] for k in keys if k in state}


class Run:
    def __init__(self, client):
        self.client = client
        self.ref = client.document(CONTROL)
        self.owner = uuid4().hex
        self.counts = Counter()
        self.starting = True

    def atomic(self, fn, *args):
        try:
            return transactional(fn)(self.client.transaction(max_attempts=1), *args)
        except ValueError as error:
            # A failed begin leaves no transaction for the SDK to roll back.
            if error.__context__ is not None and error.__cause__ is None:
                raise error.__context__ from None
            raise

    def recover(self, tx, state):
        ref = self.client.document(state["leased"])
        row = read(ref, tx).to_dict() or {}
        if state.get("owner") and row.get("status") == "processing" and row.get("lease_owner") == state["owner"]:
            stamp = now()
            if row["lease_expires_at"] > stamp:
                raise Stop("lease_active")
            tx.update(ref, release(stamp, row["lease_epoch"] + 1))
            tx.update(self.ref, dict(leased=None, owner=None))
            return True
        return False

    def owned(self, tx, ref=None) -> Any:
        row = None
        if ref:
            control, row = batch(tx, [self.ref, ref])
            state = control.to_dict() or {}
        else:
            state = read(self.ref, tx).to_dict() or {}
        enabled(state)
        stamp = now()
        if state.get("owner") != self.owner:
            raise Stop("lost_owner")
        if stamp >= state["until"] or stamp.date().isoformat() != state["day"]:
            raise Stop("lease_expired")
        if self.meter.slow:
            raise Stop("slow_rpc")
        return (state, row) if ref else state

    def begin(self, tx, first):
        state = read(self.ref, tx).to_dict() or {}
        if state.get("leased") and self.recover(tx, state):
            # Commit recovery before any switch, approval or budget refusal.
            return None
        enabled(state)
        if pinecone_enabled():
            raise Stop("pinecone_enabled")
        if not keyword.typesense_configured():
            raise Stop("index_unconfigured")
        stamp = now()
        if state.get("owner") and state["until"] > stamp:
            raise Stop("busy")
        if (stamp + LEASE).date() != stamp.date():
            raise Stop("midnight")
        rows = state.get("rows", 0)
        if not first and rows < FIRST:
            raise Stop("sample_required")
        if rows == FIRST and not state.get("projection") and state.get("reserved"):
            state['unknown'] = dict(Counter(state.get('unknown', {})) + Counter(state.pop('reserved')))
            seal(state)
            state.update(owner=None, cursor=None, leased=None, ranges=None)
            tx.set(self.ref, state)
            return 0, report(state)
        ceiling = FIRST
        if rows >= FIRST:
            proof = state.get("projection", {})
            if not proof or proof != projection(
                proof["counts"], FIRST, state.get("target", BACKLOG), state.get("sample_ms", 0)
            ):
                raise Stop("invalid_projection")
            if proof["nanodollars"] >= TOTAL or state.get("total_cost", 0) * proof["backlog"] >= TOTAL * rows:
                raise Stop("projected_cost")
            if first or state.get("approved") != proof["digest"]:
                raise Stop("approval_required")
            ceiling = min(BACKLOG, proof["backlog"])
        if rows >= ceiling:
            raise Stop("row_limit")
        size = min(PAGE, ceiling - rows)
        reserve(state, size, stamp, 3 * COUNT_READS + PAGE * 5 if self.starting else 0)
        state.update(owner=self.owner, until=stamp + LEASE, rows=rows + size, leased=None)
        self.ranges = state.get("ranges")
        self.target = state.get("target", 0)
        self.vector_left = state.get("vector_left", 0)
        self.rows = rows
        tx.set(self.ref, state)
        return size, state.get("cursor")

    def claim(self, tx, snap):
        state, current = self.owned(tx, snap.reference)
        # CollectionGroup returns a protobuf Timestamp while BatchGet
        # returns DatetimeWithNanoseconds. Compare the wire values.
        if not current.exists or current.update_time.timestamp_pb() != snap.update_time:
            raise Deferred
        row = current.to_dict()
        event = event_for(current)
        stamp = now()
        vector = event.event_type == MemoryOutboxEventType.vector_sync
        claimable = worker._is_claimable(row, now=stamp)
        if not claimable or (row.get("lease_expires_at") and row["lease_expires_at"] > stamp):
            raise Deferred
        epoch = row.get("lease_epoch", 0) + 1
        if row["status"] == "processing":
            if vector:
                # Release every expired one, so the next launch reaches the rows after it.
                tx.update(snap.reference, release(stamp + timedelta(seconds=30), epoch))
                return "vector_left"
            try:
                with external_write_fence(event.uid, firestore_client=self.client, transaction=tx):
                    pass
            except DestructiveOperationInProgress:
                # Account purge waits for every processing lease to drain.
                tx.update(snap.reference, release(stamp + timedelta(seconds=30), epoch))
                return "released"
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
                newer = event_for(other)
                if newer.memory_id != event.memory_id:
                    raise Deferred
                if raw["status"] == "processing" and not worker._is_claimable(raw, now=stamp):
                    raise Deferred
                if (
                    newer.commit_sequence > event.commit_sequence
                    and (
                        worker._is_claimable(raw, now=stamp)
                        or (raw["status"] == "delivered" and not raw.get("settled_reason"))
                    )
                    and not repair(raw)
                ):
                    superseded = True
            if superseded:
                with external_write_fence(event.uid, firestore_client=self.client, transaction=tx):
                    pass
                tx.update(snap.reference, delivered(stamp))
                return "superseded"
        initial = authority(self.client, tx, event)
        tx.update(self.ref, dict(leased=snap.reference.path))
        tx.update(
            snap.reference,
            dict(
                status="processing",
                lease_epoch=epoch,
                lease_owner=self.owner,
                lease_expires_at=state["until"],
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
            if cleanup:
                # A late send may land after the row, the memory or the switch
                # is gone. Taking it back needs only this run's ownership, but
                # a delivered row means only the acknowledgement's reply was lost.
                control, row = batch(tx, [self.ref, ref])
                if (control.to_dict() or {}).get("owner") != self.owner:
                    raise Stop("lost_owner")
                if (row.to_dict() or {}).get("status") == "delivered":
                    raise Deferred
                return
            if operation == "retry":
                row = read(ref, tx).to_dict() or {}
            else:
                _, current = self.owned(tx, ref)
                row = current.to_dict() or {}
            if (
                row.get("lease_owner") != self.owner
                or row.get("lease_epoch") != epoch
                or row.get("status") != "processing"
                or row["lease_expires_at"] <= now()
            ):
                raise Deferred
            if operation == "retry":
                tx.update(ref, release(now() + timedelta(seconds=60), epoch))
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
            if current != initial:
                raise Deferred
            # The switch stays locked through commit. The page prepaid requests.
            if operation == "ack":
                tx.update(ref, delivered(now()))

        def complete():
            nonlocal pending
            if pending:
                self.meter.finish("requests", 1, 1)
                pending = None

        def admit(operation, cleanup=False):
            nonlocal pending, sent
            complete()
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
            # A slow call still stops the run, but never blocks the clean-up.
            slow = self.meter.slow
            self.meter.slow = False
            if sent:
                pending = None
                try:
                    remove(cleanup=True)
                    complete()
                except Exception:
                    self.counts["unconfirmed_cleanup"] += 1
            # Keep a read and a write in reserve for releasing a clipped row.
            self.meter.remaining.update(reads=1, writes=1)
            slow |= self.meter.slow
            self.meter.slow = False
            try:
                self.atomic(check, "retry")
            except Exception:
                raise Stop("release_failed") from None
            if slow:
                raise Stop("slow_rpc") from None
            if self.meter.clipped:
                raise Deferred from None
            raise

    def inventory(self):
        def count(kind=None):
            n = discover(self.client, kind=kind, count=True)
            self.meter.confirmed["reads"] += max(1, (n + 999) // 1000)
            return n

        waiting = count()
        if waiting > BACKLOG:
            raise Stop("waiting_limit")
        pending = count("projection_sync")
        self.vector_left = count("vector_sync")
        if self.rows >= FIRST:
            if self.rows + pending > self.target:
                raise Stop("projection_grew")
        else:
            # Scale the measured projection share to the approved ceiling.
            share = (pending * BACKLOG + waiting - 1) // waiting if waiting else 0
            self.target = min(BACKLOG, max(self.target, share, self.rows + pending))
            if not self.rows and pending >= FIRST and FIRST >= len(PIVOTS):
                bounds = [f"users/{key}/memory_outbox/!" if key else None for key in PIVOTS]
                self.ranges = [dict(after=a, before=b) for a, b in zip(bounds, bounds[1:])]

    def checkpoint(self, tx, size, page):
        state = self.owned(tx)
        if self.counts["failed"] and state.get("leased"):
            # The claim commit may have succeeded despite a transport error.
            row = read(self.client.document(state["leased"]), tx).to_dict() or {}
            if row.get("status") == "processing" and row.get("lease_owner") == self.owner:
                raise Stop("release_failed")
        state['rows'] -= size - len(page)
        cursor = page[-1].reference.path if len(page) == size or self.counts["failed"] else None
        if self.ranges:
            self.ranges = self.ranges.copy()
            current = self.ranges.pop(0)
            if cursor:
                self.ranges.append(dict(current, after=cursor))
            state['ranges'] = self.ranges
            cursor = None
        state.update(owner=None, leased=None, cursor=cursor, target=self.target, vector_left=self.vector_left)
        state["elapsed_ms"] = state.get("elapsed_ms", 0) + round(1000 * (time.monotonic() - self.started))
        state["accounts"] = state.get("accounts", 0) + self.accounts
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
            seal(state)
            state.update(cursor=None, ranges=None)
        tx.set(self.ref, state)
        return report(state)

    def page(self, first):
        self.started = time.monotonic()
        started = now()
        admission = self.atomic(self.begin, first)
        if admission is None:
            admission = self.atomic(self.begin, first)
        size, after = admission
        if now() - started > timedelta(seconds=2):
            raise Stop("slow_rpc")
        if not size:
            return after, True
        self.counts.clear()
        self.meter = Meter(self.client._firestore_api)
        self.meter.deadline = started + LEASE
        if self.starting:
            self.inventory()
        self.client._firestore_api_internal = self.meter
        try:
            if self.starting and self.vector_left:
                # Only pre-existing processing leases can obstruct a wipe.
                self.meter.remaining = Counter(reads=PAGE * 5, writes=PAGE)
                for vector in discover(self.client, status=["processing"], kind="vector_sync", limit=PAGE):
                    try:
                        self.atomic(self.claim, vector)
                    except (Deferred, ValueError):
                        continue
            bounds: dict[str, Any] = self.ranges[0] if self.ranges else dict(after=after)
            self.meter.remaining = Counter(reads=size)
            page = discover(self.client, limit=size, **bounds)
            previous = (bounds["after"] or "/").split("/")[1]
            if bounds["after"] and bounds["after"].endswith("/!"):
                previous = None
            self.accounts = 0
            for position, snap in enumerate(page, 1):
                uid = snap.reference.path.split("/")[1]
                self.accounts += uid != previous
                previous = uid
                self.meter.clipped = False
                self.meter.remaining = Counter(reads=ROW_READS - 1, writes=ROW_WRITES - 1, requests=CALLS)
                try:
                    claim = self.atomic(self.claim, snap)
                    outcome = claim if isinstance(claim, str) else self.deliver(snap, claim)
                    self.counts[outcome] += 1
                except Stop:
                    raise
                except MergeMarker:
                    self.counts['merge_marker'] += 1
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
            result = self.atomic(self.checkpoint, size, page)
            self.starting = False
            return result, (len(page) < size and not self.ranges) or bool(self.counts["failed"])
        except BaseException as exc:
            # The checkpoint did not run, so these totals are saved nowhere else.
            setattr(exc, "page_counts", dict(self.counts))
            raise
        finally:
            self.client._firestore_api_internal = self.meter.api


def stopped(exc):
    reason = (
        str(exc)
        if isinstance(exc, Stop)
        else "interrupted" if isinstance(exc, KeyboardInterrupt) else "database_or_configuration"
    )
    return dict(stopped=reason, page_counts=getattr(exc, "page_counts", {}))


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--first", type=int, choices=[FIRST])
    mode.add_argument("--continue", dest="resume", action="store_true")
    mode.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    client = get_data_plane_firestore_client()
    if args.preflight:
        result = dry(client)
        print(json.dumps(result))
        if result["rows"] > BACKLOG:
            raise Stop("waiting_limit")
        return
    run = Run(client)
    while True:
        result, done = run.page(bool(args.first))
        if done or result["rows"] == FIRST:
            counts = {"skipped": 0, "delivered": 0, **result.pop("counts", {})}
            totals = Counter(result.get("confirmed", {})) + Counter(result.get("unknown", {}))
            result["operations"] = {key: totals[key] for key in ("reads", "writes", "requests")}
            result["by_event"] = {"projection_sync": counts, "vector_sync": {"waiting": result.pop("vector_left", 0)}}
            proof = result.get("projection", {})
            proof.pop("digest", None)
            print(json.dumps(result), flush=True)
            if proof.get("nanodollars", 0) >= TOTAL:
                raise Stop("projected_cost")
            # A sample also answers for the failures of its earlier launches.
            if run.counts["failed"] or (args.first and counts.get("failed")):
                raise Stop("delivery_failed")
            if result["rows"] < FIRST:
                raise Stop("sample_incomplete")
            break


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt) as exc:
        print(json.dumps(stopped(exc)))
        raise SystemExit(1) from None

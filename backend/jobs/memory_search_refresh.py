"""Keep memory search current. See docs/runbooks/canonical-memory-outbox-drain.md."""

import argparse
import json
import logging
import random
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from statistics import median
from string import ascii_letters, digits
from uuid import uuid4

import httpx
from google.api_core.exceptions import DeadlineExceeded
from google.cloud.firestore_v1 import FieldFilter, LastUpdateOption, SERVER_TIMESTAMP

from database._client import get_data_plane_firestore_client
from database.account_deletion_policy import ACCOUNT_DELETION_INVALID_STATUS, account_deletion_restorable
from database.account_deletion_projection_fence import read_account_deletion_projection_fence
from database.conversation_sources import visible_records
from database.firestore_retry import FIRESTORE_NO_RETRY
from database.legal_holds import external_write_fence
from database.rpc_deadline import bind_firestore_client, rpc_deadline
from models.memory_apply import MemoryControlState, MemoryOutboxEvent
from models.product_memory import MemoryAccessPolicy, MemoryItem
from utils.memory.atom_keyword_index import build_atom_keyword_document, bulk_keywords, is_indexable_atom
from utils.memory.canonical_lineage import collapse_canonical_lineages
from utils.memory.canonical_visibility_filter import filter_canonical_default_visible_items as visible_items

RPC = dict(timeout=5, retry=FIRESTORE_NO_RETRY)
CONTROL = "memory_search_refresh/control"
NOTES = "memory_search_attempts"
WAITING = ["pending", "retryable_failure", "processing"]
DOLLAR = 10_000_000
MAX_ITEMS = 90_000
PREVIEW_LIMIT = 100_000


class Stop(BaseException):
    pass


def batches(rows):
    for i in range(0, len(rows), 100):
        yield rows[i : i + 100]


def instant(value):
    return value if isinstance(value, datetime) else value.ToDatetime(tzinfo=timezone.utc)


def comparable(doc):
    return dict(doc, entity_terms=sorted(doc["entity_terms"].split())) if doc else None


def eligible(row):
    try:
        data = row.to_dict()
        event = MemoryOutboxEvent.model_validate(data)
        payload = event.payload
        expiry = data.get("lease_expires_at")
        live = expiry > instant(row.read_time) if expiry is not None else event.status == "processing"
        if live:
            return "leased"
        if (
            row.reference.path != f"users/{event.uid}/memory_outbox/{event.event_id}"
            or event.event_type.value != "projection_sync"
            or data["status"] not in WAITING
        ):
            return "malformed"
        if payload == {"action": "barrier"} and event.memory_id is None:
            return "waiting"
        if (
            payload["action"] in ("upsert", "delete")
            and (event.memory_id or "").strip()
            and payload["memory_id"] == event.memory_id
            and type(payload["item_revision"]) is int
            and payload["item_revision"] > 0
            and isinstance(payload["content_hash"], str)
            and payload["content_hash"].strip()
        ):
            return "waiting"
    except Exception:
        pass
    return "malformed"


class Run:
    # Marker reads call charge before each attempt, including retries.
    remaining_seconds, remaining_documents = 4, 0
    large_conversation_page = standard_conversation_page = False

    def __init__(self, db, provider=bulk_keywords, regular=False, preview=False):
        self.db, self.provider, self.preview = bind_firestore_client(db), provider, preview
        self.control = db.document(CONTROL)
        self.mode, self.stats = ("regular" if regular else "backlog"), Counter()
        self.estimates: dict[str, float] = {}
        self.limit = PREVIEW_LIMIT if preview else 0
        self.deadline = time.monotonic() + 1200
        self.credit, self.reads, self.recovery = 0, 0, True

    def charge(self, reads=1, writes=0, calls=0, until=None, deletes=0, **checkpoint):
        if time.monotonic() >= self.deadline:
            raise Stop("time")
        units = 3 * reads + 9 * writes + 10 * calls + deletes
        if self.limit and self.stats["reads"] + reads > self.limit:
            raise Stop("preview_limit")
        if not self.preview and (checkpoint or self.reads < reads or self.credit < units):
            # Reserve chunks before use. Lost replies and unused credit stay spent.
            r = max(1024, reads) if self.reads < reads else 0
            cost = max(10000, units) if self.credit < units else 0
            state = self.state
            state.update(checkpoint)
            state["reads"] += r
            state["daily"] += cost + 9
            state["total"] += cost + 9
            reserve = 0 if self.recovery else 1
            if (
                state["reads"] > 10_000_000 - reserve * 100000
                or state["daily"] > (15 - reserve) * DOLLAR
                or (self.mode == "backlog" and state["total"] > (60 - reserve) * DOLLAR)
            ):
                raise Stop("budget")
            try:
                updates = {self.mode: state, "until": until} if until else {self.mode: state}
                option = LastUpdateOption(self.version) if self.version else None
                write = self.control.update(updates, option, **RPC) if option else self.control.create(updates, **RPC)
            except Exception as exc:
                raise Stop("lease") from exc
            self.stats.update(reserved=cost + 9, control_writes=1)
            self.version = write.update_time
            self.reads, self.credit = self.reads + r, self.credit + cost
        self.reads, self.credit = self.reads - reads, self.credit - units
        self.stats.update(reads=reads, writes=writes, deletes=deletes, requests=calls, units=units)

    def page(self, query, size=100):
        self.charge(size)
        rows = list(query.limit(size).stream(retry=FIRESTORE_NO_RETRY, timeout=5))
        self.refund(size - max(1, len(rows)))
        return rows

    def refund(self, spare):
        self.reads, self.credit = self.reads + spare, self.credit + 3 * spare
        self.stats.subtract({"reads": spare, "units": 3 * spare})

    def count(self, query, model=False):
        reserve = self.limit - self.stats["reads"] if self.limit else MAX_ITEMS // 1000 + 1
        if model and not reserve:
            self.stats["assumed_rows"] += 1
            return 1
        self.charge(max(1, reserve))
        count = query.limit(reserve * 1000).count().get(**RPC)[0][0].value
        self.refund(reserve - max(1, (count + 999) // 1000))
        if self.limit and count == reserve * 1000 and not model:
            raise Stop("preview_limit")
        return count

    def scan(self, query, cursor=None):
        while True:
            page = self.page(query.start_after([cursor]) if cursor else query)
            yield from page
            if len(page) < 100:
                return
            cursor = page[-1].reference

    def project(self, user):
        uid = user.id
        self.charge(3)
        account = user.get(**RPC)
        fence = read_account_deletion_projection_fence(uid, db_client=self.db, **RPC)
        if fence.status == ACCOUNT_DELETION_INVALID_STATUS or account_deletion_restorable(fence.status):
            raise ValueError("marker")
        if fence.blocks_projection_writes:
            return None
        state = user.collection("memory_state").document("apply_control").get(**RPC)
        control = MemoryControlState.model_validate(state.to_dict()) if state.exists else None
        items = []
        for row in self.scan(user.collection("memory_items").order_by("__name__")):
            self.stats["scanned"] += 1
            item = MemoryItem.model_validate(row.to_dict())
            if not control or control.uid != uid or (item.uid, item.memory_id) != (uid, row.id):
                raise ValueError("identity")
            if item.account_generation != control.account_generation:
                self.stats["generation_mismatch"] += 1
                raise ValueError("generation")
            items.append(item)
        if not items and not state.exists:
            return None
        visible = visible_items(items, policy=MemoryAccessPolicy.for_omi_chat(), now=account.read_time)
        kept = collapse_canonical_lineages(visible, lineage_context=items, survivor_context=visible)
        shown = visible_records(uid, kept, client=self.db, budget=self)
        if (account.to_dict() or {}).get("data_protection_level") == "e2ee":
            return {}
        docs = (build_atom_keyword_document(item) for item in shown if is_indexable_atom(item))
        return {doc["id"]: doc for doc in docs}

    def index(self, action, values=None):
        self.charge(0, calls=1)
        try:
            return self.provider(self.note.id, action, values or [])
        except ValueError:
            raise
        except Exception as exc:
            self.stats["provider_errors"] += 1
            if isinstance(exc, (TimeoutError, httpx.TimeoutException)) or self.stats["provider_errors"] >= 3:
                raise Stop("provider") from exc
            raise

    def mark(self):
        self.charge(0, 1)
        data = dict(attempt=self.attempt, sent=SERVER_TIMESTAMP)
        if self.version_note:
            write = self.note.update(data, LastUpdateOption(self.version_note), **RPC)
        else:
            write = self.note.create(data, **RPC)
        self.version_note = write.update_time

    def refresh(self, uid, queue, old=None):
        self.charge()
        self.note = self.db.collection(NOTES).document(uid)
        start = self.note.get(**RPC)
        if start.update_time != getattr(old, "update_time", None):
            self.stats["pending_recovery"] += 1
            return
        self.version_note, self.attempt = start.update_time, uuid4().hex
        user = self.db.collection("users").document(uid)
        if self.count(user.collection("memory_items")) > MAX_ITEMS:
            self.stats["oversized"] += 1
            return
        rows = []
        if queue is not None:
            for row in self.scan(queue):
                reason = eligible(row)
                self.stats[reason] += 1
                if reason == "waiting":
                    rows.append(row)
            if not rows:
                self.stats["no_eligible_rows"] += 1
                return
        sent = self.project(user)
        if sent is None and old is None:
            self.stats["blocked"] += 1
            return
        if self.preview:
            self.stats.update(documents=len(sent or {}), accounts=1)
            return
        for batch in batches(list((sent or {}).values())):
            self.charge(2)
            with rpc_deadline(time.monotonic() + 5), external_write_fence(uid, firestore_client=self.db):
                self.mark()
                self.index("send", batch)
                self.stats["sent"] += len(batch)
        actual = self.index("list")
        confirmed = actual
        current = self.project(user)
        if current is None:
            self.mark()
            self.index("purge")
            if self.index("list"):
                raise ValueError("purge")
            self.stats["removed"] += len(actual)
        else:
            changed = {key for key, doc in (sent or {}).items() if comparable(doc) != comparable(current.get(key))}
            obsolete = (actual - current.keys()) | changed
            for batch in batches(sorted(obsolete)):
                self.mark()
                self.index("remove", batch)
                self.stats["removed"] += len(batch)
            confirmed = self.index("list") if obsolete else actual
            if changed or not (sent or {}).keys() <= confirmed <= current.keys():
                raise ValueError("drift")
        if self.version_note:
            self.charge(0, deletes=1)
            self.note.delete(LastUpdateOption(self.version_note), **RPC)
        if current is not None:
            for group in batches([row for row in rows if instant(row.update_time) < start.read_time]):
                self.charge(0, deletes=len(group))
                txn = self.db.batch()
                for row in group:
                    txn.delete(row.reference, LastUpdateOption(row.update_time))
                txn.commit(**RPC)
                self.stats["retired"] += len(group)
                self.stats.update("retired_" + row.get("payload.action") for row in group)
        self.stats.update(success=1, index_equal=current is None or confirmed == current.keys())

    def attempt_account(self, *args):
        try:
            self.refresh(*args)
        except (TimeoutError, DeadlineExceeded) as exc:
            raise Stop("slow") from exc
        except Exception as exc:
            self.stats[type(exc).__name__] += 1

    def owners(self, query, cursor=None):
        while page := self.page(query.start_after([cursor]) if cursor else query, 1):
            first = page[0].reference
            user = first.parent.parent
            # Firestore sorts name components separately. Seek past every event for this uid.
            cursor = self.db.document(f"{user.path}\0/memory_outbox/\0")
            if not self.limit:
                self.charge(0, cursor=cursor)
            yield user, query.start_at([first]).end_before([cursor])

    def sample(self, query, population):
        stats, estimates = self.stats, self.estimates
        sizes, durations, initial = [], [], ""
        self.limit = PREVIEW_LIMIT
        try:
            for user, queue in self.owners(query):
                initial = user.id[0]
                n = self.count(user.collection("memory_items"))
                stats.update(candidates=1, waiting_memories=n)
                stats["largest"] = max(n, stats["largest"])
                if n > MAX_ITEMS:
                    stats.update(oversized=1, oversized_memories=n)
                else:
                    sizes.append((n, user.id, queue))
        except Stop as exc:
            if str(exc) != "preview_limit":
                raise
            stats.update(partial=1, preview_limit=1)
            estimates["namespace_share"] = sum(c <= initial for c in digits + ascii_letters) / 62
        self.limit = PREVIEW_LIMIT if self.preview else 0
        total = stats["waiting_memories"]
        estimates["oversized_share"] = stats["oversized_memories"] / max(1, total)
        sizes.sort()
        rest = max(0, len(sizes) - 5)
        k = min(195, rest)
        bounds = [i * rest // k for i in range(k)] + list(range(rest, len(sizes) + 1))
        cost = seconds = 0.0
        for lo, hi in zip(bounds, bounds[1:]):
            n, uid, queue = random.choice(sizes[lo:hi])
            stats.update(accounts=1, memories=n)
            if self.preview:
                rows = self.count(queue, model=True)
                sends = (n + 99) // 100
                reads = 4 * n + rows + 8 + 2 * sends + max(1, (n + 999) // 1000)
                writes, deletes, calls = sends + 1, rows + bool(sends), sends + 1
                stats.update(estimated_reads=reads, estimated_writes=writes)
                stats.update(estimated_deletes=deletes, estimated_requests=calls)
                units = 3 * reads + 9 * writes + deletes + 10 * calls
            else:
                start, before = time.monotonic(), stats["units"]
                self.attempt_account(uid, queue)
                durations.append(time.monotonic() - start)
                seconds += (hi - lo) * durations[-1]
                units = stats["units"] - before + 12  # Ordinary seek and cursor write.
            cost += (hi - lo) * units
        estimates["waiting_usd"] = usd = cost / DOLLAR
        if memories := total - stats["oversized_memories"]:
            estimates.update(usd_per_memory=usd / memories, projected_usd=usd * population / memories)
            if durations:
                estimates["projected_hours"] = seconds / 3600 * population / memories
        if durations:
            estimates.update(median_seconds=median(durations), max_seconds=max(durations), waiting_hours=seconds / 3600)

    def work(self, enabled, sample):
        query = self.db.collection_group("memory_outbox").where(
            filter=FieldFilter("event_type", "==", "projection_sync")
        )
        query = query.where(filter=FieldFilter("status", "in", WAITING)).order_by("__name__")
        if sample:
            return self.sample(query, sample)
        cursor = None
        if not self.preview:
            notes = self.db.collection(NOTES).order_by("__name__")
            repair = self.state.get("repair")
            page = self.page(notes.start_after([repair]) if repair else notes)
            for note in page:
                sent = note.to_dict().get("sent")
                self.charge(0, repair=note.reference)
                if isinstance(sent, datetime) and instant(note.read_time) - sent >= timedelta(minutes=10):
                    self.attempt_account(note.id, None, note)
            if len(page) < 100:
                self.charge(0, repair=None)
            self.recovery = False
            if not enabled:
                raise Stop("disabled")
            cursor = self.state.get("cursor")
            self.charge(0, cursor=cursor)
        for user, queue in self.owners(query, cursor):
            self.attempt_account(user.id, queue)
            self.stats["owners"] += 1
            if self.stats["owners"] >= 1000:
                raise Stop("accounts")
        self.charge(0, cursor=None)

    def run(self, enabled=False, sample=0, again=False):
        try:
            if self.preview:
                self.work(False, sample)
            else:
                snap = self.control.get(**RPC)
                data = snap.to_dict() or {}
                if data.get("until", snap.read_time) > snap.read_time:
                    raise Stop("busy")
                today = snap.read_time.date().isoformat()
                midnight = snap.read_time.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
                self.deadline = min(self.deadline, time.monotonic() + (midnight - snap.read_time).total_seconds() - 15)
                self.state = data.get(self.mode, dict(total=0))
                if self.state.get("day") != today:
                    self.state.update(day=today, daily=0, reads=0)
                if sample:
                    if not enabled or self.mode != "backlog" or (self.state.get("sample_started") and not again):
                        raise Stop("sample_refused")
                    self.state["sample_started"], self.recovery = True, False
                self.version = snap.update_time
                self.charge(1, 1, until=snap.read_time + timedelta(minutes=22))
                try:
                    self.work(enabled, sample)
                finally:
                    try:
                        self.control.update(dict(until=SERVER_TIMESTAMP), LastUpdateOption(self.version), **RPC)
                    except Exception:
                        self.stats["release_failed"] += 1
        except Stop as exc:
            self.stats[str(exc)] += 1
        if sample and not self.preview:
            s = self.stats
            s.update(accounts=0, success=0, provider_errors=0, scanned=0, sent=0, removed=0, index_equal=0)
            s.update(retired_upsert=0, retired_delete=0, retired_barrier=0, candidates=0, memories=0)
            s.update(writes=s["control_writes"], units=9 * s["control_writes"], skipped=s["accounts"] - s["success"])
            self.estimates.update(reserved_usd=s["reserved"] / DOLLAR, used_usd=s["units"] / DOLLAR)
            if s["memories"]:
                self.estimates["used_usd_per_memory"] = s["units"] / DOLLAR / s["memories"]
        return {**self.stats, **self.estimates}


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    for name in ("apply", "dry-run"):
        modes.add_argument("--" + name, action="store_true")
    for name in ("sample", "regular", "again"):
        parser.add_argument("--" + name, action="store_true")
    parser.add_argument("--population", type=int)
    args = parser.parse_args()
    if args.sample and (args.regular or args.dry_run or (args.population or 0) <= 0):
        parser.error("sample needs a positive --population and backlog mode")
    if args.again and not (args.sample and args.apply):
        parser.error("--again requires --sample --apply")
    preview = args.dry_run or (args.sample and not args.apply)
    job = Run(get_data_plane_firestore_client(), regular=args.regular, preview=preview)
    print(json.dumps(job.run(args.apply, args.population if args.sample else 0, args.again)))

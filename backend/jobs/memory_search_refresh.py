"""Keep memory search current. See docs/runbooks/canonical-memory-outbox-drain.md."""

import argparse
import json
import logging
import random
import string
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from itertools import groupby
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
from utils.memory.canonical_visibility_filter import filter_canonical_default_visible_items

RPC = dict(timeout=5, retry=FIRESTORE_NO_RETRY)
CONTROL = "memory_search_refresh/control"
NOTES = "memory_search_attempts"
WAITING = ["pending", "retryable_failure", "processing"]
DOLLAR = 10_000_000


class Stop(BaseException):
    pass


def batches(rows):
    for i in range(0, len(rows), 100):
        yield rows[i : i + 100]


def instant(value):
    return value if isinstance(value, datetime) else value.ToDatetime(tzinfo=timezone.utc)


def eligible(row):
    try:
        data = row.to_dict()
        event = MemoryOutboxEvent.model_validate(data)
        payload = event.payload
        expiry = data.get("lease_expires_at")
        live = expiry > instant(row.read_time) if expiry is not None else event.status == "processing"
        if live:
            return "leased"
        if payload["action"] == "barrier":
            return "barrier"
        if (
            row.reference.path == f"users/{event.uid}/memory_outbox/{event.event_id}"
            and event.event_type.value == "projection_sync"
            and data["status"] in WAITING
            and payload["action"] in ("upsert", "delete")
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
        self.deadline = time.monotonic() + 1200
        self.credit, self.reads, self.recovery = 0, 0, True

    def charge(self, reads=1, writes=0, calls=0, until=None, **checkpoint):
        if time.monotonic() >= self.deadline:
            raise Stop("time")
        units = 6 * reads + 18 * writes + 10 * calls
        if self.preview:
            if self.stats["reads"] + reads > 10_000_000:
                raise Stop("preview_limit")
        elif checkpoint or self.reads < reads or self.credit < units:
            # Reserve chunks before use. Lost replies and unused credit stay spent.
            r = max(1024, reads) if self.reads < reads else 0
            cost = max(10000, units) if self.credit < units else 0
            state = self.state
            state.update(checkpoint)
            state["reads"] += r
            state["daily"] += cost + 18
            state["total"] += cost + 18
            reserve = 0 if self.recovery else 1
            if (
                state["reads"] > 10_000_000 - reserve * 100000
                or state["daily"] > (15 - reserve) * DOLLAR
                or (self.mode == "backlog" and state["total"] > (60 - reserve) * DOLLAR)
            ):
                raise Stop("budget")
            try:
                updates = {self.mode: state}
                if until:
                    updates["until"] = until
                option = LastUpdateOption(self.version) if self.version else None
                write = self.control.update(updates, option, **RPC) if option else self.control.create(updates, **RPC)
            except Exception as exc:
                raise Stop("lease") from exc
            self.version = write.update_time
            self.reads += r
            self.credit += cost
        self.reads -= reads
        self.credit -= units
        self.stats.update(reads=reads, writes=writes, requests=calls, units=units)

    def page(self, query, size=100):
        self.charge(size)
        rows = list(query.limit(size).stream(retry=FIRESTORE_NO_RETRY, timeout=5))
        spare = size - max(1, len(rows))
        self.reads, self.credit = self.reads + spare, self.credit + 6 * spare
        self.stats.subtract({"reads": spare, "units": 6 * spare})
        return rows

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
        if not account.exists or fence.blocks_projection_writes:
            return None
        control = MemoryControlState.model_validate(
            user.collection("memory_state").document("apply_control").get(**RPC).to_dict()
        )
        items = []
        for row in self.scan(user.collection("memory_items").order_by("__name__")):
            item = MemoryItem.model_validate(row.to_dict())
            identity = (uid, row.id, control.account_generation)
            if control.uid != uid or (item.uid, item.memory_id, item.account_generation) != identity:
                raise ValueError("identity")
            items.append(item)
        self.stats["scanned"] += len(items)
        visible = filter_canonical_default_visible_items(
            items, policy=MemoryAccessPolicy.for_omi_chat(), now=account.read_time
        )
        kept = collapse_canonical_lineages(visible, lineage_context=items, survivor_context=visible)
        shown = visible_records(uid, kept, client=self.db, budget=self)
        if account.to_dict().get("data_protection_level") == "e2ee":
            return {}
        docs = (build_atom_keyword_document(item) for item in shown if is_indexable_atom(item))
        return {doc["id"]: doc for doc in docs}

    def index(self, action, values=None):
        self.charge(0, calls=1)
        try:
            return self.provider(self.note.id, action, values or [])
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

    def refresh(self, uid, rows, old=None):
        self.charge()
        self.note = self.db.collection(NOTES).document(uid)
        start = self.note.get(**RPC)
        if start.update_time != getattr(old, "update_time", None):
            self.stats["pending_recovery"] += 1
            return
        self.version_note, self.attempt = start.update_time, uuid4().hex
        user = self.db.collection("users").document(uid)
        sent = self.project(user)
        if sent is None and old is None:
            self.stats["absent"] += 1
            return
        if self.preview:
            self.stats["documents"] += len(sent or {})
            self.stats["accounts"] += 1
            return
        for batch in batches(list((sent or {}).values())):
            self.charge(2)
            with rpc_deadline(time.monotonic() + 5), external_write_fence(uid, firestore_client=self.db):
                self.mark()
                self.index("send", batch)
        actual = self.index("list")
        current = self.project(user)
        if current is None:
            self.mark()
            self.index("purge")
            if self.index("list"):
                raise ValueError("purge")
        else:
            changed = {key for key, doc in (sent or {}).items() if doc != current.get(key)}
            obsolete = (actual - current.keys()) | changed
            for batch in batches(sorted(obsolete)):
                self.mark()
                self.index("remove", batch)
            confirmed = self.index("list") if obsolete else actual
            if current != sent or confirmed != current.keys():
                raise ValueError("drift")
        if self.version_note:
            self.charge(0, 1)
            self.note.delete(LastUpdateOption(self.version_note), **RPC)
        if current is not None:
            for group in batches([row for row in rows if instant(row.update_time) < start.read_time]):
                self.charge(0, len(group))
                txn = self.db.batch()
                for row in group:
                    txn.delete(row.reference, LastUpdateOption(row.update_time))
                txn.commit(**RPC)
                self.stats["retired"] += len(group)
        self.stats["success"] += 1

    def attempt_account(self, *args):
        try:
            self.refresh(*args)
        except (TimeoutError, DeadlineExceeded) as exc:
            raise Stop("slow") from exc
        except Exception as exc:
            self.stats[type(exc).__name__] += 1

    def sample(self, query, population):
        owners = set()
        for pivot in random.Random(0).sample(string.ascii_letters + string.digits, 40):
            ref = self.db.document(f"users/{pivot}/memory_outbox/0")
            for row in self.page(query.start_at([ref])):
                if eligible(row) == "waiting" and len(owners) < 800:
                    owners.add(row.reference.parent.parent)
        sizes = []
        for user in owners:
            self.charge(11)
            count = user.collection("memory_items").limit(10001).count().get(**RPC)[0][0].value
            sizes.append((count, user.id))
        sizes.sort()
        selected = sizes[-20:]
        rest = sizes[:-20]
        for i in range(3):
            third = rest[i * len(rest) // 3 : (i + 1) * len(rest) // 3]
            selected.extend(random.sample(third, min(60, len(third))))
        largest = max(sizes, default=(0,))[0]
        self.stats.update(candidates=len(sizes), largest=largest, ties=sum(n == largest for n, _ in sizes))
        for _, uid in selected:
            before = self.stats["units"]
            scanned = self.stats["scanned"]
            docs = self.stats["documents"]
            outbox = self.db.collection(f"users/{uid}/memory_outbox").order_by("__name__")
            rows = list(self.scan(outbox.where(filter=FieldFilter("event_type", "==", "projection_sync"))))
            self.attempt_account(uid, [])
            sends = (self.stats["documents"] - docs + 99) // 100
            # Two reads of the account, one discovery pass, notes, cursor, imports and export.
            deletes = sum(eligible(row) == "waiting" for row in rows)
            reads = 2 * (self.stats["units"] - before) - 6 * len(rows)
            self.stats["estimate"] += reads + 18 * (deletes + 2 + sends) + 22 * sends + 10
            self.stats["memories"] += self.stats["scanned"] - scanned
        if self.stats["memories"]:
            self.stats["projected_usd"] = self.stats["estimate"] * population / self.stats["memories"] / DOLLAR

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
                if not isinstance(sent, datetime):
                    self.stats["bad_note"] += 1
                elif instant(note.read_time) - sent >= timedelta(minutes=10):
                    self.attempt_account(note.id, [], note)
            self.charge(0, repair=page[-1].reference if len(page) == 100 else None)
            self.recovery = False
            if not enabled:
                raise Stop("disabled")
            cursor = self.state.get("cursor")
            self.charge(0, cursor=cursor)
        for user, group in groupby(self.scan(query, cursor), lambda row: row.reference.parent.parent):
            waiting = []
            for row in group:
                cursor = row.reference
                reason = eligible(row)
                self.stats[reason] += 1
                if reason == "waiting":
                    waiting.append(row)
            if waiting:
                self.attempt_account(user.id, waiting)
            self.charge(0, cursor=cursor)
            self.stats["owners"] += 1
            if self.stats["owners"] >= 1000:
                raise Stop("accounts")
        self.charge(0, cursor=None)

    def run(self, enabled=False, sample=0):
        try:
            if self.preview:
                self.work(False, sample)
            else:
                snap = self.control.get(**RPC)
                data = snap.to_dict() or {}
                if data.get("until", snap.read_time) > snap.read_time:
                    raise Stop("busy")
                today = snap.read_time.date().isoformat()
                midnight = snap.read_time.replace(hour=0, minute=0, second=0) + timedelta(days=1)
                self.deadline = min(self.deadline, time.monotonic() + (midnight - snap.read_time).total_seconds() - 15)
                self.state = data.get(self.mode, dict(total=0))
                if self.state.get("day") != today:
                    self.state.update(day=today, daily=0, reads=0)
                self.version = snap.update_time
                self.charge(1, 1, until=snap.read_time + timedelta(minutes=22))
                try:
                    self.work(enabled, 0)
                finally:
                    self.control.update(dict(until=SERVER_TIMESTAMP), LastUpdateOption(self.version), **RPC)
        except Stop as exc:
            self.stats[str(exc)] += 1
        return dict(self.stats)


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    for name in ("apply", "dry-run", "sample"):
        modes.add_argument("--" + name, action="store_true")
    parser.add_argument("--regular", action="store_true")
    parser.add_argument("--population", type=int)
    args = parser.parse_args()
    if args.sample and not args.population:
        parser.error("provide --population")
    job = Run(get_data_plane_firestore_client(), regular=args.regular, preview=args.dry_run or args.sample)
    print(json.dumps(job.run(args.apply, args.population if args.sample else 0)))

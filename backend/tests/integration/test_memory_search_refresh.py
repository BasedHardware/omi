"""Synthetic Firestore only. Run with a fresh loopback emulator and an empty HOME."""

import json
import logging
import time
import os
import runpy
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore_v1 import Client

from database import _client, legal_holds
from jobs import memory_search_refresh as job
from tests.unit.test_memory_outbox_worker import UID, _control, _event, _item
from utils.memory import atom_keyword_index, canonical_memory_adapter as adapter

pytestmark = pytest.mark.skipif(
    not os.environ.get("FIRESTORE_EMULATOR_HOST", "").startswith("127.0.0.1:")
    or "GOOGLE_APPLICATION_CREDENTIALS" in os.environ,
    reason="loopback Firestore only",
)
PAST = datetime.now(timezone.utc) - timedelta(hours=1)


@pytest.fixture(autouse=True)
def fast_clock(monkeypatch):
    clock = SimpleNamespace(now=None, sleeps=[])
    clock.monotonic = lambda: time.monotonic() if clock.now is None else clock.now
    clock.sleep = clock.sleeps.append
    monkeypatch.setattr(job, "time", clock)
    return clock


@pytest.fixture
def db():
    client = Client(project="demo-" + uuid4().hex[:16], credentials=AnonymousCredentials())
    yield client
    client.close()


def seed(db, uid=UID):
    user = db.document(f"users/{uid}")
    user.set(dict(data_protection_level="enhanced"))
    user.collection("memory_state").document("apply_control").set(dict(_control(), uid=uid))
    user.collection("memory_items").document("mem-1").set(_item(uid=uid))
    user.collection("memory_outbox").document("evt-1").set(dict(_event(), uid=uid))
    return user


class Index:
    def __init__(self, db):
        self.db = db
        self.entries = {}
        self.calls = []
        self.hook = lambda action: None

    def __call__(self, uid, action, values):
        self.calls.append(action)
        docs = self.entries.setdefault(uid, {})
        if action != "list":
            note = self.db.document(f"{job.NOTES}/{uid}").get()
            assert note.exists and set(note.to_dict()) == {"attempt", "sent"}
        assert len(values) <= 100
        if action == "send":
            assert all(doc["userId"] == uid for doc in values)
            docs.update({doc["id"]: doc for doc in values})
        elif action == "remove":
            for key in values:
                docs.pop(key, None)

        self.hook(action)
        return set(docs)


def conversations(db, count):
    user = db.document(f"users/{UID}")
    user.set(dict(data_protection_level="enhanced"))
    for n in range(count):
        cid = f"conv{n}"
        user.collection("conversations").document(cid).set(dict(id=cid, deleted=False))
        evidence = dict(
            evidence_id=f"ev{n}",
            source_type="conversation",
            source_id=cid,
            source_signal="transcription",
            extractor_id="x",
            extractor_version="v1",
            artifact_ref={},
            independence_group=cid,
        )
        payload = dict(
            content=f"User likes thing {n}",
            conversation_id=cid,
            category="interesting",
            visibility="private",
            evidence=[evidence],
        )
        adapter.replace_conversation_sourced_memories(UID, cid, [payload], db_client=db)
    return user


def test_real_writers(db):
    user = conversations(db, 5)
    shown = adapter.read_canonical_memories(UID, db_client=db, check_search_sources=True)
    index = Index(db)
    stats = job.Run(db, index).run(True)
    assert stats.get("retired") == 10, stats
    assert len(shown) == 5
    assert {row.content for row in shown} == {doc["content"] for doc in index.entries[UID].values()}
    assert {row.get("event_type") for row in user.collection("memory_outbox").stream()} == {"vector_sync"}


def test_basic(db):
    user = seed(db)
    index = Index(db)
    index.entries[UID] = {"legacy": {}}
    result = job.Run(db, index).run(True)
    assert result.get("retired") == 1, result
    assert index.calls == ["send", "list", "remove", "list"]
    assert len(index.entries[UID]) == 1
    assert not user.collection("memory_outbox").document("evt-1").get().exists


def test_retirement(db):
    user = seed(db)
    outbox = user.collection("memory_outbox")
    cases = {
        "expired": dict(status="processing", lease_expires_at=PAST),
        "retry": dict(status="retryable_failure"),
        "delete": dict(payload=dict(_event()["payload"], action="delete")),
        "live": dict(status="processing", lease_expires_at=PAST + timedelta(days=2)),
        "pending-live": dict(lease_expires_at=PAST + timedelta(days=2)),
        "unknown": dict(status="processing"),
        "barrier": dict(payload={"action": "barrier"}),
        "valid": dict(payload={"action": "barrier"}, memory_id=None),
        "held": dict(payload={"action": "barrier"}, memory_id=None, lease_expires_at=PAST + timedelta(days=2)),
        "vector": dict(event_type="vector_sync"),
        "wrong": dict(uid="other"),
        "event": dict(event_id="wrong"),
        "payload": dict(payload=dict(_event()["payload"], memory_id="different")),
        "revision": dict(payload=dict(_event()["payload"], item_revision=True)),
        "hash": dict(payload=dict(_event()["payload"], content_hash="")),
        "action": dict(payload=dict(_event()["payload"], action="bad")),
        "broken": dict(memory_id=None),
    }
    for key, data in cases.items():
        outbox.document(key).set(dict(_event(key), **data))
    result = job.Run(db, Index(db)).run(True)
    assert result.get("retired") == 5, result
    assert {row.id for row in outbox.stream()} == cases.keys() - {"expired", "retry", "valid"}
    assert result["cleanup_delete"] == 1 and outbox.document("delete").get().get("status") == "delivered"


def test_newer_rows_survive(db):
    user = seed(db)
    index = Index(db)
    outbox = user.collection("memory_outbox")

    def change(action):
        if action == "send":
            outbox.document("evt-1").update({"attempt_count": 1})
            outbox.document("late").set(_event("late"))

    index.hook = change
    assert not job.Run(db, index).run(True).get("retired")
    assert {row.id for row in outbox.stream()} == {"evt-1", "late"}


def age(db):
    db.document(f"{job.NOTES}/{UID}").update(dict(sent=PAST))


def test_wipe_late_commit_crash(db):
    user = seed(db)
    index = Index(db)

    def delay(uid, action, values):
        assert action == "send"
        assert db.document(f"{job.NOTES}/{uid}").get().exists
        assert job.Run(db, index, regular=True).run(True).get("busy")
        db.document(f"account_deletions/{uid}").set(dict(wipe_status="completed"))
        index.entries.clear()
        for collection in user.collections():
            for doc in collection.stream():
                doc.reference.delete()
        user.delete()
        index(uid, action, values)
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        job.Run(db, delay).run(True)
    assert index.entries[UID]
    job.Run(db, index).run(True)
    assert index.entries[UID]
    age(db)
    assert job.Run(db, index).run().get("success") == 1
    assert not index.entries[UID]
    assert not db.document(f"{job.NOTES}/{UID}").get().exists


@pytest.mark.parametrize("fail", ["send", "list", "remove"])
def test_lost_reply(db, fail):
    user = seed(db)
    index = Index(db)
    index.entries[UID] = {"legacy": {}}

    def drop(action):
        if action == fail:
            raise ConnectionError

    index.hook = drop
    assert job.Run(db, index).run(True)["provider_errors"] == 1
    assert user.collection("memory_outbox").document("evt-1").get().exists
    index.hook = lambda _: None
    job.Run(db, index).run(True)
    assert db.document(f"{job.NOTES}/{UID}").get().exists
    age(db)
    assert job.Run(db, index).run(True)["retired"] == 1
    assert len(index.entries[UID]) == 1 and "legacy" not in index.entries[UID]


def test_partial_read_and_continue(db):
    bad = seed(db, "aaa")
    seed(db)
    index = Index(db)
    index.entries["aaa"] = {"legacy": {}}
    bad.collection("memory_items").document("zzz").set(dict(malformed=True))
    stats = job.Run(db, index).run(True)
    assert stats.get("retired") == 1 and stats["ValidationError"] == 1
    assert index.entries["aaa"] == {"legacy": {}}
    assert bad.collection("memory_outbox").document("evt-1").get().exists


def test_off_and_previews(db):
    seed(db)
    index = Index(db)
    assert job.Run(db, index, preview=True).run(sample=100)["accounts"] == 1
    assert not db.document(job.CONTROL).get().exists
    assert job.Run(db, index).run()["disabled"]
    assert not index.calls


@pytest.mark.parametrize("field, cap", [("daily", 15 * job.DOLLAR), ("total", 60 * job.DOLLAR), ("reads", 10_000_000)])
def test_budget_restart(db, field, cap):
    seed(db)
    index = Index(db)
    job.Run(db, index).run()
    ref = db.document(job.CONTROL)
    ref.update({f"backlog.{field}": cap})
    for _ in range(2):
        assert job.Run(db, index).run(True)["budget"]
        assert ref.get().get(f"backlog.{field}") == cap
    assert not index.calls
    ref.update({"backlog.day": "2001-01-01"})
    assert bool(job.Run(db, index).run(True).get("retired")) == (field != "total")
    if field == "total":
        assert job.Run(db, index, regular=True).run(True)["retired"] == 1


@pytest.mark.parametrize(
    "change", ["edit", "reject", "delete", "source", "merge", "archive", "supersede", "e2ee", "wipe"]
)
@pytest.mark.parametrize(
    "phase", ["before", "scan", "marked", "send", "list", "checked", "remove", "confirmed", "retire", "after"]
)
def test_changes(db, change, phase):
    user = seed(db)
    item = user.collection("memory_items").document("mem-1")
    item.update(
        dict(
            evidence=[
                dict(
                    evidence_id="ev",
                    source_version="v1",
                    source_type="conversation",
                    source_id="conv",
                    artifact_preservation="preserved",
                )
            ]
        )
    )
    index = Index(db)
    index.entries[UID] = {"legacy": {}}
    index.entries["other"] = {"foreign": {}}

    def mutate(action):
        if phase != action:
            return
        index.hook = lambda _: None
        if change == "edit":
            item.update(dict(content="revised"))
        elif change == "reject":
            item.update(dict(promotion=dict(user_review=False)))
        elif change == "delete":
            item.delete()
        elif change in ("source", "merge"):
            user.collection("deleted_conversations").document("conv").set(dict(kept_by_merge=change == "merge"))
        elif change == "archive":
            item.update(dict(tier="archive"))
        elif change == "supersede":
            item.update(dict(status="superseded", superseded_by="other"))
        elif change == "e2ee":
            user.update(dict(data_protection_level="e2ee"))
        elif change == "wipe":
            db.document(f"account_deletions/{UID}").set(dict(wipe_status="wiping"))
            index.entries[UID].clear()
            return
        user.collection("memory_outbox").document("late").set(_event("late"))

    class PhasedRun(job.Run):
        def project(self, owner):
            projected = super().project(owner)
            mutate("checked" if index.calls else "scan")
            return projected

        def mark(self):
            super().mark()
            if not index.calls:
                mutate("marked")

        def index(self, action, values=None):
            result = super().index(action, values)
            if action == "list" and "remove" in index.calls:
                mutate("confirmed")
            return result

        def charge(self, reads=1, writes=0, calls=0, **kwargs):
            super().charge(reads, writes, calls, **kwargs)
            if kwargs.get("deletes") and "remove" in index.calls and not db.document(f"{job.NOTES}/{UID}").get().exists:
                mutate("retire")

    index.hook = mutate
    mutate("before")
    first = PhasedRun(db, index).run(True)
    if phase in ("marked", "send", "list"):
        assert not index.entries[UID], first
        if change != "wipe":
            assert user.collection("memory_outbox").document("late").get().exists
    mutate("after")
    if db.document(f"{job.NOTES}/{UID}").get().exists:
        age(db)
    job.Run(db, index).run(True)
    shown = (
        []
        if change in ("wipe", "e2ee")
        else adapter.read_canonical_memories(UID, db_client=db, check_search_sources=True)
    )
    assert {d["content"] for d in index.entries[UID].values()} == {row.content for row in shown}
    assert index.entries["other"] == {"foreign": {}}


def test_unreadable_source(db):
    user = seed(db)
    user.collection("memory_items").document("mem-1").update(
        dict(
            evidence=[
                dict(
                    evidence_id="ev",
                    source_version="v1",
                    source_type="conversation",
                    source_id="bad/id",
                    artifact_preservation="preserved",
                )
            ]
        )
    )
    index = Index(db)
    index.entries[UID] = {"legacy": {}}
    stats = job.Run(db, index).run(True)
    assert not index.calls and not stats.get("retired")
    assert user.collection("memory_outbox").document("evt-1").get().exists


def test_no_progress_on_wrong_note_version(db):
    seed(db)
    index = Index(db)
    note = db.document(f"{job.NOTES}/{UID}")
    index.hook = lambda action: note.update(dict(attempt="other")) if action == "send" else None
    assert not job.Run(db, index).run(True).get("retired")
    assert note.get().get("attempt") == "other"


def test_held_data(db):
    user = seed(db)
    hold = db.document(f"legal_holds/{UID}")
    hold.set(
        dict(
            active=True,
            issuer=sorted(legal_holds._AUTHORIZED_ISSUERS)[0],
            schema_version=legal_holds.LEGAL_HOLD_SCHEMA_VERSION,
        )
    )
    with pytest.raises(legal_holds.LegalHoldActive):
        legal_holds.assert_account_deletion_permitted(UID, firestore_client=db)
    records = [hold, user.collection("memory_items").document("mem-1")]
    records[1].update(dict(promotion={"user_review": False}))
    for name in ["knowledge_nodes", "knowledge_edges", "memory_reviews", "memory_corrections"]:
        doc = user.collection(name).document("review")
        doc.set(dict(memory_ids=["mem-1"]))
        records.append(doc)
    versions = [doc.get().update_time for doc in records]
    index = Index(db)
    index.entries[UID] = {"old": {}}
    assert job.Run(db, index).run(True)["retired"] == 1
    assert not index.entries[UID]
    assert [doc.get().update_time for doc in records] == versions


def test_provider_stop(db):
    for user in "abcd":
        seed(db, user)
    index = Index(db)

    def fail(action):
        raise ConnectionError

    index.hook = fail
    assert job.Run(db, index).run(True)["provider_errors"] == 3
    assert len(index.calls) == 3


def test_timeout(db):
    seed(db)
    seed(db, "zzz")
    index = Index(db)

    def timeout(action):
        raise TimeoutError

    index.hook = timeout
    assert job.Run(db, index).run(True)["provider"] == 1
    assert len(index.calls) == 1


def test_multiple_pages(db):
    user = seed(db)
    batch = db.batch()
    for i in range(101):
        key = f"extra-{i}"
        batch.set(user.collection("memory_items").document(key), _item(key))
        batch.set(user.collection("memory_outbox").document(key), _event(key, memory_id=key))
    batch.commit()
    index = Index(db)
    times = []

    def record(action):
        if action == "send":
            times.append(db.document(f"{job.NOTES}/{UID}").get().get("sent"))

    index.hook = record
    result = job.Run(db, index).run(True)
    assert result.get("retired") == 102, result
    assert len(index.entries[UID]) == 102
    assert len(times) == 2 and times[1] > times[0]


def test_crash_between_writes(db, monkeypatch):
    # Interrupt after every successful Commit or provider write in a complete account.
    # Drop all later writes including finally, as if the process vanished.
    user = seed(db)
    api = db._firestore_api
    commit = api.commit
    count = 0
    target = None
    dead = False
    index = Index(db)
    index.entries[UID] = {"old": {}}

    def step():
        nonlocal count, dead
        count += 1
        if count == target:
            dead = True
            raise KeyboardInterrupt

    def intercept(*args, **kwargs):
        if dead:
            raise KeyboardInterrupt
        result = commit(*args, **kwargs)
        step()
        return result

    def sent(action):
        if action != "list":
            step()

    monkeypatch.setattr(api, "commit", intercept)
    index.hook = sent
    assert job.Run(db, index).run(True)["retired"] == 1
    total = count
    for position in range(1, total + 1):
        index.entries[UID] = {"old": {}}
        seed(db)
        target, count = position, 0
        with pytest.raises(KeyboardInterrupt):
            job.Run(db, index).run(True)
        target, dead = None, False
        db.document(job.CONTROL).update({"until": PAST})
        if db.document(f"{job.NOTES}/{UID}").get().exists:
            age(db)
        for _ in range(2):
            job.Run(db, index).run(True)
        assert not user.collection("memory_outbox").document("evt-1").get().exists, position
        assert not db.document(f"{job.NOTES}/{UID}").get().exists, position
        assert len(index.entries[UID]) == 1 and "old" not in index.entries[UID], position


def test_sample_sizes(db):
    batch = db.batch()
    for i in range(208):
        uid = f"{chr(65 + i // 8)}{i}"
        user = db.document(f"users/{uid}")
        batch.set(user, dict(data_protection_level="enhanced"))
        batch.set(user.collection("memory_state").document("apply_control"), dict(_control(), uid=uid))
        batch.set(user.collection("memory_outbox").document("evt-1"), dict(_event(), uid=uid))
        for j in range(17 if i == 207 else i % 3 + 1):
            key = f"mem-{j}"
            batch.set(user.collection("memory_items").document(key), _item(key, uid=uid))
        if len(batch) >= 300:
            batch.commit()
            batch = db.batch()
    batch.commit()
    index = Index(db)
    stats = job.Run(db, index, preview=True).run(sample=100000)
    assert stats.get("accounts") == 200 and stats["largest"] == 17, stats
    assert stats["candidates"] == 208 and stats["memories"] >= 216
    assert stats["projected_usd"] > 0
    assert not index.calls and not db.document(job.CONTROL).get().exists


def test_recheck_removal(db):
    user = seed(db)
    index = Index(db)
    item = job.MemoryItem.model_validate(_item("new"))
    doc = job.build_atom_keyword_document(item)
    index.entries[UID] = {doc["id"]: doc}

    def restore(action):
        if action == "list":
            user.collection("memory_items").document("new").set(_item("new"))

    index.hook = restore
    job.Run(db, index).run(True)
    assert doc["id"] in index.entries[UID]
    assert "remove" not in index.calls


def test_expired_processing_no_longer_blocks_wipe(db):
    user = seed(db)
    user.collection("memory_outbox").document("evt-1").update(dict(status="processing", lease_expires_at=PAST))
    blocking = user.collection("memory_outbox").where(filter=job.FieldFilter("status", "==", "processing")).limit(1)
    assert list(blocking.stream())
    assert job.Run(db, Index(db)).run(True)["retired"] == 1
    assert not list(blocking.stream())


def test_failed_recovery_does_not_block_next_owner(db):
    user = seed(db, "aaa")
    user.collection("memory_items").document("bad").set({"unreadable": True})
    db.document(f"{job.NOTES}/aaa").set(dict(attempt="first", sent=PAST))
    db.document(f"{job.NOTES}/gone").set(dict(attempt="second", sent=PAST))
    index = Index(db)
    index.entries["gone"] = {"late": {}}
    result = job.Run(db, index).run()
    assert result["ValidationError"] == 1
    assert db.document(f"{job.NOTES}/aaa").get().exists
    assert not db.document(f"{job.NOTES}/gone").get().exists
    assert not index.entries["gone"]


def test_recovery_before_ordinary_limit(db):
    seed(db)
    index = Index(db)
    job.Run(db, index).run()
    db.document(job.CONTROL).update({"backlog.daily": 14 * job.DOLLAR})
    db.document(f"{job.NOTES}/gone").set(dict(attempt="first", sent=PAST))
    index.entries["gone"] = {"late": {}}
    result = job.Run(db, index).run(True)
    assert result["budget"] == result["success"] == 1 and result["notes"] == 0
    assert not index.entries["gone"] and UID not in index.entries


def test_unconfirmed_purge(db):
    db.document(f"{job.NOTES}/gone").set(dict(attempt="first", sent=PAST))
    index = Index(db)

    index.entries["gone"] = {"orphan": {}}

    def late(action):
        if action == "remove":
            index.entries["gone"]["late"] = {}

    index.hook = late
    assert not job.Run(db, index).run().get("success")
    assert db.document(f"{job.NOTES}/gone").get().exists


def test_drift_fails_closed(db):
    user = seed(db)
    index = Index(db)

    def drift(action):
        if action == "send":
            index.entries[UID].clear()

    index.hook = drift
    result = job.Run(db, index).run(True)
    assert not result.get("success")
    assert user.collection("memory_outbox").document("evt-1").get().exists
    assert db.document(f"{job.NOTES}/{UID}").get().exists


def test_real_edit_and_rejection(db):
    user = conversations(db, 1)
    item = next(user.collection("memory_items").stream()).reference
    index = Index(db)

    def edit(action):
        if action == "send":
            try:
                adapter.update_canonical_memory_content(UID, item.id, "Changed memory", db_client=db)
            except Exception as exc:
                pytest.fail(str(exc))

    index.hook = edit
    job.Run(db, index).run(True)
    assert not index.entries[UID]
    assert item.get().get("content") == "Changed memory"
    index.hook = lambda _: None
    adapter.update_canonical_memory_review(UID, item.id, False, db_client=db)
    age(db)
    result = job.Run(db, index).run(True)
    assert result.get("retired"), result
    assert not index.entries[UID]


@pytest.mark.parametrize("repair", [False, True])
@pytest.mark.parametrize("failure", ["timeout", "deadline", "crash", "slow"])
def test_resume_after_stopped_account(db, repair, failure):
    index = Index(db)
    for uid in ("a", "aa"):
        seed(db, uid)
        if repair:
            db.document(f"{job.NOTES}/{uid}").set(dict(attempt="old", sent=PAST))

    class Interrupted(job.Run):
        def refresh(self, uid, *args):
            if uid == "a":
                if failure == "deadline":
                    self.deadline = 0
                if failure == "crash":
                    raise KeyboardInterrupt
                if failure == "slow":
                    raise job.DeadlineExceeded("slow")
            super().refresh(uid, *args)

    def provider(uid, action, values):
        if uid == "a":
            raise TimeoutError
        return index(uid, action, values)

    if failure == "crash":
        with pytest.raises(KeyboardInterrupt):
            Interrupted(db, provider).run(not repair)
    else:
        reason = {"deadline": "time", "timeout": "provider", "slow": "slow"}[failure]
        assert Interrupted(db, provider).run(not repair)[reason] == 1
    state = db.document(job.CONTROL).get().get("backlog")
    assert state["repair" if repair else "cursor"] is not None
    assert Interrupted(db, provider).run(not repair)["success"] == 1
    assert set(index.entries) == {"aa"}
    note = db.document(f"{job.NOTES}/a")
    if note.get().exists:
        note.update(dict(sent=PAST))
    assert job.Run(db, index).run(not repair)["success"] >= 1
    assert index.entries["a"] and not note.get().exists


def test_rejected_documents_do_not_stop_provider(db):
    index = Index(db)
    for uid in "abcd":
        seed(db, uid)
        db.document(f"{job.NOTES}/{uid}").set(dict(attempt="old", sent=PAST))

    def reject(uid, action, values):
        if uid != "d":
            raise ValueError("partial import")
        return index(uid, action, values)

    stats = job.Run(db, reject).run()
    assert stats["ValueError"] == 3 and not stats.get("provider_errors")
    assert index.entries["d"] and len(list(db.collection(job.NOTES).stream())) == 3


def test_addition_keeps_new_barrier(db):
    user = seed(db)
    index = Index(db)
    outbox = user.collection("memory_outbox")
    outbox.document("first").set(_event("first", action="barrier", memory_id=None))

    def add(action):
        if action == "send":
            user.collection("memory_items").document("new").set(_item("new"))
            outbox.document("late").set(_event("late", action="barrier", memory_id=None))

    index.hook = add
    assert job.Run(db, index).run(True)["retired"] == 2
    assert [row.id for row in outbox.stream()] == ["late"]
    index.hook = lambda _: None
    assert job.Run(db, index).run(True)["retired"] == 1
    assert len(index.entries[UID]) == 2


@pytest.mark.parametrize("marker", ["pending_deletion", None])
def test_marker_during_repair(db, marker):
    seed(db)
    index = Index(db)
    note = db.document(f"{job.NOTES}/{UID}")
    note.set(dict(attempt="old", sent=PAST))
    ref = db.document(f"account_deletions/{UID}")
    ref.set(dict(wipe_status=marker))
    assert job.Run(db, index).run()["ValueError"] == 1
    assert note.get().exists and not index.calls
    ref.update(dict(wipe_status="cancelled"))
    assert job.Run(db, index).run()["success"] == 1
    assert index.entries[UID]


def test_generation(db):
    user = seed(db)
    user.collection("memory_items").document("old").set(_item("old", account_generation=6))
    assert len(adapter.read_canonical_memories(UID, db_client=db, check_search_sources=True)) == 2
    index = Index(db)
    assert job.Run(db, index).run(True)["generation_mismatch"] == 1
    assert not index.calls and user.collection("memory_outbox").document("evt-1").get().exists


@pytest.mark.parametrize("repair", [False, True])
def test_missing_parent(db, repair):
    seed(db).delete()
    if repair:
        db.document(f"{job.NOTES}/{UID}").set(dict(attempt="old", sent=PAST))
    index = Index(db)
    assert job.Run(db, index).run(not repair)["success"] == 1
    assert index.entries[UID] and "purge" not in index.calls


def test_fence(db):
    seed(db)
    index = Index(db)

    class Deleting(job.Run):
        def project(self, owner):
            docs = super().project(owner)
            db.document(f"account_deletions/{UID}").set(dict(wipe_status="wiping"))
            return docs

    assert Deleting(db, index).run(True)["DestructiveOperationInProgress"] == 1
    assert not index.calls


def test_charges_and_refunds(db):
    seed(db)
    result = job.Run(db, Index(db)).run(True)
    # Admission, empty notes, owner seek + end, note, count, queue, two 4-read scans and the fence.
    # One more empty page proves the final note count.
    assert result["reads"] == 18
    assert result["units"] == 18 * 3 + 2 * 9 + 2 * 10 + 2
    run = job.Run(db, preview=True)
    run.charge(job.PREVIEW_LIMIT - 1)
    assert not run.page(db.collection("empty"), 1)
    with pytest.raises(job.Stop, match="preview_limit"):
        run.charge()


def test_owner_cap(db):
    seed(db)
    seed(db, "zzz")
    run = job.Run(db, Index(db))
    run.stats["owners"] = 999
    assert run.run(True)["accounts"] == 1
    assert run.stats["retired"] == 1
    assert job.Run(db, Index(db)).run(True)["retired"] == 1


def test_deadline(db, fast_clock):
    fast_clock.now = 100
    run = job.Run(db, preview=True)
    assert run.deadline == 1300
    fast_clock.now = 1300
    assert run.run(sample=1)["time"] == 1


def test_midnight(db):
    run = job.Run(db)
    stamp = datetime(2026, 1, 1, 23, 59, 46, tzinfo=timezone.utc)
    run.control = SimpleNamespace(get=lambda **kw: SimpleNamespace(read_time=stamp, update_time=None, to_dict=dict))
    assert run.run(True)["time"] == 1


def test_lost_control(db):
    seed(db)
    index = Index(db)
    index.hook = lambda _: db.document(job.CONTROL).update({"until": PAST})
    stats = job.Run(db, index).run(True)
    assert stats["release_failed"] and stats["lease"] and stats["retired"] == 1


def test_indexability_and_lineage(db):
    user = seed(db)
    items = user.collection("memory_items")
    items.document("alias").set(_item("alias", canonical_memory_id="mem-1"))
    items.document("missing").set(_item("missing", source_state="missing"))
    index = Index(db)
    assert job.Run(db, index).run(True)["success"] == 1
    assert [doc["memory_id"] for doc in index.entries[UID].values()] == ["mem-1"]


def test_oversized(db, monkeypatch):
    monkeypatch.setattr(job, "MAX_ITEMS", 1)
    index = Index(db)
    for uid in ("a", "b"):
        user = seed(db, uid)
        user.collection("memory_items").document("extra").set(_item("extra", uid=uid))
    note = db.document(f"{job.NOTES}/b")
    note.set(dict(attempt="old", sent=PAST))
    version = note.get().update_time
    seed(db, "c")
    for _ in range(2):
        stats = job.Run(db, index, regular=True).run(True)
        assert stats["oversized"] == 2
        assert set(index.entries) == {"c"} and note.get().update_time == version
        assert db.document("users/a/memory_outbox/evt-1").get().exists


def test_entity_order(db):
    seed(db)
    index = Index(db)

    class Reordered(job.Run):
        def project(self, owner):
            docs = super().project(owner)
            next(iter(docs.values()))["entity_terms"] = "alpha beta" if index.calls else "beta alpha"
            return docs

    assert Reordered(db, index).run(True)["success"] == 1
    assert next(iter(index.entries[UID].values()))["entity_terms"] == "beta alpha"


def test_weighted_sample(db, monkeypatch):
    monkeypatch.setattr(job, "MAX_ITEMS", 10000)
    batch = db.batch()
    for i in range(400):
        uid = f"owner{i}"
        user = db.document(f"users/{uid}")
        for j in range(10002 if i == 399 else 1):
            batch.set(user.collection("memory_items").document(str(j)), {})
            if len(batch) >= 400:
                batch.commit()
                batch = db.batch()
        for j in range(86 if i < 50 else 1):
            batch.set(user.collection("memory_outbox").document(str(j)), dict(_event(str(j)), uid=uid))
    batch.commit()
    stats = job.Run(db, preview=True).run(sample=10401)
    assert stats["candidates"] == 400 and stats["accounts"] == 200
    assert stats["largest"] == 10002 and stats["memories"] == 200
    assert stats["oversized_share"] == 10002 / 10401 and stats["oversized"] == 1
    assert stats["reads"] == 1011 and stats["writes"] == stats["requests"] == 0
    assert stats["projected_usd"] == pytest.approx(stats["usd_per_memory"] * 10401)
    assert stats["waiting_usd"] == pytest.approx(stats["usd_per_memory"] * 399)
    assert stats["estimated_writes"] == 400 and stats["estimated_requests"] == 400
    monkeypatch.setattr(job, "PREVIEW_LIMIT", 6)
    partial = job.Run(db, preview=True).run(sample=10401)
    assert partial["preview_limit"] and partial["partial"] and partial["reads"] == 6
    assert partial["candidates"] == 3
    assert 0 < partial["waiting_usd"] < partial["projected_usd"]


def test_barrier_after_start(db):
    outbox = seed(db).collection("memory_outbox")

    class AddedAfterStart(job.Run):
        def count(self, query):
            outbox.document("late").set(_event("late", action="barrier", memory_id=None))
            return super().count(query)

    assert AddedAfterStart(db, Index(db)).run(True)["retired"] == 1
    assert [row.id for row in outbox.stream()] == ["late"]


def test_measured_strata(db, monkeypatch):
    # 195 pairs, five singletons, one oversized. No other account may be touched.
    monkeypatch.setattr(job, "MAX_ITEMS", 6)
    batch = db.batch()
    for i in range(396):
        uid = f"account{i:03}"
        user = db.document(f"users/{uid}")
        batch.set(user.collection("memory_state").document("apply_control"), dict(_control(), uid=uid))
        batch.set(user.collection("memory_outbox").document("evt-1"), dict(_event(), uid=uid))
        for j in range(max(1, i - 388)):
            batch.set(user.collection("memory_items").document(str(j)), _item(str(j), uid=uid))
        if len(batch) >= 300:
            batch.commit()
            batch = db.batch()
    batch.commit()
    index = Index(db)
    result = job.Run(db, index).run(True, sample=820)
    assert result["accounts"] == result["success"] == result["index_equal"] == len(index.entries) == 200
    assert result["oversized_share"] == 7 / 417
    assert {int(uid[-3:]) // 2 for uid in index.entries if uid < "account390"} == set(range(195))
    assert sorted(uid for uid in index.entries if uid >= "account390") == [f"account{i}" for i in range(390, 395)]
    # A one-memory refresh costs 13 reads, 1 note, 2 requests, 1 delete, 1 missing-item delivery and ordinary seek/checkpoint.
    expected = (395 * (13 * 3 + 9 + 20 + 2 + 12 + 8) + 15 * 6) / job.DOLLAR
    assert result["waiting_usd"] == pytest.approx(expected)
    assert result["projected_usd"] == pytest.approx(2 * expected)
    assert result["projected_hours"] == pytest.approx(2 * result["waiting_hours"])
    assert result["max_seconds"] >= result["median_seconds"] > 0
    assert "account39" not in str(result)


def test_measured_totals(db):
    outbox = seed(db).collection("memory_outbox")
    outbox.document("gone").set(_event("gone", action="delete"))
    outbox.document("bar").set(_event("bar", action="barrier", memory_id=None))
    index = Index(db)
    index.entries[UID] = {"old": {}}
    result = job.Run(db, index).run(True, sample=2)
    assert result["success"] == result["index_equal"] == result["accounts"] == 1
    assert result["scanned"] == 2 and result["sent"] == result["removed"] == 1
    assert result["retired_upsert"] == result["retired_delete"] == result["retired_barrier"] == 1
    # The capped count fits the admission reservation. Count admission, release, two marks and one delivered row.
    assert result["control_writes"] == 1
    assert result["reads"] == 20 and result["writes"] == 5 and result["deletes"] == 3 and result["requests"] == 4
    assert result["used_usd"] == (20 * 3 + 5 * 9 + 3 + 40) / job.DOLLAR
    assert result["reserved_usd"] == db.document(job.CONTROL).get().get("backlog.total") / job.DOLLAR
    assert result["used_usd_per_memory"] == result["used_usd"]
    assert result["reserved_usd"] > result["used_usd"] and result["skipped"] == result["provider_errors"] == 0
    assert not db.document(job.NOTES + "/" + UID).get().exists


def test_sample_guard(db):
    user = seed(db)
    cursor = user.collection("memory_outbox").document("end")
    repair = db.document(job.NOTES + "/other")
    repair.set(dict(attempt="before", sent=PAST))
    control = db.document(job.CONTROL)
    control.set(dict(backlog=dict(cursor=cursor, repair=repair, total=113)))
    index = Index(db)
    assert job.Run(db, index).run(True, sample=2)["success"] == 1
    state = control.get().get("backlog")
    assert state["cursor"] == cursor and state["repair"] == repair and repair.get().exists
    assert state["total"] > 113 and state["sample_started"]
    seed(db)
    assert job.Run(db, index).run(True, sample=2)["sample_refused"]
    assert control.get().get("backlog") == state
    assert job.Run(db, index).run(True, sample=2, again=True)["success"] == 1
    assert control.get().get("backlog.total") > state["total"]


def test_sample_crash(db):
    seed(db)

    def crash(*args):
        raise SystemExit

    with pytest.raises(SystemExit):
        job.Run(db, crash).run(True, sample=2)
    assert db.document(job.NOTES + "/" + UID).get().exists
    index = Index(db)
    assert job.Run(db, index).run(True, sample=2)["sample_refused"]
    assert job.Run(db, index).run(True, sample=2, again=True)["pending_recovery"] == 1
    assert not index.calls


def test_sample_partial_apply(db, monkeypatch):
    for uid in ["A", "C", "Z"]:
        seed(db, uid)
    monkeypatch.setattr(job, "PREVIEW_LIMIT", 5)
    index = Index(db)
    result = job.Run(db, index).run(True, sample=10)
    assert result["partial"] == 1 and result["candidates"] == result["accounts"] == result["success"] == 2
    assert set(index.entries) == {"A", "C"}
    assert result["projected_usd"] == pytest.approx(5 * result["waiting_usd"])
    assert "cursor" not in db.document(job.CONTROL).get().get("backlog")


def test_sample_confirmation(db):
    user = seed(db)
    index = Index(db)

    def add(action):
        if action == "send":
            user.collection("memory_items").document("late").set(_item("late"))

    index.hook = add
    result = job.Run(db, index).run(True, sample=1)
    assert result["success"] == 1 and result["index_equal"] == 0


def test_sample_skips(db, fast_clock):
    seed(db, "a").collection("memory_outbox").document("evt-1").update({"status": "processing"})
    seed(db, "b")
    seed(db, "c")
    db.document(job.NOTES + "/b").set(dict(attempt="old", sent=PAST))

    def broken(*args):
        raise ConnectionError

    result = job.Run(db, broken).run(True, sample=3)
    assert result["accounts"] == result["skipped"] == 3
    assert result["pending_recovery"] == result["no_eligible_rows"] == result["provider_errors"] == 1
    assert result["ConnectionError"] == result["partial"] == 1 and not result.get("success")
    assert fast_clock.sleeps == [0.25]


def invoke_cli(monkeypatch, *flags):
    monkeypatch.setattr(sys, "argv", ["job", *flags])
    previous = logging.root.manager.disable
    try:
        runpy.run_path(job.__file__, run_name="__main__")
    finally:
        logging.disable(previous)


def test_sample_cli(db, monkeypatch, capsys):
    seed(db)
    index = Index(db)
    monkeypatch.setattr(_client, "get_data_plane_firestore_client", lambda: db)
    monkeypatch.setattr(atom_keyword_index, "bulk_keywords", index)

    def invoke(*flags):
        invoke_cli(monkeypatch, "--sample", "--population", "10", *flags)
        raw = capsys.readouterr().out
        assert UID not in raw and "mem-1" not in raw
        return json.loads(raw)

    assert invoke()["estimated_requests"] == 2 and not index.calls
    assert invoke("--apply")["success"] == 1
    assert invoke("--apply")["sample_refused"] == 1
    seed(db)
    assert invoke("--apply", "--again")["success"] == 1
    for flags in (("--again",), ("--dry-run",), ("--apply", "--regular"), ("--apply", "--dry-run")):
        with pytest.raises(SystemExit) as exc:
            invoke(*flags)
        assert exc.value.code == 2


def test_sample_protects_recovery_reserve(db):
    seed(db)
    index = Index(db)
    db.document(job.CONTROL).set(dict(backlog=dict(total=59 * job.DOLLAR)))
    assert job.Run(db, index).run(True, sample=1)["budget"] == 1
    assert not index.calls and not db.document(job.CONTROL).get().get("backlog").get("sample_started")


def test_lease_duration_and_expiry(db):
    seed(db)
    index = Index(db)
    control = db.document(job.CONTROL)

    def inspect_lease(action):
        snap = control.get()
        assert timedelta(minutes=21) < snap.get("until") - snap.read_time <= timedelta(minutes=22)

    index.hook = inspect_lease
    control.set({"until": PAST + timedelta(hours=2)})
    assert job.Run(db, index).run(True)["busy"] == 1 and not index.calls
    control.update({"until": PAST})
    assert job.Run(db, index).run(True)["success"] == 1


@pytest.mark.parametrize("field", ["uid", "memory_id", "control"])
def test_identity(db, field):
    user = seed(db)
    ref = user.collection("memory_items").document("mem-1")
    if field == "control":
        ref, field = user.collection("memory_state").document("apply_control"), "uid"
    ref.update({field: "other"})
    index = Index(db)
    assert job.Run(db, index).run(True)["ValueError"] == 1
    assert not index.calls and user.collection("memory_outbox").document("evt-1").get().exists


@pytest.mark.parametrize("state", ["superseded", "archived", "missing", "delete"])
def test_preserve_cleanup(db, state):
    user = seed(db)
    row = user.collection("memory_outbox").document("evt-1")
    item = user.collection("memory_items").document("mem-1")
    if state == "missing":
        item.delete()
    elif state == "delete":
        row.set(_event(action="delete"))
    elif state == "archived":
        item.update({"tier": "archive"})
    else:
        item.update({"status": "superseded", "superseded_by": "new"})
    row.update(dict(status="processing", lease_expires_at=PAST, expires_at=PAST))
    index = Index(db)
    result = job.Run(db, index).run(True, sample=1)
    assert result["cleanup_delete"] == int(state == "delete")
    assert result["cleanup_upsert"] == int(state != "delete")
    snap = row.get()
    event = job.MemoryOutboxEvent.model_validate(snap.to_dict())
    assert event.status == "delivered" and event.memory_id == "mem-1"
    assert snap.get("graph_review_pending") is True
    assert timedelta(0) <= snap.update_time - snap.get("delivered_at") < timedelta(seconds=1)
    assert "expires_at" not in snap.to_dict()
    assert not job.Run(db, index).run(True).get("owners")
    assert row.get().update_time == snap.update_time


def test_delivery_race(db):
    user = seed(db)
    row = user.collection("memory_outbox").document("evt-1")
    row.set(_event(action="delete"))
    index = Index(db)
    index.hook = lambda _: row.update({"status": "processing", "lease_expires_at": PAST + timedelta(days=2)})
    result = job.Run(db, index).run(True)
    assert not result.get("cleanup_delete") and row.get().get("status") == "processing"


def test_note_expiry_and_counts(db):
    now = db.document(job.CONTROL).get().read_time
    for name, minutes in [("ready", 11), ("young", 9)]:
        db.document(f"{job.NOTES}/{name}").set(dict(attempt="old", sent=now - timedelta(minutes=minutes)))
    db.document("account_deletions/ready").set(dict(wipe_status="pending_deletion"))
    index = Index(db)
    result = job.Run(db, index).run()
    assert result["notes"] == 2 and result["ready"] == result["too_young"] == 1
    assert not index.calls
    db.document("account_deletions/ready").delete()
    db.document(f"{job.NOTES}/young").update(dict(sent=PAST))
    result = job.Run(db, index).run()
    assert result["notes"] == result["ready"] == result["too_young"] == 0


def test_final_inventory_after_work_deadline(db, fast_clock):
    seed(db)
    fast_clock.now = time.monotonic()
    index = Index(db)
    run = job.Run(db, index)
    deadline = run.deadline
    fast_clock.sleep = lambda delay: setattr(fast_clock, "now", deadline)
    result = run.run(True)
    assert result["time"] == result["notes"] == result["too_young"] == 1
    assert index.calls == ["send"] and run.deadline == deadline


def test_late_provider_cannot_start_inventory(db, fast_clock):
    seed(db)
    fast_clock.now = time.monotonic()
    index = Index(db)
    index.hook = lambda action: setattr(fast_clock, "now", fast_clock.now + 1320)
    result = job.Run(db, index).run(True)
    assert result["slow_provider"] == result["notes_unknown"] == result["release_failed"] == 1
    assert index.calls == ["send"] and "notes" not in result


def test_inventory_respects_midnight(db, fast_clock, monkeypatch):
    seed(db)
    fast_clock.now = time.monotonic()
    index = Index(db)
    run = job.Run(db, index)
    stamp = datetime(2026, 1, 1, 23, 59, tzinfo=timezone.utc)
    snapshot = SimpleNamespace(read_time=stamp, update_time=None, to_dict=dict)
    monkeypatch.setattr(run.control, "get", lambda **kw: snapshot)
    fast_clock.sleep = lambda delay: setattr(fast_clock, "now", fast_clock.now + 45)
    result = run.run(True)
    assert result["time"] == result["notes_unknown"] == 1
    assert index.calls == ["send"] and "notes" not in result


def test_failed_count_reservation(db):
    run = job.Run(db, preview=True)
    run.discovering = True

    def lost_reply(limit):
        raise ConnectionError

    with pytest.raises(ConnectionError):
        run.count(SimpleNamespace(limit=lost_reply))
    assert 0 < run.stats["reads"] <= 1000


def test_discovery_deadline(db, fast_clock):
    for uid in "ab":
        seed(db, uid)
    fast_clock.now = time.monotonic()

    class Slow(job.Run):
        def count(self, query):
            size = super().count(query)
            if self.discovering:
                fast_clock.now += 480
            return size

    index = Index(db)
    result = Slow(db, index).run(True, sample=2)
    assert result["partial"] == result["discovery_time"] == result["success"] == 1
    assert set(index.entries) == {"a"} and result["waiting_usd"] > 0


@pytest.mark.parametrize("method", ["page", "count"])
@pytest.mark.parametrize("failures", [1, 2])
def test_retry_discovery(db, monkeypatch, method, failures):
    for uid in "ab":
        seed(db, uid)
    run = job.Run(db, Index(db))
    original = getattr(run, method)
    calls = []

    def fail(*args):
        if run.discovering:
            calls.append(1)
            if 1 < len(calls) <= 1 + failures:
                run.charge()
                raise ConnectionError("users/private-id/memory_items/private-text")
        return original(*args)

    monkeypatch.setattr(run, method, fail)
    result = run.run(True, sample=2)
    assert result["ConnectionError"] == failures and "private" not in str(result)
    assert result["success"] == 3 - failures and bool(result.get("partial")) == (failures == 2)
    assert len(calls) == (3 if failures == 2 or method == "count" else 4)


def test_private_failure(db, monkeypatch, capsys, caplog):
    secret = "users/private-id/memory_items/private-text"

    def fail(*args, **kwargs):
        logging.getLogger("httpx").error("oops %s", secret)
        raise RuntimeError(secret)

    class Broken(job.Run):
        def work(self, enabled, sample):
            fail()

    stats = Broken(db).run(True, sample=3)
    assert stats["RuntimeError"] == stats["partial"] == 1
    monkeypatch.setattr(_client, "get_data_plane_firestore_client", fail)
    invoke_cli(monkeypatch)
    out, err = capsys.readouterr()
    assert json.loads(out)["RuntimeError"] == 1
    assert "private" not in caplog.text + str(stats) + out + err and "Traceback" not in err


def test_stopped_sample_keeps_finished_estimates(db, monkeypatch, fast_clock):
    for uid in "abc":
        seed(db, uid)
    fast_clock.now = time.monotonic()
    monkeypatch.setattr(job.random, "shuffle", lambda values: values.reverse())
    index = Index(db)

    def provider(uid, action, values):
        fast_clock.now += 1
        if uid == "b":
            raise TimeoutError("users/private-id/memory_items/private-text")
        return index(uid, action, values)

    stats = job.Run(db, provider).run(True, sample=3)
    assert set(index.entries) == {"c"}
    assert stats["success"] == stats["partial"] == stats["provider"] == stats["represented"] == 1
    assert stats["waiting_hours"] == pytest.approx(2 / 3600) and stats["projected_hours"] == pytest.approx(6 / 3600)
    assert stats["waiting_usd"] > 0 and stats["projected_usd"] == pytest.approx(stats["waiting_usd"] * 3)
    assert stats["notes"] == stats["too_young"] == 1 and "private" not in str(stats)


def test_random_weighted_hours_and_large_limit(db, monkeypatch, fast_clock):
    sizes = [1] * 390 + [10, 20, 30, 30000, 30001, 40000, 90000]
    fast_clock.now, picks = 0, []
    monkeypatch.setattr(job.random, "choice", lambda group: group[-1])

    class Synthetic(job.Run):
        def owners(self, query, cursor=None):
            for i in range(len(sizes)):
                yield db.document(f"users/{i:03}"), i

        def count(self, query):
            return sizes[int(query.parent.id)]

        def attempt_account(self, uid, queue):
            picks.append(queue)
            fast_clock.now += 1 if queue < 390 else 2
            self.stats["success"] += 1

    result = Synthetic(db, Index(db)).run(True, sample=200000)
    assert sorted(picks) == list(range(1, 390, 2)) + [390, 391, 392, 393, 396]
    assert result["deferred"] == 2 and result["deferred_memories"] == 70001
    assert result["waiting_hours"] == pytest.approx(400 / 3600)
    assert result["accounts_per_hour"] == pytest.approx(395 * 3600 / 400)


def test_provider_pacing(db, fast_clock):
    seed(db)
    fast_clock.now = time.monotonic()
    index = Index(db)
    index.entries[UID] = {str(i): {} for i in range(201)}
    durations = iter([0, 0.125, 3, 3.25])

    def provider(uid, action, values):
        assert len(values) <= 100
        fast_clock.now += next(durations)
        return index(uid, action, values)

    result = job.Run(db, provider).run(True)
    assert fast_clock.sleeps == [0.25, 0.5, 12, 13] and result["slow_provider"] == 1
    assert index.calls == ["send", "list", "remove", "remove"] and result["notes"] == 1


def test_wipe_batch_and_confirmation(db):
    db.document(f"{job.NOTES}/gone").set(dict(sent=PAST))
    index = Index(db)
    index.entries["gone"] = {str(i): {} for i in range(201)}
    batches = []

    def provider(uid, action, values):
        if action == "remove":
            batches.append(len(values))
        return index(uid, action, values)

    result = job.Run(db, provider).run()
    assert result["removed"] == 201 and batches == [100, 100, 1] and result["notes"] == 0


def test_prefix_seek(db):
    for uid in ("a", "aa", "aaa", "ab", "b"):
        seed(db, uid)
    index = Index(db)
    result = job.Run(db, index).run(True)
    assert result["success"] == 5 and set(index.entries) == {"a", "aa", "aaa", "ab", "b"}


def test_expired_active_short_term_follows_visibility(db):
    # Expiry alone does not remove an active item while adjudication is pending.
    user = seed(db)
    user.collection("memory_items").document("mem-1").update(
        dict(tier="short_term", captured_at=PAST - timedelta(days=3), updated_at=PAST, expires_at=PAST)
    )
    index = Index(db)
    result = job.Run(db, index).run(True)
    assert result["success"] == 1 and index.entries[UID] and not result.get("cleanup_upsert")

"""Synthetic Firestore only. Run with a fresh loopback emulator and an empty HOME."""

import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore_v1 import Client

from database import legal_holds
from jobs import memory_search_refresh as job
from tests.unit.test_memory_outbox_worker import UID, _control, _event, _item
from utils.memory import canonical_memory_adapter as adapter

pytestmark = pytest.mark.skipif(
    not os.environ.get("FIRESTORE_EMULATOR_HOST", "").startswith("127.0.0.1:")
    or "GOOGLE_APPLICATION_CREDENTIALS" in os.environ,
    reason="loopback Firestore only",
)
PAST = datetime.now(timezone.utc) - timedelta(hours=1)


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
        if action == "send":
            assert all(doc["userId"] == uid for doc in values)
            docs.update({doc["id"]: doc for doc in values})
        elif action == "remove":
            for key in values:
                docs.pop(key, None)
        elif action == "purge":
            docs.clear()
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
    assert stats.get("retired") == 5, stats
    assert len(shown) == 5
    assert {row.content for row in shown} == {doc["content"] for doc in index.entries[UID].values()}
    assert len(list(user.collection("memory_outbox").stream())) == 15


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
    assert result.get("retired") == 4, result
    assert {row.id for row in outbox.stream()} == cases.keys() - {"expired", "retry", "delete"}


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
    assert job.Run(db, index, preview=True).run()["documents"] == 1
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
            if writes and "remove" in index.calls and not db.document(f"{job.NOTES}/{UID}").get().exists:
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
    assert stats["documents"] == stats["memories"]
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
    assert result["budget"] == 1 and result["success"] == 1
    assert not index.entries["gone"] and UID not in index.entries


def test_unconfirmed_purge(db):
    db.document(f"{job.NOTES}/gone").set(dict(attempt="first", sent=PAST))
    index = Index(db)

    def late(action):
        if action == "purge":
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

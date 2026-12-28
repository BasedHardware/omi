from datetime import timedelta
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import ServiceUnavailable

from database import memory_apply_store as store
from database.conversation_sources import visible_records
from jobs import memory_delivery as job
from models.memory_apply import MemoryControlState, MemoryOutboxEventType
from models.product_memory import MemoryItem
from tests.unit.test_memory_delivery import db  # noqa: F401
from tests.unit.test_memory_outbox_worker import UID, _control, _item_path, _event, _event_path
from utils.memory import atom_keyword_index as keyword


@pytest.fixture
def calls(monkeypatch):
    operations = []
    docs = SimpleNamespace(
        delete=lambda where: operations.append("delete"), upsert=lambda doc: operations.append("upsert")
    )
    monkeypatch.setattr(
        keyword,
        "_typesense_search_client",
        lambda: SimpleNamespace(collections={keyword.memories_collection_name(): SimpleNamespace(documents=docs)}),
    )
    return operations


def test_three_pages(db):
    batch = db.batch()
    batch.delete(db.document(_event_path("evt-1")))
    for i in range(70):
        key = f"b{i:03}"
        batch.set(db.document(_event_path(key)), _event(key, action="barrier", memory_id=None))
    batch.commit()
    run = job.Run(db)
    api = db._firestore_api
    for n, expected in ((32, False), (64, False), (70, True)):
        result, done = run.page(True)
        assert (result["rows"], done, result["counts"]) == (n, expected, {"barrier": n})
    assert db._firestore_api is api


def test_privacy_writer_delete(db, calls):
    ref = db.document(_item_path("mem-1"))
    item = MemoryItem.model_validate(ref.get().to_dict())
    parent = MemoryControlState.model_validate(_control())
    committed = parent.advance_head("commit_x")
    tombstone = store._privacy_tombstoned_memory_item(
        item,
        embedded_evidence=[store._privacy_tombstoned_evidence(item.evidence[0], scrub_source_identity=True)],
        now=job.now(),
        commit_id="commit_x",
        commit_sequence=committed.commit_sequence,
        account_generation=7,
    )
    ref.set(tombstone.model_dump(mode="python"))
    db.document(_event_path("evt-1")).delete()
    for event in store._privacy_delete_events(
        uid=UID,
        item=tombstone,
        parent_control=parent,
        committed_control=committed,
        operation_id="op",
        reason="user",
        now=job.now(),
    ):
        db.document(_event_path(event.event_id)).set(event.model_dump(mode="python"))
    result, _ = job.Run(db).page(True)
    assert calls == ["delete"]
    assert result["counts"] == {"delivered": 1} and result["vector_left"] == 1


@pytest.mark.parametrize("source", ["missing", "deleted", "marker", "merged", "merged_marker"])
def test_source_visibility(db, calls, source):
    ref = db.document(f"users/{UID}/conversations/src")
    if source == "missing":
        ref.delete()
    elif source == "deleted":
        ref.update(dict(deleted=True))
    elif source == "merged":
        ref.update(dict(deleted=True, sync_merged_into="other"))
        db.document(f"users/{UID}/conversations/other").set(dict(deleted=False))
    else:
        if source == "merged_marker":
            ref.update(dict(deleted=True, sync_merged_into="other"))
        db.document(f"users/{UID}/deleted_conversations/src").set(dict(legal_hold_deferred=True))
    item = MemoryItem.model_validate(db.document(_item_path("mem-1")).get().to_dict())
    if source != "deleted":
        assert bool(visible_records(UID, [item], client=db)) == (source in ("missing", "merged"))
    result, _ = job.Run(db).page(True)
    assert calls == (["delete", "upsert"] if source in ("missing", "merged") else ["delete"])
    assert result["counts"] == {"delivered": 1}


@pytest.mark.parametrize("kind", [MemoryOutboxEventType.projection_sync, MemoryOutboxEventType.vector_sync])
def test_wipe_passes_lease_check(db, monkeypatch, kind):
    from utils.memory import canonical_memory_adapter as adapter

    ref = db.document(_event_path("evt-1"))
    ref.set(
        dict(
            _event(event_type=kind),
            status="processing",
            lease_epoch=5,
            lease_owner="lost",
            lease_expires_at=job.now() - timedelta(seconds=1),
        )
    )
    db.document(f"account_deletions/{UID}").set(dict(wipe_status="wiping"))
    job.Run(db).page(True)

    class PastLeaseCheck(Exception):
        pass

    def reached(**kwargs):
        raise PastLeaseCheck

    monkeypatch.setattr(adapter, "fetch_authoritative_product_memory_items", reached)
    with pytest.raises(PastLeaseCheck):
        adapter.purge_canonical_derived_user_data(UID, db_client=db)
    row = ref.get().to_dict()
    assert row["status"] == "retryable_failure" and row["repair_required"]
    assert row["lease_epoch"] == 6 and row["lease_owner"] is None and row["lease_expires_at"] is None


def test_backwards_day():
    state = {}
    stamp = job.now()
    job.reserve(state, 32, stamp)
    with pytest.raises(job.Stop):
        job.reserve(state, 32, stamp - timedelta(days=1))


def test_outage_backs_off(db, monkeypatch):
    api = db._firestore_api
    begin = api.begin_transaction
    attempts = 0
    delays = []

    def flaky(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 2:
            raise ServiceUnavailable("busy")
        return begin(*args, **kwargs)

    monkeypatch.setattr(api, "begin_transaction", flaky)
    monkeypatch.setattr(job.time, "sleep", delays.append)
    result, done = job.Run(db).page(True)
    assert done and result["counts"] == {"failed": 1}
    assert delays == [5]


@pytest.mark.parametrize("action", ["upsert", "delete"])
def test_vector_left(db, calls, action):
    ref = db.document(_event_path("evt-1"))
    ref.set(_event(event_type=MemoryOutboxEventType.vector_sync, action=action))
    before = ref.get()
    result, _ = job.Run(db).page(True)
    assert result["rows"] == 0 and result["vector_left"] == 1
    assert not calls and ref.get().update_time == before.update_time


@pytest.mark.parametrize("setting", [None, "0", "true"])
def test_drain_requires_explicit_opt_in(db, monkeypatch, setting):
    key = "CANONICAL_MEMORY_OUTBOX_DRAIN_ENABLED"
    if setting is None:
        monkeypatch.delenv(key)
    else:
        monkeypatch.setenv(key, setting)
    with pytest.raises(job.Stop):
        job.Run(db).page(True)
    assert db.document(_event_path("evt-1")).get().to_dict()["status"] == "pending"


def test_a_lost_acknowledgement_keeps_the_entry(db, calls, monkeypatch):
    commit, lost = db._firestore_api.commit, []

    def answer_lost(request, **kwargs):
        response = commit(request=request, **kwargs)
        if not lost and any("delivered_at" in str(write) for write in request["writes"]):
            lost.append(True)
            raise ServiceUnavailable("reply lost after commit")
        return response

    monkeypatch.setattr(db._firestore_api, "commit", answer_lost)
    with pytest.raises(job.Stop):
        job.Run(db).page(True)
    row = db.document(_event_path("evt-1")).get().to_dict()
    assert lost and row["status"] == "delivered" and not row["repair_required"]
    assert calls == ["delete", "upsert"]


@pytest.mark.parametrize("row_deleted, reason", [(True, "release_failed"), (False, "slow_rpc")])
@pytest.mark.parametrize("removed", [True, False])
def test_a_slow_call_after_the_send_still_cleans_up(db, monkeypatch, row_deleted, reason, removed):
    begin, clock, calls = db._firestore_api.begin_transaction, [0], []

    def upsert(doc):
        calls.append("upsert")
        db.document(_item_path("mem-1")).delete()
        if row_deleted:
            db.document(_event_path("evt-1")).delete()

    def delete(where):
        if "upsert" in calls and not removed:
            raise ServiceUnavailable("busy")
        calls.append("delete")

    def slow_once(*args, **kwargs):
        if calls == ["delete", "upsert"] and not clock[0]:
            clock[0] = 3
        return begin(*args, **kwargs)

    docs = SimpleNamespace(delete=delete, upsert=upsert)
    collections = {keyword.memories_collection_name(): SimpleNamespace(documents=docs)}
    monkeypatch.setattr(keyword, "_typesense_search_client", lambda: SimpleNamespace(collections=collections))
    monkeypatch.setattr(db._firestore_api, "begin_transaction", slow_once)
    monkeypatch.setattr(job, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=lambda _: None))
    with pytest.raises(job.Stop) as error:
        job.Run(db).page(True)
    assert clock == [3]
    assert calls == ["delete", "upsert"] + ["delete"] * removed
    counts = {} if removed else {"unconfirmed_cleanup": 1}
    assert job.stopped(error.value) == dict(stopped=reason, page_counts=counts)

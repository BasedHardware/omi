import os
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore_v1 import Client

from jobs import memory_delivery as job
from tests.unit.test_memory_outbox_worker import UID, CONTROL_PATH, _control, _item, _item_path, _event, _event_path
from utils.memory import atom_keyword_index as keyword


def test_exact_cap_and_restart():
    state = {}
    job.reserve(state, 1, job.now())
    amount = state["total_cost"]
    state["total_cost"] = job.TOTAL - amount
    job.reserve(state, 1, job.now())
    assert state["total_cost"] == job.TOTAL
    assert state["unknown"] == state["reserved"]
    with pytest.raises(job.Stop):
        job.reserve(state, 1, job.now())


def test_projection_binds_counts():
    assert job.projection(dict(reads=100), 100)["digest"] != job.projection(dict(reads=101), 100)["digest"]


@pytest.fixture
def db(monkeypatch):
    if not os.getenv("FIRESTORE_EMULATOR_HOST", "").startswith("127.0.0.1:"):
        pytest.skip("local emulator required")
    monkeypatch.setenv("CANONICAL_MEMORY_OUTBOX_DRAIN_ENABLED", "1")
    monkeypatch.setenv("OMI_PINECONE_ENABLED", "false")
    monkeypatch.setenv("TYPESENSE_HOST", "localhost")
    monkeypatch.setenv("TYPESENSE_API_KEY", "synthetic")
    monkeypatch.setattr(job.time, "sleep", lambda _: None)
    client = Client(project="demo-" + uuid4().hex[:14], credentials=AnonymousCredentials())
    client.document(job.CONTROL).set(dict(enabled=True))
    client.document(f"users/{UID}").set(dict(data_protection_level="enhanced"))
    client.document(CONTROL_PATH).set(_control())
    client.document(_item_path("mem-1")).set(
        _item(
            evidence=[
                dict(
                    evidence_id="ev",
                    conversation_id="src",
                    source_type="conversation",
                    source_id="src",
                    source_version="v1",
                    artifact_preservation="preserved",
                )
            ]
        )
    )
    client.document(f"users/{UID}/conversations/src").set(dict(deleted=False))
    client.document(_event_path("evt-1")).set(_event())
    yield client
    client.close()


def test_restart_and_contention(db):
    run = job.Run(db)
    size, _ = run.atomic(run.begin, True)
    assert size == job.PAGE
    contender = job.Run(db)
    with pytest.raises(job.Stop, match="busy"):
        contender.atomic(contender.begin, True)
    hold = run.ref.get().to_dict()["reserved"]
    run.meter = SimpleNamespace(slow=False)
    snap = job.discover(db)[0]
    run.atomic(run.claim, snap)
    assert snap.reference.get().to_dict()["repair_required"]
    with pytest.raises(job.Stop):
        contender.atomic(contender.begin, True)
    run.ref.update(dict(until=job.now() - timedelta(seconds=1)))
    snap.reference.update(dict(lease_expires_at=job.now() - timedelta(seconds=1)))
    assert contender.atomic(contender.begin, True) is None
    contender.atomic(contender.begin, True)
    assert run.ref.get().to_dict()["unknown"] == hold


def test_newer_after_discovery(db):
    run = job.Run(db)
    run.atomic(run.begin, True)
    snap = job.discover(db)[0]
    db.document(_event_path("evt-2")).set(dict(_event("evt-2"), commit_sequence=2))
    run.meter = SimpleNamespace(slow=False)
    assert run.atomic(run.claim, snap) == "superseded"
    assert snap.reference.get().to_dict()["expires_at"] > job.now()
    assert db.document(_event_path("evt-2")).get().to_dict()["status"] == "pending"


def test_barrier_and_dry(db):
    ref = db.document(_event_path("evt-1"))
    ref.set(_event(action="barrier", memory_id=None))
    assert job.dry(db)["by_status"]["pending"]["projection_sync"] == 1
    result, _ = job.Run(db).page(True)
    assert result["counts"] == dict(barrier=1)
    assert result["confirmed"]["writes"] == 3


@pytest.mark.parametrize("change", ["source", "item", "stop", "row"])
@pytest.mark.parametrize("when", ["before_delete", "before_upsert", "during_upsert"])
def test_request_fences(db, monkeypatch, change, when):
    external = Client(project=db.project, credentials=AnonymousCredentials())
    calls = []

    def mutate():
        if change == "source":
            external.document(f"users/{UID}/deleted_conversations/src").set({"deleted": True})
        elif change == "item":
            external.document(_item_path("mem-1")).delete()
        elif change == "row":
            # The app's own delete removes the memory with its waiting rows.
            external.document(_item_path("mem-1")).delete()
            external.document(_event_path("evt-1")).delete()
        else:
            external.document(job.CONTROL).update({"enabled": False})

    class Documents:
        def delete(self, where):
            calls.append("delete")
            if when == "before_upsert":
                mutate()

        def upsert(self, doc):
            calls.append("upsert")
            if when == "during_upsert":
                mutate()

    def provider():
        if when == "before_delete":
            mutate()
        return SimpleNamespace(collections={keyword.memories_collection_name(): SimpleNamespace(documents=Documents())})

    monkeypatch.setattr(keyword, "_typesense_search_client", provider)
    try:
        if change in ("stop", "row"):
            with pytest.raises(job.Stop):
                job.Run(db).page(True)
        else:
            job.Run(db).page(True)
    finally:
        external.close()
    expected = {"before_delete": [], "before_upsert": ["delete"], "during_upsert": ["delete", "upsert"]}[when]
    if when == "during_upsert":
        expected.append("delete")
    assert calls == expected
    if change == "row":
        return
    row = db.document(_event_path("evt-1")).get().to_dict()
    assert row["status"] != "delivered" and row["repair_required"]


def test_delivery_and_expired_lease(db, monkeypatch):
    ref = db.document(_event_path("evt-1"))
    ref.update(dict(status="processing", lease_expires_at=job.now() - timedelta(seconds=1)))
    docs = SimpleNamespace(delete=lambda where: None, upsert=lambda doc: None)
    monkeypatch.setattr(
        keyword,
        "_typesense_search_client",
        lambda: SimpleNamespace(collections={keyword.memories_collection_name(): SimpleNamespace(documents=docs)}),
    )
    result, _ = job.Run(db).page(True)
    assert result["confirmed"]["requests"] == 2
    assert ref.get().to_dict()["status"] == "delivered"


def test_projection_requires_exact_approval(db):
    run = job.Run(db)
    proof = job.projection({"reads": job.FIRST}, job.FIRST)
    run.ref.update(dict(rows=job.FIRST, projection=proof, approved="old"))
    with pytest.raises(job.Stop):
        run.atomic(run.begin, False)
    run.ref.update(dict(approved=proof["digest"]))
    assert run.atomic(run.begin, False)[0] == job.PAGE


def test_overspend_cannot_be_approved(db):
    run = job.Run(db)
    proof = job.projection({"reads": job.FIRST * 100}, job.FIRST)
    run.ref.update(dict(rows=job.FIRST, projection=proof, approved=proof["digest"]))
    with pytest.raises(job.Stop):
        run.atomic(run.begin, False)


def test_existing_marker_only_deletes(db, monkeypatch):
    db.document(f"users/{UID}/deleted_conversations/src").set({"deleted": True})
    calls = []
    docs = SimpleNamespace(delete=lambda where: calls.append("delete"), upsert=lambda doc: calls.append("upsert"))
    monkeypatch.setattr(
        keyword,
        "_typesense_search_client",
        lambda: SimpleNamespace(collections={keyword.memories_collection_name(): SimpleNamespace(documents=docs)}),
    )
    result, _ = job.Run(db).page(True)
    assert calls == ["delete"]
    assert result["counts"] == {"delivered": 1}


def test_live_lease_untouched(db):
    ref = db.document(_event_path("evt-1"))
    ref.update(dict(status="processing", lease_owner="other", lease_expires_at=job.now() + job.LEASE))
    result, _ = job.Run(db).page(True)
    assert result["counts"] == {"skipped": 1}
    assert ref.get().to_dict()["lease_owner"] == "other"


def test_correction_scan_cannot_ack_partial_result(db, monkeypatch):
    db.document(_item_path("mem-1")).delete()
    batch = db.batch()
    for i in range(job.ROW_READS + 1):
        batch.set(db.document(f"users/{UID}/memory_corrections/{i}"), {"unrelated": True})
    batch.commit()
    docs = SimpleNamespace(delete=lambda where: None)
    monkeypatch.setattr(
        keyword,
        "_typesense_search_client",
        lambda: SimpleNamespace(collections={keyword.memories_collection_name(): SimpleNamespace(documents=docs)}),
    )
    result, _ = job.Run(db).page(True)
    assert result["counts"]["skipped"] == 1
    assert db.document(_event_path("evt-1")).get().to_dict()["repair_required"]


def test_account_deletion_blocks_claim(db):
    db.document(f"account_deletions/{UID}").set({"wipe_status": "pending_deletion"})
    job.Run(db).page(True)
    assert db.document(_event_path("evt-1")).get().to_dict()["status"] == "pending"


def test_failed_compensation_stays_repairable(db, monkeypatch):
    source = f"users/{UID}/deleted_conversations/src"
    external = Client(project=db.project, credentials=AnonymousCredentials())

    class Documents:
        def delete(self, where):
            if external.document(source).get().exists:
                raise RuntimeError("provider unavailable")

        def upsert(self, document):
            external.document(source).set(dict(deleted=True))

    monkeypatch.setattr(
        keyword,
        "_typesense_search_client",
        lambda: SimpleNamespace(
            collections={keyword.memories_collection_name(): SimpleNamespace(documents=Documents())}
        ),
    )
    try:
        result, _ = job.Run(db).page(True)
        assert result["counts"]["unconfirmed_cleanup"] == 1
        assert result["unknown"]["requests"] == 1
        row = db.document(_event_path("evt-1")).get().to_dict()
        assert row["status"] == "retryable_failure" and row["repair_required"]
    finally:
        external.close()


def test_sample_seals_before_continuation(db, monkeypatch):
    monkeypatch.setattr(job, "FIRST", 1)
    db.document(_event_path("evt-1")).set(_event(action="barrier", memory_id=None))
    run = job.Run(db)
    result, _ = run.page(True)
    assert result["rows"] == 1 and result["projection"]["rows"] == 1
    with pytest.raises(job.Stop):
        run.page(False)

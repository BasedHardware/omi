import json
import sys
from collections import Counter
from datetime import timedelta
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import ServiceUnavailable

from jobs import memory_delivery as job
from tests.unit.test_memory_delivery import db  # noqa: F401
from tests.unit.test_memory_delivery_recovery import calls  # noqa: F401
from tests.unit.test_memory_outbox_worker import UID, _control, _event, _event_path, _item_path
from utils.memory import atom_keyword_index as keyword
from utils.memory import canonical_memory_adapter as adapter


@pytest.mark.parametrize("key,cap", [("daily_reads", job.DAY_READS), ("daily_cost", job.DAILY)])
def test_daily_caps(key, cap):
    stamp = job.now()
    state = dict(day=stamp.date().isoformat(), daily_reads=0, daily_cost=0)
    state[key] = cap
    with pytest.raises(job.Stop, match=key):
        job.reserve(state, 1, stamp)


def test_midnight(db, monkeypatch, calls):
    late = job.now().replace(hour=23, minute=59)
    monkeypatch.setattr(job, "now", lambda: late)
    with pytest.raises(job.Stop, match="midnight"):
        job.Run(db).page(True)


def test_no_early_continuation(db, calls):
    with pytest.raises(job.Stop, match="sample_required"):
        job.Run(db).page(False)


def test_no_pinecone(db, monkeypatch, calls):
    monkeypatch.setenv("OMI_PINECONE_ENABLED", "yes")
    with pytest.raises(job.Stop, match="pinecone_enabled"):
        job.Run(db).page(True)


def test_lost_control(db):
    run = job.Run(db)
    run.atomic(run.begin, True)
    run.meter = SimpleNamespace(slow=False)
    run.ref.update(dict(owner="other"))
    with pytest.raises(job.Stop, match="lost_owner"):
        run.atomic(run.owned)


def test_slow_rpc(monkeypatch):
    clock = iter([0, 3])
    monkeypatch.setattr(job.time, "monotonic", lambda: next(clock))
    meter = job.Meter(SimpleNamespace(begin_transaction=lambda **kw: None))
    meter.begin_transaction({})
    with pytest.raises(job.Stop, match="slow_rpc"):
        meter.begin_transaction({})


@pytest.mark.parametrize("which", ["event", "item"])
def test_cross_account(db, calls, which):
    # Give the other account a valid control so the event check is independently necessary.
    if which == "event":
        db.document(_event_path("evt-1")).update(dict(uid="other"))
        db.document(job.MemoryCollections(uid="other").memory_apply_control_state).set(dict(_control(), uid="other"))
    else:
        db.document(_item_path("mem-1")).update(dict(uid="other"))
    assert job.Run(db).page(True)[0]["counts"] == {"skipped": 1}
    assert not calls


@pytest.mark.parametrize("marker", [None, "pending_deletion", "wiping", "completed"])
def test_user_document_is_not_deletion_authority(db, calls, marker):
    db.document(f"users/{UID}").delete()
    if marker:
        db.document(f"account_deletions/{UID}").set(dict(wipe_status=marker))
    old = job.now() - timedelta(days=7)
    db.document(_item_path("mem-1")).update(
        dict(tier="short_term", captured_at=old, updated_at=job.now(), expires_at=old + timedelta(days=2))
    )
    job.Run(db).page(True)
    assert calls == ([] if marker else ["delete", "upsert"])


@pytest.mark.parametrize(
    "flag", ["chat_deleted", "suppressed", "hidden", "pre_pairing_quarantined", "superseded_by", "e2ee"]
)
def test_never_send(db, calls, flag):
    if flag == "e2ee":
        db.document(f"users/{UID}").update(dict(data_protection_level="e2ee"))
    else:
        change = dict(superseded_by="other") if flag == "superseded_by" else dict(promotion={flag: True})
        db.document(_item_path("mem-1")).update(change)
    job.Run(db).page(True)
    assert calls == ["delete"]


@pytest.mark.parametrize("case", ["repair", "newer_repair", "stale", "partial"])
def test_no_false_supersession(db, calls, case):
    if case == "repair":
        db.document(_event_path("evt-1")).update(dict(repair_required=True))
    for i in range(2, 18 if case == "partial" else 3):
        key = f"evt-{i}"
        newer = dict(_event(key), commit_sequence=i, repair_required=case == "newer_repair")
        if case == "stale":
            newer.update(status="delivered", settled_reason="stale_item_revision")
        db.document(_event_path(key)).set(newer)
    result, _ = job.Run(db).page(True)
    assert "superseded" not in result["counts"]
    assert calls == ([] if case == "partial" else ["delete", "upsert"] * (1 if case == "stale" else 2))


def provider(monkeypatch, operation):
    docs = SimpleNamespace(delete=operation, upsert=operation)
    fake = SimpleNamespace(collections={keyword.memories_collection_name(): SimpleNamespace(documents=docs)})
    monkeypatch.setattr(keyword, "_typesense_search_client", lambda: fake)


def test_truncated_page_and_uncertain_charge(db, monkeypatch):
    def outage(_):
        raise RuntimeError

    provider(monkeypatch, outage)
    db.document(_event_path("z")).set(_event("z", action="barrier", memory_id=None))
    result, done = job.Run(db).page(True)
    assert done and result["unknown"]["requests"] == 1
    assert result["total_cost"] == job.cost(Counter(result["confirmed"]) + Counter(result["unknown"]))
    assert db.document(job.CONTROL).get().to_dict()["cursor"] == _event_path("evt-1")
    assert job.Run(db).page(True)[0]["counts"] == {"failed": 1, "barrier": 1}


@pytest.mark.parametrize("fault", ["interrupt", "last", "release"])
def test_crash_cannot_strand_wipe(db, monkeypatch, fault):
    run = job.Run(db)
    api = db._firestore_api
    begin = api.begin_transaction
    if fault == "last":
        run.ref.update(dict(rows=job.FIRST - 1))

    def fail_release(**kw):
        raise ServiceUnavailable("offline")

    def interrupt(_):
        if fault == "release":
            monkeypatch.setattr(api, "begin_transaction", fail_release)
            raise RuntimeError
        raise KeyboardInterrupt

    provider(monkeypatch, interrupt)
    with pytest.raises(job.Stop if fault == "release" else KeyboardInterrupt):
        run.page(True)
    monkeypatch.setattr(api, "begin_transaction", begin)
    state = run.ref.get().to_dict()
    assert state["leased"] == _event_path("evt-1") and not state.get("cursor")
    ref = db.document(state["leased"])
    assert ref.get().to_dict()["status"] == "processing"
    past = job.now() - timedelta(seconds=1)
    run.ref.update(dict(until=past, enabled=fault == "last"))
    ref.update(dict(lease_expires_at=past))
    db.document(f"account_deletions/{UID}").set(dict(wipe_status="wiping"))
    if fault == "last":
        assert job.Run(db).page(True)[0]["projection"]
    else:
        monkeypatch.setenv("CANONICAL_MEMORY_OUTBOX_DRAIN_ENABLED", "0")
        with pytest.raises(job.Stop, match="disabled"):
            job.Run(db).page(True)
    assert ref.get().to_dict()["status"] == "retryable_failure"
    assert not run.ref.get().to_dict().get("leased")

    class PassedLeaseCheck(Exception):
        pass

    def reached(**kwargs):
        raise PassedLeaseCheck

    monkeypatch.setattr(adapter, "fetch_authoritative_product_memory_items", reached)
    with pytest.raises(PassedLeaseCheck):
        adapter.purge_canonical_derived_user_data(UID, db_client=db)


def test_large_graph_delete(db, calls):
    db.document(_item_path("mem-1")).delete()
    batch = db.batch()
    for i in range(40):
        batch.set(db.document(f"users/{UID}/knowledge_nodes/{i}"), dict(memory_ids=["else"]))
    batch.commit()
    assert job.Run(db).page(True)[0]["counts"] == {"delivered": 1}
    assert calls == ["delete"]


def test_preflight_and_waiting_ceiling(db, calls, monkeypatch):
    before = db.document(job.CONTROL).get().update_time
    db.document(_event_path("v")).set(_event("v", event_type=job.MemoryOutboxEventType.vector_sync))
    db.document(_event_path("d")).set(dict(_event("d"), status="dead_letter"))
    counts = job.dry(db)
    assert counts["rows"] == 2 and counts["by_status"]["dead_letter"]["projection_sync"] == 1
    assert db.document(job.CONTROL).get().update_time == before
    monkeypatch.setattr(job, "BACKLOG", 1)
    with pytest.raises(job.Stop, match="waiting_limit"):
        job.Run(db).page(True)
    assert not calls


def test_sample_totals_and_resume(db, calls, monkeypatch, capsys):
    monkeypatch.setattr(job, "FIRST", 9)
    monkeypatch.setattr(job, "PAGE", 2)
    monkeypatch.setattr(job, "get_data_plane_firestore_client", lambda: db)
    monkeypatch.setattr(sys, "argv", ["job", "--first", "9"])
    batch = db.batch()
    batch.delete(db.document(_event_path("evt-1")))
    for uid in ("1-private", "z-private"):
        batch.set(db.document(job.MemoryCollections(uid=uid).memory_apply_control_state), dict(_control(), uid=uid))
        for i in range(6):
            for kind in ("vector_sync", "projection_sync"):
                key = f"{kind}-{i}"
                row = dict(_event(key, action="barrier", memory_id=None), uid=uid, event_type=kind)
                if uid == "1-private" and i == 0:
                    row.update(available_at=job.now() + job.LEASE)
                batch.set(db.document(f"users/{uid}/memory_outbox/{key}"), row)
    batch.commit()
    job.main()
    output = capsys.readouterr().out
    assert "private" not in output and "digest" not in output
    result = json.loads(output)
    assert result["accounts"] == 2 and result["rows"] == 9 and result["elapsed_ms"] > 0
    assert result["by_event"] == {
        "projection_sync": {"skipped": 1, "barrier": 8, "delivered": 0},
        "vector_sync": {"waiting": 12},
    }
    assert result["total_cost"] == job.cost(result["confirmed"])
    assert result["operations"]["requests"] == 0
    assert result["projection"]["backlog"] == job.BACKLOG // 2
    assert result["projection"]["projected_ms"] > result["elapsed_ms"]
    assert job.discover(db, kind="vector_sync", count=True) == 12 and not calls
    run = job.Run(db)
    with pytest.raises(job.Stop, match="approval_required"):
        run.page(False)
    run.ref.update({"approved": run.ref.get().to_dict()["projection"]["digest"]})
    assert run.page(False)[0]["rows"] == 11


def test_pending_short_term_is_not_indexable(db, calls):
    old = job.now() - timedelta(days=3)
    db.document(_item_path("mem-1")).update(
        dict(
            tier="short_term",
            processing_state="pending",
            captured_at=old,
            updated_at=job.now(),
            expires_at=old + job.LEASE,
        )
    )
    job.Run(db).page(True)
    assert calls == ["delete"]


def test_clipped_last_scan_is_never_complete():
    record = SimpleNamespace(document=SimpleNamespace(name="node"))
    meter = job.Meter(SimpleNamespace(run_query=lambda **kw: [record]))
    meter.remaining = Counter(reads=1)
    with pytest.raises(job.Deferred):
        meter.run_query(dict(structured_query=SimpleNamespace(limit=0, offset=0)))
    assert meter.clipped and meter.confirmed["reads"] == 1

import json
import sys

import pytest

from jobs import memory_delivery as job
from models.memory_apply import MemoryOutboxEventType
from tests.unit.test_memory_delivery import db  # noqa: F401
from tests.unit.test_memory_outbox_worker import _event, _event_path


def test_each_launch_reaches_the_next_expired_vector_leases(db, monkeypatch):
    monkeypatch.setattr(job, "PAGE", 1)
    refs = [db.document(_event_path(f"v{i}")) for i in range(2)]
    for ref in refs:
        lease = dict(status="processing", lease_epoch=5, lease_owner="lost", lease_expires_at=job.now() - job.LEASE)
        ref.set(dict(_event(ref.id, event_type=MemoryOutboxEventType.vector_sync), **lease))
    for released in (1, 2):
        job.Run(db).page(True)
        rows = [ref.get().to_dict() for ref in refs]
        assert [row["status"] for row in rows] == ["retryable_failure"] * released + ["processing"] * (2 - released)
        assert all(row["repair_required"] and row["lease_epoch"] == 6 for row in rows[:released])


def test_a_sample_reports_failures_of_earlier_launches(db, monkeypatch, capsys):
    monkeypatch.setattr(job, "FIRST", 1)
    monkeypatch.setattr(job, "BACKLOG", 10)
    monkeypatch.setattr(job, "get_data_plane_firestore_client", lambda: db)
    monkeypatch.setattr(sys, "argv", ["job", "--first", "1"])
    db.document(_event_path("evt-1")).set(_event(action="barrier", memory_id=None))
    db.document(job.CONTROL).update(dict(counts=dict(failed=1)))
    with pytest.raises(job.Stop, match="delivery_failed"):
        job.main()
    assert json.loads(capsys.readouterr().out)["by_event"]["projection_sync"]["failed"] == 1


def test_a_sample_sealed_after_a_crash_continues_from_the_beginning(db, monkeypatch):
    monkeypatch.setattr(job, "FIRST", 1)
    run = job.Run(db)
    run.atomic(run.begin, True)
    run.ref.update(dict(until=job.now() - job.LEASE, ranges=[dict(after="users/z/memory_outbox/z", before=None)]))
    result, done = job.Run(db).page(True)
    assert done and result["projection"]["rows"] == 1
    assert run.ref.get().to_dict()["ranges"] is None

"""Exercise review resolution before historical import and through the correction audit."""

from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from database import review_queue
from utils.memory import canonical_memory_adapter, memory_service


@pytest.fixture
def pending(monkeypatch):
    item = {
        "review_id": "review",
        "fact_id": "new",
        "candidate": {"id": "new"},
        "conflict_with": ["old"],
        "status": "pending",
    }
    monkeypatch.setattr(review_queue, "get_review_conflict", lambda *_: item)
    monkeypatch.setattr(review_queue, "db", MagicMock())
    return item


@pytest.mark.parametrize("authority", [None, "canonical_memory"])
@pytest.mark.parametrize(
    "payload",
    [
        {"target_fact_id": "other", "arg_changes": {"city": "Oakland"}},
        {"target_fact_id": ["old"]},
        {"target_fact_id": ""},
        {"arg_changes": []},
        {"arg_changes": {str(i): i for i in range(17)}},
        {"arg_changes": {"city": "é" * 1025}},
        {"arg_changes": {"x" * 2049: True}},
        {"arg_changes": {"city": [{"to": ["Oakland"]}]}},
        {"arg_changes": {"a": ["x" * 2048] * 4}},
        {"extra": ["x" * 2048] * 16},
        {"extra": float("inf")},
    ],
)
def test_invalid_correction_stops_before_mutations(monkeypatch, pending, authority, payload):
    pending["authority"] = authority
    writes = MagicMock()
    monkeypatch.setattr(review_queue, "resolution_mutations", writes)
    monkeypatch.setattr(review_queue, "_append_canonical_resolution_commit", writes)
    monkeypatch.setattr(review_queue, "append_resolution_commit", writes)
    with pytest.raises(HTTPException) as error:
        review_queue.resolve_review_conflict("uid", "review", "correct", correction=payload)
    assert error.value.status_code == 400
    writes.assert_not_called()
    assert not review_queue.db.mock_calls


@pytest.mark.parametrize("target,historical", [(None, False), ("new", True), ("old", False), ("old", True)])
def test_linked_correction_and_audit(monkeypatch, pending, target, historical):
    read = MagicMock(return_value=None if historical else object())
    materialize = MagicMock()
    refine = MagicMock()
    monkeypatch.setattr(memory_service, "read_canonical_memory_item", read)
    monkeypatch.setattr(memory_service, "memory_item_to_memorydb", MagicMock(return_value=MagicMock(is_locked=False)))
    monkeypatch.setattr(memory_service.MemoryService, "_materialize_legacy", materialize)
    monkeypatch.setattr(canonical_memory_adapter, "refine_canonical_memory", refine)
    payload = {"arg_changes": {"city": {"to": "Oakland"}}}
    if target:
        payload["target_fact_id"] = target
    result = review_queue.resolve_review_conflict("uid", "review", "correct", correction=payload)
    expected = target or "new"
    if historical:
        materialize.assert_called_once_with("uid", expected)
    else:
        materialize.assert_not_called()
    assert refine.call_args.args == ("uid", expected, payload["arg_changes"])
    resolution = refine.call_args.kwargs["review_resolution"]
    assert resolution.mutation_target_memory_id == expected
    assert resolution.correction_record == result["correction"]
    assert result["correction"]["final_correction"] == payload
    payload["arg_changes"].clear()
    assert result["correction"]["final_correction"]["arg_changes"] == {"city": {"to": "Oakland"}}


def test_canonical_review_keeps_source_authority(monkeypatch, pending):
    pending["authority"] = "canonical_memory"
    commit = MagicMock(return_value={})
    monkeypatch.setattr(canonical_memory_adapter, "resolve_canonical_memory_review", commit)
    payload = {"target_fact_id": "old", "memory_text": "a" * 2048, "arg_changes": {str(i): i for i in range(16)}}
    with pytest.raises(HTTPException) as error:
        review_queue.resolve_review_conflict("uid", "review", "correct", correction=payload)
    assert error.value.status_code == 400
    commit.assert_not_called()
    payload["target_fact_id"] = "new"
    review_queue.resolve_review_conflict("uid", "review", "correct", correction=payload)
    assert commit.call_args.args == ("uid", "new")
    assert commit.call_args.kwargs["correction"] == payload

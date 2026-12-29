"""Conversation index delete decisions, outcomes and scrape coverage."""

import runpy
from itertools import product
from pathlib import Path
from unittest.mock import MagicMock

import prometheus_client
import pytest

from scripts.check_prometheus_gmp_keep import kept, profile_rules
from utils.conversations import typesense_index as index
from utils.conversations.index_delete_reason import delete_for

METRIC = "omi_conversation_typesense_delete_total"
REASONS = [
    'recording',
    'deleted',
    'duplicate',
    'quarantined',
    'encrypted',
    'missing',
    'explicit_delete',
    'merge',
    'repair',
    'unknown',
]
RESULTS = ['positive', 'zero', 'not_found', 'unknown', 'error']


def samples(counter=index.CONVERSATION_TYPESENSE_DELETE):
    return {
        (sample.labels["reason"], sample.labels["result"]): sample.value
        for sample in next(iter(counter.collect())).samples
        if sample.name == METRIC
    }


def test_initial_series(monkeypatch):
    registry = prometheus_client.CollectorRegistry()
    counter = prometheus_client.Counter
    monkeypatch.setattr(prometheus_client, "Counter", lambda *a, **kw: counter(*a, **kw, registry=registry))
    module = runpy.run_path(index.__file__)
    assert samples(module["CONVERSATION_TYPESENSE_DELETE"]) == dict.fromkeys(product(REASONS, RESULTS), 0)


@pytest.fixture
def hooks(monkeypatch):
    hooks = MagicMock()
    monkeypatch.setattr(index, "typesense_configured", lambda: True)
    monkeypatch.setattr(index, "conversation_index_writes_enabled", lambda: True)
    monkeypatch.setattr(index, "user_allows_conversation_index", hooks.policy)
    monkeypatch.setattr(index, "_fetch_index_projection", hooks.fetch)
    monkeypatch.setattr(index, "_typesense_client", hooks.client)
    monkeypatch.setattr(index, "_record_index_fallback", hooks.fallback)
    monkeypatch.setattr(index, "count_index_event", hooks.event)
    hooks.documents = hooks.client.return_value.collections.__getitem__.return_value.documents
    hooks.documents.delete.return_value = {"num_deleted": 1}
    return hooks


@pytest.mark.parametrize(
    "reason,data",
    [
        ("encrypted", None),
        ("missing", None),
        ("recording", {"recording": True, "deleted": True}),
        ("deleted", {"deleted": True, "dream_duplicate_of": "other"}),
        ("duplicate", {"dream_duplicate_of": "other", "pre_pairing_quarantined": True}),
        ("quarantined", {"pre_pairing_quarantined": True}),
    ],
)
def test_sync_decision(hooks, reason, data):
    before = samples()
    hooks.policy.return_value = reason != "encrypted"
    hooks.fetch.return_value = data
    assert index.sync_conversation_index_after_write("u", "c")
    hooks.policy.assert_called_once()
    assert hooks.fetch.call_count == int(reason != "encrypted")
    hooks.client.assert_called_once()
    hooks.documents.delete.assert_called_once_with({"filter_by": "id:=`c` && userId:=`u`"})
    assert len(hooks.documents.method_calls) == 1
    before[reason, "positive"] += 1
    assert samples() == before
    assert [call.args[0] for call in hooks.event.call_args_list] == (
        ["skipped_e2ee", "deleted"] if reason == "encrypted" else ["deleted"]
    )


@pytest.mark.parametrize("reason", ["explicit_delete", "merge", "repair"])
def test_direct_delete(hooks, reason):
    before = samples()
    assert delete_for(reason, index.delete_conversation_index_doc, "u", "c")
    assert index.delete_conversation_index_doc("u", "c")
    before[reason, "positive"] += 1
    before["unknown", "positive"] += 1
    assert samples() == before
    hooks.fetch.assert_not_called()
    hooks.policy.assert_not_called()


@pytest.mark.parametrize(
    "response,result",
    [
        ({"num_deleted": 2}, "positive"),
        ({"num_deleted": 0}, "zero"),
        (None, "unknown"),
        ([], "unknown"),
        ({}, "unknown"),
        *[({"num_deleted": value}, "unknown") for value in (None, "1", 1.0, True, False, -1)],
    ],
)
def test_response(hooks, response, result):
    before = samples()
    hooks.documents.delete.return_value = response
    assert index.delete_conversation_index_doc("u", "c", reason="repair")
    hooks.documents.delete.assert_called_once()
    hooks.event.assert_called_once_with("deleted")
    before["repair", result] += 1
    assert samples() == before


@pytest.mark.parametrize("missing", [True, False])
def test_exception(hooks, missing):
    before = samples()
    hooks.documents.delete.side_effect = (
        type("ObjectNotFound", (Exception,), {"__module__": "typesense.exceptions"})() if missing else TimeoutError()
    )
    before["unknown", "not_found" if missing else "error"] += 1

    def check_order(event):
        assert samples() == before

    hooks.event.side_effect = check_order
    assert index.delete_conversation_index_doc("u", "c", record_retry=False, reason="other") is missing
    hooks.event.assert_called_once_with("deleted" if missing else "error")
    assert samples() == before


def test_closed_labels():
    before = samples()
    index.count_delete("unexpected", "unexpected")
    before["unknown", "unknown"] += 1
    assert samples() == before


@pytest.mark.parametrize("profile", ["sidecar", "backend_integration", "backend_sync", "sync"])
def test_cloud_run_profiles(profile):
    config = Path(__file__).resolve().parents[2] / "deploy" / f"cloud_run_gmp_{profile}.yaml"
    rules = profile_rules(config.read_text())
    assert rules and kept(rules, METRIC)


def test_retry_uses_last_projection(hooks, monkeypatch):
    before = samples()
    hooks.fetch.side_effect = [{"id": "c"}, {"deleted": True}]
    monkeypatch.setattr(index, "_upsert_index_entry", hooks.upsert)
    index.repair_conversation_index("u", "c")
    assert hooks.fetch.call_count == hooks.policy.call_count == 2
    hooks.upsert.assert_called_once()
    hooks.documents.delete.assert_called_once()
    before["deleted", "positive"] += 1
    assert samples() == before


def test_assignment_deletes_donor_once(hooks, monkeypatch):
    from database import conversations

    monkeypatch.setattr(conversations, "invalidate_people_stats_cache", hooks.invalidate)
    before = samples()
    conversations.index_sync_assignment("u", ["c"], ["c", "c"])
    hooks.fetch.assert_not_called()
    hooks.documents.delete.assert_called_once()
    before["merge", "positive"] += 1
    assert samples() == before

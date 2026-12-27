"""KG pruning against real local Firestore queries, transactions, and deletes."""

from __future__ import annotations

import os
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore_v1 import Client

from database import knowledge_graph as kg

pytestmark = pytest.mark.integration


@pytest.fixture
def graph():
    host = os.getenv("FIRESTORE_EMULATOR_HOST", "")
    if not host.startswith(("127.0.0.1:", "localhost:")):
        pytest.skip("requires a local Firestore emulator")
    db = Client(project="demo-omi-kg-prune", credentials=AnonymousCredentials())
    uid = f"kg-prune-{uuid4().hex}"
    user = db.collection("users").document(uid)
    nodes = user.collection("knowledge_nodes")
    edges = user.collection("knowledge_edges")
    marker = db.collection("account_deletions").document(uid)
    try:
        yield db, uid, nodes, edges, marker
    finally:
        # Only this test's synthetic namespace is removed.
        for collection in (nodes, edges):
            for snapshot in collection.stream():
                snapshot.reference.delete()
        marker.delete()
        db.close()


def _before_candidate_transaction(monkeypatch, candidate, callback):
    """Interleave after real discovery, before the real transaction begins."""
    original = kg.run_transactional
    called = []

    def run(client, operation, *args, **kwargs):
        if not called and args[2].path == candidate.path:
            called.append(True)
            callback()
        return original(client, operation, *args, **kwargs)

    monkeypatch.setattr(kg, "run_transactional", run)
    return called


@pytest.mark.parametrize("indexed", [True, False])
def test_prune_deletes_empty_node_and_orphans_preserving_other_citations(graph, monkeypatch, indexed):
    db, uid, nodes, edges, _ = graph
    monkeypatch.setenv("FSR_KG_CITATION_INDEX", "on" if indexed else "off")
    nodes.document("removed").set({"memory_ids": ["old"]})
    nodes.document("partial").set({"memory_ids": ["old", "keep"], "label": "Keep label"})
    nodes.document("unrelated").set({"memory_ids": ["keep"]})
    for edge, source, citations in (
        ("incident", "removed", ["keep"]),
        ("orphan", "missing", ["keep"]),
        ("survives", "partial", ["old", "keep"]),
        ("empty", "partial", ["old"]),
    ):
        edges.document(edge).set({"source_id": source, "target_id": "unrelated", "memory_ids": citations})

    assert kg.prune_memory_citations_from_kg(uid, ["old"], db_client=db) == 6
    assert not nodes.document("removed").get().exists
    assert nodes.document("partial").get().to_dict()["memory_ids"] == ["keep"]
    assert nodes.document("partial").get().to_dict()["label"] == "Keep label"
    assert nodes.document("unrelated").get().to_dict() == {"memory_ids": ["keep"]}
    assert {row.id for row in edges.stream()} == {"survives"}
    assert edges.document("survives").get().to_dict()["memory_ids"] == ["keep"]


@pytest.mark.parametrize("kind", ["node", "edge"])
@pytest.mark.parametrize("change", ["delete", "edit"])
def test_prune_rechecks_discovered_row_before_delete_or_update(graph, monkeypatch, kind, change):
    db, uid, nodes, edges, _ = graph
    nodes.document("source").set({"memory_ids": ["keep"]})
    nodes.document("target").set({"memory_ids": ["keep"]})
    candidate = (nodes if kind == "node" else edges).document("candidate")
    original = {"memory_ids": ["old", "keep"], "label": "Original"}
    if kind == "edge":
        original.update(source_id="source", target_id="target")
    candidate.set(original)

    def change_row():
        if change == "delete":
            candidate.delete()
        else:
            candidate.update({"label": "New label", "memory_ids": ["old", "keep", "new"]})

    called = _before_candidate_transaction(monkeypatch, candidate, change_row)
    assert kg.prune_memory_citations_from_kg(uid, ["old"], db_client=db) == (0 if change == "delete" else 1)
    assert called == [True]
    current = candidate.get()
    if change == "delete":
        assert not current.exists
    else:
        assert current.to_dict()["label"] == "New label"
        assert current.to_dict()["memory_ids"] == ["keep", "new"]


@pytest.mark.parametrize("kind", ["node", "edge"])
@pytest.mark.parametrize("status", ["pending_deletion", "running", "completed"])
def test_account_deletion_after_discovery_fences_pruning(graph, monkeypatch, kind, status):
    db, uid, nodes, edges, marker = graph
    nodes.document("source").set({"memory_ids": ["keep"]})
    nodes.document("target").set({"memory_ids": ["keep"]})
    candidate = (nodes if kind == "node" else edges).document("candidate")
    original = {"memory_ids": ["old", "keep"]}
    if kind == "edge":
        original.update(source_id="source", target_id="target")
    candidate.set(original)

    def deletion_begins():
        batch = db.batch()
        batch.set(marker, {"wipe_status": status})
        if status == "completed":
            batch.delete(candidate)
        batch.commit()

    called = _before_candidate_transaction(monkeypatch, candidate, deletion_begins)
    assert kg.prune_memory_citations_from_kg(uid, ["old"], db_client=db) == 0
    assert called == [True]
    assert candidate.get().to_dict() == (None if status == "completed" else original)
    assert marker.get().to_dict() == {"wipe_status": status}


def test_prune_preserves_edge_relinked_after_orphan_discovery(graph, monkeypatch):
    db, uid, nodes, edges, _ = graph
    for node in ("source", "target"):
        nodes.document(node).set({"memory_ids": ["keep"]})
    edge = edges.document("candidate")
    edge.set({"source_id": "missing", "target_id": "target", "memory_ids": ["keep"]})
    called = _before_candidate_transaction(monkeypatch, edge, lambda: edge.update({"source_id": "source"}))
    assert kg.prune_memory_citations_from_kg(uid, ["old"], db_client=db) == 0
    assert called == [True]
    assert edge.get().to_dict() == {"source_id": "source", "target_id": "target", "memory_ids": ["keep"]}

"""A blank stored graph argument must not break or distort the account graph read."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional

from database import knowledge_graph as kg_db
from models.memory_promotion import (
    MemoryGraphAssertion,
    PromotionGraphPlan,
    build_memory_graph_assertion,
    canonical_graph_entity_id,
)

UID = "uid-blank-argument-read"
NOW = datetime(2026, 7, 27, 12, 0, tzinfo=timezone.utc)


def _assertion(
    memory_id: str, subject_entity_id: str, predicate: str, arguments: Dict[str, Any]
) -> MemoryGraphAssertion:
    graph_plan = PromotionGraphPlan(
        subject_entity_id=subject_entity_id,
        predicate=predicate,
        arguments=arguments,
    )
    return build_memory_graph_assertion(
        uid=UID,
        memory_id=memory_id,
        item_revision=1,
        content_hash=f"hash-{memory_id}",
        evidence_ids=[f"ev-{memory_id}"],
        graph_plan=graph_plan,
        commit_id=f"commit-{memory_id}",
        commit_sequence=1 if memory_id == "mem-blank" else 2,
        created_at=NOW,
    )


def test_blank_argument_creates_no_entity_and_keeps_the_account_graph_readable():
    """GET /v1/knowledge-graph merges every active assertion or the account has no graph."""
    blank = _assertion("mem-blank", "user", "resides_in", {"location": "   ", "team": "Roma"})
    healthy = _assertion("mem-healthy", "user", "works_on", {"project": "Omi Glass"})

    graph: Optional[Dict[str, Any]] = None
    try:
        graph = kg_db.merge_knowledge_graph_records({"nodes": [], "edges": []}, [blank, healthy])
    except ValueError:
        # main: the blank scalar reaches canonical_graph_entity_id and the whole
        # account read fails; keep going so the user-visible outcome is asserted.
        pass

    assert graph is not None, "the account knowledge graph read must not fail for one blank argument"

    roma_id = canonical_graph_entity_id("Roma")
    project_id = canonical_graph_entity_id("Omi Glass")
    assert {node["id"] for node in graph["nodes"]} == {"user", roma_id, project_id}
    labels = {node["id"]: node["label"] for node in graph["nodes"]}
    assert sorted(labels.values()) == ["Omi Glass", "Roma", "user"]
    assert {(edge["source_id"], edge["target_id"], edge["label"]) for edge in graph["edges"]} == {
        ("user", roma_id, "resides_in:team"),
        ("user", project_id, "works_on"),
    }
    roma_node = next(node for node in graph["nodes"] if node["id"] == roma_id)
    project_node = next(node for node in graph["nodes"] if node["id"] == project_id)
    assert roma_node["memory_ids"] == ["mem-blank"]
    assert project_node["memory_ids"] == ["mem-healthy"]

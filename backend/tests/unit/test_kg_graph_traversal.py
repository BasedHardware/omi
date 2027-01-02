"""Chat graph traversal refuses to hydrate an unbounded set of edge citations."""

from __future__ import annotations

import pytest

from utils.memory import kg_graph_traversal


def _graph(citations: int):
    return {
        "nodes": [{"id": "n-alice", "label": "Alice"}, {"id": "n-omi", "label": "Omi"}],
        "edges": [
            {
                "id": "e-alice-omi",
                "source_id": "n-alice",
                "target_id": "n-omi",
                "label": "works_at",
                "memory_ids": [f"mem-{index}" for index in range(citations)],
            }
        ],
    }


@pytest.fixture
def fetches(monkeypatch):
    calls: list[list[str]] = []

    def fake_fetch(uid, memory_ids, *, db_client):
        calls.append(list(memory_ids))
        return []

    monkeypatch.setattr(kg_graph_traversal, "fetch_authoritative_product_memory_items_by_ids", fake_fetch)
    monkeypatch.setattr(kg_graph_traversal, "visible_citations", lambda uid, items, *, client: {})
    return calls


def test_over_budget_citations_are_never_fetched(fetches):
    result = kg_graph_traversal.traverse_knowledge_graph("uid", "Alice", graph=_graph(501), db_client=object())

    assert result.skipped_reason == "citation_budget"
    assert fetches == []
    assert "unavailable" in kg_graph_traversal.format_traversal_result(result)


def test_in_budget_citations_are_fetched_in_one_batch(fetches):
    result = kg_graph_traversal.traverse_knowledge_graph("uid", "Alice", graph=_graph(2), db_client=object())

    assert result.skipped_reason is None
    assert fetches == [["mem-0", "mem-1"]] or fetches == [["mem-1", "mem-0"]]

"""One canonical graph page reads a bounded number of memories, however few are visible."""

from __future__ import annotations

from tests.unit.test_knowledge_graph_canonical_pagination import UID, _assertion_and_item, _fake_db_for
from utils.memory import canonical_graph as kg


def test_page_of_ineligible_memories_stops_at_the_scan_cap(monkeypatch):
    monkeypatch.setenv("MEMORY_V3_CURSOR_SECRET", "canonical-graph-test-secret")
    rows = [_assertion_and_item(f"mem-{index:03d}", index + 1) for index in range(100)]
    for item, _ in rows:
        item._payload["source_state"] = "missing"
    db = _fake_db_for(rows)

    page = kg.get_canonical_knowledge_graph(UID, db_client=db, limit=1)

    assert page.nodes == [] and page.catalog_nodes == []
    assert page.has_more is True and page.next_cursor
    # 20 memories in windows of two, then the one-row has_more probe.
    assert db.query_limits == [2] * 10 + [1]

    following = kg.get_canonical_knowledge_graph(UID, db_client=db, limit=1, cursor=page.next_cursor)

    assert db.query_snapshot_ids[11][0] == "mem-079"
    assert following.next_cursor != page.next_cursor

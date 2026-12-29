"""WS-N bounded read-only knowledge-graph traversal."""

from __future__ import annotations

import os
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock, patch

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[2]

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)

_db_client_mod = types.ModuleType("database._client")
_db_client_mod.db = MagicMock()


def _document_id_from_seed(seed: str) -> str:
    import hashlib
    import uuid

    seed_hash = hashlib.sha256(seed.encode("utf-8")).digest()
    return str(uuid.UUID(bytes=seed_hash[:16], version=4))


_db_client_mod.document_id_from_seed = _document_id_from_seed

from tests.unit.memory_import_isolation import (
    ensure_utils_memory_packages_importable,
    install_database_client_stub,
    install_ws_n_heavy_import_stubs,
    restore_sys_modules,
    snapshot_sys_modules,
)


@pytest.fixture(scope="module", autouse=True)
def _ws_n_import_isolation():
    saved = snapshot_sys_modules(["database._client"])
    install_database_client_stub()
    touched = install_ws_n_heavy_import_stubs()
    saved.update(snapshot_sys_modules(touched))
    yield
    restore_sys_modules(saved)


ensure_utils_memory_packages_importable(str(BACKEND_DIR))
from models.memory_evidence import ArtifactPreservationState, MemoryEvidence, SourceState
from models.product_memory import MemoryItemStatus, MemoryTier, ProcessingState, MemoryItem
from utils.memory import kg_chat_access
from utils.memory.kg_graph_traversal import (
    MAX_EDGES_PER_NODE,
    MAX_TRAVERSAL_HOPS,
    MAX_TRIPLES,
    TraversalResult,
    format_traversal_result,
    traverse_knowledge_graph,
    user_allows_kg_traversal,
)
from utils.memory.memory_system import MemorySystem

CANONICAL_UID = "uid-canonical-ws-n"
LEGACY_UID = "uid-legacy-ws-n"
NOW = datetime(2026, 6, 23, tzinfo=timezone.utc)


def _evidence() -> MemoryEvidence:
    return MemoryEvidence(
        evidence_id="ev_ws_n",
        source_id="conv-1",
        source_type="conversation",
        source_version="v1",
        conversation_id="conv-1",
        artifact_preservation=ArtifactPreservationState.preserved,
    )


def _long_term_item(memory_id: str, content: str) -> MemoryItem:
    now = datetime(2026, 6, 1, tzinfo=timezone.utc)
    return MemoryItem(
        memory_id=memory_id,
        uid=CANONICAL_UID,
        version=1,
        account_generation=0,
        tier=MemoryTier.long_term,
        status=MemoryItemStatus.active,
        processing_state=ProcessingState.processed,
        content=content,
        evidence=[_evidence()],
        source_state=SourceState.active,
        sensitivity_labels=[],
        visibility="private",
        user_asserted=False,
        captured_at=now,
        updated_at=now,
        expires_at=None,
        ledger_commit_id="commit_ws_n",
        ledger_sequence=1,
    )


def _sample_graph():
    return {
        "nodes": [
            {"id": "n-alice", "label": "Alice", "aliases": [], "node_type": "person"},
            {"id": "n-omi", "label": "Omi", "aliases": [], "node_type": "organization"},
            {"id": "n-seattle", "label": "Seattle", "aliases": [], "node_type": "place"},
            {"id": "n-bob", "label": "Bob", "aliases": [], "node_type": "person"},
        ],
        "edges": [
            {
                "id": "e-alice-omi",
                "source_id": "n-alice",
                "target_id": "n-omi",
                "label": "works_at",
                "memory_ids": ["mem-alice-omi"],
            },
            {
                "id": "e-omi-seattle",
                "source_id": "n-omi",
                "target_id": "n-seattle",
                "label": "located_in",
                "memory_ids": ["mem-omi-seattle"],
            },
            {
                "id": "e-bob-alice",
                "source_id": "n-bob",
                "target_id": "n-alice",
                "label": "knows",
                "memory_ids": ["mem-bob-alice"],
            },
            {
                "id": "e-alice-far",
                "source_id": "n-alice",
                "target_id": "n-bob",
                "label": "knows",
                "memory_ids": ["mem-hop3-only"],
            },
        ],
    }


def _canonical_items():
    return [
        _long_term_item("mem-alice-omi", "Alice works at Omi."),
        _long_term_item("mem-omi-seattle", "Omi is located in Seattle."),
        _long_term_item("mem-bob-alice", "Bob knows Alice."),
        _long_term_item("mem-hop3-only", "Alice knows Bob."),
    ]


@pytest.fixture
def canonical_graph_context():
    graph = _sample_graph()
    items = _canonical_items()
    with (
        patch(
            "utils.memory.kg_graph_traversal.resolve_memory_system",
            return_value=MemorySystem.CANONICAL,
        ),
        patch(
            "utils.memory.kg_graph_traversal.fetch_authoritative_product_memory_items_by_ids",
            return_value=items,
        ),
        patch.object(kg_chat_access, "_read_access", return_value=(0, set())),
        patch("database.knowledge_graph.get_knowledge_graph", return_value=graph),
        patch("database.knowledge_graph.upsert_knowledge_node") as upsert_node,
        patch("database.knowledge_graph.upsert_knowledge_edge") as upsert_edge,
        patch("database.knowledge_graph.delete_knowledge_graph") as delete_graph,
    ):
        yield {
            "graph": graph,
            "upsert_node": upsert_node,
            "upsert_edge": upsert_edge,
            "delete_graph": delete_graph,
        }


def test_user_allows_kg_traversal_for_every_authenticated_account(canonical_graph_context):
    assert user_allows_kg_traversal(CANONICAL_UID) is True
    assert user_allows_kg_traversal(LEGACY_UID) is True


def test_former_legacy_account_uses_the_same_traversal(canonical_graph_context):
    result = traverse_knowledge_graph(LEGACY_UID, "Alice", hops=1, graph=canonical_graph_context["graph"])
    assert result.skipped_reason is None
    assert result.triples


def test_one_hop_from_alice_returns_direct_neighbors(canonical_graph_context):
    result = traverse_knowledge_graph(CANONICAL_UID, "Alice", hops=1, graph=canonical_graph_context["graph"])
    relations = {(t.source_label, t.relation, t.target_label) for t in result.triples}
    assert ("Alice", "works_at", "Omi") in relations
    assert ("Alice", "knows", "Bob") in relations
    assert all(t.hop_distance == 1 for t in result.triples)
    assert not any(t.target_label == "Seattle" for t in result.triples)


def test_two_hop_from_alice_reaches_seattle(canonical_graph_context):
    result = traverse_knowledge_graph(CANONICAL_UID, "Alice", hops=2, graph=canonical_graph_context["graph"])
    relations = {(t.source_label, t.relation, t.target_label) for t in result.triples}
    assert ("Alice", "works_at", "Omi") in relations
    assert ("Omi", "located_in", "Seattle") in relations
    hop_distances = {t.hop_distance for t in result.triples}
    assert hop_distances <= {1, 2}


def test_user_rejected_memory_cannot_reappear_through_graph_traversal(canonical_graph_context):
    rejected_items = [
        item.model_copy(update={"promotion": {"user_review": False}}) if item.memory_id == "mem-alice-omi" else item
        for item in _canonical_items()
    ]
    with patch(
        "utils.memory.kg_graph_traversal.fetch_authoritative_product_memory_items_by_ids",
        return_value=rejected_items,
    ):
        result = traverse_knowledge_graph(
            CANONICAL_UID,
            "Alice",
            hops=1,
            graph=canonical_graph_context["graph"],
        )

    assert all("mem-alice-omi" not in triple.memory_ids for triple in result.triples)
    assert all(citation["memory_id"] != "mem-alice-omi" for citation in result.memory_citations)


def test_three_hop_request_is_capped(canonical_graph_context):
    result = traverse_knowledge_graph(CANONICAL_UID, "Alice", hops=3, graph=canonical_graph_context["graph"])
    assert result.requested_hops == 3
    assert result.effective_hops == MAX_TRAVERSAL_HOPS
    assert result.hops_capped is True
    assert all(t.hop_distance <= MAX_TRAVERSAL_HOPS for t in result.triples)


def test_read_only_never_writes_graph(canonical_graph_context):
    traverse_knowledge_graph(CANONICAL_UID, "Alice", hops=2, graph=canonical_graph_context["graph"])
    canonical_graph_context["upsert_node"].assert_not_called()
    canonical_graph_context["upsert_edge"].assert_not_called()
    canonical_graph_context["delete_graph"].assert_not_called()


def test_per_node_edge_cap_enforced(canonical_graph_context):
    graph = canonical_graph_context["graph"]
    hub_id = "n-hub"
    graph["nodes"].append({"id": hub_id, "label": "Hub", "aliases": [], "node_type": "concept"})
    for index in range(MAX_EDGES_PER_NODE + 5):
        target_id = f"n-spoke-{index}"
        graph["nodes"].append({"id": target_id, "label": f"Spoke{index}", "aliases": [], "node_type": "concept"})
        graph["edges"].append(
            {
                "id": f"e-hub-{index}",
                "source_id": hub_id,
                "target_id": target_id,
                "label": "links",
                "memory_ids": ["mem-alice-omi"],
            }
        )

    result = traverse_knowledge_graph(CANONICAL_UID, "Hub", hops=1, graph=graph)
    assert len(result.triples) == MAX_EDGES_PER_NODE


def test_global_triple_cap_enforced(canonical_graph_context):
    graph = canonical_graph_context["graph"]
    hub_id = "n-hub"
    graph["nodes"].append({"id": hub_id, "label": "Hub", "aliases": [], "node_type": "concept"})
    for index in range(MAX_TRIPLES + 5):
        target_id = f"n-spoke-{index}"
        graph["nodes"].append({"id": target_id, "label": f"Spoke{index}", "aliases": [], "node_type": "concept"})
        graph["edges"].append(
            {
                "id": f"e-hub-{index}",
                "source_id": hub_id,
                "target_id": target_id,
                "label": "links",
                "memory_ids": ["mem-alice-omi"],
            }
        )

    with patch("utils.memory.kg_graph_traversal.MAX_EDGES_PER_NODE", MAX_TRIPLES + 10):
        result = traverse_knowledge_graph(CANONICAL_UID, "Hub", hops=1, graph=graph)
    assert len(result.triples) == MAX_TRIPLES


def test_memory_citations_include_long_term_content(canonical_graph_context):
    result = traverse_knowledge_graph(CANONICAL_UID, "Alice", hops=1, graph=canonical_graph_context["graph"])
    cited = {row["memory_id"]: row["content"] for row in result.memory_citations}
    assert cited["mem-alice-omi"] == "Alice works at Omi."


def test_traverse_knowledge_graph_tool_registered_in_core_tools():
    agentic_source = (BACKEND_DIR / "utils" / "retrieval" / "agentic.py").read_text(encoding="utf-8")
    assert "traverse_knowledge_graph_tool" in agentic_source
    tools_init = (BACKEND_DIR / "utils" / "retrieval" / "tools" / "__init__.py").read_text(encoding="utf-8")
    assert "traverse_knowledge_graph_tool" in tools_init


def test_empty_formatted_message(canonical_graph_context):
    result = TraversalResult(
        entity_query="Alice",
        requested_hops=1,
        effective_hops=1,
        hops_capped=False,
    )
    output = format_traversal_result(result)
    assert "no knowledge-graph entities matched" in output.lower()


def test_canonical_formatted_neighbors(canonical_graph_context):
    result = traverse_knowledge_graph(CANONICAL_UID, "Alice", hops=2, graph=canonical_graph_context["graph"])
    output = format_traversal_result(result)
    assert "works_at" in output
    assert "located_in" in output
    assert "Seattle" in output


def test_traversal_reads_only_graph_references_and_returned_citations() -> None:
    """A 1.5k-item corpus must never be enumerated for a four-reference graph.

    18k items reproduced the prod-scale scan but blew test.sh's 0.30s per-test
    timing guard (0.33s); the scan-vs-by-ID-read property holds at 1.5k.
    """
    items = {item.memory_id: item for item in _canonical_items()}
    items.update({f"unrelated-{i}": _long_term_item(f"unrelated-{i}", "Unrelated") for i in range(1_500)})
    items["mem-bob-alice"] = items["mem-bob-alice"].model_copy(update={"promotion": {"user_review": False}})
    db = MagicMock()
    db.collection.side_effect = AssertionError("Traversal must not scan memory_items")
    db.document.side_effect = lambda path: path

    def get_all(refs: list[str]) -> list[MagicMock]:
        snapshots: list[MagicMock] = []
        for ref in refs:
            memory_id = ref.rsplit("/", 1)[-1]
            item = items.get(memory_id)
            snapshot = MagicMock(id=memory_id, exists=item is not None)
            snapshot.to_dict.return_value = item.model_dump(mode="python") if item else {}
            snapshots.append(snapshot)
        return snapshots

    db.get_all.side_effect = get_all
    with patch.object(kg_chat_access, "_read_access", return_value=(0, set())) as access:
        result = traverse_knowledge_graph(CANONICAL_UID, "Alice", hops=1, graph=_sample_graph(), db_client=db)
    access.assert_called_once_with(CANONICAL_UID, ["conv-1"], db)
    assert [triple.memory_ids for triple in result.triples] == [("mem-alice-omi",), ("mem-hop3-only",)]
    assert result.memory_citations == [
        {"memory_id": "mem-alice-omi", "content": "Alice works at Omi."},
        {"memory_id": "mem-hop3-only", "content": "Alice knows Bob."},
    ]
    requested = [[ref.rsplit("/", 1)[-1] for ref in call.args[0]] for call in db.get_all.call_args_list]
    assert set(requested[0]) == set(item.memory_id for item in _canonical_items())
    assert requested[1] == ["mem-alice-omi", "mem-hop3-only"]
    assert sum(map(len, requested)) == 6
    db.collection.assert_not_called()


def test_graph_reference_batches_preserve_every_id_beyond_500() -> None:
    from utils.memory.kg_graph_traversal import _graph_memory_items

    # 550 IDs: two batches (500 + 50), still exercising batch-boundary
    # preservation and duplicate elimination. A larger corpus (1,201) blew
    # test.sh's 0.30s per-test timing guard on pydantic model construction.
    ids = [f"memory-{i}" for i in range(550)]
    items = {memory_id: _long_term_item(memory_id, memory_id) for memory_id in ids}
    db = MagicMock()
    # Exercise the real owner/document-checked batch seam, not a mocked reader.
    db.document.side_effect = lambda path: path

    def get_all(refs: list[str]) -> list[MagicMock]:
        assert 1 <= len(refs) <= 500
        snapshots: list[MagicMock] = []
        for ref in refs:
            memory_id = ref.rsplit("/", 1)[-1]
            snapshot = MagicMock(id=memory_id, exists=True)
            snapshot.to_dict.return_value = items[memory_id].model_dump(mode="python")
            snapshots.append(snapshot)
        return snapshots

    db.get_all.side_effect = get_all
    result = _graph_memory_items(CANONICAL_UID, ids + ids[:10], db_client=db)
    assert [item.memory_id for item in result] == ids
    assert [len(call.args[0]) for call in db.get_all.call_args_list] == [500, 50]
    db.collection.assert_not_called()


def test_unmatched_graph_seed_does_not_read_memories() -> None:
    db = MagicMock()
    result = traverse_knowledge_graph(CANONICAL_UID, "unknown", graph=_sample_graph(), db_client=db)
    assert result.seed_node_ids == []
    db.get_all.assert_not_called()
    db.collection.assert_not_called()


def _chat_access_db(items, *, deleted=(), generation=0, fail=False):
    db = MagicMock()
    db.document.side_effect = lambda path: path
    rows = {item.memory_id: item for item in items}

    def snapshots(refs, **kwargs):
        docs = []
        for path in reversed(refs):
            key = path.split("/")[-1]
            if "/memory_items/" in path:
                row = rows[key].model_dump()
            elif "/memory_state/" in path:
                if fail:
                    raise TimeoutError("test-only private error")
                row = dict(
                    schema_version=1,
                    source="memory_state_head",
                    uid=CANONICAL_UID,
                    account_generation=generation,
                    head_commit_id="commit",
                    commit_sequence=10,
                )
            else:
                row = {} if key in deleted else None
            doc = MagicMock(id=key, exists=row is not None)
            doc.reference.path = path
            doc.to_dict.return_value = row
            docs.append(doc)
        return docs

    db.get_all.side_effect = snapshots
    return db


def _with_sources(mid, *source_ids):
    item = _long_term_item(mid, "Test citation")
    item.evidence = [
        _evidence().model_copy(update={"conversation_id": cid, "source_id": cid}) for cid in source_ids
    ] or [
        _evidence().model_copy(
            update={"source_type": "explicit_user_correction", "source_id": mid, "conversation_id": None}
        )
    ]
    return item


def _traverse(items, **options):
    db = _chat_access_db(items, **options)
    graph = _sample_graph()
    graph["edges"] = [{**graph["edges"][0], "memory_ids": [item.memory_id for item in items]}]
    return traverse_knowledge_graph(CANONICAL_UID, "Alice", graph=graph, db_client=db), db


def test_drop_either_deleted_source_but_keep_explicitly_detached_and_current():
    items = [_with_sources("shared", "head", "removed"), _with_sources("detached"), _with_sources("live", "head")]
    with patch.object(kg_chat_access, "_HIDDEN") as hidden:
        result, db = _traverse(items, deleted={"removed"})
    assert result.triples[0].memory_ids == ("detached", "live")
    assert [c["memory_id"] for c in result.memory_citations] == ["detached", "live"]
    hidden.labels.assert_called_once_with("deleted")
    assert len(db.get_all.call_args_list) == 3
    assert len(db.get_all.call_args.args[0]) == 3


def test_graph_hides_old_generation_even_after_detach():
    with patch.object(kg_chat_access, "_HIDDEN") as hidden:
        result, db = _traverse([_with_sources("stale")], generation=1)
    assert not result.triples and not result.nodes and not result.memory_citations
    assert not result.seed_node_ids
    assert len(db.get_all.call_args.args[0]) == 1
    hidden.labels.assert_called_once_with("generation")


def test_first_hundred_sources_are_checked_in_answer_order():
    items = [_with_sources("first", *(f"s{i}" for i in range(99))), _with_sources("boundary", "s99")]
    items.extend([_with_sources("unchecked", "s0", "s100"), _with_sources("again", "s99")])
    with patch.object(kg_chat_access, "_HIDDEN") as hidden, patch.object(kg_chat_access, "_REQUESTS") as requests:
        result, db = _traverse(items)
    assert result.triples[0].memory_ids == ("first", "boundary", "again")
    refs = db.get_all.call_args.args[0]
    assert len(refs) == 101 and refs[-1].endswith("/s99")
    assert db.get_all.call_args.kwargs["timeout"] == 0.25
    requests.labels.assert_called_once_with("101+")
    hidden.labels.assert_called_once_with("unchecked")


def test_deleted_bridge_also_disconnects_second_hop():
    graph = _sample_graph()
    graph["edges"] = graph["edges"][:2]
    db = _chat_access_db(
        [_with_sources("mem-alice-omi", "removed"), _with_sources("mem-omi-seattle", "live")], deleted={"removed"}
    )
    result = traverse_knowledge_graph(CANONICAL_UID, "Alice", hops=2, graph=graph, db_client=db)
    assert not result.triples and not result.memory_citations and not result.nodes
    assert not result.seed_node_ids
    absent = traverse_knowledge_graph(CANONICAL_UID, "Alice", hops=2, graph={"nodes": [], "edges": []}, db_client=db)
    assert format_traversal_result(result) == format_traversal_result(absent)


def test_no_graph_or_private_log_on_access_failure(caplog):
    with patch.object(kg_chat_access, "record_fallback") as fallback:
        result, _ = _traverse([_with_sources("mid", "source")], fail=True)
    assert result.skipped_reason == "access_unavailable" and not result.triples
    assert "Alice" not in format_traversal_result(result)
    assert "private error" not in caplog.text
    fallback.assert_called_once()
    assert fallback.call_args.kwargs["reason"] == "authorization_unavailable"


@pytest.mark.parametrize("change", ["missing", "duplicate", "wrong_owner"])
def test_incomplete_marker_batch_never_authorizes_an_answer(change):
    db = _chat_access_db([])
    read = db.get_all.side_effect

    def incomplete(refs, **kwargs):
        rows = read(refs, **kwargs)
        if change == "missing":
            return rows[1:]
        if change == "duplicate":
            return rows + [rows[0]]
        rows[-1].to_dict.return_value["uid"] = "other"
        return rows

    db.get_all.side_effect = incomplete
    assert kg_chat_access.visible_citations(CANONICAL_UID, [_with_sources("mid", "conv")], client=db) is None


@pytest.mark.parametrize(
    "update",
    [
        {"promotion": {"pre_pairing_quarantined": True}},
        {"promotion": {"home_hidden_reason": "pre_account_untrusted_capture"}},
        {"promotion": {"suppressed": True}},
        {"promotion": {"hidden": True}},
        {"promotion": {"chat_deleted": True}},
        {"promotion": {"is_locked": True}},
        {"visibility": "unknown"},
        {"valid_to": NOW},
    ],
)
def test_graph_requires_chat_eligibility_before_any_source_check(update):
    result, db = _traverse([_with_sources("mid", "source").model_copy(update=update)])
    assert not result.triples and not result.memory_citations
    assert db.get_all.call_count == 1


@pytest.mark.parametrize("missing", ["head", "legacy_head", "item"])
def test_unversioned_memory_still_checks_each_source(missing):
    items = [_with_sources("keep", "kept"), _with_sources("hide", "deleted")]
    db = _chat_access_db(items, deleted={"deleted"}, generation=2)
    read = db.get_all.side_effect

    def legacy(refs, **kwargs):
        rows = read(refs, **kwargs)
        if missing == "head":
            rows[-1].exists = False
        elif missing == "legacy_head":
            rows[-1].to_dict.return_value = {}
        return rows

    if missing == "item":
        items = [MemoryItem.model_validate(item.model_dump(exclude={"account_generation"})) for item in items]
    db.get_all.side_effect = legacy
    with patch.object(kg_chat_access, "_UNVERSIONED") as count, patch.object(kg_chat_access, "_LATENCY") as elapsed:
        assert kg_chat_access.visible_citations(CANONICAL_UID, items, client=db) == {"keep": items[0]}
    count.labels.assert_called_once_with("item" if missing == "item" else "head")
    elapsed.observe.assert_called_once()
    db.get_all.assert_called_once()

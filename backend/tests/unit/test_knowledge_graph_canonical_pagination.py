from __future__ import annotations

from datetime import datetime, timezone
import logging
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from database import knowledge_graph as kg_db
from database.memory_collections import MemoryCollections
from models.memory_promotion import PromotionGraphPlan, build_memory_graph_assertion
from routers import knowledge_graph as kg_router
from utils.memory import canonical_graph as kg
from utils.other.account_gate_app import register_account_gate_handlers

UID = "uid-canonical-graph"
NOW = datetime(2026, 8, 2, 12, 0, tzinfo=timezone.utc)


class _Snapshot:
    def __init__(self, doc_id: str, payload: dict, *, exists: bool = True):
        self.id = doc_id
        self._payload = dict(payload)
        self.exists = exists

    def to_dict(self):
        return dict(self._payload)


class _DocumentRef:
    def __init__(self, doc_id: str, *, collection: str | None = None):
        self.id = doc_id
        self.collection = collection


class _Query:
    def __init__(self, db: "_FakeDB", docs: list[_Snapshot]):
        self.db = db
        self.docs = docs
        self.filters = []
        self.boundary = None
        self.limit_value = None

    def where(self, *args, **kwargs):
        filt = kwargs.get("filter") or (args[0] if args else None)
        self.filters.append(filt)
        return self

    def order_by(self, *_args, **_kwargs):
        return self

    def start_after(self, boundary):
        self.boundary = boundary
        return self

    def limit(self, value: int):
        self.limit_value = value
        self.db.query_limits.append(value)
        return self

    def stream(self):
        docs = list(self.docs)
        for filt in self.filters:
            field = getattr(filt, "field_path", None)
            value = getattr(filt, "value", None)
            if field is not None:
                docs = [doc for doc in docs if doc.to_dict().get(field) == value]
        docs.sort(
            key=lambda doc: (doc.to_dict()["updated_at"], doc.to_dict()["memory_id"]),
            reverse=True,
        )
        if self.boundary is not None:
            boundary_time = self.boundary["updated_at"]
            boundary_ref = self.boundary["__name__"]
            assert isinstance(boundary_ref, _DocumentRef)
            boundary_id = boundary_ref.id
            docs = [
                doc
                for doc in docs
                if (doc.to_dict()["updated_at"], doc.to_dict()["memory_id"]) < (boundary_time, boundary_id)
            ]
        if self.limit_value is not None:
            docs = docs[: self.limit_value]
        self.db.query_snapshot_ids.append([doc.id for doc in docs])
        return iter(docs)


class _AssertionCollection:
    def document(self, memory_id: str):
        return _DocumentRef(memory_id, collection="memory_graph_assertions")


class _MemoryItemsUserCollection:
    def __init__(self, db: "_FakeDB"):
        self.db = db

    def document(self, memory_id: str):
        return _DocumentRef(memory_id, collection="memory_items")


class _UserRef:
    def __init__(self, db: "_FakeDB"):
        self.db = db

    def collection(self, name: str):
        if name == "deleted_conversations":
            return SimpleNamespace(
                document=lambda cid: _DocumentRef(cid, collection=name),
                select=lambda _: SimpleNamespace(limit=lambda n: SimpleNamespace(stream=lambda **kw: iter([object()]))),
            )
        if name == "memory_graph_assertions":
            return _AssertionCollection()
        if name == "memory_items":
            return _MemoryItemsUserCollection(self.db)
        raise AssertionError(f"unexpected collection {name!r}")


class _UsersCollection:
    def __init__(self, db: "_FakeDB"):
        self.db = db

    def document(self, uid: str):
        assert uid == UID
        return _UserRef(self.db)


class _ItemsCollection(_Query):
    def __init__(self, db: "_FakeDB"):
        super().__init__(db, db.items)

    def document(self, memory_id: str):
        return _DocumentRef(memory_id)


class _FakeDB:
    def __init__(self, items: list[_Snapshot], assertions: dict[str, dict]):
        self.items = items
        self.items_by_id = {item.id: item for item in items}
        self.assertions = assertions
        self.query_limits: list[int] = []
        self.query_snapshot_ids: list[list[str]] = []
        self.assertion_batch_sizes: list[int] = []
        self.assertion_ref_pages: list[list[str]] = []
        self.state = {
            "schema_version": 1,
            "uid": UID,
            "source": "memory_state_head",
            "account_generation": 4,
            "head_commit_id": "head-4",
            "commit_sequence": 999,
        }

    def collection(self, path: str):
        if path == "users":
            return _UsersCollection(self)
        assert path == MemoryCollections(uid=UID).memory_items
        return _ItemsCollection(self)

    def document(self, path: str):
        assert path == f"users/{UID}/memory_state/head"
        return SimpleNamespace(get=lambda: _Snapshot("head", self.state))

    def get_all(self, refs, **kwargs):
        refs = list(refs)
        if refs[0].collection == "deleted_conversations":
            return [_Snapshot(ref.id, {}, exists=ref.id == "gone") for ref in refs if ref.id != "unavailable"]
        self.assertion_batch_sizes.append(len(refs))
        assertion_refs = [
            ref
            for ref in refs
            if getattr(ref, "collection", None) == "memory_graph_assertions" and ref.id in self.assertions
        ]
        if assertion_refs and self.query_snapshot_ids:
            page_index = len(self.query_snapshot_ids) - 1
            while len(self.assertion_ref_pages) <= page_index:
                self.assertion_ref_pages.append([])
            self.assertion_ref_pages[page_index].extend(ref.id for ref in assertion_refs)
        snapshots = []
        for ref in refs:
            collection = getattr(ref, "collection", None)
            if collection == "memory_graph_assertions" and ref.id in self.assertions:
                snapshots.append(_Snapshot(ref.id, self.assertions[ref.id]))
            elif collection == "memory_items" and ref.id in self.items_by_id:
                snapshots.append(_Snapshot(ref.id, self.items_by_id[ref.id].to_dict()))
        return snapshots


def _assertion_and_item(
    memory_id: str,
    sequence: int,
    *,
    updated_at: datetime = NOW,
    sensitivity_labels: list[str] | None = None,
    status: str = "active",
    graph_ready: bool = True,
    assertion_content_hash: str | None = None,
    account_generation: int = 4,
):
    plan = PromotionGraphPlan(
        subject_entity_id=f"subject-{memory_id}",
        predicate="knows",
        arguments={"object": {"entity_id": f"object-{memory_id}"}},
    )
    content_hash = assertion_content_hash or f"hash-{memory_id}"
    evidence_id = f"evidence-{memory_id}"
    assertion = build_memory_graph_assertion(
        uid=UID,
        memory_id=memory_id,
        item_revision=1,
        content_hash=content_hash,
        evidence_ids=[evidence_id],
        graph_plan=plan,
        commit_id=f"commit-{sequence}",
        commit_sequence=max(sequence, 1),
        created_at=updated_at,
    )
    item = {
        "uid": UID,
        "memory_id": memory_id,
        "account_generation": account_generation,
        "status": status,
        "tier": "long_term",
        "processing_state": "processed",
        "source_state": "active",
        "graph_ready": graph_ready,
        "graph_assertion_id": assertion.assertion_id,
        "graph_plan_hash": assertion.graph_plan_hash,
        "item_revision": 1,
        "content_hash": content_hash,
        "ledger_commit_id": assertion.commit_id,
        "ledger_sequence": assertion.commit_sequence,
        "subject_entity_id": assertion.subject_entity_id,
        "predicate": assertion.predicate,
        "arguments": assertion.arguments,
        "evidence": [{"evidence_id": evidence_id}],
        "sensitivity_labels": sensitivity_labels or [],
        "promotion": {"user_review": True},
        "updated_at": updated_at,
    }
    return _Snapshot(memory_id, item), assertion.model_dump(mode="python")


def _fake_db_for(rows):
    items, assertions = zip(*rows) if rows else ([], [])
    return _FakeDB(list(items), {payload["memory_id"]: payload for payload in assertions})


def _page_memory_ids(page: kg.CanonicalKnowledgeGraphPage) -> set[str]:
    return {memory_id for record in [*page.nodes, *page.edges] for memory_id in record.get("memory_ids", [])}


def test_graph_checks_sources_before_catalog_and_assertions_and_pages_past_hidden_items(monkeypatch):
    monkeypatch.setenv("MEMORY_V3_CURSOR_SECRET", "canonical-graph-test-secret")
    mixed, detached, live = [_assertion_and_item(mid, 1) for mid in ("z", "b", "a")]
    for snapshot, _ in (mixed, detached, live):
        snapshot._payload["content"] = f"label-{snapshot.id}"
    mixed[0]._payload["evidence"][0].update(source_type="conversation", source_id="gone")
    mixed[0]._payload["evidence"].append({"conversation_id": "live"})
    detached[0]._payload["evidence"][0].update(source_type="explicit_user_correction", source_id="gone")
    live[0]._payload["evidence"][0].update(conversation_id="live")
    db = _fake_db_for([mixed, detached, live])
    monkeypatch.setattr(kg, "get_firestore_client", lambda: db)
    app = FastAPI()
    register_account_gate_handlers(app)
    app.include_router(kg_router.router)
    app.dependency_overrides[kg_router.auth.get_current_user_uid] = lambda: UID
    client = TestClient(app)
    path = "/v1/knowledge-graph"
    page = client.get(path + "/canonical?limit=1").json()
    assert [node["label"] for node in page["catalog_nodes"]] == ["label-b"]
    assert [edge["memory_ids"] for edge in page["edges"]] == [["b"]]
    next_page = client.get(path + "/canonical", params={"cursor": page["next_cursor"]}).json()
    assert [node["label"] for node in next_page["catalog_nodes"]] == ["label-a"]
    assert {mid for node in client.get(path).json()["nodes"] for mid in node["memory_ids"]} == {"a", "b"}

    mixed[0]._payload["evidence"][0]["source_id"] = "unavailable"
    monkeypatch.setattr(kg_db, "get_knowledge_graph", lambda *a, **kw: pytest.fail("unexpected legacy fallback"))
    for route in (path, path + "/canonical"):
        response = client.get(route)
        assert response.status_code == 503
        assert response.json() == {"detail": "Conversation temporarily unavailable"}
        assert response.headers["Retry-After"] == "2"


def test_canonical_graph_pages_more_than_500_tied_items_without_omissions(monkeypatch):
    monkeypatch.setenv("MEMORY_V3_CURSOR_SECRET", "canonical-graph-test-secret")
    rows = [_assertion_and_item(f"mem-{index:04d}", index + 1) for index in range(650)]
    db = _fake_db_for(rows)

    pages = []
    cursor = None
    while True:
        page = kg.get_canonical_knowledge_graph(
            UID,
            db_client=db,
            limit=500,
            cursor=cursor,
        )
        pages.append(page)
        if not page.has_more:
            assert page.next_cursor is None
            break
        cursor = page.next_cursor
        assert isinstance(cursor, str)

    seen = set().union(*(_page_memory_ids(page) for page in pages))
    assert seen == {f"mem-{index:04d}" for index in range(650)}
    assert len(pages) == 2
    assert db.query_limits == [501, 501]
    assert all(len(snapshot_ids) <= 501 for snapshot_ids in db.query_snapshot_ids)
    consumed_windows = [set(snapshot_ids[:500]) for snapshot_ids in db.query_snapshot_ids]
    assert consumed_windows[0].isdisjoint(consumed_windows[1])
    assert set().union(*consumed_windows) == {f"mem-{index:04d}" for index in range(650)}
    assert all(len(refs) <= 500 for refs in db.assertion_ref_pages)
    assert [len(refs) for refs in db.assertion_ref_pages] == [500, 150]
    assert max(db.assertion_batch_sizes) <= kg_db.MEMORY_GRAPH_ASSERTION_BATCH_SIZE
    assertion_ref_ids = [memory_id for page in db.assertion_ref_pages for memory_id in page]
    assert len(assertion_ref_ids) == len(set(assertion_ref_ids)) == 650


def test_canonical_graph_filters_stale_ineligible_and_restricted_assertions(monkeypatch):
    monkeypatch.setenv("MEMORY_V3_CURSOR_SECRET", "canonical-graph-test-secret")
    valid_row = _assertion_and_item("valid", 1, updated_at=NOW.replace(minute=1))
    restricted_row = _assertion_and_item(
        "restricted",
        2,
        updated_at=NOW.replace(minute=4),
        sensitivity_labels=["financial"],
    )
    stale_item, stale_assertion = _assertion_and_item("stale", 3, updated_at=NOW.replace(minute=3))
    stale_item._payload["content_hash"] = "different-item-version"
    stale_generation_row = _assertion_and_item(
        "stale-generation",
        5,
        updated_at=NOW.replace(minute=5),
        account_generation=3,
    )
    ineligible_row = _assertion_and_item(
        "ineligible",
        4,
        updated_at=NOW.replace(minute=2),
        status="superseded",
    )
    db = _fake_db_for([stale_generation_row, restricted_row, (stale_item, stale_assertion), ineligible_row, valid_row])

    page = kg.get_canonical_knowledge_graph(
        UID,
        db_client=db,
        limit=10,
    )

    assert _page_memory_ids(page) == {"valid"}
    assert page.has_more is False
    assert page.next_cursor is None
    assert "stale-generation" not in {memory_id for refs in db.assertion_ref_pages for memory_id in refs}


def test_canonical_graph_never_exposes_locked_memory_content(monkeypatch):
    monkeypatch.setenv("MEMORY_V3_CURSOR_SECRET", "canonical-graph-test-secret")
    secret = "LOCKED_GRAPH_SECRET_CONTENT"
    locked_item, locked_assertion = _assertion_and_item("locked", 2, updated_at=NOW.replace(minute=2))
    locked_item._payload["content"] = secret
    locked_item._payload["promotion"] = {"user_review": True, "is_locked": True}
    valid_item, valid_assertion = _assertion_and_item("valid", 1, updated_at=NOW.replace(minute=1))
    valid_item._payload["content"] = "Visible unlocked canonical memory"
    db = _FakeDB(
        [locked_item, valid_item],
        {"locked": locked_assertion, "valid": valid_assertion},
    )

    page = kg.get_canonical_knowledge_graph(UID, db_client=db, limit=10)

    assert _page_memory_ids(page) == {"valid"}
    assert all(secret not in (node.get("label") or "") for node in page.nodes)
    assert all(secret not in (node.get("label") or "") for node in page.catalog_nodes)
    assert "locked" not in {memory_id for refs in db.assertion_ref_pages for memory_id in refs}
    assert all(node["memory_ids"] != ["locked"] for node in page.catalog_nodes)


def test_canonical_graph_returns_every_canonical_memory_as_a_catalog_record(monkeypatch):
    monkeypatch.setenv("MEMORY_V3_CURSOR_SECRET", "canonical-graph-test-secret")
    linked_item, linked_assertion = _assertion_and_item("linked", 1, updated_at=NOW.replace(minute=1))
    linked_item._payload["content"] = "A durable canonical memory with a verified relationship."
    unlinked_updated_at = NOW.replace(minute=2)
    unlinked_item, _unlinked_assertion = _assertion_and_item("unlinked", 2, updated_at=unlinked_updated_at)
    unlinked_item._payload["content"] = "A durable canonical memory that has no inferred relationship yet."
    db = _FakeDB([linked_item, unlinked_item], {"linked": linked_assertion})

    page = kg.get_canonical_knowledge_graph(UID, db_client=db, limit=10)

    assert page.nodes
    assert _page_memory_ids(page) == {"linked"}
    assert all(not node["id"].startswith("memory:") for node in page.nodes)
    assert page.catalog_nodes == [
        {
            "id": "memory:unlinked",
            "label": "A durable canonical memory that has no inferred relationship yet.",
            "node_type": "concept",
            "aliases": [],
            "memory_ids": ["unlinked"],
            "created_at": unlinked_updated_at,
            "updated_at": unlinked_updated_at,
        },
        {
            "id": "memory:linked",
            "label": "A durable canonical memory with a verified relationship.",
            "node_type": "concept",
            "aliases": [],
            "memory_ids": ["linked"],
            "created_at": NOW.replace(minute=1),
            "updated_at": NOW.replace(minute=1),
        },
    ]


def test_blank_canonical_content_remains_a_neutral_catalog_record(monkeypatch):
    monkeypatch.setenv("MEMORY_V3_CURSOR_SECRET", "canonical-graph-test-secret")
    blank_updated_at = NOW.replace(minute=3)
    blank_item, _blank_assertion = _assertion_and_item("blank", 1, updated_at=blank_updated_at)
    blank_item._payload["content"] = " \n\t "
    db = _FakeDB([blank_item], {})

    page = kg.get_canonical_knowledge_graph(UID, db_client=db, limit=10)

    assert page.nodes == []
    assert page.catalog_nodes == [
        {
            "id": "memory:blank",
            "label": "Untitled canonical memory",
            "node_type": "concept",
            "aliases": [],
            "memory_ids": ["blank"],
            "created_at": blank_updated_at,
            "updated_at": blank_updated_at,
        }
    ]


def test_assertion_loader_rechecks_account_generation_before_fetch():
    stale_item, stale_assertion = _assertion_and_item("stale-generation", 1, account_generation=3)
    db = _fake_db_for([(stale_item, stale_assertion)])

    loaded = kg_db.load_fenced_assertions_for_memory_items(
        UID,
        ["stale-generation"],
        account_generation=4,
        db_client=db,
    )

    assert loaded == []


def test_underfilled_empty_item_window_advances_without_overlap(monkeypatch):
    monkeypatch.setenv("MEMORY_V3_CURSOR_SECRET", "canonical-graph-test-secret")
    stale_item, stale_assertion = _assertion_and_item(
        "stale",
        3,
        updated_at=NOW.replace(minute=3),
    )
    stale_item._payload["content_hash"] = "different-item-version"
    missing_item, _missing_assertion = _assertion_and_item(
        "missing",
        2,
        updated_at=NOW.replace(minute=2),
    )
    valid_row = _assertion_and_item("valid", 1, updated_at=NOW.replace(minute=1))
    db = _fake_db_for([(stale_item, stale_assertion), valid_row])
    db.items.append(missing_item)

    page = kg.get_canonical_knowledge_graph(UID, db_client=db, limit=2)

    assert _page_memory_ids(page) == {"valid"}
    assert page.has_more is False
    assert page.next_cursor is None
    assert db.query_snapshot_ids[0] == ["stale", "missing", "valid"]
    assert "valid" in db.assertion_ref_pages[0]


def test_invalid_consumed_cursor_boundary_fails_closed(monkeypatch):
    monkeypatch.setenv("MEMORY_V3_CURSOR_SECRET", "canonical-graph-test-secret")
    malformed_row = _assertion_and_item("z-malformed", 2, updated_at=NOW.replace(minute=2))
    malformed_row[0].id = "different-document-id"
    valid_row = _assertion_and_item("a-valid", 1, updated_at=NOW.replace(minute=1))
    db = _fake_db_for([malformed_row, valid_row])

    page = kg.get_canonical_knowledge_graph(UID, db_client=db, limit=1)

    assert _page_memory_ids(page) == {"a-valid"}
    with pytest.raises(kg.CanonicalGraphReadUnavailable, match="malformed_cursor_boundary"):
        kg._canonical_graph_cursor_boundary_from_snapshot(malformed_row[0])


def test_canonical_graph_rejects_tampered_and_stale_cursors(monkeypatch):
    monkeypatch.setenv("MEMORY_V3_CURSOR_SECRET", "canonical-graph-test-secret")
    rows = [_assertion_and_item(f"mem-{index}", index + 1) for index in range(3)]
    db = _fake_db_for(rows)
    first = kg.get_canonical_knowledge_graph(UID, db_client=db, limit=1)
    cursor = first.next_cursor
    assert cursor
    with pytest.raises(kg.CanonicalGraphCursorError):
        kg.get_canonical_knowledge_graph(UID, db_client=db, limit=1, cursor=f"{cursor}x")

    db.state["commit_sequence"] += 1
    with pytest.raises(kg.CanonicalGraphCursorError):
        kg.get_canonical_knowledge_graph(UID, db_client=db, limit=1, cursor=cursor)


def test_both_graph_routes_use_canonical_assertions_with_compatible_response_shapes(
    monkeypatch,
):
    canonical_payload = {
        "nodes": [{"id": "canonical-node"}],
        "edges": [],
        "catalog_nodes": [{"id": "memory:catalog-only"}],
        "has_more": True,
        "next_cursor": "v3.opaque.signed",
    }
    monkeypatch.setattr(
        kg_router.canonical_graph_service,
        "get_canonical_knowledge_graph",
        lambda *_args, **_kwargs: SimpleNamespace(**canonical_payload),
    )
    app = FastAPI()
    app.include_router(kg_router.router)
    app.dependency_overrides[kg_router.auth.get_current_user_uid] = lambda: UID
    client = TestClient(app)

    legacy_response = client.get("/v1/knowledge-graph")
    canonical_response = client.get("/v1/knowledge-graph/canonical?limit=200")

    assert legacy_response.status_code == 200
    assert legacy_response.json() == {
        "nodes": [{"id": "canonical-node"}],
        "edges": [],
        "truncated": True,
        "node_count": 1,
        "edge_count": 0,
        "node_limit": kg_router.canonical_graph_service.MAX_CANONICAL_GRAPH_PAGE_LIMIT,
        "edge_limit": kg_router.canonical_graph_service.MAX_CANONICAL_GRAPH_PAGE_LIMIT,
    }
    assert canonical_response.status_code == 200
    assert canonical_response.json() == canonical_payload


def test_legacy_graph_route_filters_edges_to_returned_nodes_and_marks_truncation(monkeypatch):
    canonical_payload = {
        "nodes": [{"id": "node-a"}, {"id": "node-b"}],
        "edges": [
            {"id": "edge-ok", "source_id": "node-a", "target_id": "node-b"},
            {"id": "edge-dangling", "source_id": "node-a", "target_id": "node-missing"},
        ],
        "catalog_nodes": [],
        "has_more": False,
        "next_cursor": None,
    }
    monkeypatch.setattr(
        kg_router.canonical_graph_service,
        "get_canonical_knowledge_graph",
        lambda *_args, **_kwargs: SimpleNamespace(**canonical_payload),
    )
    app = FastAPI()
    app.include_router(kg_router.router)
    app.dependency_overrides[kg_router.auth.get_current_user_uid] = lambda: UID
    client = TestClient(app)

    response = client.get("/v1/knowledge-graph")

    assert response.status_code == 200
    payload = response.json()
    assert payload["nodes"] == canonical_payload["nodes"]
    assert payload["edges"] == [canonical_payload["edges"][0]]
    assert payload["truncated"] is True
    node_ids = {node["id"] for node in payload["nodes"]}
    assert all(edge["source_id"] in node_ids and edge["target_id"] in node_ids for edge in payload["edges"])


def test_canonical_route_fails_closed_for_invalid_cursor(monkeypatch):
    monkeypatch.setattr(
        kg_router.canonical_graph_service,
        "get_canonical_knowledge_graph",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(kg.CanonicalGraphCursorError("invalid_signature")),
    )
    app = FastAPI()
    app.include_router(kg_router.router)
    app.dependency_overrides[kg_router.auth.get_current_user_uid] = lambda: UID

    response = TestClient(app).get("/v1/knowledge-graph/canonical?cursor=bad")

    assert response.status_code == 400
    assert response.json()["detail"] == "invalid_or_stale_cursor"


@pytest.mark.parametrize(
    ('reason', 'logged_reason'),
    [
        ('missing_state_head', 'missing_state_head'),
        ('malformed_state_head', 'malformed_state_head'),
        ('malformed_memory_state_head', 'malformed_memory_state_head'),
        ('read_failed', 'read_failed'),
        ('missing_cursor_secret', 'missing_cursor_secret'),
        ('canonical_revision_changed_during_read', 'canonical_revision_changed_during_read'),
        ('unexpected failure with private data', 'unknown'),
    ],
)
def test_canonical_route_maps_read_unavailable_to_503(monkeypatch, caplog, reason, logged_reason):
    monkeypatch.setattr(
        kg_router.canonical_graph_service,
        "get_canonical_knowledge_graph",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(kg.CanonicalGraphReadUnavailable(reason)),
    )
    app = FastAPI()
    app.include_router(kg_router.router)
    app.dependency_overrides[kg_router.auth.get_current_user_uid] = lambda: UID

    with caplog.at_level(logging.INFO, logger=kg_router.__name__):
        response = TestClient(app).get("/v1/knowledge-graph/canonical")

    assert response.status_code == 503
    assert response.json()["detail"] == "canonical_graph_unavailable"
    assert response.headers.get('x-omi-knowledge-graph-state') == (
        'unestablished' if reason == 'missing_state_head' else None
    )
    records = [record for record in caplog.records if record.name == kg_router.__name__]
    assert [record.getMessage() for record in records] == [f'canonical_graph_unavailable reason={logged_reason}']
    assert records[0].exc_info is None


def test_canonical_graph_retries_once_when_revision_changes_during_read(monkeypatch):
    monkeypatch.setenv("MEMORY_V3_CURSOR_SECRET", "canonical-graph-test-secret")
    valid_row = _assertion_and_item("valid", 1)
    db = _fake_db_for([valid_row])
    original_read = kg._read_canonical_graph_revision
    revision_reads = 0

    def flaky_read(uid: str, *, db_client):
        nonlocal revision_reads
        revision_reads += 1
        revision = original_read(uid, db_client=db_client)
        if revision_reads == 2:
            return kg._CanonicalGraphRevision(
                account_generation=revision.account_generation,
                commit_sequence=revision.commit_sequence + 1,
                head_commit_id="head-changed",
            )
        return revision

    monkeypatch.setattr(kg, "_read_canonical_graph_revision", flaky_read)

    page = kg.get_canonical_knowledge_graph(UID, db_client=db, limit=10)

    assert _page_memory_ids(page) == {"valid"}
    assert revision_reads == 4


def test_canonical_graph_fails_after_bounded_revision_retry_exhausted(monkeypatch):
    monkeypatch.setenv("MEMORY_V3_CURSOR_SECRET", "canonical-graph-test-secret")
    valid_row = _assertion_and_item("valid", 1)
    db = _fake_db_for([valid_row])
    original_read = kg._read_canonical_graph_revision
    revision_reads = 0

    def always_changing_ending_read(uid: str, *, db_client):
        nonlocal revision_reads
        revision_reads += 1
        revision = original_read(uid, db_client=db_client)
        if revision_reads % 2 == 0:
            return kg._CanonicalGraphRevision(
                account_generation=revision.account_generation,
                commit_sequence=revision.commit_sequence + revision_reads,
                head_commit_id=f"head-{revision_reads}",
            )
        return revision

    monkeypatch.setattr(kg, "_read_canonical_graph_revision", always_changing_ending_read)

    with pytest.raises(kg.CanonicalGraphReadUnavailable, match="canonical_revision_changed_during_read"):
        kg.get_canonical_knowledge_graph(UID, db_client=db, limit=10)

    assert revision_reads == 4

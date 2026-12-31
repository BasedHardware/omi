"""Exercise both Review writers against the same transactional memory fixtures."""

import pytest
from google.cloud.firestore_v1.transaction import transactional

from database import memory_apply_store, memory_ledger, review_memory_hygiene, review_store
from models.memory_apply import memory_content_hash
from models.memory_evidence import MemoryEvidence
from models.memory_promotion import PromotionGraphPlan
from models.review import ReviewChange
from tests.support.dream_firestore import Document
from tests.unit.fixtures.canonical_memory_fakes import _DocRef, _FakeDb, _FakeTransaction
from tests.unit.test_dream_memory_hygiene import NOW, UID, edit, memory

USER = f"users/{UID}/"
ITEM = USER + "memory_items/"
EVIDENCE = USER + "memory_evidence/"
TEXT = {"one": "Home is North Hill.", "two": "Home is near the lake.", "three": "Home is in Toytown."}


@pytest.fixture
def merged(hygiene, monkeypatch):
    db, _ = hygiene
    # This fake supports source queries and rollback. Also enforce read-before-write.
    get = _DocRef.get

    def checked_get(ref, transaction=None, **kwargs):
        if transaction is not None:
            assert not transaction.sets and not transaction.deletes
        return get(ref, transaction=transaction, **kwargs)

    monkeypatch.setattr(_DocRef, "get", checked_get)
    for unused in ("old", "new"):
        del db.rows["users", UID, "memory_items", unused]

    def setup(
        *, three=False, authored=False, citations=True, graph=False, manual=False, duplicate=False, unmerged=False
    ):
        for cid, content in TEXT.items():
            if cid == "three" and not three:
                continue
            ev = MemoryEvidence(
                evidence_id="ev_" + cid,
                source_type="conversation",
                source_id=cid,
                source_version="v1",
                conversation_id=None if duplicate else cid,
                artifact_preservation="preserved",
            )
            row = memory("fact_" + cid, content)
            if manual and cid == "one":
                row.update(slot="home_city", write_reason="direct_user_statement")
                db.rows["users", UID, "memory_items", row["memory_id"]] = row
                continue
            row.update(
                slot="home_city",
                user_asserted=authored and cid == "one",
                evidence=[ev.model_dump(mode="json")],
                source_ids=[cid],
                content_hash=memory_content_hash(content=content, evidence_ids=[ev.evidence_id]),
            )
            if manual and authored and cid == "two":
                row.update(user_asserted=True, promotion={"person_edited": True}, write_reason="direct_user_statement")
            if graph and cid == "two":
                plan = PromotionGraphPlan(subject_entity_id="user", predicate="lives_near", arguments={"place": "lake"})
                row.update(promotion={"graph_plan": plan.model_dump(mode="json")}, graph_ready=True)
            db.rows["users", UID, "memory_items", row["memory_id"]] = row
            db.rows["users", UID, "memory_evidence", ev.evidence_id] = ev.model_dump(mode="json")

        def merge(left, right, text):
            if duplicate:
                from database import review_changes, review_memory_changes

                change = ReviewChange(change_id="duplicate", kind="merge_memories", title=text, created_at=NOW)
                operation = review_memory_changes.MemoryEdit(memory_id=left, duplicate_memory_id=right, content=text)
                review_changes.record_agent_change(UID, change, [], edit_key="duplicate", memory_edit=operation)
                return db.rows["users", UID, "memory_items", left]["superseded_by"]
            operation = edit(
                "merge_memories",
                target="memory_items/" + left,
                other="memory_items/" + right,
                after=text,
                evidence=["conversations/one"] if citations else ["memory_items/" + right],
            )
            change = ReviewChange(change_id="change_" + right, kind="merge_memories", title=text, created_at=NOW)
            review_memory_hygiene.record_change(UID, change, operation, "dream:" + right)
            return db.rows["users", UID, "memory_items", left]["superseded_by"]

        first = "fact_one" if unmerged else merge("fact_one", "fact_two", "Home is North Hill near the lake.")
        tail = merge(first, "fact_three", "Home is North Hill near the lake in Toytown.") if three else first
        client = _FakeDb({"/".join(k): v for k, v in db.rows.items() if k[:2] == ("users", UID)})
        monkeypatch.setattr(memory_apply_store, "_firestore_transactional", transactional)
        monkeypatch.setattr(memory_ledger, "transactional", transactional)
        return client, first, tail

    return setup


@pytest.fixture
def duplicate_writer(monkeypatch):
    monkeypatch.setattr(
        Document, "update", lambda ref, values: ref._database.transaction().update(ref, values), raising=False
    )


@pytest.fixture
def review_client(merged, duplicate_writer, monkeypatch):
    def setup(duplicate=False, unmerged=False):
        client, _, tail = merged(duplicate=duplicate, unmerged=unmerged)
        monkeypatch.setattr(review_store, "client", lambda: client)
        monkeypatch.setattr(review_store.firestore, "transactional", transactional)
        client.transaction = lambda: _FakeTransaction(client)
        client.get_all = lambda refs, **kw: [r.get() for r in refs]
        return client, tail

    return setup

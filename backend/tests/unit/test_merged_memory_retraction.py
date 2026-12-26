"""Dream's canonical merge writer followed by conversation cascade deletion."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.cloud.firestore_v1.transaction import transactional

from database import memory_apply_store, memory_ledger, memory_source_index, review_memory_hygiene
from database.legal_holds import LegalHoldActive, destructive_operation_gate
from models.memory_apply import memory_content_hash
from models.memory_evidence import MemoryEvidence
from models.memory_promotion import PromotionGraphPlan
from models.review import ReviewChange
from tests.unit.fixtures.canonical_memory_fakes import _DocRef, _FakeDb
from tests.unit.test_conversation_delete_wire_contract import _delete_client, conversations
from tests.unit.test_dream_memory_hygiene import NOW, UID, edit, memory
from tests.unit.test_dream_memory_hygiene import hygiene, runtime, store  # pyright: ignore[reportUnusedImport]
from utils.memory import atom_keyword_index, canonical_memory_adapter as adapter
from utils.memory.memory_service import HistoricalMemoryAdapter, MemoryService
from utils.memory.retraction_scope import retraction_can_be_skipped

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

    def setup(*, three=False, authored=False, citations=True, graph=False, manual=False, duplicate=False):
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

        first = merge("fact_one", "fact_two", "Home is North Hill near the lake.")
        tail = merge(first, "fact_three", "Home is North Hill near the lake in Toytown.") if three else first
        client = _FakeDb({"/".join(k): v for k, v in db.rows.items() if k[:2] == ("users", UID)})
        monkeypatch.setattr(memory_apply_store, "_firestore_transactional", transactional)
        monkeypatch.setattr(memory_ledger, "transactional", transactional)
        return client, first, tail

    return setup


@pytest.fixture
def cascade(monkeypatch):
    with _delete_client(monkeypatch) as http:
        http.app.dependency_overrides[conversations.auth.get_current_user_uid] = lambda: UID
        monkeypatch.setattr(conversations, "accepts_conversation_deletes", lambda: False)
        monkeypatch.setattr(conversations, "retraction_can_be_skipped", retraction_can_be_skipped)
        monkeypatch.setattr(conversations, "MemoryService", MemoryService)
        monkeypatch.setattr(conversations, "destructive_operation_gate", destructive_operation_gate)
        monkeypatch.setattr(memory_source_index, "store", lambda *a, **kw: "stored")
        monkeypatch.setattr(HistoricalMemoryAdapter, "all_live", lambda self, uid, include_inactive=False: [])
        monkeypatch.setattr(conversations, "_delete_privacy_audio_after_response", MagicMock())
        monkeypatch.setattr(adapter, "delete_canonical_memory_vector", MagicMock(return_value=True))
        monkeypatch.setattr(atom_keyword_index, "delete_atom_keyword_doc", MagicMock(return_value=True))
        intents = set()
        conversations.conversation_tombstones.record_deletion.side_effect = lambda uid, cid, **kw: intents.add(
            cid
        ) or frozenset({cid})
        monkeypatch.setattr(conversations.conversation_tombstones, "is_deleted", lambda uid, cid: cid in intents)

        def delete(client, cid):
            monkeypatch.setattr(conversations, "db_client_module", SimpleNamespace(db=client))
            return http.delete(f"/v1/conversations/{cid}?cascade=true")

        yield delete


@pytest.mark.parametrize("first,second", [("one", "two"), ("two", "one")])
@pytest.mark.parametrize("edited", [False, True])
def test_delete_both_orders(merged, cascade, first, second, edited):
    client, _, tail = merged()
    corrected = None
    if edited:
        service = MemoryService(db_client=client)
        corrected = service.update_content(UID, tail, "My corrected address.")
    survivor = "fact_" + second
    original = deepcopy(client.docs[ITEM + survivor])
    evidence = deepcopy(client.docs[EVIDENCE + "ev_" + second])
    response = cascade(client, first)
    assert response.status_code == 204, response.text
    conversations.action_items_db.delete_action_items_for_conversation.assert_called_once_with(UID, first)
    conversations._delete_privacy_audio_after_response.assert_called_once_with(UID, first, source_ids=[])
    conversations.delete_conversation_and_frame_evidence.assert_called_once()
    assert ITEM + tail not in client.docs and ITEM + "fact_" + first not in client.docs
    assert EVIDENCE + "ev_" + first not in client.docs
    assert client.docs[EVIDENCE + "ev_" + second] == evidence
    row = client.docs[ITEM + survivor]
    assert (row["status"], row["valid_to"], row["superseded_by"]) == ("active", None, None)
    for key in ("content", "evidence", "source_ids", "content_hash"):
        assert row[key] == original[key]
    assert not any("/review_changes/" in path for path in client.docs)
    assert not any(v.get("source_type") == "agent_conclusion" for k, v in client.docs.items() if k.startswith(EVIDENCE))
    for delete in (adapter.delete_canonical_memory_vector, atom_keyword_index.delete_atom_keyword_doc):
        assert {call.args[1] for call in delete.call_args_list} == {"fact_" + first, tail}
    events = [v for k, v in client.docs.items() if "/memory_outbox/" in k and v.get("memory_id") == survivor]
    assert {(e["event_type"], e["payload"]["action"], e["commit_id"]) for e in events} == {
        (kind, "upsert", row["ledger_commit_id"]) for kind in ("vector_sync", "projection_sync")
    }
    assert cascade(client, second).status_code == 204
    assert ITEM + survivor not in client.docs
    if corrected is not None:
        kept = client.docs[ITEM + corrected.id]
        assert (kept["status"], kept["content"]) == ("active", "My corrected address.")
    else:
        assert not any(path.startswith(EVIDENCE) for path in client.docs)


@pytest.mark.parametrize("order", [("one", "two", "three"), ("two", "three", "one"), ("three", "two", "one")])
def test_nested_merges_restore_only_independent_branches(merged, cascade, order):
    client, first, tail = merged(three=True)
    for index, cid in enumerate(order):
        response = cascade(client, cid)
        assert response.status_code == 204, response.text
        assert ITEM + tail not in client.docs
        assert EVIDENCE + "ev_" + cid not in client.docs
        remaining = set(order[index + 1 :])
        active = {
            row["memory_id"]: row
            for path, row in client.docs.items()
            if path.startswith(ITEM) and row["status"] == "active"
        }
        if remaining == {"one", "two"}:
            assert set(active) == {first}
            for ev in active[first]["evidence"]:
                assert client.docs[EVIDENCE + ev["evidence_id"]]["source_state"] == "active"
            assert active[first]["content"] == "Home is North Hill near the lake."
        else:
            assert {key: row["content"] for key, row in active.items()} == {
                "fact_" + source: TEXT[source] for source in remaining
            }
        for source in remaining:
            assert client.docs[EVIDENCE + "ev_" + source]["source_state"] == "active"


def test_person_written_original_is_detached_and_restored(merged, cascade):
    client, _, tail = merged(authored=True)
    assert cascade(client, "one").status_code == 204
    assert ITEM + tail not in client.docs
    assert cascade(client, "two").status_code == 204
    row = client.docs[ITEM + "fact_one"]
    assert (row["status"], row["content"]) == ("active", TEXT["one"])
    assert row["evidence"][0]["source_type"] == "explicit_user_correction"
    assert EVIDENCE + "ev_one" not in client.docs


def test_held_merge_cannot_be_retracted(merged):
    client, _, _ = merged()
    client.docs[f"legal_holds/{UID}"] = {"schema_version": "legal_hold.v1", "issuer": "admin", "active": True}
    before = deepcopy(client.docs)
    with pytest.raises(LegalHoldActive):
        adapter.retract_conversation_sourced_memories(UID, "one", db_client=client)
    assert client.docs == before


def test_changed_evidence_still_refuses_deletion(merged, cascade):
    client, _, tail = merged()
    ev = next(v for k, v in client.docs.items() if k.startswith(EVIDENCE) and v["source_type"] == "agent_conclusion")
    ev["source_version"] = "concurrent-write"
    response = cascade(client, "one")
    assert response.status_code == 503 and "retraction" in response.json()["detail"]
    assert conversations.conversation_tombstones.is_deleted(UID, "one")
    assert client.docs[ITEM + tail]["status"] == "active"
    conversations.action_items_db.delete_action_items_for_conversation.assert_not_called()
    conversations._delete_privacy_audio_after_response.assert_not_called()
    conversations.delete_conversation_and_frame_evidence.assert_not_called()
    ev["source_version"] = "v1"
    assert cascade(client, "one").status_code == 204
    assert ITEM + tail not in client.docs
    assert client.docs[ITEM + "fact_two"]["status"] == "active"


def test_retry_after_provider_interruption(merged, cascade, monkeypatch):
    client, _, tail = merged()
    delete = atom_keyword_index.delete_atom_keyword_doc
    delete.side_effect = lambda uid, mid, **kw: mid != tail
    with pytest.raises(RuntimeError, match="keyword privacy cleanup"):
        cascade(client, "one")
    assert client.docs[ITEM + tail]["status"] == "tombstoned"
    restored = deepcopy(client.docs[ITEM + "fact_two"])
    assert restored["status"] == "active"
    delete.reset_mock(side_effect=True)
    replace = MagicMock(wraps=adapter.replace_conversation_source_firestore)
    monkeypatch.setattr(adapter, "replace_conversation_source_firestore", replace)
    assert cascade(client, "one").status_code == 204
    replace.assert_called_once()
    assert ITEM + tail not in client.docs
    assert client.docs[ITEM + "fact_two"] == restored
    assert tail in [call.args[1] for call in delete.call_args_list]


def test_retry_an_intent_from_the_single_source_writer(merged, cascade, monkeypatch):
    client, _, tail = merged(citations=False)
    with monkeypatch.context() as old:
        old.setattr(memory_apply_store, "review_fact", lambda item: False)
        assert cascade(client, "two").status_code == 503
    assert conversations.conversation_tombstones.is_deleted(UID, "two")
    assert client.docs[ITEM + tail]["status"] == "active"
    assert cascade(client, "two").status_code == 204
    assert ITEM + tail not in client.docs
    assert client.docs[ITEM + "fact_one"]["content"] == TEXT["one"]


def test_restore_original_graph_with_the_new_revision(merged, cascade):
    client, _, _ = merged(graph=True)
    assert cascade(client, "one").status_code == 204
    row = client.docs[ITEM + "fact_two"]
    graph = client.docs[USER + "memory_graph_assertions/fact_two"]
    assert row["valid_to"] is None
    assert graph["item_revision"] == row["item_revision"]
    assert graph["content_hash"] == row["content_hash"]
    assert graph["evidence_ids"] == ["ev_two"]


def test_manual_fact_without_a_conversation_source(merged, cascade):
    client, _, tail = merged(manual=True, citations=False)
    assert cascade(client, "two").status_code == 204
    assert ITEM + tail not in client.docs
    row = client.docs[ITEM + "fact_one"]
    assert (row["status"], row["content"], row["evidence"]) == ("active", TEXT["one"], [])


def test_capture_metadata_is_not_a_source_change(merged, cascade):
    client, _, _ = merged()
    survivor = client.docs[EVIDENCE + "ev_two"]
    survivor["extractor_version"] = "later"
    assert cascade(client, "one").status_code == 204
    assert client.docs[EVIDENCE + "ev_two"] == survivor

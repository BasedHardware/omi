"""Dream's canonical merge writer followed by conversation cascade deletion."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.cloud.firestore_v1.transaction import transactional  # pyright: ignore[reportUnusedImport]

from database import memory_apply_store, memory_source_index, review_memory_hygiene
from database.legal_holds import LegalHoldActive, destructive_operation_gate
from models.memory_apply import memory_content_hash
from models.review import ReviewChange
from tests.unit.fixtures.merged_memory_review import EVIDENCE, ITEM, TEXT, USER, duplicate_writer, merged, review_client
from tests.unit.test_conversation_delete_wire_contract import _delete_client, conversations
from tests.unit.test_dream_memory_hygiene import NOW, UID, edit, memory
from tests.unit.test_dream_memory_hygiene import hygiene, runtime, store  # pyright: ignore[reportUnusedImport]
from utils.memory import atom_keyword_index, canonical_memory_adapter as adapter
from utils.memory.memory_service import HistoricalMemoryAdapter, MemoryService
from utils.memory.retraction_scope import retraction_can_be_skipped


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


def _agent_edit(client, parent, key, duplicate=None):
    from database import review_changes
    from database.review_memory_changes import MemoryEdit

    text = "Updated home near North Hill " + key
    change = ReviewChange(
        change_id=key,
        kind="merge_memories" if duplicate else "other",
        title=text,
        before=client.docs[ITEM + parent]["content"],
        after=text,
        created_at=NOW,
    )
    review_changes.record_agent_change(
        UID,
        change,
        [],
        edit_key=key,
        memory_edit=MemoryEdit(memory_id=parent, duplicate_memory_id=duplicate, content=text),
    )
    return client.docs[ITEM + parent]["superseded_by"]


@pytest.mark.parametrize("duplicate", [True, False])
@pytest.mark.parametrize("redo", [False, True])
@pytest.mark.parametrize("deleted,other", [("one", "two"), ("two", "one")])
def test_review_reversal_copies(review_client, cascade, monkeypatch, duplicate, redo, deleted, other):
    from database import review_changes
    from services.users.data_export_sources import ExportSources

    client, tail = review_client(duplicate)
    key = "duplicate" if duplicate else "rewrite"
    if not duplicate:
        _agent_edit(client, tail, key)
    review_changes.set_undone(UID, key, True, now=NOW)
    if redo:
        review_changes.set_undone(UID, key, False, now=NOW)
    copies = {k[len(ITEM) :] for k in client.docs if k.startswith(ITEM)} - {"fact_one", "fact_two"}
    assert len(copies) >= 3
    for _ in range(2):
        assert cascade(client, deleted).status_code == 204
    assert [k for k in client.docs if k.startswith(ITEM)] == [ITEM + "fact_" + other]
    assert not any("/review_changes/" in k for k in client.docs)
    for delete in (adapter.delete_canonical_memory_vector, atom_keyword_index.delete_atom_keyword_doc):
        assert copies <= {call.args[1] for call in delete.call_args_list}
    service = MemoryService(db_client=client)
    monkeypatch.setattr(service.history, "iter_all_live", lambda *a, **kw: iter([]))
    sources = ExportSources()
    sources.settle([deleted], [], [other])
    rows = sources.memories(m.model_dump(mode="python") for m in service.iter_portability_export_memories(UID))
    assert [row["content"] for row in rows] == [TEXT[other]]
    assert cascade(client, other).status_code == 204
    assert not any(k.startswith(ITEM) for k in client.docs)


@pytest.mark.parametrize("writer", ["rewrite", "dream", "duplicate"])
def test_merge_after_rewrite(review_client, cascade, writer):
    client, tail = review_client()
    rewrite = _agent_edit(client, tail, "rewrite")
    survivors = {"fact_two": TEXT["two"]}
    if writer == "rewrite":
        final = _agent_edit(client, rewrite, "rewrite_again")
    else:
        evidence = deepcopy(client.docs[EVIDENCE + "ev_two"])
        evidence.update(
            evidence_id="ev_three", source_id="three", conversation_id="three" if writer == "dream" else None
        )
        client.docs[EVIDENCE + "ev_three"] = evidence
        third = memory("fact_three", TEXT["three"])
        third.update(
            slot="home_city",
            user_asserted=False,
            evidence=[evidence],
            source_ids=["three"],
            content_hash=memory_content_hash(content=TEXT["three"], evidence_ids=["ev_three"]),
        )
        client.docs[ITEM + "fact_three"] = third
        survivors["fact_three"] = TEXT["three"]
        if writer == "duplicate":
            final = _agent_edit(client, "fact_three", "again", duplicate=rewrite)
        else:
            op = edit(
                "merge_memories",
                target="memory_items/" + rewrite,
                other="memory_items/fact_three",
                after="Home near North Hill in Toytown",
                evidence=["memory_items/fact_three"],
            )
            change = ReviewChange(change_id="again", kind="merge_memories", title=op.after, created_at=NOW)
            review_memory_hygiene.record_change(UID, change, op, "again")
            final = client.docs[ITEM + rewrite]["superseded_by"]
    assert cascade(client, "one").status_code == 204
    assert not any("/review_changes/" in key for key in client.docs)
    assert {
        row["memory_id"]: row["content"]
        for key, row in client.docs.items()
        if key.startswith(ITEM) and row["status"] == "active"
    } == survivors
    for delete in (adapter.delete_canonical_memory_vector, atom_keyword_index.delete_atom_keyword_doc):
        assert {tail, rewrite, final} <= {call.args[1] for call in delete.call_args_list}


def test_interrupted_rewrite_prepare(review_client, cascade, monkeypatch):
    from utils.memory import knowledge_ledger

    client, tail = review_client()
    with monkeypatch.context() as writer:
        writer.setattr(knowledge_ledger, "amend_fact", MagicMock(side_effect=RuntimeError("interrupted")))
        with pytest.raises(RuntimeError, match="interrupted"):
            _agent_edit(client, tail, "pending")
    assert any(row.get("phase") == "applying" for row in client.docs.values())
    assert cascade(client, "one").status_code == 204
    assert not any("/review_changes/" in key for key in client.docs)


@pytest.mark.parametrize("deleted,other", [("one", "two"), ("two", "one")])
def test_person_edit_after_duplicate_undo(review_client, cascade, deleted, other):
    from database import review_changes

    client, _ = review_client(duplicate=True)
    review_changes.set_undone(UID, "duplicate", True, now=NOW)
    copy = next(
        row["memory_id"]
        for key, row in client.docs.items()
        if key.startswith(ITEM) and row["status"] == "active" and row["content"] == TEXT[other]
    )
    correction = MemoryService(db_client=client).update_content(UID, copy, "My current address.")
    for cid in (deleted, other):
        assert cascade(client, cid).status_code == 204
        assert [
            row["memory_id"] for key, row in client.docs.items() if key.startswith(ITEM) and row["status"] == "active"
        ] == [correction.id]

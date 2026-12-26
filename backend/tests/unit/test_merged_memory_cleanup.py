"""Failure boundaries across source replacement, Review and derived copies."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import MagicMock

import pytest

from database import memory_apply_store, memory_ledger, review_memory_hygiene, users
from database.chat_context import ChatContextStore
from database.conversation_effect_fence import AccountUnavailable
from models.product_memory import MemoryItem
from services.users import data_export
from tests.unit.fixtures.merged_memory_review import duplicate_writer
from tests.unit.test_merged_memory_retraction import (
    EVIDENCE,
    ITEM,
    TEXT,
    UID,
    USER,
    adapter,
    atom_keyword_index,
    cascade,
    hygiene,
    merged,
    review_client,
    runtime,
    store,
)
from utils import encryption


@pytest.mark.parametrize("coalesce", [False, True])
@pytest.mark.parametrize("provider", ["keyword", "vector"])
def test_peer_cascade_cannot_consume_unfinished_deletes(merged, cascade, monkeypatch, coalesce, provider):
    client, _, tail = merged()
    lever = adapter.firestore_read_levers.lever_enabled
    monkeypatch.setattr(
        adapter.firestore_read_levers,
        "lever_enabled",
        lambda name, *a, **kw: coalesce if name == "ledger_purge_coalesce" else lever(name, *a, **kw),
    )
    delete = (
        atom_keyword_index.delete_atom_keyword_doc if provider == "keyword" else adapter.delete_canonical_memory_vector
    )
    pending = {tail}
    blocked = True

    def remove(uid, mid, **kwargs):
        if blocked and mid == tail:
            return False
        pending.discard(mid)
        return True

    delete.side_effect = remove
    with pytest.raises(RuntimeError, match=provider):
        cascade(client, "one")
    # A rolling deployment can send the next cascade to a worker which
    # drops every receipt and operation naming its target, plus all their events.
    receipt = next(row for path, row in client.docs.items() if "/memory_source_replacements/" in path)
    operation = client.docs[USER + "memory_operations/" + receipt["operation_id"]]
    assert not memory_ledger._value_references_memory_id(receipt, {"fact_two"})
    assert not memory_ledger._value_references_memory_id(operation, {"fact_two"})
    blocked = False
    assert cascade(client, "two").status_code == 204
    receipts = [row for path, row in client.docs.items() if "/memory_source_replacements/" in path]
    assert [(r["conversation_id"], set(r["retracted_memory_ids"])) for r in receipts] == [("one", {"fact_one", tail})]
    events = [row for path, row in client.docs.items() if "/memory_outbox/" in path and row.get("memory_id") == tail]
    assert {e["event_type"] for e in events if e["payload"]["action"] == "delete"} == {"projection_sync", "vector_sync"}
    replace = MagicMock(wraps=adapter.replace_conversation_source_firestore)
    monkeypatch.setattr(adapter, "replace_conversation_source_firestore", replace)
    assert cascade(client, "one").status_code == 204
    replace.assert_called_once()
    assert not pending
    assert not any("/memory_source_replacements/" in path or path.startswith(ITEM) for path in client.docs)


@pytest.mark.parametrize("duplicate", [True, False])
@pytest.mark.parametrize("authored", [True, False])
def test_missing_original_preserves_backup(merged, cascade, duplicate_writer, duplicate, authored):
    client, _, tail = merged(duplicate=duplicate, authored=authored)
    del client.docs[ITEM + "fact_two"]
    backup = {k: deepcopy(v) for k, v in client.docs.items() if "/review_changes/" in k}
    assert backup
    assert cascade(client, "one").status_code == 503
    assert client.docs[ITEM + tail]["status"] == "active"
    assert backup == {k: v for k, v in client.docs.items() if "/review_changes/" in k}
    assert client.docs[EVIDENCE + "ev_two"]["source_state"] == "active"


def test_duplicate_review_writer_clears_only_its_journal(merged, cascade, duplicate_writer):
    client, _, tail = merged(duplicate=True)
    unrelated = USER + "review_changes/other"
    client.docs[unrelated] = {"active_memory_ids": [tail], "phase": "applied"}
    assert cascade(client, "one").status_code == 204
    assert [k for k in client.docs if "/review_changes/" in k] == [unrelated]
    assert client.docs[ITEM + "fact_two"]["content"] == TEXT["two"]


def test_receipted_original_never_reopens(merged, cascade):
    client, _, tail = merged()
    key = memory_apply_store.privacy_deletion_receipt_id(UID, "fact_two")
    now = datetime.now(timezone.utc)
    client.docs[USER + "memory_deletion_receipts/" + key] = {
        "schema_version": "memory_deletion_receipt.v2",
        "uid": UID,
        "receipt_id": key,
        "privacy_epoch_commit_id": "previous",
        "deleted_at": now,
        "expires_at": now + timedelta(days=30),
    }
    before = deepcopy(client.docs)
    assert cascade(client, "one").status_code == 503
    assert client.docs[ITEM + tail]["status"] == "active"
    assert all(client.docs[k] == v for k, v in before.items())
    assert not any("/memory_outbox/" in k and k not in before for k in client.docs)


@pytest.mark.parametrize("status", ["pending_deletion", "running", "stopped", "completed"])
def test_account_blocked_before_detach_or_history_write(merged, cascade, status, monkeypatch):
    purge = MagicMock(wraps=adapter.purge_stale_review_conflicts_for_memories)
    monkeypatch.setattr(adapter, "purge_stale_review_conflicts_for_memories", purge)
    client, _, _ = merged(authored=True)
    client.docs["account_deletions/" + UID] = {"wipe_status": status}
    before = deepcopy({k: v for k, v in client.docs.items() if k.startswith(USER)})
    with pytest.raises(AccountUnavailable):
        cascade(client, "one")
    purge.assert_not_called()
    assert {k: v for k, v in client.docs.items() if k.startswith(USER)} == before


@pytest.mark.parametrize("entry", ["detach_person_memory", "replace_conversation_source_firestore"])
def test_marker_after_planning_prevents_commit(merged, cascade, monkeypatch, entry):
    client, _, _ = merged(authored=entry == "detach_person_memory")
    before = {}
    original = getattr(adapter, entry)

    def start_wipe(*args, **kwargs):
        before.update(deepcopy({k: v for k, v in client.docs.items() if k.startswith(USER)}))
        client.docs["account_deletions/" + UID] = {"wipe_status": "pending_deletion"}
        return original(*args, **kwargs)

    monkeypatch.setattr(adapter, entry, start_wipe)
    with pytest.raises(AccountUnavailable):
        cascade(client, "one")
    assert before and {k: v for k, v in client.docs.items() if k.startswith(USER)} == before


@pytest.mark.parametrize("source", ["auto", "backend", "user_edit"])
def test_prompt_and_export_after_retraction(merged, cascade, monkeypatch, source):
    client, _, tail = merged()
    text = client.docs[ITEM + tail]["content"]
    profile = {"source": source, "source_memory_ids": [tail], "profile_text": text}
    client.docs[USER[:-1]] = {"chat_context_generation": 2, "ai_user_profile": profile}
    session = {"shaped_context": encryption.encrypt(json.dumps({"generation": 2, "summary": text}), UID)}
    context = ChatContextStore(messaging=object())
    monkeypatch.setattr(context, "assert_access", lambda owner, key: (session, client.docs[USER[:-1]]))
    monkeypatch.setattr(users, "db", client)
    assert context.load(UID, "session")["summary"] == text
    assert cascade(client, "one").status_code == 204
    assert not context.load(UID, "session").get("summary")
    stream = data_export._iter_user_data_export_from_spool(UID, None)
    try:
        payload = next(stream) + next(stream)
    finally:
        stream.close()
    assert (text in payload) == (source == "user_edit")


def test_inactive_merge_citation_refuses_deletion(merged, cascade):
    client, _, tail = merged()
    citation = client.docs[ITEM + tail]["evidence"][0]
    client.docs[EVIDENCE + citation["evidence_id"]].update(source_state="missing", source_state_reason="explicit_loss")
    assert cascade(client, "one").status_code == 503
    assert client.docs[ITEM + tail]["status"] == "active"


def test_daily_reconciliation_and_single_source_boundary(merged, cascade, monkeypatch):
    monkeypatch.setattr(review_memory_hygiene, "_background_pass", lambda: True)
    client, _, tail = merged(citations=False)
    item = MemoryItem.model_validate(client.docs[ITEM + tail])
    assert item.write_reason == "daily_reconciliation"
    assert cascade(client, "one").status_code == 204
    assert client.docs[ITEM + "fact_two"]["content"] == TEXT["two"]


@pytest.mark.parametrize("missing_original", [False, True])
def test_missing_journal_requires_complete_lineage(merged, cascade, missing_original):
    client, _, tail = merged()
    for path in list(client.docs):
        if "/review_changes/" in path:
            del client.docs[path]
    if missing_original:
        del client.docs[ITEM + "fact_two"]
        assert cascade(client, "one").status_code == 503
        assert client.docs[ITEM + tail]["status"] == "active"
    else:
        assert cascade(client, "one").status_code == 204
        assert ITEM + tail not in client.docs
        assert client.docs[ITEM + "fact_two"]["status"] == "active"


@pytest.mark.parametrize("duplicate", [True, False])
def test_incomplete_journal_cannot_authorize_withdrawal(merged, cascade, duplicate_writer, duplicate):
    from database import review_store

    client, _, tail = merged(duplicate=duplicate)
    path = next(k for k in client.docs if "/review_changes/" in k)
    data = review_store.require_doc(UID, client.docs[path])
    if duplicate:
        data["before"].pop()
    else:
        data["memory_hygiene"]["before"].pop("fact_two")
    client.docs[path] = review_store.encode_doc(UID, data)
    assert cascade(client, "one").status_code == 503
    assert path in client.docs and client.docs[ITEM + tail]["status"] == "active"


def test_one_citation_merge_preserves_person_edit(merged, cascade):
    client, _, tail = merged(manual=True, authored=True, citations=False)
    assert len(client.docs[ITEM + tail]["evidence"]) == 1
    for _ in range(2):
        assert cascade(client, "two").status_code == 204
    assert ITEM + tail not in client.docs
    for cid in ("one", "two"):
        row = client.docs[ITEM + "fact_" + cid]
        assert (row["content"], row["status"]) == (TEXT[cid], "active")
        assert "two" not in row["source_ids"]


def test_unpublished_duplicate_with_backup(merged, cascade, duplicate_writer):
    client, _, tail = merged(duplicate=True)
    raw = next(v for k, v in client.docs.items() if "/review_changes/" in k)
    assert raw.pop("active_memory_ids") == [tail]
    raw["phase"] = "applying"
    assert cascade(client, "one").status_code == 204
    assert client.docs[ITEM + "fact_two"]["status"] == "active"
    assert not any("/review_changes/" in path for path in client.docs)


@pytest.mark.parametrize("undo", [True, False, "edit", "hash", "receipt"])
def test_later_dream_history(merged, cascade, hygiene, monkeypatch, undo):
    from tests.unit.fixtures.canonical_memory_fakes import _FakeDb
    from tests.unit.test_dream_memory_hygiene import edit
    from utils.agent_capabilities.change_view import edit_change

    client, _, tail = merged()
    with monkeypatch.context() as writer:
        writer.setattr(memory_apply_store, "_firestore_transactional", lambda fn: fn)
        if undo:
            review_memory_hygiene.set_undone(UID, "change_fact_two", True)
        else:
            target = "memory_items/" + tail
            op = edit("retire_memory", target=target, evidence=["conversations/two"])
            change = edit_change(UID, op, {target: client.docs[ITEM + tail]}, "dream:retired")
            review_memory_hygiene.record_change(UID, change, op, "dream:retired")
    client = _FakeDb({"/".join(k): v for k, v in hygiene[0].rows.items() if k[:2] == ("users", UID)})
    if undo == "edit":
        from utils.memory.memory_service import MemoryService

        correction = MemoryService(db_client=client).update_content(UID, "fact_two", "My new address.")
        corrected_row = deepcopy(client.docs[ITEM + correction.id])
    elif undo == "hash":
        client.docs[ITEM + "fact_two"]["content_hash"] = "stale"
    elif undo == "receipt":
        key = memory_apply_store.privacy_deletion_receipt_id(UID, "fact_two")
        client.docs[USER + "memory_deletion_receipts/" + key] = {"uid": UID}
    original = deepcopy(client.docs[ITEM + "fact_two"])
    if undo in ("hash", "receipt"):
        assert cascade(client, "one").status_code == 503
        assert client.docs[ITEM + "fact_two"] == original
        assert any("/review_changes/" in k for k in client.docs)
        return
    assert sum("/review_changes/" in k for k in client.docs) == (1 if undo else 2)
    for _ in range(2):
        assert cascade(client, "one").status_code == 204
    assert not any("/review_changes/" in k for k in client.docs)
    if undo == "edit":
        assert client.docs[ITEM + correction.id] == corrected_row
        assert client.docs[ITEM + "fact_two"]["status"] == "superseded"
    else:
        assert client.docs[ITEM + "fact_two"]["status"] == "active"
    if undo:
        assert client.docs[ITEM + "fact_two"] == original
    assert ITEM + tail not in client.docs


@pytest.mark.parametrize("corrected", [False, True])
def test_agent_rewrite_and_portability_export(review_client, cascade, monkeypatch, corrected):
    from fastapi import HTTPException
    from database import review_changes
    from database.review_memory_changes import MemoryEdit
    from models.review import ReviewChange
    from services.users.data_export_sources import ExportSources
    from tests.unit.test_dream_memory_hygiene import NOW
    from utils.memory.memory_service import MemoryService

    client, tail = review_client()
    text = "Home is in North Hill by the lake."
    change = ReviewChange(
        change_id="refinement",
        kind="other",
        title="Refine memory",
        edit_kind="memory",
        before=client.docs[ITEM + tail]["content"],
        after=text,
        created_at=NOW,
    )
    review_changes.record_agent_change(
        UID, change, [], edit_key="agent:refinement", memory_edit=MemoryEdit(memory_id=tail, content=text)
    )
    rewrite = client.docs[ITEM + tail]["superseded_by"]
    service = MemoryService(db_client=client)
    assert service.fetch(UID, rewrite).content == text
    personal = service.update_content(UID, rewrite, "My new address.") if corrected else None
    for _ in range(2):
        assert cascade(client, "one").status_code == 204
    with pytest.raises(HTTPException) as error:
        service.fetch(UID, rewrite)
    assert error.value.status_code == 404
    for delete in (adapter.delete_canonical_memory_vector, atom_keyword_index.delete_atom_keyword_doc):
        assert rewrite in {call.args[1] for call in delete.call_args_list}
    assert not any("/review_changes/" in path for path in client.docs)
    client.docs[USER + "deleted_conversations/one"] = {"id": "one"}
    client.get_all = lambda refs, **kw: [r.get() for r in refs]
    monkeypatch.setattr(service.history, "iter_all_live", lambda *a, **kw: iter([]))
    sources = ExportSources()
    sources.settle(["one"], [], ["two"])
    exported = sources.memories(m.model_dump(mode="python") for m in service.iter_portability_export_memories(UID))
    assert {row["content"] for row in exported} == ({TEXT["two"], personal.content} if personal else {TEXT["two"]})


def test_confirmed_merge_with_later_personal_correction(merged, cascade):
    from utils.memory.memory_service import MemoryService

    client, _, tail = merged()
    correction = MemoryService(db_client=client).update_content(UID, tail, "My corrected address.")
    # Confirmation alone does not make the older wording a personal edit.
    client.docs[ITEM + tail].update(user_asserted=True, promotion={"review_decision": "accept"})
    assert cascade(client, "one").status_code == 204
    assert ITEM + tail not in client.docs
    assert client.docs[ITEM + correction.id]["content"] == "My corrected address."
    assert client.docs[ITEM + "fact_two"]["status"] == "active"


def test_retry_existing_receipt_that_also_names_restored_original(merged, cascade):
    client, _, tail = merged()
    delete = atom_keyword_index.delete_atom_keyword_doc
    delete.side_effect = lambda uid, mid, **kw: mid != tail
    with pytest.raises(RuntimeError, match="keyword"):
        cascade(client, "one")
    receipt = next(row for path, row in client.docs.items() if "/memory_source_replacements/" in path)
    receipt["reactivated_memory_ids"] = ["fact_two"]
    operation = client.docs[USER + "memory_operations/" + receipt["operation_id"]]
    operation["committed_memory_item_ids"].append("fact_two")
    delete.side_effect = None
    assert cascade(client, "two").status_code == 204
    assert any("/memory_outbox/" in path and row.get("memory_id") == tail for path, row in client.docs.items())
    delete.reset_mock()
    assert cascade(client, "one").status_code == 204
    assert tail in {call.args[1] for call in delete.call_args_list}


def test_no_journal_requires_both_parents_even_when_one_has_no_evidence(merged, cascade, duplicate_writer):
    client, _, tail = merged(manual=True, duplicate=True)
    del client.docs[ITEM + "fact_one"]
    del client.docs[next(k for k in client.docs if "/review_changes/" in k)]
    assert cascade(client, "two").status_code == 503
    assert client.docs[ITEM + tail]["status"] == "active"


def test_unrelated_generated_profile_and_cache(merged, cascade, monkeypatch):
    client, _, _ = merged()
    profile = {"source": "backend", "source_memory_ids": ["other"], "profile_text": "Other"}
    client.docs[USER[:-1]] = {"ai_user_profile": deepcopy(profile)}
    invalidated = MagicMock()
    monkeypatch.setattr(users, "invalidate", invalidated)
    assert cascade(client, "one").status_code == 204
    assert client.docs[USER[:-1]]["ai_user_profile"] == profile
    invalidated.assert_any_call(users._USER_AI_PROFILE_CACHE, UID)


def test_history_cleanup_rechecks_account_in_transaction(merged):
    from database.legal_holds import destructive_operation_gate

    client, _, _ = merged()
    ref = client.document(USER + "memory_operations/example")
    ref.set({"uid": UID})
    with destructive_operation_gate(UID, kind="explicit_memory_deletion", firestore_client=client):
        client.docs["account_deletions/" + UID] = {"wipe_status": "pending_deletion"}
        with pytest.raises(AccountUnavailable):
            memory_ledger.erase_memory_history(UID, client, ref)
    assert ref.get().exists


def test_journals_and_context_count_against_transaction_limit(merged, cascade, monkeypatch):
    client, _, tail = merged()
    client.docs[USER[:-1]] = {"chat_context_generation": 4}
    # Two tombstone receipts and a replacement receipt use the remaining three slots.
    monkeypatch.setattr(memory_apply_store, "_replacement_mutation_count", lambda **kw: 497)
    assert cascade(client, "one").status_code == 503
    assert client.docs[USER[:-1]]["chat_context_generation"] == 4
    assert client.docs[ITEM + tail]["status"] == "active"
    assert any("/review_changes/" in key for key in client.docs)


def test_cross_day_recap_keeps_other_learnings(review_client, cascade):
    from utils.memory.learned_today import select_memories_learned
    from utils.memory.memory_service import MemoryService

    client, tail = review_client()
    refs = select_memories_learned([MemoryService(db_client=client).fetch(UID, tail)], conversation_ids=["two"])
    assert refs[0].memory_id == tail
    unrelated = {"memory_id": "other", "content": "Independent"}
    path = USER + "daily_summaries/day_b"
    client.docs[path] = {"conversation_refs": [{"id": "two"}], "memories_learned": [refs[0].model_dump(), unrelated]}
    for _ in range(2):
        assert cascade(client, "one").status_code == 204
    assert client.docs[path] == {
        "conversation_refs": [{"id": "two"}],
        "memories_learned": [unrelated],
        "learning_memory_ids": ["other"],
    }


def test_profile_refresh_finishing_after_cascade(merged, cascade, monkeypatch):
    from utils import ai_profile_refresh as refresh

    client, _, tail = merged()
    text = client.docs[ITEM + tail]["content"]
    client.docs[USER[:-1]] = {}
    client.get_all = lambda refs, transaction: [ref.get(transaction=transaction) for ref in refs]
    monkeypatch.setattr(users, "get_data_plane_firestore_client", lambda: client)
    monkeypatch.setattr(users, "get_ai_user_profile_fresh", lambda uid: client.docs[USER[:-1]].get("ai_user_profile"))
    sources = refresh.profile_llm.ProfileSources(memories=[text], source_memory_ids=[tail])
    monkeypatch.setattr(refresh, "collect_sources", lambda *args: (sources, ()))

    def finish(*args, **kwargs):
        assert cascade(client, "one").status_code == 204
        return refresh.profile_llm.ProfileSynthesis(
            profile_text=text, data_sources_used=["memories"], memory_count=1, item_count=1
        )

    monkeypatch.setattr(refresh.profile_llm, "synthesize_ai_user_profile", finish)
    assert refresh._generate(UID) == ({}, False)
    assert cascade(client, "one").status_code == 204
    assert "ai_user_profile" not in client.docs[USER[:-1]]
    independent = {"source_memory_ids": ["fact_two"], "profile_text": TEXT["two"]}
    assert users.write_ai_user_profile_if_unchanged(UID, "", independent, firestore_client=client)

"""Failure boundaries across source replacement, Review and derived copies."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import MagicMock

import pytest

from database import memory_apply_store, review_memory_hygiene, users
from database.chat_context import ChatContextStore
from database.conversation_effect_fence import AccountUnavailable
from models.product_memory import MemoryItem
from services.users import data_export
from tests.support.dream_firestore import Document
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


@pytest.fixture
def duplicate_writer(monkeypatch):
    monkeypatch.setattr(
        Document, "update", lambda ref, values: ref._database.transaction().update(ref, values), raising=False
    )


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
    assert not memory_apply_store.is_combined_ledger_fact(item.model_copy(update={"evidence": item.evidence[:1]}))
    assert cascade(client, "one").status_code == 204
    assert client.docs[ITEM + "fact_two"]["content"] == TEXT["two"]


def test_mixed_sources_require_a_verifiable_journal(merged, cascade):
    client, _, tail = merged()
    for path in list(client.docs):
        if "/review_changes/" in path:
            del client.docs[path]
    assert cascade(client, "one").status_code == 503
    assert client.docs[ITEM + tail]["status"] == "active"
    assert client.docs[ITEM + "fact_two"]["status"] == "superseded"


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

"""Review revisions and concurrent publications around a conversation cascade."""

import pytest

from database import daily_summaries, review_changes, review_memory_hygiene, review_memory_merges, review_store
from models.review import ReviewChange
from tests.unit.fixtures.merged_memory_review import ITEM, TEXT, USER, duplicate_writer, merged, review_client
from tests.unit.test_dream_memory_hygiene import NOW, UID, edit, hygiene, runtime, store
from tests.unit.test_merged_memory_retraction import _agent_edit, cascade
from utils.memory.memory_service import MemoryService


def _active(client):
    return {
        row["memory_id"]: row["content"]
        for key, row in client.docs.items()
        if key.startswith(ITEM) and row["status"] == "active"
    }


def _undo(client):
    review_changes.set_undone(UID, "duplicate", True, now=NOW)
    return {content: key for key, content in _active(client).items()}


@pytest.mark.parametrize("previous_undo", [False, True])
def test_refined_source_before_rewrite_and_merge(review_client, cascade, previous_undo):
    client, _ = review_client(unmerged=not previous_undo)
    if previous_undo:
        review_memory_hygiene.set_undone(UID, "change_fact_two", True)
    original = "fact_one"
    MemoryService(db_client=client).refine(UID, original, {"content": "My own wording."})
    rewrite = _agent_edit(client, original, "rewrite")
    op = edit(
        "merge_memories",
        target="memory_items/" + rewrite,
        other="memory_items/fact_two",
        after="My wording near the lake.",
        evidence=["memory_items/fact_two"],
    )
    change = ReviewChange(change_id="merge", kind="merge_memories", title="Combined", created_at=NOW)
    review_memory_hygiene.record_change(UID, change, op, "dream:merge")
    history = {
        k for k in client.docs if "/review_changes/" in k and not k.endswith(review_store.safe_id("change_fact_two"))
    }
    assert len(history) == 2
    for _ in range(2):
        assert cascade(client, "one").status_code == 204
        assert client.docs[ITEM + original]["content"] == "My own wording."
        assert all(ev["source_id"] != "one" for ev in client.docs[ITEM + original]["evidence"])
        assert history.issubset(client.docs)


@pytest.mark.parametrize("writer", ["amend_user_fact", "save_fact"])
def test_cascade_between_review_writes(review_client, cascade, monkeypatch, writer):
    client, _ = review_client(duplicate=True)
    write = getattr(review_memory_merges, writer)
    results = []

    def interleave(*args, **kwargs):
        results.append(cascade(client, "two").status_code)
        return write(*args, **kwargs)

    monkeypatch.setattr(review_memory_merges, writer, interleave)
    with pytest.raises((review_store.ReviewConflict, RuntimeError)):
        _undo(client)
    assert results == [204]
    assert cascade(client, "two").status_code == 204
    assert _active(client) == {"fact_one": TEXT["one"]}


@pytest.mark.parametrize("action", ["delete", "reject"])
@pytest.mark.parametrize("side,other", [("one", "two"), ("two", "one")])
def test_review_decision_on_undo_copy(review_client, cascade, action, side, other):
    client, _ = review_client(duplicate=True)
    copy = _undo(client)[TEXT[side]]
    service = MemoryService(db_client=client)
    if action == "delete":
        service.delete(UID, copy)
    else:
        service.review(UID, copy, False)
    for _ in range(2):
        assert cascade(client, other).status_code == 204
        assert not _active(client)
        if action == "delete":
            assert not any(k.startswith(ITEM) for k in client.docs)


def test_undo_successor_owner(review_client):
    from database.merged_memory_retraction import _live_original

    client, _ = review_client(duplicate=True)
    copy = _undo(client)[TEXT["two"]]
    correction = MemoryService(db_client=client).update_content(UID, copy, "Corrected")
    client.docs[ITEM + correction.id]["uid"] = "other"
    assert not _live_original(client.transaction(), client.document(USER[:-1]), UID, client.docs[ITEM + copy])


@pytest.mark.parametrize("rewrite", [False, True])
@pytest.mark.parametrize("regenerate", [False, True])
def test_recap_commit_after_cascade(review_client, cascade, monkeypatch, rewrite, regenerate):
    client, tail = review_client()
    if rewrite:
        tail = _agent_edit(client, tail, "rewrite")
    monkeypatch.setattr(daily_summaries, "db", client)
    ref = {"memory_id": tail, "content": client.docs[ITEM + tail]["content"]}
    other = {"memory_id": "fact_two", "content": TEXT["two"]}
    payload = {"id": "day_b", "conversation_refs": [{"id": "two"}], "memories_learned": [ref, other]}
    assert cascade(client, "one").status_code == 204
    if regenerate:
        daily_summaries.update_daily_summary(UID, "day_b", payload)
    else:
        daily_summaries.create_daily_summary(UID, payload)
    assert client.docs[USER + "daily_summaries/day_b"]["memories_learned"] == [other]
    assert payload["memories_learned"] == [other]


@pytest.mark.parametrize("redo", [False, True])
def test_repeat_review_cycle(review_client, cascade, redo):
    client, _ = review_client(duplicate=True)
    for flag in [True, False, True] + ([False] if redo else []):
        review_changes.set_undone(UID, "duplicate", flag, now=NOW)
    for _ in range(2):
        assert cascade(client, "one").status_code == 204
        assert _active(client) == {"fact_two": TEXT["two"]}
        assert not any("/review_changes/" in k for k in client.docs)


@pytest.mark.parametrize("interrupt", [False, True])
def test_many_older_recaps(review_client, cascade, monkeypatch, interrupt):
    from database import recap_memory_refs

    client, tail = review_client()
    cards = [USER + f"daily_summaries/day_{i}" for i in range(501)]
    for path in cards:
        client.docs[path] = {"memories_learned": [{"memory_id": tail, "content": client.docs[ITEM + tail]["content"]}]}
    pages = []
    page = recap_memory_refs._page

    def observe(transaction, owner, ids, cursor):
        pages.append(cursor)
        if interrupt and len(pages) == 2:
            raise RuntimeError("interrupted")
        return page(transaction, owner, ids, cursor)

    monkeypatch.setattr(recap_memory_refs, "_page", observe)
    if interrupt:
        assert cascade(client, "one").status_code == 503
        assert any("/memory_source_replacements/" in path for path in client.docs)
    assert cascade(client, "one").status_code == 204
    assert all(not client.docs[path]["memories_learned"] for path in cards)
    if interrupt:
        assert pages[1] and pages[1] == pages[2]


def test_indexed_recaps_only_read_matching_cards(review_client, cascade, monkeypatch):
    from database import recap_memory_refs

    client, tail = review_client()
    monkeypatch.setattr(daily_summaries, "db", client)
    client.docs[USER + "memory_control/recap_learning_index"] = {"complete": True}
    for i, key in enumerate([tail, "fact_two"]):
        daily_summaries.create_daily_summary(
            UID, {"id": str(i), "memories_learned": [{"memory_id": key, "content": client.docs[ITEM + key]["content"]}]}
        )
    page = recap_memory_refs._page
    seen = []

    def observe(transaction, owner, ids, cursor):
        assert ids
        rows = page(transaction, owner, ids, cursor)
        seen.extend(row.id for row in rows)
        return rows

    monkeypatch.setattr(recap_memory_refs, "_page", observe)
    assert cascade(client, "one").status_code == 204
    assert seen == ["0"]
    assert not client.docs[USER + "daily_summaries/0"]["memories_learned"]
    assert client.docs[USER + "daily_summaries/1"]["memories_learned"][0]["memory_id"] == "fact_two"

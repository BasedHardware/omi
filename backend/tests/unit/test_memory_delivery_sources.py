import pytest

from jobs import memory_delivery as job
from models.memory_apply import MemoryOutboxStatus
from tests.unit.test_memory_delivery import db  # noqa: F401
from tests.unit.test_memory_delivery_recovery import calls  # noqa: F401
from tests.unit.test_memory_outbox_worker import UID, _event_path, _item_path

SENT, REMOVED = (["delete", "upsert"], "delivered"), (["delete"], "delivered")
SKIPPED, MERGE_MARKER = ([], "skipped"), ([], "merge_marker")
OWNER, BY_MERGE = dict(deleted_at=1), dict(kept_by_merge=True)


def into(target):
    return dict(deleted=True, sync_merged_into=target)


@pytest.mark.parametrize(
    "rows, marks, expected",
    [
        (dict(src=into("b"), b={}), {}, SENT),
        (dict(src=into("b"), b=into("c"), c={}), {}, SENT),
        (dict(src=into("b"), b=into("c"), c=into("d"), d=into("e"), e={}), {}, SENT),
        (dict(src=into("b"), b={}), dict(b=OWNER), REMOVED),
        (dict(src=into("b")), dict(b=OWNER), REMOVED),
        (dict(src=into("b"), b=dict(deleted=True)), {}, REMOVED),
        (dict(src=into("b"), b=into("c"), c={}), dict(c=OWNER), REMOVED),
        (dict(src=into("b"), b=into("src")), {}, SKIPPED),
        (dict(src=into("src")), {}, SKIPPED),
        (dict(src=into("b")), {}, SKIPPED),
        (dict(src=into("b"), b=into("c"), c=into("d"), d=into("e"), e=into("f"), f={}), {}, SKIPPED),
        (dict(src=into("b"), b={}), dict(src=BY_MERGE), MERGE_MARKER),
        (dict(src=None), dict(src=BY_MERGE), MERGE_MARKER),
        (dict(src=None, b={}), dict(src=dict(sync_merged_into="b")), MERGE_MARKER),
        (dict(src=into("b"), b={}), dict(src=BY_MERGE, b=OWNER), REMOVED),
        (dict(src=None, b={}), dict(src=dict(sync_merged_into="b"), b=OWNER), REMOVED),
        (dict(src=into("b"), b=into("c"), c={}), dict(b=BY_MERGE, c=OWNER), REMOVED),
    ],
)
def test_a_merge_keeps_what_its_owner_did_not_delete(db, calls, rows, marks, expected):
    user = db.document(f"users/{UID}")
    for key, row in rows.items():
        ref = user.collection("conversations").document(key)
        ref.delete() if row is None else ref.set(row)
    for key, mark in marks.items():
        user.collection("deleted_conversations").document(key).set(mark)
    before = db.document(_event_path("evt-1")).get()
    result, _ = job.Run(db).page(True)
    sent, outcome = expected
    assert calls == sent and result["counts"] == {outcome: 1}
    after = db.document(_event_path("evt-1")).get()
    if outcome == "delivered":
        assert after.to_dict()["status"] == MemoryOutboxStatus.delivered.value
    else:
        assert after.update_time == before.update_time


def test_two_sources_of_one_memory_can_share_a_merge(db, calls):
    ref = db.document(_item_path("mem-1"))
    first = ref.get().to_dict()["evidence"][0]
    other = {**first, "evidence_id": "ev2", "conversation_id": "b", "source_id": "b"}
    ref.update(dict(evidence=[first, other]))
    conversations = db.collection("users").document(UID).collection("conversations")
    conversations.document("src").set(into("b"))
    conversations.document("b").set({})
    assert job.Run(db).page(True)[0]["counts"] == {"delivered": 1}
    assert calls == ["delete", "upsert"]

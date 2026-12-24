"""The per-conversation voice evidence object never outlives the conversation's delete."""

import types

import pytest

from utils.other import storage

PATH = f'audio/u/c/{storage.OWNER_EVIDENCE_CACHE_NAME}'


@pytest.fixture
def objects(monkeypatch):
    stored = {}

    class Blob:
        bucket = None

        def __init__(self, name):
            self.name = name

        def upload_from_string(self, data, **kwargs):
            stored[self.name] = data

        def delete(self):
            if self.name not in stored:
                raise storage.BlobNotFound('already gone')
            del stored[self.name]

    client = types.SimpleNamespace(bucket=lambda name: types.SimpleNamespace(blob=Blob))
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    return stored


def _tombstone_answers(monkeypatch, *answers):
    remaining = list(answers)

    def is_deleted(uid, conversation_id):
        assert (uid, conversation_id) == ('u', 'c')
        answer = remaining.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(storage.conversation_tombstones, 'is_deleted', is_deleted)
    return remaining


def test_a_live_conversation_keeps_its_evidence(monkeypatch, objects):
    unused = _tombstone_answers(monkeypatch, False, False)
    storage.upload_owner_evidence_cache('u', 'c', b'vectors')
    assert set(objects) == {PATH} and not unused


def test_a_deleted_conversation_gets_no_evidence(monkeypatch, objects):
    _tombstone_answers(monkeypatch, True)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: pytest.fail('storage was reached'))
    storage.upload_owner_evidence_cache('u', 'c', b'vectors')
    assert objects == {}


def test_evidence_written_during_a_delete_is_removed(monkeypatch, objects):
    other = 'audio/u/other/' + storage.OWNER_EVIDENCE_CACHE_NAME
    objects[other] = b'kept'
    _tombstone_answers(monkeypatch, False, True)
    storage.upload_owner_evidence_cache('u', 'c', b'vectors')
    assert set(objects) == {other}


def test_an_unconfirmed_second_check_removes_the_evidence_and_raises(monkeypatch, objects):
    _tombstone_answers(monkeypatch, False, RuntimeError('unavailable'))
    with pytest.raises(RuntimeError, match='unavailable'):
        storage.upload_owner_evidence_cache('u', 'c', b'vectors')
    assert objects == {}


def test_losing_the_race_to_the_conversation_purge_is_not_an_error(monkeypatch, objects):
    def is_deleted(uid, conversation_id):
        deleted = PATH in objects
        objects.pop(PATH, None)
        return deleted

    monkeypatch.setattr(storage.conversation_tombstones, 'is_deleted', is_deleted)
    storage.upload_owner_evidence_cache('u', 'c', b'vectors')
    assert objects == {}

import os
from datetime import datetime, timezone
from unittest.mock import Mock

os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")

import pytest

import utils.other.chat_file as chat_file


def _session(session_id, file_ids):
    return {'id': session_id, 'file_ids': file_ids, 'created_at': datetime.now(timezone.utc)}


class _ChatDb:
    """Mirrors the production contract: no ids means every file the account owns."""

    def __init__(self):
        self.files = {
            'file-a': {'id': 'file-a', 'openai_file_id': 'openai-a'},
            'file-b': {'id': 'file-b', 'openai_file_id': 'openai-b'},
        }
        self.sessions = {
            'session-a': _session('session-a', ['file-a']),
            'session-b': _session('session-b', ['file-b']),
            'session-empty': _session('session-empty', []),
        }

    def get_chat_session_by_id(self, _uid, session_id):
        return self.sessions.get(session_id)

    def get_shared_file_ids(self, _uid, session_id, file_ids):
        return {
            fid
            for sid, session in self.sessions.items()
            if sid != session_id
            for fid in session['file_ids']
            if fid in file_ids
        }

    def get_chat_files(self, _uid, files_id=None):
        if not files_id:
            return list(self.files.values())
        return [self.files[file_id] for file_id in files_id if file_id in self.files]

    def delete_multi_files(self, _uid, files_data):
        for file_data in files_data:
            self.files.pop(file_data['id'], None)

    def remove_file_text(self, _uid, files_data):
        self.scrubbed = [row['id'] for row in files_data]

    def remove_files_from_chat_session(self, _uid, session_id, file_ids):
        session = self.sessions[session_id]
        session['file_ids'] = [file_id for file_id in session['file_ids'] if file_id not in file_ids]


@pytest.fixture
def chat_db(monkeypatch):
    fake = _ChatDb()
    deleted = []
    monkeypatch.setattr(chat_file, 'chat_db', fake)
    monkeypatch.setattr(chat_file.legal_holds, 'assert_account_deletion_permitted', lambda _uid: None)
    monkeypatch.setattr(
        chat_file.openai,
        'files',
        type('Files', (), {'delete': staticmethod(lambda file_id, **_kwargs: deleted.append(file_id))})(),
    )
    return fake, deleted


def test_clearing_one_chat_keeps_the_other_sessions_files(chat_db):
    fake, deleted = chat_db

    chat_file.delete_session_files('u1', 'session-a')

    assert sorted(fake.files) == ['file-b']
    assert fake.sessions['session-a']['file_ids'] == []
    assert deleted == ['openai-a']


def test_clearing_a_chat_without_files_deletes_nothing(chat_db):
    fake, deleted = chat_db

    chat_file.delete_session_files('u1', 'session-empty')

    assert sorted(fake.files) == ['file-a', 'file-b']
    assert deleted == []


def test_shared_only_unlinks_without_touching_files(chat_db, monkeypatch):
    fake, deleted = chat_db
    fake.sessions['session-b']['file_ids'] = ['file-a']
    for name in ('get_chat_files', 'remove_file_text', 'delete_multi_files'):
        monkeypatch.setattr(fake, name, Mock(side_effect=AssertionError(name)))
    monkeypatch.setattr(chat_file.FileChatTool, 'cleanup', Mock(side_effect=AssertionError('cleanup')))

    chat_file.delete_session_files('u1', 'session-a')

    assert fake.sessions['session-a']['file_ids'] == []
    assert fake.sessions['session-b']['file_ids'] == ['file-a']
    assert deleted == []


def test_mixed_files_unlink_all_but_only_scrub_and_delete_private_files(chat_db):
    fake, deleted = chat_db
    fake.sessions['session-a']['file_ids'].append('file-b')

    chat_file.delete_session_files('u1', 'session-a')

    assert fake.sessions['session-a']['file_ids'] == []
    assert fake.sessions['session-b']['file_ids'] == ['file-b']
    assert fake.scrubbed == ['file-a']
    assert deleted == ['openai-a']
    assert list(fake.files) == ['file-b']


@pytest.mark.parametrize('held', [True, False])
def test_hold_or_lookup_failure_preserves_links_and_files(chat_db, monkeypatch, held):
    fake, deleted = chat_db
    lookup = Mock(side_effect=RuntimeError('lookup failed'))
    monkeypatch.setattr(fake, 'get_shared_file_ids', lookup)
    if held:
        monkeypatch.setattr(
            chat_file.legal_holds,
            'assert_account_deletion_permitted',
            Mock(side_effect=chat_file.legal_holds.LegalHoldActive),
        )
        chat_file.delete_session_files('u1', 'session-a')
        lookup.assert_not_called()
    else:
        with pytest.raises(RuntimeError, match='lookup failed'):
            chat_file.delete_session_files('u1', 'session-a')

    assert fake.sessions['session-a']['file_ids'] == ['file-a']
    assert not hasattr(fake, 'scrubbed')
    assert list(fake.files) == ['file-a', 'file-b']
    assert deleted == []


def test_shared_file_query_batches_unique_ids_and_streams_all_matches():
    client = Mock()
    user = client.collection.return_value.document.return_value
    sessions = user.collection.return_value
    query = sessions.where.return_value.select.return_value
    ids = [f'f{i}' for i in range(31)]

    def doc(sid, links):
        return Mock(id=sid, to_dict=lambda: {'file_ids': links})

    query.stream.side_effect = [
        [doc('self', ids)] + [doc(str(i), ['f0']) for i in range(100)] + [doc('late', ['f29', 'other'])],
        [doc('last', ['f30'])],
    ]
    shared = chat_file.chat_db.get_shared_file_ids('u1', 'self', ['', None, *ids, 'f0'], firestore_client=client)

    assert shared == {'f0', 'f29', 'f30'}
    client.collection.assert_called_once_with('users')
    client.collection.return_value.document.assert_called_once_with('u1')
    user.collection.assert_called_once_with('chat_sessions')
    filters = [call.kwargs['filter'] for call in sessions.where.call_args_list]
    assert [(f.field_path, f.op_string, f.value) for f in filters] == [
        ('file_ids', 'array_contains_any', ids[:30]),
        ('file_ids', 'array_contains_any', ids[30:]),
    ]


def test_shared_file_query_skips_empty_ids_and_propagates_later_batch_failure():
    client = Mock()
    lookup = chat_file.chat_db.get_shared_file_ids
    assert lookup('u1', 'self', ['', None], firestore_client=client) == set()
    client.collection.assert_not_called()

    sessions = client.collection.return_value.document.return_value.collection.return_value
    sessions.where.return_value.select.return_value.stream.side_effect = [[], RuntimeError('second batch')]
    with pytest.raises(RuntimeError, match='second batch'):
        lookup('u1', 'self', [str(i) for i in range(31)], firestore_client=client)

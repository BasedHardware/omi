import os
from unittest.mock import Mock

os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")

import pytest

import utils.other.chat_file as chat_file


@pytest.fixture
def chat_db(monkeypatch):
    from testing.e2e.fakes import firestore as fake_firestore

    store = fake_firestore.setup_fake_firestore()
    monkeypatch.setattr(chat_file.chat_db, 'db', store)
    user = store.collection('users').document('u1')
    for suffix in ('a', 'b'):
        fid = f'file-{suffix}'
        user.collection('files').document(fid).set(
            {'id': fid, 'openai_file_id': f'openai-{suffix}', 'document_text': 'sealed'}
        )
        user.collection('chat_sessions').document(f'session-{suffix}').set({'file_ids': [fid]})
    user.collection('chat_sessions').document('session-empty').set({'file_ids': []})
    deleted = []
    monkeypatch.setattr(chat_file.legal_holds, 'assert_account_deletion_permitted', lambda _uid: None)
    monkeypatch.setattr(
        chat_file.openai,
        'files',
        type('Files', (), {'delete': staticmethod(lambda file_id, **_kwargs: deleted.append(file_id))})(),
    )
    yield user, deleted
    fake_firestore.teardown_fake_firestore()


def _files(user):
    return {doc.id: doc.to_dict() for doc in user.collection('files').stream()}


def _session(user, suffix):
    return user.collection('chat_sessions').document(f'session-{suffix}')


def test_clearing_one_chat_keeps_the_other_sessions_files(chat_db):
    user, deleted = chat_db

    chat_file.delete_session_files('u1', 'session-a')

    assert sorted(_files(user)) == ['file-b']
    assert _session(user, 'a').get().to_dict()['file_ids'] == []
    assert deleted == ['openai-a']


def test_clearing_a_chat_without_files_deletes_nothing(chat_db):
    user, deleted = chat_db

    chat_file.delete_session_files('u1', 'session-empty')

    assert sorted(_files(user)) == ['file-a', 'file-b']
    assert deleted == []


def test_shared_only_unlinks_without_touching_files(chat_db, monkeypatch):
    user, deleted = chat_db
    _session(user, 'b').update({'file_ids': ['file-a']})
    before = _files(user)
    monkeypatch.setattr(chat_file.FileChatTool, 'cleanup', Mock(side_effect=AssertionError('cleanup')))

    chat_file.delete_session_files('u1', 'session-a')

    assert _session(user, 'a').get().to_dict()['file_ids'] == []
    assert _session(user, 'b').get().to_dict()['file_ids'] == ['file-a']
    assert _files(user) == before
    assert deleted == []


def test_mixed_files_unlink_all_but_only_scrub_and_delete_private_files(chat_db):
    user, deleted = chat_db
    _session(user, 'a').update({'file_ids': ['file-a', 'file-b']})

    chat_file.delete_session_files('u1', 'session-a')

    assert _session(user, 'a').get().to_dict()['file_ids'] == []
    assert _session(user, 'b').get().to_dict()['file_ids'] == ['file-b']
    assert _files(user)['file-b']['document_text'] == 'sealed'
    assert deleted == ['openai-a']
    assert sorted(_files(user)) == ['file-b']


@pytest.mark.parametrize('held', [True, False])
def test_hold_or_lookup_failure_preserves_links_and_files(chat_db, monkeypatch, held):
    user, deleted = chat_db
    lookup = Mock(side_effect=RuntimeError('lookup failed'))
    monkeypatch.setattr(chat_file.chat_db, 'get_shared_file_ids', lookup)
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

    assert _session(user, 'a').get().to_dict()['file_ids'] == ['file-a']
    assert _files(user)['file-a']['document_text'] == 'sealed'
    assert sorted(_files(user)) == ['file-a', 'file-b']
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


def test_multiple_batches_remove_local_files_and_keep_shared_links(chat_db):
    user, deleted = chat_db
    local = [f'local-{i}' for i in range(30)]
    for fid in local:
        user.collection('files').document(fid).set({'id': fid, 'document_text': 'sealed'})
    _session(user, 'a').update({'file_ids': [*local, 'file-a', 'file-b', 'file-a', 'missing']})

    chat_file.delete_session_files('u1', 'session-a')

    assert _session(user, 'a').get().to_dict()['file_ids'] == []
    assert _session(user, 'b').get().to_dict()['file_ids'] == ['file-b']
    assert sorted(_files(user)) == ['file-b']
    assert deleted == ['openai-a']

"""Chat attachments leave the provider with their chat or account, and an outage holds back neither."""

from types import SimpleNamespace

import httpx
import openai
import pytest

import database.chat as chat_db
import database.users as users_db
from routers import chat_sessions
from testing.e2e.fakes.firestore import setup_fake_firestore, teardown_fake_firestore
from utils.other import chat_file

UID = 'uid-1'


def keep():
    pass


class Provider:
    def __init__(self, files):
        self.files = set(files)
        self.refused = set()
        self.down = None
        self.calls = []

    def delete(self, file_id, timeout):
        self.calls.append(file_id)
        request = httpx.Request('DELETE', 'https://provider.invalid/files')
        if self.down:
            raise self.down
        if file_id in self.refused:
            raise openai.BadRequestError('no', response=httpx.Response(400, request=request), body=None)
        if file_id not in self.files:
            raise openai.NotFoundError('gone', response=httpx.Response(404, request=request), body=None)
        self.files.remove(file_id)


@pytest.fixture
def world(monkeypatch):
    rows = {
        'photo': {'id': 'photo', 'openai_file_id': 'file-photo'},
        'video': {'id': 'video', 'openai_file_id': 'file-sheet', 'video': {'strip_file_id': 'file-strip'}},
        'elsewhere': {'id': 'elsewhere', 'openai_file_id': 'file-elsewhere'},
    }
    provider = Provider({'file-photo', 'file-sheet', 'file-strip', 'file-elsewhere'})
    sessions = {'s1': {'id': 's1', 'file_ids': ['photo', 'video']}}
    order = []
    monkeypatch.setattr(chat_file.openai, 'files', provider)
    monkeypatch.setattr(
        chat_db, 'get_chat_files', lambda uid, ids=None: [r for k, r in rows.items() if not ids or k in ids]
    )
    monkeypatch.setattr(chat_db, 'delete_multi_files', lambda uid, gone: [rows.pop(r['id']) for r in gone])
    monkeypatch.setattr(chat_db, 'get_chat_session_by_id', lambda uid, sid: sessions.get(sid))
    monkeypatch.setattr(
        chat_db, 'delete_chat_session', lambda uid, sid, cascade_messages=False: sessions.pop(sid, None)
    )
    monkeypatch.setattr(
        chat_db, 'remove_file_text', lambda uid, files: order.append(('text', [row['id'] for row in files]))
    )
    monkeypatch.setattr(
        chat_db, 'remove_files_from_chat_session', lambda uid, sid, ids: order.append(('unlink', sid, ids))
    )
    monkeypatch.setattr(chat_file.legal_holds, 'assert_account_deletion_permitted', lambda _uid: None)
    record = []
    monkeypatch.setattr(users_db, 'get_pending_chat_provider_files', lambda uid: list(record))
    monkeypatch.setattr(
        users_db, 'set_pending_chat_provider_files', lambda uid, ids: record.__setitem__(slice(None), ids)
    )
    return SimpleNamespace(rows=rows, provider=provider, sessions=sessions, order=order, record=record)


NO_KEY = openai.OpenAIError('The api_key client option must be set')
OUTAGE = openai.APITimeoutError(request=httpx.Request('DELETE', 'https://provider.invalid/files'))


def test_deleting_one_chat_deletes_only_its_files(world):
    for _ in range(2):
        assert chat_sessions.delete_chat_session('s1', uid=UID) == {'status': 'ok'}
    assert world.sessions == {}
    assert world.provider.files == {'file-elsewhere'}
    assert set(world.rows) == {'elsewhere'}


def test_a_file_the_provider_refuses_keeps_its_row_but_leaves_the_chat(world):
    world.provider.refused = {'file-strip'}
    assert chat_sessions.delete_chat_session('s1', uid=UID) == {'status': 'ok'}
    assert set(world.rows) == {'video', 'elsewhere'}
    assert world.order == [('text', ['photo', 'video']), ('unlink', 's1', ['photo', 'video'])]


@pytest.mark.parametrize('down', [NO_KEY, OUTAGE])
def test_an_outage_is_met_once_and_the_chat_still_goes(world, down):
    world.provider.down = down
    assert chat_sessions.delete_chat_session('s1', uid=UID) == {'status': 'ok'}
    assert world.sessions == {} and len(world.provider.calls) == 1
    assert set(world.rows) == {'photo', 'video', 'elsewhere'}
    assert [step[0] for step in world.order] == ['text', 'unlink']


def test_a_kept_row_loses_the_text_and_a_removed_row_does_not_come_back(monkeypatch):
    store = setup_fake_firestore()
    monkeypatch.setattr(chat_db, 'db', store)
    try:
        files = store.collection('users').document(UID).collection('files')
        stored = [
            {'id': 'note', 'openai_file_id': 'file-note', 'document_text': 'sealed'},
            {'id': 'clip', 'openai_file_id': 'file-sheet', 'video': {'strip_file_id': 's', 'transcript': 'sealed'}},
            {'id': 'photo', 'openai_file_id': 'file-photo', 'video': None},
        ]
        for row in stored:
            files.document(row['id']).set(row)
        chat_db.remove_file_text(UID, [{'id': 'gone', 'document_text': 'sealed'}, *stored])
        assert {doc.id: doc.to_dict() for doc in files.stream()} == {
            'note': {'id': 'note', 'openai_file_id': 'file-note'},
            'clip': {'id': 'clip', 'openai_file_id': 'file-sheet', 'video': {'strip_file_id': 's'}},
            'photo': stored[2],
        }
    finally:
        teardown_fake_firestore()


@pytest.mark.parametrize('down', [NO_KEY, OUTAGE])
def test_account_wipe_moves_what_is_left_to_the_deletion_record_after_one_failure(world, down, caplog):
    world.provider.down = down
    assert chat_file.delete_all_chat_files(UID, keep_claim=keep) == 4
    assert len(world.provider.calls) == 1, 'an outage is met once, not once per file'
    assert set(world.record) == world.provider.files
    assert f"provider_key={'missing' if down is NO_KEY else 'set'}" in caplog.text

    world.rows.clear()  # the rest of the wipe removes the rows
    world.provider.down = None
    assert chat_file.delete_all_chat_files(UID, keep_claim=keep) == 0
    assert world.record == [] and world.provider.files == set()


def test_account_wipe_passes_a_refused_file_and_can_be_repeated(world):
    world.provider.refused = {'file-strip'}
    for _ in range(2):
        assert chat_file.delete_all_chat_files(UID, keep_claim=keep) == 1
        assert world.record == ['file-strip'] and world.provider.files == {'file-strip'}


def test_account_wipe_stops_at_its_time_budget_and_the_next_attempt_goes_on(world, monkeypatch):
    clock = iter([0.0, 0.0, chat_file._ACCOUNT_WIPE_BUDGET_SECONDS])
    monkeypatch.setattr(chat_file, 'time', SimpleNamespace(monotonic=lambda: next(clock)))
    assert chat_file.delete_all_chat_files(UID, keep_claim=keep) == 3
    assert len(world.provider.calls) == 1 and set(world.record) == world.provider.files

    world.rows.clear()
    monkeypatch.setattr(chat_file, 'time', SimpleNamespace(monotonic=lambda: 0.0))
    assert chat_file.delete_all_chat_files(UID, keep_claim=keep) == 0
    assert world.record == [] and world.provider.files == set()


def test_account_wipe_renews_its_claim_on_the_way_and_stops_when_it_is_lost(world, monkeypatch):
    clock = iter([0.0, 0.0, 29.0, 31.0, 40.0, 0.0, 31.0])
    monkeypatch.setattr(chat_file, 'time', SimpleNamespace(monotonic=lambda: next(clock)))
    renewed = []
    assert chat_file.delete_all_chat_files(UID, keep_claim=lambda: renewed.append(len(world.provider.calls))) == 0
    assert renewed == [2]

    world.record[:] = ['file-late']

    def lost():
        raise RuntimeError('claim lost')

    with pytest.raises(RuntimeError, match='claim lost'):
        chat_file.delete_all_chat_files(UID, keep_claim=lost)
    assert world.record == ['file-late'] and len(world.provider.calls) == 4


def test_the_deletion_record_keeps_the_list_until_it_is_empty(monkeypatch):
    store = setup_fake_firestore()
    monkeypatch.setattr(users_db, 'account_deletion_firestore_client', lambda: store)
    monkeypatch.setattr(
        users_db, 'account_deletion_document', lambda uid, **_kw: store.collection('account_deletions').document(uid)
    )
    try:
        record = store.collection('account_deletions').document(UID)
        record.set({'wipe_status': 'running'})
        users_db.set_pending_chat_provider_files(UID, ['file-1', 'file-2'])
        assert users_db.get_pending_chat_provider_files(UID) == ['file-1', 'file-2']
        users_db.set_pending_chat_provider_files(UID, [])
        assert record.get().to_dict() == {'wipe_status': 'running'}
        assert users_db.get_pending_chat_provider_files(UID) == []
    finally:
        teardown_fake_firestore()

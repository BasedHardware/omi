"""Chat attachments leave the provider with their chat or account, and an outage holds back neither."""

from datetime import datetime, timezone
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
NOW = datetime(2026, 12, 25, tzinfo=timezone.utc)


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


class World:
    """One account in the fake store, with the real chat database code on it."""

    def __init__(self, user, provider, record):
        self.user, self.provider, self.record = user, provider, record

    @property
    def rows(self):
        return {doc.id: doc.to_dict() for doc in self.user.collection('files').stream()}

    @property
    def sessions(self):
        return {doc.id: doc.to_dict()['file_ids'] for doc in self.user.collection('chat_sessions').stream()}

    def remove_rows(self):
        for file_id in self.rows:
            self.user.collection('files').document(file_id).delete()


FILES = [
    {'id': 'photo', 'openai_file_id': 'file-photo', 'document_text': 'sealed'},
    {'id': 'video', 'openai_file_id': 'file-sheet', 'video': {'strip_file_id': 'file-strip', 'transcript': 'sealed'}},
    {'id': 'elsewhere', 'openai_file_id': 'file-elsewhere', 'document_text': 'sealed'},
]


@pytest.fixture
def world(monkeypatch):
    store = setup_fake_firestore()
    monkeypatch.setattr(chat_db, 'db', store)
    user = store.collection('users').document(UID)
    user.set({'id': UID})
    for row in FILES:
        user.collection('files').document(row['id']).set(row)
    user.collection('chat_sessions').document('s1').set({'created_at': NOW, 'file_ids': ['photo', 'video']})
    provider = Provider({'file-photo', 'file-sheet', 'file-strip', 'file-elsewhere'})
    monkeypatch.setattr(chat_file.openai, 'files', provider)
    monkeypatch.setattr(chat_file.legal_holds, 'assert_account_deletion_permitted', lambda _uid: None)
    record = []
    monkeypatch.setattr(users_db, 'get_pending_chat_provider_files', lambda uid: list(record))
    monkeypatch.setattr(
        users_db, 'set_pending_chat_provider_files', lambda uid, ids: record.__setitem__(slice(None), ids)
    )
    yield World(user, provider, record)
    teardown_fake_firestore()


NO_KEY = openai.OpenAIError('The api_key client option must be set')
OUTAGE = openai.APITimeoutError(request=httpx.Request('DELETE', 'https://provider.invalid/files'))


def test_deleting_one_chat_deletes_only_its_files(world):
    for _ in range(2):
        assert chat_sessions.delete_chat_session('s1', uid=UID) == {'status': 'ok'}
    assert world.sessions == {}
    assert world.provider.files == {'file-elsewhere'}
    assert set(world.rows) == {'elsewhere'}


KEPT_VIDEO = {'id': 'video', 'openai_file_id': 'file-sheet', 'video': {'strip_file_id': 'file-strip'}}


def test_a_file_the_provider_refuses_keeps_its_row_without_the_text(world):
    world.provider.refused = {'file-strip'}
    assert chat_sessions.delete_chat_session('s1', uid=UID) == {'status': 'ok'}
    assert world.rows == {'video': KEPT_VIDEO, 'elsewhere': FILES[2]}


@pytest.mark.parametrize('down', [NO_KEY, OUTAGE])
def test_an_outage_is_met_once_and_text_and_link_are_gone_before_it(world, down, monkeypatch):
    seen = []

    def delete(file_id, timeout):
        seen.append((world.sessions, world.rows))
        raise down

    monkeypatch.setattr(world.provider, 'delete', delete)
    assert chat_sessions.delete_chat_session('s1', uid=UID) == {'status': 'ok'}
    kept = {'photo': {'id': 'photo', 'openai_file_id': 'file-photo'}, 'video': KEPT_VIDEO, 'elsewhere': FILES[2]}
    assert seen == [({'s1': []}, kept)]
    assert world.sessions == {} and world.rows == kept


def test_removing_the_text_does_not_bring_a_removed_row_back(world):
    chat_db.remove_file_text(UID, [{'id': 'gone', 'document_text': 'sealed'}])
    assert set(world.rows) == {'photo', 'video', 'elsewhere'}


@pytest.mark.parametrize('down', [NO_KEY, OUTAGE])
def test_account_wipe_moves_what_is_left_to_the_deletion_record_after_one_failure(world, down, caplog):
    world.provider.down = down
    assert chat_file.delete_all_chat_files(UID, keep_claim=keep) == 4
    assert len(world.provider.calls) == 1, 'an outage is met once, not once per file'
    assert set(world.record) == world.provider.files
    assert f"provider_key={'missing' if down is NO_KEY else 'set'}" in caplog.text

    world.remove_rows()  # the rest of the wipe removes the rows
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

    world.remove_rows()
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


def test_interleaved_deletions_retry_the_last_link(world, monkeypatch):
    from fake_firestore.transaction import FakeTransaction
    from google.api_core.exceptions import Aborted

    world.user.collection('chat_sessions').document('s2').set({'file_ids': ['photo', 'video']})
    observed = []

    def interleave(tx):
        # The fake stages writes but does not detect conflicts. Commit s2 between
        # s1's read and commit, then deliver the conflict Firestore would report.
        conflict.undo()
        chat_file.delete_session_files(UID, 's2')
        observed.append((world.sessions, world.rows, list(world.provider.calls)))
        raise Aborted('another session unlinked the files')

    with monkeypatch.context() as conflict:
        conflict.setattr(FakeTransaction, '_commit', interleave)
        chat_file.delete_session_files(UID, 's1')

    assert observed == [({'s1': ['photo', 'video'], 's2': []}, {row['id']: row for row in FILES}, [])]
    assert world.sessions == {'s1': [], 's2': []}
    assert sorted(world.provider.calls) == ['file-photo', 'file-sheet', 'file-strip']
    assert world.provider.files == {'file-elsewhere'}
    assert world.rows == {'elsewhere': FILES[2]}

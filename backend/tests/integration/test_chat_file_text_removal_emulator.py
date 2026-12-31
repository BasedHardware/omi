"""The stored text of a chat attachment goes with the chat and with the account, and stays under a legal hold.

It goes also when the provider refuses to delete its file; then the row stays, without the text.

Real routes and real deletion code on the Firestore emulator, synthetic owners only.

Run: firebase emulators:exec --only firestore --project demo-omi \
  "pytest tests/integration/test_chat_file_text_removal_emulator.py"
"""

from datetime import datetime, timezone
import os
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import _client, batch_pipeline_purge, legal_holds, user_data_deletion
from database import users as users_db
from models.chat import FileChat
from routers import chat, chat_sessions
from services.users import account_deletion
from utils.other import chat_file

pytestmark = pytest.mark.integration
NOW = datetime(2026, 12, 25, tzinfo=timezone.utc)


@pytest.fixture
def owner(monkeypatch):
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback emulator required; no cloud fallback')
    store = firestore.Client(project=f'demo-chat-files-{uuid4().hex[:8]}', credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_firestore_client', store)
    monkeypatch.setattr(_client, '_data_plane_firestore_client', store)
    provider = []
    monkeypatch.setattr(
        chat_file.openai, 'files', SimpleNamespace(delete=lambda file_id, **_kwargs: provider.append(file_id))
    )
    # Cloud Storage and Redis steps of the wipe; this owner has nothing there.
    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda _uid: None)
    monkeypatch.setattr(user_data_deletion, 'purge_plugin_user_state', lambda *_args: None)
    monkeypatch.setattr(user_data_deletion, 'delete_generic_cache', lambda *_args: None)
    monkeypatch.setattr(chat, 'initial_message_util', lambda *_args, **_kwargs: _greeting())
    uid = f'synthetic-{uuid4().hex[:8]}'
    user = store.collection('users').document(uid)
    user.set({'id': uid})
    yield SimpleNamespace(store=store, uid=uid, user=user, provider=provider)
    store.close()


def _greeting():
    return {'id': 'm', 'text': 'hi', 'created_at': NOW, 'sender': 'ai', 'type': 'text'}


def _chat(owner, session_id: str, app_id: str | None = None):
    """A chat with one message and one text file, stored the way the upload and send routes store them."""
    file = FileChat(
        id=f'file-{session_id}', name='note.txt', mime_type='text/plain', openai_file_id=session_id, created_at=NOW
    )
    row = owner.user.collection('files').document(file.id)
    row.set(chat_file.stored_file_row(file, {'document_text': 'The code word is tangerine.'}, owner.uid))
    session = {'id': session_id, 'plugin_id': app_id, 'app_id': app_id, 'created_at': NOW, 'updated_at': NOW}
    owner.user.collection('chat_sessions').document(session_id).set({**session, 'file_ids': [file.id]})
    message = {'id': f'message-{session_id}', 'text': 'x', 'sender': 'human', 'type': 'text', 'created_at': NOW}
    owner.user.collection('messages').document(message['id']).set(
        {**message, 'plugin_id': app_id, 'chat_session_id': session_id, 'files_id': [file.id]}
    )
    assert row.get().to_dict()['document_text']
    return row


def _client_for(owner):
    app = FastAPI()
    for module in (chat, chat_sessions):
        app.include_router(module.router)
        app.dependency_overrides[module.auth.get_current_user_uid] = lambda: owner.uid
    return TestClient(app)


REMOVALS = [
    pytest.param('/v2/messages', id='clear the current chat'),
    pytest.param('/v2/messages?chat_session_id=gone', id='clear a chosen chat'),
    pytest.param('/v1/messages', id='clear the chat, old route'),
    pytest.param('/v2/desktop/messages', id='clear the main chat, Mac'),
    pytest.param('/v2/desktop/messages?session_id=gone', id='clear a chosen chat, desktop'),
    pytest.param('/v2/chat-sessions/gone', id='delete a single chat'),
]


@pytest.mark.parametrize('route', REMOVALS)
def test_removing_a_chat_removes_the_text_of_its_files_only(owner, route):
    gone, kept = _chat(owner, 'gone'), _chat(owner, 'kept', app_id='another-app')

    response = _client_for(owner).delete(route)

    assert response.status_code == 200, response.text
    assert not gone.get().exists
    assert not owner.user.collection('messages').document('message-gone').get().exists
    assert owner.provider == ['gone']
    assert kept.get().to_dict()['document_text']


@pytest.mark.parametrize('route', REMOVALS)
def test_a_file_the_provider_keeps_leaves_a_row_without_the_text(owner, route, monkeypatch):
    row = _chat(owner, 'gone')
    before = row.get().to_dict()

    def refuse(_file_id, **_kwargs):
        raise RuntimeError('provider down')

    monkeypatch.setattr(chat_file.openai, 'files', SimpleNamespace(delete=refuse))

    response = _client_for(owner).delete(route)

    assert response.status_code == 200, response.text
    assert not owner.user.collection('messages').document('message-gone').get().exists
    del before['document_text']
    assert row.get().to_dict() == before
    session = owner.user.collection('chat_sessions').document('gone').get()
    assert not session.exists or session.to_dict()['file_ids'] == []


@pytest.mark.parametrize('route', REMOVALS)
def test_a_legal_hold_keeps_the_text_and_the_chat_still_goes(owner, route):
    row = _chat(owner, 'gone')
    before = row.get().to_dict()
    legal_holds.place_legal_hold(owner.uid, issuer=next(iter(legal_holds._AUTHORIZED_ISSUERS)))

    response = _client_for(owner).delete(route)

    assert response.status_code == 200, response.text
    assert not owner.user.collection('messages').document('message-gone').get().exists
    assert row.get().to_dict() == before
    assert owner.provider == []


def test_deleting_the_account_removes_the_text(owner):
    row = _chat(owner, 'gone')
    _chat(owner, 'also', app_id='another-app')

    assert users_db.delete_user_data(owner.uid, preserved_plugin_app_ids=None)['status'] == 'ok'

    assert not row.get().exists
    assert list(owner.user.collections()) == []
    assert not owner.user.get().exists


def test_a_legal_hold_stops_the_account_deletion_before_the_text(owner, monkeypatch):
    row = _chat(owner, 'gone')
    before = row.get().to_dict()
    issuer = next(iter(legal_holds._AUTHORIZED_ISSUERS))
    legal_holds.place_legal_hold(owner.uid, issuer=issuer)
    monkeypatch.setattr(account_deletion, '_emit_deletion_telemetry', lambda *_args: None)

    with pytest.raises(legal_holds.LegalHoldActive):
        account_deletion.start_account_deletion(owner.uid)
    assert account_deletion.background_wipe_user_data(owner.uid) is not True
    assert row.get().to_dict() == before

    legal_holds.place_legal_hold(owner.uid, issuer=issuer, active=False)
    users_db.delete_user_data(owner.uid, preserved_plugin_app_ids=None)
    assert not row.get().exists


@pytest.mark.parametrize('survivor', [False, True])
def test_desktop_clear_only_removes_a_shared_file_at_its_last_session(owner, survivor):
    row = _chat(owner, 'first')
    row.update({'video.transcript': 'shared transcript'})
    original = row.get().to_dict()
    sessions = owner.user.collection('chat_sessions')
    for sid in ['second'] + (['kept'] if survivor else []):
        sessions.document(sid).set(
            {'id': sid, 'created_at': NOW, 'plugin_id': 'other' if sid == 'kept' else None, 'file_ids': [row.id]}
        )

    response = _client_for(owner).delete('/v2/desktop/messages')

    assert response.status_code == 200, response.text
    for sid in ('first', 'second'):
        assert sessions.document(sid).get().to_dict()['file_ids'] == []
    if survivor:
        assert sessions.document('kept').get().to_dict()['file_ids'] == [row.id]
        assert row.get().to_dict() == original
        assert owner.provider == []
    else:
        assert not row.get().exists
        assert owner.provider == ['first']


def test_concurrent_removals_scrub_and_delete_the_last_copy(owner, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, local

    row = _chat(owner, 'first')
    row.update({'video': {'transcript': 'sealed', 'strip_file_id': 'strip'}})
    sessions = owner.user.collection('chat_sessions')
    sessions.document('second').set({'file_ids': [row.id]})
    ready = Barrier(2, timeout=15)
    worker = local()
    check_hold = legal_holds.assert_account_deletion_permitted

    def meet_after_session_read(uid):
        check_hold(uid)
        if not getattr(worker, 'started', False):
            worker.started = True
            ready.wait()

    seen = []

    def delete(file_id, **_kwargs):
        seen.append((file_id, row.get().to_dict(), [doc.to_dict()['file_ids'] for doc in sessions.stream()]))

    monkeypatch.setattr(legal_holds, 'assert_account_deletion_permitted', meet_after_session_read)
    monkeypatch.setattr(chat_file.openai, 'files', SimpleNamespace(delete=delete))
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(chat_file.delete_session_files, owner.uid, sid) for sid in ('first', 'second')]
        for future in futures:
            future.result(timeout=60)

    assert sorted(file_id for file_id, _, _ in seen) == ['first', 'strip']
    for _, data, links in seen:
        assert links == [[], []]
        assert 'document_text' not in data and data['video'] == {'strip_file_id': 'strip'}
    assert not row.get().exists

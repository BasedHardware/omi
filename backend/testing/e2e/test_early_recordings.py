"""A recording with the pre-pairing mark, through the real routes.

No list, search or screen serves it, it can still be deleted, and Support can open it for its owner.
"""

from datetime import timedelta

import pytest

from early_recording_fixture import CLOSED, MARK, PAIRED, UID, WORD, account, row

LISTS = [
    ('app', '/v1/conversations?limit=10'),
    ('app', '/v1/conversations?limit=10&statuses=completed'),
    ('app', '/v1/folders/folder/conversations'),
    ('dev', '/v1/dev/user/conversations'),
    ('dev', '/v1/dev/user/conversations?include_transcript=true'),
    ('mcp', '/v1/mcp/conversations'),
    ('app', '/v1/users/export'),
]


@pytest.mark.parametrize('who, path', LISTS)
def test_no_list_has_it(account, who, path):
    shown = account(path, who)
    assert shown.status_code == 200, shown.text
    body = shown.json()
    rows = {row['id']: row for row in (body['conversations'] if isinstance(body, dict) else body)}
    assert set(rows) == {'later'} and WORD not in str(rows)
    # The in-memory store cannot select the nested title the MCP card asks for.
    assert who == 'mcp' or rows['later']['structured']['title'] == 'harbor'


def test_it_does_not_open(account):
    path = '/v1/conversations/early'
    answers = [account(path), account(path, **{'X-Omi-Recording-Detail': '1'}), account(f'{path}?status_poll=1')]
    assert [(a.status_code, a.json()) for a in answers] == [(404, CLOSED)] * 3
    for part in ('photos', 'transcripts', 'recording', 'shared', 'entities'):
        assert account(f'{path}/{part}').status_code == 404, part
    assert account('/v1/sync/audio/early/urls').status_code == 404
    assert account('/v1/conversations/later').json()['structured']['title'] == 'harbor'


def test_support_can_open_one_for_its_owner_and_undo_it(account, fake_firestore, monkeypatch, tmp_path):
    from scripts.support import ops
    from utils.support import early_recordings

    monkeypatch.setattr(early_recordings, 'PROOF_RULE_APPROVED', True)
    monkeypatch.setattr(early_recordings, '_firestore_client', lambda: fake_firestore)

    def support(command, *options):
        words = ['--ticket', 't', '--actor', 'a', '--reason', 'r', 'early-recordings', command, UID, *options]
        assert ops.main([*words, '--apply'], firestore_client=fake_firestore) == 0

    row('second', PAIRED - timedelta(days=2), 'walrus', capture_time_trust='untrusted', **MARK)
    (tmp_path / 'list').write_text('early\n')
    path = '/v1/conversations/early'
    support('open', '--recordings', str(tmp_path / 'list'), '--sha256', early_recordings.checksum(['early']))
    for who, listing in LISTS:
        shown = account(listing, who)
        assert shown.status_code == 200 and WORD in shown.text and 'walrus' not in shown.text, listing
    assert (account(path).status_code, account(path).json()['structured']['title']) == (200, WORD)
    assert account('/v1/sync/audio/early/urls').status_code == 200
    assert account('/v1/conversations/second').status_code == 404

    support('undo')
    assert (account(path).status_code, account(path).json()) == (404, CLOSED)
    assert WORD not in account('/v1/conversations?limit=10').text


def test_a_speaker_label_cannot_be_rejected_in_it(account, client, auth_headers, live_user):
    before = live_user.collection('conversations').document('early').get().to_dict()
    path = '/v1/conversations/early/speakers/0/reject'
    answer = client.post(path, headers=auth_headers, json={'kind': 'not_me', 'segment_ids': ['s1']})
    assert answer.status_code == 404
    assert live_user.collection('conversations').document('early').get().to_dict() == before


def test_a_missing_recording_has_no_reason(account, live_user):
    live_user.collection('deleted_conversations').document('early').set({'conversation_id': 'early'})
    for cid in ('early', 'never'):
        gone = account(f'/v1/conversations/{cid}')
        assert (gone.status_code, gone.json()) == (404, {'detail': 'Conversation not found'})


@pytest.mark.parametrize(
    'who, path',
    [
        ('dev', '/v1/dev/user/conversations/early?include_transcript=true'),
        ('mcp', '/v1/mcp/conversations/early'),
    ],
)
def test_an_app_cannot_read_it_by_id(account, who, path):
    assert account(path, who).status_code == 404
    assert account(path.replace('early', 'later'), who).status_code == 200


@pytest.mark.parametrize(
    'query, titles',
    [
        ('fish', {'later': 'harbor'}),
        ('', {'later': 'harbor'}),
        ('conversation:early', {}),
    ],
)
def test_no_search_finds_it(account, client, auth_headers, monkeypatch, query, titles):
    import routers.conversations as routes

    page = {'items': [{'id': 'early'}, {'id': 'later'}], 'total_pages': 1, 'current_page': 1, 'per_page': 10}
    monkeypatch.setattr(routes, 'search_conversations', lambda **_options: page)
    monkeypatch.setattr(routes, 'pinecone_enabled', lambda: False)
    found = client.post('/v1/conversations/search', headers=auth_headers, json={'query': query})
    assert found.status_code == 200, found.text
    assert {row['id']: row['structured']['title'] for row in found.json()['items']} == titles
    assert WORD not in found.text


def test_an_enabled_app_neither_lists_nor_finds_it(account, client, monkeypatch):
    import routers.integration as routes

    monkeypatch.setattr(routes, 'verify_api_key', lambda *_args: True)
    monkeypatch.setattr(routes.apps_utils, 'get_available_app_by_id', lambda *_args, **_options: {'id': 'app'})
    monkeypatch.setattr(routes.redis_db, 'get_enabled_apps', lambda _uid: ['app'])
    monkeypatch.setattr(routes.apps_utils, 'app_can_read_conversations', lambda _app: True)
    page = {'items': [{'id': 'early'}, {'id': 'later'}], 'total_pages': 1, 'current_page': 1, 'per_page': 10}
    monkeypatch.setattr(routes, 'search_conversations', lambda **_options: page)
    key = {'Authorization': 'Bearer key'}
    listed = client.get(f'/v2/integrations/app/conversations?uid={UID}', headers=key)
    found = client.post(f'/v2/integrations/app/search/conversations?uid={UID}', headers=key, json={'query': 'fish'})
    for answer in (listed, found):
        assert answer.status_code == 200, answer.text
        assert {row['id'] for row in answer.json()['conversations']} == {'later'} and WORD not in answer.text


def test_a_chat_answer_links_only_to_recordings_that_open(account, live_user):
    from database import chat

    message = {'id': 'm', 'text': 'Answer', 'sender': 'ai', 'type': 'text', 'created_at': PAIRED}
    message.update(chat_session_id='s', plugin_id='app', memories_id=['early', 'later'])
    live_user.collection('messages').document('m').set(message)
    live_user.collection('chat_sessions').document('s').set({'id': 's', 'created_at': PAIRED, 'message_ids': ['m']})
    shown = account('/v2/messages?chat_session_id=s')
    assert shown.status_code == 200, shown.text
    in_app = chat.get_app_messages(UID, 'app', include_conversations=True)
    for messages in (shown.json(), in_app):
        links = {link['id'] for row in messages for link in row['memories']}
        assert links == {'later'}


def test_it_can_be_deleted_and_reading_changed_nothing(account, client, auth_headers, live_user):
    stored = live_user.collection('conversations').document('early')
    before = stored.get().to_dict()
    for who, path in LISTS:
        account(path, who)
    assert stored.get().to_dict() == before
    assert client.delete('/v1/conversations/early', headers=auth_headers).status_code in (200, 204)
    assert [row['id'] for row in account('/v1/conversations?limit=10').json()] == ['later']

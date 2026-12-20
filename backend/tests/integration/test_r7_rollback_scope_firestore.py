"""Main's recording-rename reader and erasure on legacy-shaped sync rows."""

import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import conversations, recording_speakers, user_data_deletion
from database._client import delete_collection_recursive
from utils import recording_speakers as rename

pytestmark = pytest.mark.integration


@pytest.mark.parametrize('scopes', [[], ['stream:1']], ids=['no-scope', 'one-scope'])
def test_rollback_scope_coverage_matches_and_account_erasure_removes_index(monkeypatch, scopes):
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback emulator required; no cloud fallback')
    client = firestore.Client(project=f'demo-r7-scopes-{uuid4().hex[:10]}', credentials=AnonymousCredentials())
    monkeypatch.setenv('RECORDING_SPEAKER_RENAME_ENABLED', 'true')
    monkeypatch.setattr(conversations, 'db', client)
    monkeypatch.setattr(recording_speakers, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(user_data_deletion, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(user_data_deletion, 'search_apps_db', lambda _uid, my_apps: [])
    monkeypatch.setattr(user_data_deletion, 'delete_generic_cache', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(user_data_deletion, 'generation_ref', lambda _ref: SimpleNamespace(delete=lambda: None))
    monkeypatch.setattr('database.batch_pipeline_purge.purge_batch_owner', lambda _uid: None)

    row = {
        'id': 'capture',
        'status': 'completed',
        'data_protection_level': 'standard',
        'transcript_segments': [
            {
                'id': f'speech-{index}',
                'text': 'fixture',
                'start': index,
                'end': index + 1,
                'speaker': 'SPEAKER_00',
                'is_user': True,
                'speaker_id_scope': scope,
            }
            for index, scope in enumerate(scopes * 2)
        ],
    }
    results = {}
    for owner, fields in [('python', row), ('go', {**row, 'recording_speaker_scopes': scopes})]:
        user = client.collection('users').document(owner)
        user.set({'data_protection_level': 'standard'})
        user.collection('conversations').document('capture').set(fields)
        members, coverage = rename.members(owner, 'capture')
        results[owner] = ([member['id'] for member in members], coverage)

    assert results == {'python': (['capture'], 'partial'), 'go': (['capture'], 'partial')}
    if scopes:
        assert recording_speakers.scope_conversation_ids('go', scopes) == ['capture']

    client.collection('account_deletions').document('go').set({'wipe_status': 'running'})
    result = user_data_deletion.purge_user_subtree(
        'go', client, lambda sub, **_kwargs: delete_collection_recursive(sub, client=client)
    )

    assert result['status'] == 'ok'
    assert not client.document('users/go/conversations/capture').get().exists
    if scopes:
        assert recording_speakers.scope_conversation_ids('go', scopes) == []
    assert client.document('users/python/conversations/capture').get().exists

"""One account with a recording that carries the pre-pairing mark (``early``) and an ordinary one (``later``)."""

from datetime import datetime, timedelta, timezone

import pytest

UID = '123'
PAIRED = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
CLOSED = {'detail': 'Conversation not found'}
WORD = 'zebrafish'
MARK = {
    'pre_pairing_quarantined': True,
    'home_hidden': True,
    'home_hidden_reason': 'pre_account_untrusted_capture',
    'terminal_no_derived_effects': True,
}


def row(cid, at, title=WORD, **fields):
    from fakes.firestore import seed_conversation

    words = [{'id': 's1', 'text': f'{title} said', 'speaker': 'SPEAKER_00', 'is_user': True, 'start': 0.0, 'end': 9.0}]
    stored = {
        'id': cid,
        'created_at': at,
        'started_at': at,
        'finished_at': at + timedelta(minutes=5),
        'source': 'omi',
        'language': 'en',
        'status': 'completed',
        'discarded': False,
        'visibility': 'private',
        'structured': {
            'title': title,
            'overview': f'{title} overview',
            'emoji': '🧠',
            'category': 'health',
            'action_items': [{'description': f'{title} task', 'completed': False}],
            'events': [],
        },
        'apps_results': [{'app_id': None, 'content': f'{title} notes'}],
        'transcript_segments': words,
        'folder_id': 'folder',
        'folder_user_set': True,
        'data_protection_level': 'standard',
        **fields,
    }
    seed_conversation(UID, stored)


@pytest.fixture()
def account(client, live_user, fake_firestore, auth_headers, monkeypatch):
    from database import mcp_api_key, plugin_user_state
    from database.dev_api_key import create_dev_key
    from database.mcp_api_key import create_mcp_key
    from services.users import data_export

    # The in-memory store takes no retry policy and keeps subcollections inside the user document.
    # The export's plugin fields come from Redis.
    monkeypatch.setattr(data_export, 'get_user_profile', lambda uid: {'id': uid})
    monkeypatch.setattr(mcp_api_key, 'mcp_auth_stream', lambda query: query.stream())
    monkeypatch.setattr(plugin_user_state, '_redis_state', lambda uid: {})
    live_user.set({'id': UID, 'first_device_paired_at': PAIRED}, merge=True)
    row('early', PAIRED - timedelta(days=3), capture_time_trust='untrusted', **MARK)
    row('later', PAIRED + timedelta(days=1), 'harbor')
    live_user.collection('folders').document('folder').set(
        {'id': 'folder', 'name': 'Work', 'order': 0, 'created_at': PAIRED}
    )
    for cid in ('early', 'later'):
        live_user.collection('action_items').document(cid).set(
            {
                'id': cid,
                'description': f"{WORD if cid == 'early' else 'harbor'} task",
                'completed': False,
                'conversation_id': cid,
                'created_at': PAIRED,
                'updated_at': PAIRED,
            }
        )
    dev, _ = create_dev_key(UID, 'fixture', scopes=['conversations:read', 'action_items:read'])
    mcp, _ = create_mcp_key(UID, 'fixture')
    keys = {'app': auth_headers, 'dev': {'Authorization': f'Bearer {dev}'}, 'mcp': {'Authorization': f'Bearer {mcp}'}}
    return lambda path, who='app', **headers: client.get(path, headers={**keys[who], **headers})

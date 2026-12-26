"""Exercise the metadata filter and the notification check after generation."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from utils import app_integrations as apps
from utils.conversations import transcript_delivery as source

OWNER = 'users/owner'
CARD = OWNER + '/conversations/card'
SESSION = 'macos-local-test'


class Reference:
    def __init__(self, rows, path=''):
        self.rows, self.path = rows, path

    def collection(self, part):
        return Reference(self.rows, (self.path + '/' + part).strip('/'))

    document = collection

    def get(self, *, transaction, field_paths=None):
        assert transaction is self.rows
        data = deepcopy(self.rows.get(self.path))
        if self.path == CARD:
            assert 'transcript_segments' not in field_paths
            assert 'external_data.from_segments_client_session_id' in field_paths
            assert not set(data or {}) - {field.split('.')[0] for field in field_paths}
        return SimpleNamespace(exists=data is not None, to_dict=lambda: data)


@pytest.fixture
def rows(monkeypatch):
    rows = {
        OWNER: {},
        CARD: {'status': 'completed', 'external_data': {'from_segments_client_session_id': SESSION}},
    }
    monkeypatch.setattr(source, 'get_data_plane_firestore_client', lambda: Reference(rows))
    monkeypatch.setattr(source, 'run_in_transaction', lambda client, fn, *args: fn(rows, *args))
    monkeypatch.setattr(source.history_gate, 'hides', lambda uid, row: False)
    return rows


@pytest.mark.parametrize(
    'state',
    [
        'visible',
        'row',
        'owner',
        'pending',
        'running',
        'session',
        'card',
        'hold',
        'unavailable',
        'mismatch',
        'deleted',
        'discarded',
        'is_locked',
        'home_hidden',
        'sync_merged_into',
        'recording',
        'pre_pairing_quarantined',
        'sync_processing_hold',
        'v3_audio_erased',
        'deleted_spans',
        'history',
    ],
)
def test_current_source_metadata(rows, monkeypatch, state):
    if state in ('row', 'owner'):
        del rows[CARD if state == 'row' else OWNER]
    elif state in ('pending', 'running'):
        rows['account_deletions/owner'] = {'wipe_status': state}
    elif state in ('card', 'session'):
        rows[OWNER + '/deleted_conversations/' + ('card' if state == 'card' else SESSION)] = {}
    elif state == 'hold':
        rows['legal_holds/owner'] = {'active': True, 'issuer': 'admin', 'schema_version': 'legal_hold.v1'}
    elif state == 'unavailable':
        monkeypatch.setattr(source, 'get_data_plane_firestore_client', MagicMock(side_effect=TimeoutError))
    elif state == 'mismatch':
        rows[CARD]['external_data'] = {}
    elif state == 'history':
        monkeypatch.setattr(source.history_gate, 'hides', lambda *_: True)
    elif state != 'visible':
        rows[CARD][state] = {'held': True} if state == 'sync_processing_hold' else True
    assert source.allowed('owner', 'card', SESSION) is (state in ('visible', 'hold'))
    assert source.allowed('owner', 'card', SESSION, realtime=True) is (state in ('visible', 'hold', 'recording'))


def test_notification_rechecks_source_after_generation(rows, monkeypatch):
    app = MagicMock(id='app')
    app.filter_proactive_notification_scopes.return_value = []
    notify = MagicMock()
    monkeypatch.setattr(apps, 'send_app_notification', notify)
    monkeypatch.setattr(apps, 'account_deletion_blocks_user_work', lambda *_: False)
    monkeypatch.setattr(apps, 'generated_compute_allowed', lambda *_: True)
    monkeypatch.setattr(apps, '_hit_proactive_notification_rate_limits', lambda *_: False)
    monkeypatch.setattr(apps, '_proactive_daily_cap_reached', lambda *_: False)
    monkeypatch.setattr(apps, 'get_prompt_memories', lambda *_: ('', ''))
    monkeypatch.setattr(apps, 'track_usage', MagicMock())

    def generate(prompt):
        del rows[CARD]
        return SimpleNamespace(content='synthetic response')

    monkeypatch.setattr(apps, 'get_llm', lambda *_: SimpleNamespace(invoke=generate))
    apps._process_proactive_notification(
        'owner', app, {'prompt': 'test'}, source_check=lambda: source.allowed('owner', 'card')
    )
    assert CARD not in rows
    notify.assert_not_called()

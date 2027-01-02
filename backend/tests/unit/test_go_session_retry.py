import pytest
from fastapi import HTTPException
from routers import conversations
from utils.batch_pipeline import go_session


@pytest.mark.parametrize(
    'outcome,status',
    [('accepted', 200), ('duplicate', 200), ('cap', 409), ('expired', 409), ('deleted', 404), ('held', 409)],
)
def test_try_again_before_summary_gates(monkeypatch, outcome, status):
    monkeypatch.setenv('GO_OWNER_RETRY', 'true')
    row = {
        'id': 'c',
        'created_at': '2026-12-29T00:00:00Z',
        'started_at': None,
        'finished_at': None,
        'go_recording_session': 's',
        'status': 'completed',
        'tile_state': 'failed',
        'go_recording_state': 'transcribing' if outcome == 'duplicate' else 'failed',
        'deleted': outcome == 'deleted',
        'legal_hold': outcome == 'held',
    }
    monkeypatch.setattr(conversations, '_get_valid_conversation_by_id', lambda *_: row)
    monkeypatch.setattr(conversations, 'python_owns_finalization', lambda *_: pytest.fail('summary gate'))

    def send(method, path, uid, payload, **kwargs):
        assert outcome not in ('deleted', 'held')
        assert (method, path, uid) == ('POST', '/internal/batch/session-retry', 'owner')
        return {'version': 1, 'home_step': 'transcribing'} if status == 200 else {'refused': True}

    monkeypatch.setattr(go_session, '_call', send)

    def tap():
        return conversations.reprocess_conversation(conversation_id='c', uid='owner', rate_limit_expiry=None)

    if status != 200:
        with pytest.raises(HTTPException) as exc:
            tap()
        assert exc.value.status_code == status
    else:
        response = conversations.Conversation.model_validate(tap()).model_dump(mode='json')
        assert response['id'] == 'c' and response['home_step'] == 'transcribing'
        assert response['status'] == 'processing' and response['structured']['title'] == 'Transcribing…'


def test_retry_disabled_preserves_summary_gate(monkeypatch):
    monkeypatch.setenv('GO_OWNER_RETRY', 'false')
    row = {'id': 'c', 'go_recording_state': 'failed', 'go_recording_session': 's'}
    monkeypatch.setattr(conversations, '_get_valid_conversation_by_id', lambda *_: row)
    monkeypatch.setattr(conversations, 'python_owns_finalization', lambda *_: False)
    monkeypatch.setattr(go_session, '_call', lambda *_a, **_kw: pytest.fail('retry was sent'))
    with pytest.raises(HTTPException) as exc:
        conversations.reprocess_conversation(conversation_id='c', uid='owner', rate_limit_expiry=None)
    assert exc.value.status_code == 409
    assert exc.value.detail == 'Conversation finalization is in progress'

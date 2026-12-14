"""`POST /v2/chat/generate-title` must 404 an unknown session before calling the LLM.

`routers/chat_sessions.py::generate_session_title` ran the `session_titles` LLM call first and
then wrote the result with `chat_db.update_chat_session(uid, request.session_id, title=...)`.
That helper returns `None` without writing when the session document does not exist
(`database/chat.py::update_chat_session`, the `if not ref.get().exists: return None` guard),
and the route ignored the return value. A deleted, mistyped, or never-created `session_id`
therefore spent a generated-compute LLM call and answered 200 `{"title": ...}` for a title
that was never stored anywhere.

Sibling routes on the same session already treat an unknown id as 404:
`PATCH /v2/chat-sessions/{id}` (`update_chat_session` returning `None`) and
`POST /v2/chat/initial-message` (`utils/chat.py::initial_message_util`, which checks
`get_chat_session_by_id` before generating). The title route now does the same check up front.
"""

import os

os.environ.setdefault(
    'ENCRYPTION_SECRET',
    'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv',
)

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import routers.chat_sessions as sessions_router


def _request(session_id='s1'):
    return sessions_router.GenerateTitleRequest(
        session_id=session_id,
        messages=[sessions_router.TitleMessageInput(text='planning the offsite', sender='human')],
    )


@pytest.fixture
def calls(monkeypatch):
    recorded = {'llm': [], 'compute': [], 'writes': []}

    def fake_get_llm(feature):
        recorded['llm'].append(feature)
        return SimpleNamespace(invoke=lambda prompt: SimpleNamespace(content='Offsite Planning'))

    monkeypatch.setattr(sessions_router, 'get_llm', fake_get_llm)
    monkeypatch.setattr(
        sessions_router, 'require_generated_compute', lambda uid, feature: recorded['compute'].append(feature)
    )
    monkeypatch.setattr(
        sessions_router.chat_db,
        'update_chat_session',
        lambda uid, session_id, title=None, starred=None: recorded['writes'].append((uid, session_id, title)),
    )
    return recorded


def test_unknown_session_is_404_without_llm_call_or_write(monkeypatch, calls):
    monkeypatch.setattr(sessions_router.chat_db, 'get_chat_session_by_id', lambda uid, session_id: None)

    with pytest.raises(HTTPException) as exc:
        sessions_router.generate_session_title(_request('missing-session'), uid='u1')

    assert exc.value.status_code == 404
    assert calls['llm'] == []
    assert calls['compute'] == []
    assert calls['writes'] == []


def test_existing_session_still_generates_and_stores_title(monkeypatch, calls):
    looked_up = []

    def fake_get_session(uid, session_id):
        looked_up.append((uid, session_id))
        return {'id': session_id}

    monkeypatch.setattr(sessions_router.chat_db, 'get_chat_session_by_id', fake_get_session)

    result = sessions_router.generate_session_title(_request('s1'), uid='u1')

    assert result == {'title': 'Offsite Planning'}
    assert looked_up == [('u1', 's1')]
    assert calls['llm'] == ['session_titles']
    assert calls['compute'] == ['session_titles']
    assert calls['writes'] == [('u1', 's1', 'Offsite Planning')]

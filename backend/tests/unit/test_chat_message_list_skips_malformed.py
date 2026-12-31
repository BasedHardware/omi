"""Desktop message history skips malformed stored rows during response validation."""

import os

os.environ.setdefault(
    'ENCRYPTION_SECRET',
    'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv',
)

import routers.chat_sessions as sessions_router

_GOOD = {
    'id': 'good-1',
    'text': "what's the plan?",
    'created_at': '2026-01-01T00:00:00+00:00',
    'sender': 'human',
    'type': 'text',
}
# Missing text / created_at / sender / type -> Message(**record) raises ValidationError.
_MALFORMED = {'id': 'legacy-broken'}


def test_v2_desktop_messages_skips_malformed_rows(monkeypatch):
    monkeypatch.setattr(
        sessions_router.chat_db, 'get_messages', lambda *args, **kwargs: [dict(_GOOD), dict(_MALFORMED)]
    )

    messages = sessions_router.get_messages(app_id=None, session_id=None, limit=100, offset=0, uid='u1')

    assert [m.id for m in messages] == ['good-1']

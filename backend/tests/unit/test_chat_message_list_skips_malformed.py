"""GET /v2/messages skips malformed stored rows before response validation."""

import os
from types import SimpleNamespace

os.environ.setdefault(
    'ENCRYPTION_SECRET',
    'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv',
)

import routers.chat as chat_router

_GOOD = {
    'id': 'good-1',
    'text': "what's the plan?",
    'created_at': '2026-01-01T00:00:00+00:00',
    'sender': 'human',
    'type': 'text',
}
# Missing text / created_at / sender / type -> Message(**record) raises ValidationError.
_MALFORMED = {'id': 'legacy-broken'}


def test_v2_messages_skips_malformed_rows(monkeypatch):
    monkeypatch.setattr(chat_router.chat_db, 'get_messages', lambda *args, **kwargs: [dict(_GOOD), dict(_MALFORMED)])
    monkeypatch.setattr(
        chat_router,
        'resolve_chat_target',
        lambda uid, app_id, session_id: SimpleNamespace(app_id=None, session_id=None),
    )

    messages = chat_router.get_messages(
        plugin_id=None, app_id=None, chat_session_id=None, limit=100, offset=0, uid='u1'
    )

    # Pre-fix this returned raw dicts (AttributeError here) and one bad row 500s the route in production.
    assert [m.id for m in messages] == ['good-1']

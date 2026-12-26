"""Record synthetic detail responses through Python's real router, card and response model.

From backend/ use the unit suite's offline conftest:
    export PENDING_ORACLE_DIR=$PWD/../backend-go/internal/adapters/conversationviews/testdata
    cp "$PENDING_ORACLE_DIR/pending_audio_oracle.py" tests/unit/test_zz_pending_audio_oracle.py
    .venv/bin/python -m pytest -q tests/unit/test_zz_pending_audio_oracle.py
    rm tests/unit/test_zz_pending_audio_oracle.py
"""

import json
import os
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient


def test_record_pending_audio(monkeypatch):
    from routers import conversations as routes
    from utils.conversations.v3 import pending_audio as audio

    owner = 'uid-test-owner'
    now = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
    identifier = audio.card_id(owner)
    unit = dict(capture_at=now.timestamp() - 900.125, duration_seconds=60, enqueued_at=now.timestamp() - 15, state='ready')

    def missing(*args, **kwargs):
        raise HTTPException(404, 'Conversation not found')

    def units(*args, **kwargs):
        if name == 'read_failure':
            raise TimeoutError
        return [] if name == 'absent' else [unit]

    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: owner
    monkeypatch.setattr(routes, '_get_valid_conversation_by_id', missing)
    monkeypatch.setattr(routes, 'conversations_v3_enabled', lambda uid: True)
    monkeypatch.setattr(routes, 'v3_intake_held_out', lambda uid: False)
    monkeypatch.setattr(audio, 'enabled', lambda uid: name != 'disabled')
    monkeypatch.setattr(audio, 'card', partial(audio.card, now=now, read_units=units, read_windows=lambda *a, **kw: []))
    cases = {}
    with TestClient(app, headers={'X-App-Platform': 'ios'}) as client:
        for name in ('present', 'step_off', 'absent', 'disabled', 'read_failure', 'other_owner', 'ordinary'):
            monkeypatch.setenv('HOME_STEP_PROJECTION', 'off' if name == 'step_off' else 'on')
            cid = {'other_owner': audio.card_id('another-owner'), 'ordinary': 'ordinary'}.get(name, identifier)
            response = client.get(f'/v1/conversations/{cid}')
            cases[name] = dict(id=cid, status=response.status_code, retry=response.headers.get('Retry-After', ''),
                               body=response.text)
    output = Path(os.environ['PENDING_ORACLE_DIR']) / 'pending_audio.json'
    output.write_text(json.dumps(dict(unit=unit, cases=cases), indent=2, ensure_ascii=False) + '\n')

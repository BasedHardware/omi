"""Record FastAPI Developer card responses and cursor bytes with synthetic storage rows.

Run from backend/ with OMI_ENV_STAGE=local, a test ENCRYPTION_SECRET, and
HOME_TRANSCRIPTION_PRESENTATION_GATE=on. No production reads or real credentials.
"""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.getcwd())

from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.datetime_helpers import DatetimeWithNanoseconds

from dependencies import ApiKeyAuth
from routers import developer
from utils.mcp_server.handlers.conversations import mcp_conversation_pages

OWNER = 'dev-card-test-owner'
PATH = '/v1/dev/user/conversations'
rows = []
for doc_id, second, extra in [
    ('z', 6, {'language': 'en', 'source': 'omi', 'user_title': 'Chosen',
              'geolocation': {'latitude': 12.5, 'longitude': -4.75, 'capture_source': 'manual', 'private': 'hidden'}}),
    ('y', 5, {'is_locked': True}),
    ('x', 4, {'deleted': True}),
    ('w', 3, {'structured': {'title': 'Work', 'overview': 'Recap', 'category': 'work',
                            'action_items': [{'description': 'Review', 'id': 'hidden'}]}}),
    ('v', 3, {'finished_at': None, 'structured': {'title': 'Tie', 'category': 'unknown'}}),
    ('u', 2, {'structured': {'title': 'Earlier', 'category': 'other',
                            'events': [{'title': 'Meet', 'start': '2026-01-02T00:00:02Z'}]}}),
    ('t', 1, {'home_hidden_reason': 'pre_account_untrusted_capture'}),
    ('s', 1, {'relevance_decision': {'verdict': 'keep', 'decided_by': 'rule', 'reason': 'content_below_floor'}}),
    ('r', 1, {'structured': {'title': 'Discussion 1', 'category': 'work'}}),
]:
    stamp = DatetimeWithNanoseconds(2026, 1, 2, 0, 0, second, tzinfo=timezone.utc)
    row = dict(id=doc_id, created_at=stamp, started_at=stamp, finished_at=stamp,
               status='completed', discarded=False, structured={'title': 'Base', 'category': 'work'})
    row.update(extra)
    rows.append(row)


def page(uid, limit, *, after=None, start_date=None, end_date=None, categories=None, **_):
    assert uid == OWNER
    visible = []
    for row in rows:
        stamp = row['created_at']
        if after and (stamp, row['id']) >= after:
            continue
        if (start_date and stamp < start_date) or (end_date and stamp > end_date):
            continue
        if categories and row['structured']['category'] not in categories:
            continue
        if not mcp_conversation_pages.is_listed_card(row):
            continue
        # prepare_conversation_for_read applies the title before the handler sees the projection.
        card = {**row, 'structured': dict(row['structured'])}
        if row.get('user_title'):
            card['structured']['title'] = row['user_title']
        visible.append(card)
    last = visible[limit - 1] if len(visible) > limit else None
    return visible[:limit], (last['created_at'], last['id']) if last else None


app = FastAPI()
app.include_router(developer.router)
app.dependency_overrides[developer.get_auth_with_conversations_read] = lambda: ApiKeyAuth(
    OWNER, ['conversations:read'], app_id='developer_api', key_id='fixture'
)
cases = []
with patch.object(mcp_conversation_pages, 'get_mcp_conversation_cards_page', page), TestClient(app) as client:
    def record(query):
        response = client.get(PATH + query)
        headers = {k: v for k, v in response.headers.items() if k.startswith('x-omi-')}
        cases.append(dict(query=query, status=response.status_code, body=response.json(), headers=headers))
        return headers.get('x-omi-next-cursor')

    cursor = record('?limit=2')
    assert cursor
    record('?cursor=' + cursor + '&limit=1')
    record('?cursor=' + cursor + '&categories=work')
    record('')
    record('?categories=work&limit=1')
    record('?start_date=2027-01-01')
    record('?limit=0&filter=a&filter=b&ts=123')
    record('?end_date=2026-01-02T00:00:01Z&limit=1')
    record('?limit=300')
    record('?limit=bad')
    record('?query=search')
    record('?cursor=broken')
    record('?categories=invalid')
    record('?start_date=2026-01-03&end_date=2026-01-01')
    record('?end_date=2026-01-02T00:00:03Z')

with Path(__file__).with_name('python.jsonl').open('w') as out:
    print(json.dumps({'owner': OWNER, 'rows': rows}, default=lambda dt: dt.isoformat()), file=out)
    for case in cases:
        print(json.dumps(case, ensure_ascii=False), file=out)

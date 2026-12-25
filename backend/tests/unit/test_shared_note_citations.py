"""Transcript ids in the text of a stored note are not shown to the people it is shared with."""

import json
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import conversations as routes
from utils.conversations.summary_selection import render_sections_markdown

KNOWN = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
UNKNOWN = 'bbbbbbbb-cccc-4ddd-8eee-ffffffffffff'
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
SECTIONS = [{'heading': 'Plan', 'body_markdown': f'- Order seeds ({KNOWN})\n- Water beds ({UNKNOWN}) (weekly)'}]


def _stored() -> dict:
    return {
        'id': 'garden',
        'created_at': NOW,
        'started_at': NOW,
        'finished_at': NOW,
        'status': 'completed',
        'visibility': 'shared',
        'v3_derived': True,
        'v3_notes_written': True,
        'transcript_segments': [
            {'id': KNOWN, 'text': 'Order seeds.', 'speaker': 'SPEAKER_00', 'is_user': True, 'start': 0, 'end': 1}
        ],
        'structured': {
            'title': 'Garden plan',
            'overview': render_sections_markdown(SECTIONS),
            'category': 'other',
            'sections': SECTIONS,
        },
    }


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(routes, 'deleted_ids', lambda uid, ids: set())
    monkeypatch.setattr(routes, '_get_valid_conversation_by_id', lambda uid, cid, **kw: _stored())
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: 'owner'
    return TestClient(app)


def test_shared_read_drops_transcript_ids_from_the_overview_and_every_section(client, monkeypatch):
    monkeypatch.setattr(routes.redis_db, 'get_conversation_uid', lambda cid: 'owner')
    monkeypatch.setattr(routes, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(routes.conversation_tombstones, 'is_deleted', lambda uid, cid: False)

    response = client.get('/v1/conversations/garden/shared')

    assert response.status_code == 200, response.text
    structured = response.json()['structured']
    assert structured['sections'][0]['body_markdown'] == '- Order seeds\n- Water beds (weekly)'
    assert KNOWN not in structured['overview'] and UNKNOWN not in structured['overview']
    assert UNKNOWN not in json.dumps(response.json())


def test_shared_read_drops_only_proven_citations_from_an_edited_overview(client, monkeypatch):
    stored = _stored()
    stored['structured']['overview'] = f'My own words ({KNOWN}). Ticket ({UNKNOWN}), both ({KNOWN}, {UNKNOWN}).'
    stored['structured']['sections'] = [{**SECTIONS[0], 'source_segment_ids': [KNOWN]}]
    monkeypatch.setattr(routes, '_get_valid_conversation_by_id', lambda uid, cid, **kw: stored)
    monkeypatch.setattr(routes.redis_db, 'get_conversation_uid', lambda cid: 'owner')
    monkeypatch.setattr(routes, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(routes.conversation_tombstones, 'is_deleted', lambda uid, cid: False)

    structured = client.get('/v1/conversations/garden/shared').json()['structured']

    assert structured['overview'] == f'My own words. Ticket ({UNKNOWN}), both ({KNOWN}, {UNKNOWN}).'
    # The note's references are kept on purpose. Only its text is cleaned.
    assert structured['sections'][0]['source_segment_ids'] == [KNOWN]
    assert KNOWN in stored['structured']['overview']


def test_summary_email_drops_transcript_ids(client, monkeypatch):
    sent = []
    monkeypatch.setenv('RESEND_API_KEY', 'invented')
    monkeypatch.setattr(routes.share_email, 'get_user_from_uid', lambda uid: {'display_name': 'Ada'})
    monkeypatch.setattr(routes.share_email, 'consume_daily_send_quota', lambda uid, count: True)
    monkeypatch.setattr(
        routes.share_email.httpx,
        'post',
        lambda url, **kwargs: sent.append(kwargs['json']['html']) or type('Accepted', (), {'status_code': 200})(),
    )
    monkeypatch.setattr(
        routes.conversations_db, 'reserve_share_email_recipients', lambda uid, cid, emails: (emails, [], [])
    )
    monkeypatch.setattr(routes.conversations_db, 'confirm_share_email_recipients', lambda uid, cid, emails: None)
    monkeypatch.setattr(routes.conversations_db, 'set_conversation_visibility', lambda *args: None)
    monkeypatch.setattr(routes.redis_db, 'store_conversation_to_uid', lambda *args: None)
    monkeypatch.setattr(routes.redis_db, 'add_public_conversation', lambda *args: None)
    monkeypatch.setattr(routes, 'emit_posthog_event', lambda *args: None)

    response = client.post('/v1/conversations/garden/share-email', json={'recipient_emails': ['bob@example.com']})

    assert response.status_code == 200, response.text
    assert len(sent) == 1
    assert 'Order seeds' in sent[0] and '(weekly)' in sent[0]
    assert KNOWN not in sent[0] and UNKNOWN not in sent[0]

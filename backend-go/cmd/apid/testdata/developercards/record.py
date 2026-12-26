"""Run from backend/ with PYTHONPATH=.:../backend-go and a loopback Firestore emulator."""

import hashlib
import json
import os
from datetime import timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from google.api_core.datetime_helpers import DatetimeWithNanoseconds

from parity.port_goldens import app as oracle
from parity.port_goldens.__main__ import loopback_emulator_host
from testing.firestore_operation_meter import install_firestore_meter, measure

project = f'demo-dev-cards-{os.getpid()}'
host = loopback_emulator_host()
stub, blocked, cost = oracle.ProviderStub([]), oracle._Blocked(), oracle._Cost()
install_firestore_meter()
oracle._count_query_shape(cost)
app, redis = oracle._hermetic_app(
    project, stub, blocked, "developer-cards", {"HOME_TRANSCRIPTION_PRESENTATION_GATE": "on"}
)
from database._client import db
from database import auth, mcp_conversation_pages
from database.conversation_markers import ConversationMarkersUnavailable

OWNER = 'dev-card-test-owner'
PATH = '/v1/dev/user/conversations'
rows = []
for doc_id, second, extra in [
    (
        'z',
        6,
        {
            'language': 'en',
            'source': 'omi',
            'user_title': 'Chosen',
            'geolocation': {'latitude': 12.5, 'longitude': -4.75, 'capture_source': 'manual', 'private': 'hidden'},
        },
    ),
    ('y', 5, {'is_locked': True}),
    ('x', 4, {'deleted': True}),
    (
        'w',
        3,
        {
            'structured': {
                'title': 'Work',
                'overview': 'Recap',
                'category': 'work',
                'action_items': [{'description': 'Review', 'id': 'hidden'}],
            }
        },
    ),
    ('v', 3, {'finished_at': None, 'structured': {'title': 'Tie', 'category': 'unknown'}}),
    (
        'u',
        2,
        {
            'structured': {
                'title': 'Earlier',
                'category': 'other',
                'events': [{'title': 'Meet', 'start': '2026-01-02T00:00:02Z'}],
            }
        },
    ),
    ('t', 1, {'home_hidden_reason': 'pre_account_untrusted_capture'}),
    ('s', 1, {'relevance_decision': {'verdict': 'keep', 'decided_by': 'rule', 'reason': 'content_below_floor'}}),
    ('r', 1, {'structured': {'title': 'Discussion 1', 'category': 'work'}}),
]:
    stamp = DatetimeWithNanoseconds(2026, 1, 2, 0, 0, second, tzinfo=timezone.utc)
    row = dict(
        id=doc_id,
        created_at=stamp,
        started_at=stamp,
        finished_at=stamp,
        status='completed',
        discarded=False,
        structured={'title': 'Base', 'category': 'work'},
    )
    row['starred'] = doc_id in ('z', 'y', 'w', 'u')
    if doc_id in ('w', 'u'):
        row['folder_id'] = 'notes'
    if doc_id == 'z':
        row['transcript_segments'] = [
            dict(id='s1', text='Hello', speaker_id=8, start=0.0, end=1.5, is_user=False),
            dict(id='s2', text='Hi', speaker_id=12, start=2.0, end=3.0, is_user=False, original_text='Hey'),
            dict(id='s3', text='Good day', speaker_id=8, start=4.0, end=5.0, is_user=False),
        ]
    row.update(extra)
    rows.append(row)


secret = "a" * 32
digest = hashlib.sha256(secret.encode()).hexdigest()
key = db.collection("dev_api_keys").document("fixture")
key.set(dict(user_id=OWNER, hashed_key=digest, scopes=["conversations:read"]))
for row in rows:
    db.document("users", OWNER, "conversations", row["id"]).set(row)
db.document("users", "foreign", "conversations", "other").set(rows[0])
cases = []
client = TestClient(app, raise_server_exceptions=False)
try:

    def record(query, scenario="", token="omi_dev_" + secret):
        cost.counts.clear()
        with measure(cost):
            response = client.get(PATH + query, headers={"Authorization": "Bearer " + token} if token else {})
        headers = {k: v for k, v in response.headers.items() if k.startswith(("x-omi-", "x-ratelimit-", "retry-after"))}
        cases.append(
            dict(
                query=query,
                scenario=scenario,
                status=response.status_code,
                body=oracle._response_body(response),
                headers=headers,
                cost=cost.summary(),
            )
        )
        return headers.get('x-omi-next-cursor')

    record('?start_date=2026-01-02T00:00:02Z', 'cold')
    record('?start_date=2026-01-02T00:00:02Z', 'warm')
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

    record('?include_transcript=false')
    record('?folder_id=notes')
    record('?folder_id=absent')
    record('?starred=true')
    record('?starred=false')
    record('?starred=true&limit=1')
    record('?folder_id=notes&starred=true&limit=1&offset=1')
    with patch.object(auth, '_firebase_get_user', return_value=None):
        record('?include_transcript=true&limit=1')
        record('?include_transcript=true&folder_id=notes')
        record('?include_transcript=true&starred=false')
        record('?include_transcript=true&offset=1&limit=2')
    record('?offset=1&limit=2')
    record('?offset=2&cursor=bad')
    record('?folder_id=')
    record('?folder_id=a&cursor=bad')
    record('?starred=true&cursor=bad')
    record('?include_transcript=true&cursor=bad')
    record('?starred=bad')
    record('?include_transcript=bad')
    record('', 'missing', '')
    record('', 'malformed', 'bad')
    with patch.object(mcp_conversation_pages, 'deleted_ids', side_effect=ConversationMarkersUnavailable()):
        record('', 'markers-unavailable')
    db.document('users', OWNER, 'deleted_conversations', 'w').set({'deleted_at': rows[0]['created_at']})
    record('', 'marked')
    redis.delete('dev_api_key:' + digest)
    key.update({'scopes': []})
    record('', 'no-scope')
    redis.delete('dev_api_key:' + digest)
    key.update({'scopes': ['conversations:read']})
    redis.set('rl:dev:conversation_reads_total:dev:' + OWNER + ':developer_api:fixture', '60', ex=3600)
    record('', 'limited')

finally:
    client.close()
    stub.close()
assert not blocked.attempts and not stub.calls
with Path(__file__).with_name('python.jsonl').open('w') as out:
    print(json.dumps({'owner': OWNER, 'rows': rows}, default=lambda dt: dt.isoformat()), file=out)
    for case in cases:
        print(json.dumps(case, ensure_ascii=False, separators=(",",":")), file=out)

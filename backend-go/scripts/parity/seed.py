"""Populate the disposable demo-parity emulators and materialize read cases."""
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen

import firebase_admin
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from firebase_admin import auth
from google.cloud import firestore

PROJECT = 'demo-parity'
# Fixed at midnight for repeatable journal and recap windows within each UTC day.
TODAY = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
SCENARIOS = ('empty', 'single', 'many', 'deleted', 'locked', 'malformed')
out = Path(os.environ['PARITY_DIR'])
if (os.environ.get('FIRESTORE_EMULATOR_HOST'), os.environ.get('FIREBASE_AUTH_EMULATOR_HOST')) != (
    '127.0.0.1:18089', '127.0.0.1:19099'
):
    raise SystemExit('requires private parity emulators')
firebase_admin.initialize_app(options={'projectId': PROJECT})
db = firestore.Client(project=PROJECT)
key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
public.update(kid='parity', alg='RS256', use='sig')
(out / 'jwks').write_text(json.dumps({'keys': [public]}))


def token(uid):
    # The emulator issues unsigned tokens. Sign the same claims for apid's RSA verifier.
    try:
        auth.create_user(uid=uid)
    except auth.UidAlreadyExistsError:
        pass
    body = json.dumps(dict(token=auth.create_custom_token(uid).decode(), returnSecureToken=True)).encode()
    url = 'http://127.0.0.1:19099/identitytoolkit.googleapis.com/v1/accounts:signInWithCustomToken?key=demo'
    with urlopen(Request(url, body, {'Content-Type': 'application/json'}), timeout=5) as response:
        claims = auth.verify_id_token(json.load(response)['idToken'])
    return jwt.encode(claims, key, algorithm='RS256', headers={'kid': 'parity'})


def seed(uid, scenario):
    user = db.collection('users').document(uid)
    user.set({} if scenario == 'empty' else dict(language='es', name='Demo', store_recording_permission=False))
    for i in range({'empty': 0, 'many': 3}.get(scenario, 1)):
        ident = f'item{i}'
        ts = datetime(2025, 4, i + 1, tzinfo=timezone.utc)
        common = dict(id=ident, created_at=ts, updated_at=ts, deleted=scenario == 'deleted',
                      is_locked=scenario == 'locked')
        rows = {
            'folders': dict(name='Demo'),
            'conversations': dict(folder_id='item0', discarded=False, status='completed', started_at=ts,
                                  finished_at=ts, structured={'title': 'Demo', 'overview': 'Example'}),
            'goals': dict(title='Run', goal_id=ident, desired_outcome='Run', status='focused',
                          focus_rank=i, goal_type='numeric', current_value=2, target_value=5, is_active=True),
            'chat_sessions': dict(message_ids=[ident], file_ids=[], app_id=None),
            'messages': dict(text='Hello', sender='human', chat_session_id=ident, type='text', app_id=None),
            'memory_review_queue': dict(review_id=ident, status='pending', fact_id=ident),
            'candidates': dict(candidate_id=ident, account_generation=0, status='pending',
                               idempotency_key=ident, subject_kind='task', proposed_action='create',
                               task_change={'description': 'Read'}, capture_confidence=.9, ownership_confidence=.9,
                               source_surface='manual', evidence_refs=[dict(kind='external', id=ident, scope='canonical')]),
            'staged_tasks': dict(description='Read', completed=False),
            'advice': dict(advice='Read', is_read=False),
            'knowledge_nodes': dict(label='Demo', node_type='person'),
            'workstreams': dict(title='Project ' + ident, account_generation=0,
                                status='deleted' if scenario == 'deleted' else 'active'),
            'action_items': dict(description='Read', completed=False, goal_id=ident),
            'wrapped': dict(year=2025-i, title='Example'),
            'llm_usage': dict(desktop_chat={'cost_usd': 1.0, 'demo': dict(input_tokens=8, output_tokens=12, call_count=1)}),
        }
        for collection, fields in rows.items():
            doc_id = str(2025-i) if collection == 'wrapped' else ident
            data = {'created_at': 'invalid'} if scenario == 'malformed' else common | fields
            if collection == 'candidates' and scenario != 'malformed':
                data = fields | {'created_at': ts}
            doc = user.collection(collection).document(doc_id)
            doc.set(data)
            if collection == 'goals' and scenario != 'malformed':
                doc.collection('goal_history').document('2025-04-01').set(
                    dict(date='2025-04-01', value=2, recorded_at=ts))
                doc.collection('events').document('event').set(
                    dict(event_id='event', goal_id=ident, sequence=1, kind='milestone',
                         summary='First run', evidence_refs=[], created_at=ts))
        change_id = hashlib.sha256(ident.encode()).hexdigest()
        at = TODAY - timedelta(days=i + 1)
        change = dict(change_id=ident, kind='other', title='Journal entry', created_at=at)
        user.collection('review_changes').document(change_id).set(dict(
            created_at=at, change=change, phase='undo' if scenario == 'deleted' else 'applied'))
        if i == 0:
            count = 3 if scenario == 'many' else 1
            cards = [dict(id=f'card{n}', question='Read?', state='answered' if scenario == 'deleted' else 'pending')
                     for n in range(count)]
            user.collection('open_loop_cards').document(at.date().isoformat()).set({'data': cards})
        if i == 0 and scenario != 'malformed':
            db.collection('announcements').document(scenario).set(dict(
                id=scenario, type='announcement', active=scenario != 'deleted', created_at=ts,
                content={'title': scenario, 'body': 'Demo'}))


cases = []
routes = json.loads((out / 'routes').read_text())
for scenario in SCENARIOS:
    uid = 'parity-' + scenario
    seed(uid, scenario)
    bearer = 'Bearer ' + token(uid)
    for route in routes:
        if not route['mountable_in_mode'] or route['method'] != 'GET':
            continue
        path = re.sub(r'{[^}]+}', 'item0', route['path'].replace('{year}', '2025'))
        headers = {'Authorization': bearer}
        if route['unit'] == 'telemetry':
            headers = {'secret-key': os.environ['ADMIN_KEY']}
            path = path.replace('item0', scenario)
        if path.endswith('/aggregates'):
            headers = {'X-Admin-Key': os.environ['ADMIN_KEY']}
        query = {
            '/v1/announcements/features': dict(version='1.0.0', version_type='app'),
            '/v1/telemetry/client/aggregates': dict(days='7', channel='all'),
            '/v1/conversations/hidden-noise-counts': dict(start_date='2025-04-01', end_date='2025-04-10'),
            '/v1/entities': dict(type='project'),
        }.get(path, {})
        if scenario == 'malformed':
            query = {}
        cases.append(dict(method='GET', path=path, query=query, headers=headers))
(out / 'cases').write_text(json.dumps(cases))

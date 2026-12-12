"""Fresh demo emulator only. Emit the full-mode read cohort and short-lived fixture keys."""
import datetime as dt
import json
import os
from pathlib import Path
import re
import sys
import time

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from google.cloud import firestore

out = Path(sys.argv[1])
project = 'demo-parity'
if not re.fullmatch(r'127\.0\.0\.1:\d+', os.environ['FIRESTORE_EMULATOR_HOST']):
    raise SystemExit('loopback emulator required')
db = firestore.Client(project=project)
batch = db.batch()
key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
(out / 'jwks').write_text(json.dumps({'keys': [dict(public, kid='local')]}))
now = int(time.time())
tokens = {}
for variant, count in [('empty', 0), ('single', 1), ('many', 3), ('deleted', 1), ('locked', 1), ('malformed', 1)]:
    uid = 'parity-' + variant
    tokens[variant] = jwt.encode(dict(sub=uid, user_id=uid, aud=project, iat=now, auth_time=now,
                                      exp=now + 3600, iss='https://securetoken.google.com/' + project),
                                 key, algorithm='RS256', headers={'kid': 'local'})
    user = db.collection('users').document(uid)
    batch.set(user, dict(uid=uid, language='en', name='Fixture'))
    for i in range(count):
        stamp = dt.datetime(2026, 1, i+1, 12, tzinfo=dt.timezone.utc)
        ident = variant + str(i)
        row = dict(id=ident, created_at=stamp, updated_at=stamp, deleted=variant == 'deleted',
                   is_locked=variant == 'locked')
        docs = {
            'action_items': dict(description='Fixture', completed=False, conversation_id=ident),
            'conversations': dict(started_at=stamp, finished_at=stamp, status='completed'),
            'people': dict(name='Fixture', speech_samples=[]),
            'daily_summaries': dict(date=stamp.date().isoformat(), summary='Fixture'),
            'meetings': dict(title='Fixture', start_time=stamp, calendar_event_id=ident, duration_minutes=30),
            'channel_links': dict(channel='telegram', provider='telegram', external_id=ident, linked_at=stamp),
            'integrations': dict(connected=True),
            'frame_requests': dict(uid=uid, device_id='local', dedupe_key=ident, created_at=stamp,
                                   expires_at=stamp + dt.timedelta(minutes=5)),
            'screen_activity': dict(timestamp=stamp.isoformat(), app_name='Fixture'),
            'screen_frames': dict(timestamp=stamp, conversation_id=ident),
            'focus_sessions': dict(status='focused', app_or_site='Fixture', description='Fixture',
                                   message='Fixture', duration_seconds=60),
            'workstreams': dict(title='Fixture'),
            f'workstreams/{variant}0/artifact_refs': dict(
                workstream_id=variant+'0', logical_key=ident, version=1, kind='note', uri='local:'+ident,
                content_hash='0'*64, artifact_id=ident, status='draft', evidence_refs=[], evidence_event_ids=[]),
            f'workstreams/{variant}0/events': dict(
                workstream_id=variant+'0', event_id=ident, sequence=i+1, kind='user_note', summary='Fixture',
                sensitivity='normal', evidence_refs=[]),
            f'workstreams/{variant}0/continuation_checkpoints': dict(
                workstream_id=variant+'0', checkpoint_id=ident, runtime_id=ident, last_event_sequence=i+1,
                context_summary='Fixture', evidence_refs=[]),
        }
        for collection, fields in docs.items():
            data = fields if collection == 'frame_requests' else row | fields
            if collection.startswith('workstreams/'):
                data = dict(fields)
                data['updated_at' if collection.endswith('checkpoints') else 'created_at'] = stamp
            if variant == 'malformed':
                data.update(created_at='invalid', name=123, description=[])
            batch.set(user.collection(collection).document(ident), data)
        batch.set(db.collection('import_jobs').document(ident),
                  dict(uid=uid, id=ident, status='completed', source_type='limitless', created_at=stamp.isoformat()))
        batch.set(db.collection('plugins_data').document(ident),
                  dict(row, uid=uid, private=True, approved=False, author='Fixture', name='Fixture',
                       category='other', description='Fixture', image='https://example.test/a', capabilities=['chat']))
batch.commit()
routes = [r for r in json.loads((out / 'all').read_text())
          if r['unit'] in ('desktop', 'edge', 'appscatalog', 'updates') or
          (r['auth_activity'] == 'with_activity_hooks' and r['method'] == 'GET' and r['effect'] != 'mutation')]
if len(routes) != 83 or sum(r['method'] in ('GET', 'HEAD') for r in routes) != 77:
    raise SystemExit('review changed route inventory before running parity')
(out / 'manifest').write_text(json.dumps(routes))
(out / 'units').write_text(','.join(sorted({r['unit'] for r in routes})))
cases = []
for route in routes:
    if route['method'] not in ('GET', 'HEAD'):
        continue
    for variant, token in tokens.items():
        path = re.sub(r'\{[^}]+\}', variant + '0', route['path'].replace('{$}', ''))
        query = {'query': 'Fixture'} if path.endswith('/search') else {}
        if variant != 'malformed':
            if path == '/v1/focus-stats':
                query = {'date': '2026-01-01'}
            if path == '/v1/static-map':
                query = {'pins': 'invalid'}
            if path == '/v1/flags':
                query = {'surface': 'mobile'}
            if path.endswith('/memory_summary'):
                query = {'memory_id': variant + '0'}
            if '/developer/webhook/' in path:
                path = '/v1/users/developer/webhook/audio_bytes'
            if path.startswith('/v2/firmware/'):
                query = dict(device_model='Omi', firmware_revision='1.0.0', hardware_revision='1.0',
                             manufacturer_name='Fixture', version='1.0.0')
        cases.append(dict(method=route['method'], path=path, query=query, headers={'Authorization': 'Bearer ' + token}))
(out / 'cases').write_text(json.dumps(cases))

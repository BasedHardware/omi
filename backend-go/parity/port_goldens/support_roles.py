"""Record the support admission matrix on a fresh loopback emulator.

From backend: ../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens.support_roles
"""

import base64
import zlib
import gzip
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from .app import freeze_clock, ProviderStub, _Blocked, _hermetic_app
from .snapshot import changed_documents, Emulator, loopback_emulator_host

ROOT = Path(__file__).resolve().parent
BASE = '/v1/support/'
OPS = [
    'health', 'account/resolve', 'account/fixture-owner', 'trace/fixture-owner',
    'conversation/fixture-owner/conv1', 'holds', 'holds/fixture-owner',
    'holds/fixture-owner/place', 'holds/fixture-owner/release', 'retention/fixture-owner',
    'credits/fixture-owner', 'credits/fixture-owner/grant', 'credits/fixture-owner/revoke',
    'dsar/fixture-owner/export', 'held-uploads/fixture-owner', 'held-uploads/fixture-owner/cancel',
]
POST = {'place', 'release', 'grant', 'revoke', 'export', 'cancel'}
COMMON = [{}, {'X-Admin-Key': 'fixture'}, {'Authorization': 'Basic fixture'}, {'Authorization': 'Bearer invalid'}]


def record(client, paths, cases):
    for case in cases:
        results = []
        for path in paths:
            op = path.split('/')[-1]
            method = 'POST' if op in POST else 'GET'
            response = client.request(method, BASE + path, headers=case['headers'])
            assert response.headers['content-type'] == 'application/json'
            assert response.status_code in (401, 403, 422, 503) or op == 'health'
            results.append(dict(status=response.status_code, body=response.json()))
        if paths == OPS:
            case['health'] = results.pop(0)
        assert all(row == results[0] for row in results), results
        case['expected'] = results[0]


def cli_cases():
    email = 'email=Fixture%40EXAMPLE.org'
    window = '&from=2026-01-01T00:00:00Z&to=2026-01-08T00:00:00Z'
    for path in ('lookup', 'trace'):
        for query in ('', 'email=', 'email=foo', 'email=a,b@example.org', 'email=*%40example.org',
                      'email=none@example.org', 'email=down@example.org', 'email=other@example.org',
                      'email=%20Fixture@example.org%20', 'email=x&' + email):
            yield path + '?' + query + (window if path == 'trace' and query else ''), {}
    for query in ('', '&from=bad', '&to=bad', '&from=bad&to=bad', '&from=2026-01-01&to=bad',
                  '&from=2026-01-01&to=2026-01-02', '&from=2026-01-01T00:00:00Z&to=2026-01-01T00:00:00Z',
                  '&from=2026-01-01T00:00:00Z&to=2026-01-08T00:00:00.001Z',
                  '&from=2026-01-01T03:00%2B03:00&to=2026-01-02T00:00:00Z'):
        yield 'trace?' + email + query, {}
    for plan in ('basic', 'free', 'unlimited', 'plus', 'architect', 'operator', 'unlimited_v2', 'invalid'):
        yield 'lookup?' + email, {'': {'subscription': {'plan': plan}}}
    for limit in (0, 10, 100, None):
        yield 'lookup?' + email, {
            '': {'subscription': {'limits': {'transcription_seconds': limit}},
                 'last_active_at': '@2025-10-10T00:00:00.120000Z', 'last_active_platform': 'ios'},
            '/hourly_usage/a': {'year': 2026, 'month': 1, 'transcription_seconds': 10},
            '/hourly_usage/b': {'year': 2026, 'month': 1, 'transcription_seconds': 2.5},
            '/hourly_usage/c': {'year': 2025, 'month': 1, 'transcription_seconds': 30},
            '/fair_use_state/current': {'stage': 'warning'},
        }
    for data in ({'subscription': None}, {'last_active_platform': 1}, {'last_active_at': 'broken'}):
        yield 'lookup?' + email, {'': data}
    yield 'lookup?' + email, {'/fair_use_state/current': {'stage': 3}}
    yield 'lookup?' + email, {'/hourly_usage/a': {'year': 2026, 'month': 1, 'transcription_seconds': 'bad'}}
    path = 'trace?' + email + window
    base = {'started_at': '@2026-01-01T00:00:00Z', 'status': 'completed'}
    for change in ({}, {'status': None}, {'postprocessing_status': 'unknown'},
                   {'started_at': '@2026-01-08T00:00:00Z', 'finished_at': '@2026-01-08T00:00:02Z'},
                   {'finished_at': '@2025-12-30T01:00:01Z', 'deleted': True, 'discarded': True},
                   {'status': 'failed', 'postprocessing': {'status': 'completed'}, 'audio_files': ['x']},
                   {'status': 'failed', 'postprocessing_status': 'failed', 'transcript_segments_compressed': True}):
        yield path, {'/conversations/a': base | change}
    yield path, {'/conversations/missing': {'started_at': base['started_at']}}
    yield path, {'/conversations/' + str(i): base | {'started_at': '@2026-01-0%dT00:00:00Z' % i}
                 for i in range(1, 10)}
    for count in (50, 51, 52):
        yield path, {'/conversations/c%02d' % i: base for i in range(count)}


def lookup(email):
    from firebase_admin import auth
    if email == 'none@example.org':
        raise auth.UserNotFoundError('fixture')
    if email == 'down@example.org':
        raise ValueError
    return SimpleNamespace(uid='other' if email == 'other@example.org' else 'target')

def record_cli(client, db, emulator):
    result = []
    for path, seed in cli_cases():
        emulator.clear()
        db.document('supportData/reader').set({'role': 'support:read'})
        db.document('users/other').set({'last_active_platform': 'desktop'})
        for suffix, fields in seed.items():
            db.document('users/target' + suffix).set({
                k: datetime.fromisoformat(v[1:]) if isinstance(v, str) and v.startswith('@')
                else base64.b64decode(v[4:]) if isinstance(v, str) and v.startswith('b64:') else v
                for k, v in fields.items()
            })
        before = emulator.dump()
        with patch('firebase_admin.auth.get_user_by_email', lookup):
            response = client.get(BASE + path, headers={'Authorization': 'Bearer reader'})
        assert response.headers['content-type'] == 'application/json'
        delta = changed_documents(before, emulator.dump())
        audit = None
        if delta:
            [(name, document)] = delta.items()
            assert name.startswith('support_audit_log/')
            audit = document['fields']
            assert audit.pop('at')['timestampValue']
        assert (response.status_code == 200) == bool(audit), path
        result.append(dict(path=path, seed=seed, status=response.status_code, body=response.json(), audit=audit))
    (ROOT / 'support_reads.json').write_text('[\n' + ',\n'.join(json.dumps(c, separators=(',', ':')) for c in result) + '\n]\n')



def action_cases():
    for path, seed in cli_cases():
        route, _, query = path.partition('?')
        if route == 'lookup':
            if not seed:
                yield 'account/resolve?' + query, {}, None
        else:
            window = '&'.join(v for v in query.split('&') if not v.startswith('email='))
            if not query or query.startswith('email=Fixture%40'):
                yield 'trace/target?' + window, seed, None
    path = 'credits/target/revoke'
    grant = dict(seconds=50, granted_at=1767225600, expires_at=1767484800)
    key = 'support_transcription_credit'
    seed = {'': {key: {'g': grant}, 'keep': True}}
    for body in (None, {}, {'grant_id': ''}, {'grant_id': 2}, {'grant_id': 'a'*201},
                 {'grant_id': 'g', 'unknown': True}, {'grant_id': 'g', 'apply': True},
                 {'grant_id': 'g', 'apply': 'invalid'}, {'grant_id': 'g', 'approval_id': 'a'*201}):
        yield path, seed, body
    for body in ({'grant_id': 'g'}, {'grant_id': 'g', 'apply': True, 'approval_id': ' approved '}):
        for data in (None, {}, {key: 'invalid'}, {key: {'other': grant}}, seed[''],
                     {key: {'g': False}}, {key: {'g': {'seconds': 10}, 'z': 'broken'}},
                     {key: {'g': grant, 'a': grant, 'b': grant | dict(granted_at=1767000000, expires_at=1767000100)}},
                     {key: {'g': grant, 'bad': {'seconds': 0}}}, {key: {'g': grant, 'bad': grant | {'expires_at': 1}}}):
            yield path, {} if data is None else {'': data}, body
    yield path, {'': {key: {'d.ot': grant, 'd': grant}}}, dict(grant_id='d.ot', apply=True, approval_id='ok')
    yield path, seed, dict(grant_id='g', apply='true', approval_id='ok')


    path = 'account/target'
    yield path, {}, None
    yield path, {'': {}}, None
    yield path, {'': {'language': 'en', 'signup_platform': 'ios', 'last_active_platform': 'desktop',
                      'platforms_used': ['ios', 'desktop'], 'time_zone': 'Asia/Tokyo',
                      'created_at': '@2025-01-01T00:00:00Z', 'extra': 'ignored',
                      'subscription': {'plan': 'plus', 'current_period_end': 100, 'status': 'active'}},
                 '/hourly_usage/a': {'year': 2026, 'month': 1, 'transcription_seconds': 10},
                 '/fair_use_state/current': {'stage': 'warning'}}, None
    for sub in ({'plan': 'unlimited'}, {'plan': 'invalid'}, {'limits': {'transcription_seconds': 30}}):
        yield path, {'': {'subscription': sub}}, None
    for data in ({'a': grant}, {'g': grant, 'h': grant | {'expires_at': 1768000000}}, {'a': 'bad'}, 'bad'):
        yield path, {'': {key: data}}, None
    for hold in ({'active': True, 'schema_version': 'legal_hold.v1', 'issuer': 'admin'},
                 {'active': False, 'schema_version': 'legal_hold.v1', 'issuer': 'legal_hold_service'},
                 {'active': True}):
        yield path, {'': {}, 'legal_holds/target': hold}, None
    conv = {'started_at': '@2026-01-01T23:00:00Z', 'status': 'processing'}
    for change in ({}, {'status': 'merging'}, {'status': 'in_progress'}, {'status': None},
                   {'status': 'completed'}, {'status': 'completed', 'transcript_segments_compressed': True},
                   {'status': 'completed', 'discarded': True}, {'status': 'failed', 'deleted': True},
                   {'started_at': '@2025-12-03T00:00:00Z'}, {'started_at': '@2025-12-02T23:59:59Z'}):
        yield path, {'': {}, '/conversations/a': conv | change}, None
    yield path, {'': {}, '/conversations/missing': {'started_at': conv['started_at']}}, None
    yield path, {'': {}} | {'/conversations/c%03d' % i: conv for i in range(201)}, None

    path = 'held-uploads/target'
    yield path, {}, None
    base = {'job_id': 'job1', 'status': 'held', 'dispatch_protocol': 'stt_cap_hold_v1'}
    ledger = '/sync_content_ledger_dev/'
    for change in ({}, {'job_id': 'bp_a'}, {'job_id': 12}, {'job_id': 'invalid/invalid'},
                   {'status': 'completed'}, {'dispatch_protocol': 'invalid'}, {'cap_hold_ids': ['missing']}):
        yield path, {ledger + 'one': base | change}, None
    row = base | {'cap_hold_ids': ['a', 'b', '', 'a', 3], 'created_at': '@2025-12-31T00:00:00Z'}
    for change in ({}, {'state': 'completed'}, {'state': 'retained', 'failed_reconciliation': True},
                   {'seconds': -10}, {'seconds': 'bad'},
                   {'piece_plan': {'a': {'seconds': 1}, 'b': {'seconds': 20}, 'c': {'seconds': 4.5}},
                    'piece_receipts': {'b': {'state': 'transcribed'}}, 'processed_paths': ['a']}):
        yield path, {ledger + 'one': row, ledger + 'two': base | {'job_id': 'alpha'},
                     '/stt_cap_holds/a': {'state': 'held', 'seconds': 1.7} | change,
                     '/stt_cap_holds/b': {'state': 'held', 'seconds': 2.6}}, None
    yield path, {ledger + str(i): {'status': 'held'} for i in range(201)}, None


    yield 'holds', {}, None
    holds = {
        'legal_holds/a': {'active': True, 'ticket': 'T', 'review_by': '@2026-01-02T00:00:00Z'},
        'legal_holds/b': {'active': False, 'review_by': '@2026-01-01T00:00:00Z'},
        'legal_holds/c': {'active': True, 'reason': 'example', 'review_by': '@2026-01-03T00:00:00Z'},
        'legal_holds/d': {'active': 'true', 'issuer': 'admin'},
        'legal_holds/e': {'active': True, 'review_by': 'malformed', 'ticket': ''},
    }
    for query in ('', '?all', '?all=true', '?all=no', '?all=bad', '?all=true&all=false', '?all=1'):
        yield 'holds' + query, holds, None
    for n in (500, 501, 1999, 2000, 2001):
        yield 'holds', {'released': n, 'legal_holds/z': {'active': True}}, None


    path = 'credits/target'
    for query in ('', '?namespace=bad', '?namespace=' + 'a' * 65, '?namespace=batch_pipeline_prod'):
        yield path + query, {'': {}}, None
    path += '?namespace=batch_pipeline_dev'
    yield path, {}, None
    for account in ({}, {'subscription': {'plan': 'basic', 'status': 'inactive'}},
                    {'subscription': {'plan': 'plus', 'current_period_end': 1800000000}},
                    {'subscription': {'plan': 'unlimited', 'current_period_end': 1800000000}},
                    {'subscription': {'plan': 'unlimited', 'current_period_end': 1600000000}},
                    {'subscription': {'plan': 'invalid'}}, {key: 'bad'}, {key: {'bad': {}}}):
        yield path, {'': account}, None
    for used in (0, 18005, 18100, 20000, 3.4, -1):
        a = grant | {'baseline_seconds': 18003, 'allowance_seconds': 18000}
        b = grant | {'granted_at': 1767300000, 'baseline_seconds': 18030}
        yield path, {'': {key: {'a': a, 'b': b}},
                     '/hourly_usage/jan': {'id': '2026-01-01-10', 'year': 2026, 'month': 1, 'transcription_seconds': used}}, None
    for past in (0, 18020, 18100):
        prev = grant | {'granted_at': 1767139200, 'allowance_seconds': 18000}
        yield path, {'': {key: {'a': prev}},
                     '/hourly_usage/dec': {'id': '2025-12-31-10', 'year': 2025, 'month': 12, 'transcription_seconds': past}}, None
    for n in (1, 2, 100, 101):
        yield path, {'': {}, 'parked': n}, None



    path = 'credits/target/grant'
    grant_args = dict(seconds=15, namespace='batch_pipeline_dev')
    apply = dict(apply=True, approval_id=' approved ')
    for body in (None, {}, {'hours': 1, 'seconds': 10}, {'seconds': 1}, {'seconds': 'bad'},
                 {'hours': 'bad'}, {'expires_days': 3.5}, {'seconds': -1}, {'hours': 0}, {'namespace': None},
                 {'seconds': 90, 'expires_days': 0}, {'seconds': 90, 'expires_days': 91},
                 {'apply': True}, {'apply': 'err'}, {'allow_partial': 'err'}, {'extra': 1},
                 {'approval_id': 'a'*201}, grant_args | {'apply': True}, grant_args | {'namespace': 'wrong'}):
        yield path, seed, body
    yield path, {}, grant_args
    yield path, {'': {}, 'account_deletions/target': {'wipe_status': 'pending_deletion'}}, grant_args | apply
    for account in ({}, {key:'bad'}, {key:{'g':{}}}, {'subscription': {'plan':'unlimited','current_period_end':1800000000}},
                    {'subscription': {'plan':'basic','status':'inactive'}}, {'subscription':{'plan':'invalid'}}):
        yield path, {'': account}, grant_args | apply
    for opts in ({}, apply):
        for body in [grant_args, grant_args | {'seconds':'1'}, grant_args | {'seconds':1,'allow_partial':True},
                     {'hours':'0.5','namespace':'batch_pipeline_dev','expires_days':'90'},
                     {'hours':1,'namespace':'batch_pipeline_dev','expires_days':1}]:
            yield path, {'': {}, 'parked': 4}, opts | body
        for grants in ({'latest':grant}, {'expired':grant | dict(granted_at=1767000000, expires_at=1767000100)},
                       {'keep':grant, 'older':grant | dict(expires_at=1767280000)}):
            yield path, {'':{key:grants, 'keep':True},
                         '/hourly_usage/jan': {'id':'2026-01-01-10','year':2026,'month':1,'transcription_seconds':18010}}, opts | grant_args


    path = 'retention/target'
    for query in ('', '?month=2026-13', '?month=bad', '?month=2026-001', '?month=2026-01', '?conversation=',
                  '?conversation=gone', '?conversation=' + 'a'*201, '?conversation=gone&month=bad',
                  '?conversation=gone&month=2026-01', '?conversation=gone&month=', '?month=2026-1'):
        yield path + query, {}, None
    conv = dict(created_at='@2026-01-01T00:00:00Z', status='completed', structured={'title':'Fixture'},
                discarded=False, transcript_segments=[{'text':'fixture'}, {}])
    for delta in ({}, {'transcript_segments':[]}, {'data_protection_level':'enhanced'}, {'transcript_segments':'opaque'},
                  {'transcript_segments':None}, {'transcript_segments':{}}, {'transcript_segments':{'bad':1}}):
        yield path+'?conversation=c', {'/conversations/c':conv | delta}, None
    state = {'/conversations/c': conv, '/conversations/media':conv | dict(created_at='@2026-01-31T23:59:59Z'),
             '/conversations/before':dict(created_at='@2025-12-31T23:59:59Z'),
             '/conversations/after':dict(created_at='@2026-02-01T00:00:00Z'),
             'legal_holds/target':dict(active=True, ticket='T'),
             'legal_hold_deletion_gates/target':dict(kind='purge', state='closed', ignored=True)}
    for query in ('?month=2026-01', '?month=2025-12', '?conversation=c&month=2025-12', '?conversation=media',
                  '?conversation=c&conversation=media', '?conversation=unavailable', '?conversation=error'):
        yield path + query, state, None


    for packed in (zlib.compress(b'[{},{}]'), b'broken', zlib.compress(b'{}')):
        yield path+'?conversation=z', {'/conversations/z':dict(transcript_segments_compressed=True,
                                          transcript_segments='b64:'+base64.b64encode(packed).decode())}, None
    yield path+'?month=2025-07', {'/conversations/c%03d'%i:dict(created_at='@2025-07-01T00:00:00Z') for i in range(201)}, None
    yield path+'?conversation=backup', {}, None


def retention_providers():
    from google.cloud.storage.client import Client
    from google.auth.credentials import AnonymousCredentials
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from urllib.parse import parse_qs, urlsplit

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            query = parse_qs(urlsplit(self.path).query)
            prefix = query['prefix'][0]
            soft = 'softDeleted' in query
            items = []
            code = 200
            if prefix == 'chunks/target/media/':
                if soft:
                    items.append(dict(size='11',softDeleteTime='2026-01-05T00:00:00Z',hardDeleteTime='2026-01-12T00:00:00Z'))
                else:
                    items.extend([dict(size='5',timeCreated='2026-01-02T00:00:00Z'),
                                  dict(size='10',timeCreated='2026-01-01T00:00:00Z',timeDeleted='2026-01-02T00:00:00Z')])
            if '/error/' in prefix or ('/unavailable/' in prefix and soft):
                code = 403
            for i,item in enumerate(items):
                item.update(name=prefix+str(i))
            data = json.dumps({'items':items} if code==200 else {'error':{'code':403,'message':'fixture'}}).encode()
            self.send_response(code)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(('127.0.0.1',0),Handler)
    Thread(target=server.serve_forever,daemon=True).start()
    gcs = Client(project='demo-support-roles',credentials=AnonymousCredentials(),client_options={'api_endpoint':'http://127.0.0.1:%d'%server.server_port})
    assert len(list(gcs.list_blobs("archive", prefix="chunks/target/media/", versions=True))) == 2
    admin = SimpleNamespace(get_database=lambda name: SimpleNamespace(point_in_time_recovery_enablement='POINT_IN_TIME_RECOVERY_ENABLED',
        version_retention_period=SimpleNamespace(seconds=604800),earliest_version_time=datetime(2025,12,1,tzinfo=timezone.utc)),
        list_backup_schedules=lambda parent: [SimpleNamespace(name='weekly',retention=SimpleNamespace(seconds=1209600),weekly_recurrence=True),
                                            SimpleNamespace(name='daily',retention=SimpleNamespace(seconds=86400))])
    return server,gcs,admin


def record_actions(client, db, emulator, headers):
    result = []
    for path, seed, body in action_cases():
        emulator.clear()
        db.document('users/other').set({'keep': True})
        parked = seed.pop('parked', 0)
        if parked:
            batch = db.batch()
            for i in range(parked):
                segment = 'seg%04d' % i
                batch.set(db.document('batch_pipeline_dev_jobs/' + segment), dict(
                    segment_id=segment, owner_id='target', owner_key=hashlib.sha256(b'target').hexdigest(),
                    state='allowance_held', duration_seconds=1.5, capture_at=float(i)))
            batch.commit()
        for start in range(0, seed.get('released', 0), 400):
            batch = db.batch()
            for i in range(start, min(start + 400, seed['released'])):
                batch.set(db.document('legal_holds/a%04d' % i), {'active': False})
            batch.commit()
        for suffix, fields in seed.items():
            if suffix == 'released':
                continue
            db.document(suffix if suffix.startswith(('legal_holds/', 'account_deletions/', 'legal_hold_deletion_gates/')) else 'users/target' + suffix).set({
                k: datetime.fromisoformat(v[1:]) if isinstance(v, str) and v.startswith('@')
                else base64.b64decode(v[4:]) if isinstance(v, str) and v.startswith('b64:') else v
                for k, v in fields.items()
            })
        before = emulator.dump()
        method = 'POST' if path.endswith(('/revoke','/grant')) else 'GET'
        if path.endswith('conversation=backup'):
            from google.api_core.exceptions import Forbidden
            with patch('utils.support.retention._firestore_admin_client', side_effect=Forbidden('fixture')):
                response = client.request(method, BASE + path, headers=headers, json=body)
        else:
            response = client.request(method, BASE + path, headers=headers, json=body)
        assert response.headers['content-type'] == 'application/json'
        delta = changed_documents(before, emulator.dump())
        releases = [k for k in delta if k.startswith('go_paid_releases/')]
        release = None
        if releases:
            [key] = releases
            release = db.document(key).get().to_dict()
            assert key == 'go_paid_releases/' + release['key'] and release['key'].startswith('cover-release:')
            release['key'] = 'cover-release:ID'
        assert set(k for k in delta if not k.startswith('support_actions/')) <= {'users/target', *releases}
        audit = None
        data = response.json()
        ids = [name for name in delta if name.startswith('support_actions/')]
        if ids:
            [name] = ids
            audit = db.document(name).get().to_dict()
            for field in ('started_at', 'finished_at'):
                audit[field] = audit[field].isoformat().replace('+00:00', 'Z')
            if response.status_code != 404:
                output = data if response.status_code == 200 else data['detail']
                assert output['action_id'] == name.split('/')[1]
                output['action_id'] = 'ACTION'
        else:
            assert response.status_code == 422
        user = db.document('users/target').get().to_dict()
        if path.endswith('/grant') and ids and response.status_code == 200:
            from database.support_actions import digest
            action_id = name.split('/')[1]
            if release:
                credits = user['support_transcription_credit']
                assert audit['after_digest'] == digest(credits)
                credits['ACTION'] = credits.pop(action_id)
                audit['after_digest'] = digest(credits)
            data = json.loads(json.dumps(data).replace(action_id,'ACTION'))
        result.append(dict(path=path, release=release, parked=parked, released=seed.pop('released', 0), seed=seed, method=method, input=body, status=response.status_code,
                           body=data, audit=audit, user=user))
    payload = ('[\n' + ',\n'.join(json.dumps(c, separators=(',', ':'), default=lambda v: v.isoformat().replace('+00:00', 'Z')) for c in result) + '\n]\n')


    (ROOT / 'support_actions.json.gz').write_bytes(gzip.compress(payload.encode(), mtime=0))


def main():
    freeze_clock(datetime(2026, 1, 2, tzinfo=timezone.utc))
    project = 'demo-support-roles'
    emulator = Emulator(loopback_emulator_host(), project)
    blocked = _Blocked()
    stub = ProviderStub([])
    api, _ = _hermetic_app(project, stub, blocked, 'support-roles')
    from fastapi.testclient import TestClient
    from database._client import get_firestore_client
    from support_api import app

    emulator.clear()
    cli = [{'headers': h} for h in COMMON]
    for uid, role, expiry in [
        ('ordinary', '', None), ('admin', 'admin', None), ('other', 'support:write', None),
        ('expired', 'support:read', 2000), ('malformed', 'support:read', 'invalid'),
    ]:
        doc = {'role': role} if role else {}
        if expiry:
            doc['expires_at'] = datetime(expiry, 1, 1, tzinfo=timezone.utc) if isinstance(expiry, int) else expiry
        if doc:
            get_firestore_client().collection('supportData').document(uid).set(doc)
        cli.append({'headers': {'Authorization': 'Bearer ' + uid}, 'uid': uid, 'role': role, 'expiry': expiry})

    def firebase(token):
        if token == 'invalid':
            raise ValueError
        return {'uid': token}

    before = emulator.dump()
    assert len(before) == 4
    with patch('firebase_admin.auth.verify_id_token', firebase):
        record(TestClient(api), ['lookup', 'trace'], cli)

    caller = 'fixture@example.org'
    claims = dict(aud='test', iss='accounts.google.com', email=caller.upper(), email_verified=True)
    bearer = {'Authorization': 'bEaReR fixture'}
    ops = [{'headers': h} for h in COMMON]
    for change in [dict(aud='other'), dict(iss='other'), dict(email='other@example.org'),
                   dict(email_verified=False), dict(email_verified='true'), dict(email=None)]:
        ops.append({'headers': bearer, 'claims': claims | change})
    headers = bearer.copy()
    for name, bound in [('Ticket', 128), ('Actor', 200), ('Reason', 300), ('Agent', 128)]:
        key = 'X-Support-' + name
        for value in ['%20', 'a%0Ab', 'x' * (bound + 1)]:
            ops.append({'headers': headers | {key: value}, 'claims': claims})
        headers[key] = 'example'
    ops.extend([{'headers': {}, 'disabled': 'audience'}, {'headers': {}, 'disabled': 'callers'}])
    client = TestClient(app)
    for case in ops:
        env = dict(SUPPORT_API_AUDIENCE='' if case.get('disabled') == 'audience' else 'test',
                   SUPPORT_API_ALLOWED_CALLERS='' if case.get('disabled') == 'callers' else caller)
        with patch.dict(os.environ, env), patch('utils.support_api_auth._verify_id_token',
                                              return_value=case.get('claims'),
                                              side_effect=None if 'claims' in case else ValueError):
            record(client, OPS, [case])
    assert emulator.dump() == before and not blocked.attempts and not stub.calls
    with patch('firebase_admin.auth.verify_id_token', firebase):
        record_cli(TestClient(api), get_firestore_client(), emulator)
    assert not blocked.attempts and not stub.calls
    env = dict(SUPPORT_API_AUDIENCE='test', SUPPORT_API_ALLOWED_CALLERS=caller, OMI_ENV_STAGE='dev', SUBSCRIPTION_LAUNCH_DATE='2025-01-01')
    with patch.dict(os.environ, env), patch('utils.support_api_auth._verify_id_token', return_value=claims), patch(
        'firebase_admin.auth.get_user_by_email', lookup
    ):
        with patch('utils.support.transcription_credit._now', return_value=1767312000.0), patch('database.go_paid_release.time', SimpleNamespace(time=lambda: 1767312000.0)):
            server,gcs,admin = retention_providers()
            buckets = dict(BUCKET_PRIVATE_CLOUD_SYNC='archive',BUCKET_MEMORIES_RECORDINGS='recordings',
                           BUCKET_AUDIO_DERIVED='derived',BUCKET_AUDIO_CANONICAL_REGIONAL='regional')
            with patch.dict(os.environ,buckets), patch('utils.support.retention._storage_client',return_value=gcs), patch(
                'utils.support.retention._firestore_admin_client', return_value=admin
            ):
                record_actions(client, get_firestore_client(), emulator, headers)
            server.shutdown()
            server.server_close()
    assert not blocked.attempts and not stub.calls
    stub.close()
    for name, cases in [('cli', cli), ('iam', ops)]:
        (ROOT / ('support_' + name + '.json')).write_text(json.dumps(cases, indent=2) + '\n')


if __name__ == '__main__':
    main()

"""Populate the disposable demo-parity emulators and materialize read cases."""

import base64
import redis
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
    '127.0.0.1:18085',
    '127.0.0.1:19099',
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
        common = dict(
            id=ident, created_at=ts, updated_at=ts, deleted=scenario == 'deleted', is_locked=scenario == 'locked'
        )
        rows = {
            'folders': dict(name='Demo'),
            'conversations': dict(
                folder_id='item0',
                discarded=False,
                status='completed',
                started_at=ts,
                finished_at=ts,
                structured={'title': 'Demo', 'overview': 'Example'},
            ),
            'goals': dict(
                title='Run',
                goal_id=ident,
                desired_outcome='Run',
                status='focused',
                focus_rank=i,
                goal_type='numeric',
                current_value=2,
                target_value=5,
                is_active=True,
            ),
            'chat_sessions': dict(message_ids=[ident], file_ids=[], app_id=None),
            'messages': dict(text='Hello', sender='human', chat_session_id=ident, type='text', app_id=None),
            'memory_review_queue': dict(review_id=ident, status='pending', fact_id=ident),
            'candidates': dict(
                candidate_id=ident,
                account_generation=0,
                status='pending',
                idempotency_key=ident,
                subject_kind='task',
                proposed_action='create',
                task_change={'description': 'Read'},
                capture_confidence=0.9,
                ownership_confidence=0.9,
                source_surface='manual',
                evidence_refs=[dict(kind='external', id=ident, scope='canonical')],
            ),
            'staged_tasks': dict(description='Read', completed=False),
            'advice': dict(advice='Read', is_read=False),
            'knowledge_nodes': dict(label='Demo', node_type='person'),
            'workstreams': dict(
                title='Project ' + ident, account_generation=0, status='deleted' if scenario == 'deleted' else 'active'
            ),
            'action_items': dict(description='Read', completed=False, goal_id=ident),
            'wrapped': dict(year=2025 - i, title='Example'),
            'llm_usage': dict(
                desktop_chat={'cost_usd': 1.0, 'demo': dict(input_tokens=8, output_tokens=12, call_count=1)}
            ),
        }
        for collection, fields in rows.items():
            doc_id = str(2025 - i) if collection == 'wrapped' else ident
            data = {'created_at': 'invalid'} if scenario == 'malformed' else common | fields
            if collection == 'candidates' and scenario != 'malformed':
                data = fields | {'created_at': ts}
            doc = user.collection(collection).document(doc_id)
            doc.set(data)
            if collection == 'goals' and scenario != 'malformed':
                doc.collection('goal_history').document('2025-04-01').set(
                    dict(date='2025-04-01', value=2, recorded_at=ts)
                )
                doc.collection('events').document('event').set(
                    dict(
                        event_id='event',
                        goal_id=ident,
                        sequence=1,
                        kind='milestone',
                        summary='First run',
                        evidence_refs=[],
                        created_at=ts,
                    )
                )
        change_id = hashlib.sha256(ident.encode()).hexdigest()
        at = TODAY - timedelta(days=i + 1)
        change = dict(change_id=ident, kind='other', title='Journal entry', created_at=at)
        user.collection('review_changes').document(change_id).set(
            dict(created_at=at, change=change, phase='undo' if scenario == 'deleted' else 'applied')
        )
        if i == 0:
            count = 3 if scenario == 'many' else 1
            cards = [
                dict(id=f'card{n}', question='Read?', state='answered' if scenario == 'deleted' else 'pending')
                for n in range(count)
            ]
            user.collection('open_loop_cards').document(at.date().isoformat()).set({'data': cards})
        if i == 0 and scenario != 'malformed':
            db.collection('announcements').document(scenario).set(
                dict(
                    id=scenario,
                    type='announcement',
                    active=scenario != 'deleted',
                    created_at=ts,
                    content={'title': scenario, 'body': 'Demo'},
                )
            )


def public_cases():
    vectors = json.loads(Path('internal/api/updates/rules/testdata/vectors.json').read_text())
    cache = redis.Redis(
        host='127.0.0.1', port=int(os.environ['REDIS_DB_PORT']), password=os.environ['REDIS_DB_PASSWORD']
    )

    def put(path, **fields):
        db.document(path).set(fields)

    tokens = {uid: token(uid) for uid in SCENARIOS}
    for uid in ('empty', 'single', 'many', 'deleted', 'locked', 'malformed'):
        put('users/' + uid, uid=uid)
    put('account_deletions/deleted', wipe_status='pending')
    put('testers/single', uid='single')
    for uid in ('locked', 'deleted'):
        put(
            'plugins_data/' + uid,
            uid=uid,
            id=uid,
            name=uid,
            private=uid == 'locked',
            approved=True,
            category='other',
            author='Example',
            description='Fixture',
            image='local',
            capabilities=['chat'],
        )
    put('plugins_data/malformed', id='malformed', approved=True, private=False)
    put('trends/example', category='company', id='example')
    put('trends/example/topics/a', topic='Apple', memory_ids=['one', 'two'])
    put('trends/example/topics/b', topic='Adobe')
    put('trends/example/topics/c', memory_ids=[])

    cache.sadd('users:single:enabled_plugins', '1')
    cache.sadd('users:many:enabled_plugins', '1', '2')
    for feed in ('desktop', 'omi'):
        name = base64.b64encode(('github_releases_' + feed).encode()).decode()
        cache.set('cache:' + name, json.dumps(vectors['release_sets'][0] if feed == 'omi' else []))
    rows = []

    def add(path, uid=None, query=None, method='GET'):
        headers = {'Authorization': 'Bearer ' + tokens[uid]} if uid else {}
        if path.startswith('/v2/desktop/releases/'):
            headers['Secret-Key'] = os.environ['ADMIN_KEY']
        rows.append(dict(method=method, path=path, query=query or {}, headers=headers))

    for path in (
        '/',
        '/health',
        '/ready',
        '/.well-known/apple-developer-domain-association.txt',
        '/v2/agent/status',
        '/v1/health',
        '/metrics',
        '/v1/trends',
    ):
        add(path)
    add('/v1/health', method='HEAD')
    for suffix in (
        'jit/knowledge-ledger/mirror-snapshot',
        'jit/knowledge-ledger/prompt-snapshot',
        'jit/rollout-decision',
        'jit/trigger-snapshot',
        'frame-requests/temporary/old-request/image',
    ):
        add('/v1/' + suffix, 'empty')
    add('/v1/flags', 'empty', {'surface': 'mobile'})
    for row in json.loads(Path('internal/api/edge/rules/testdata/validation.json').read_text())['get']:
        if row['status'] == 422 and len(dict(row['query'])) == len(row['query']):
            add(row['path'], 'empty', dict(row['query']))
    for path in ('app-categories', 'app/proactive-notification-scopes', 'app-capabilities', 'app/payment-plans'):
        add('/v1/' + path)
    for path in ('app/plans', 'apps', 'apps/popular'):
        add('/v1/' + path, 'empty')
    add('/v1/approved-apps')
    for uid in ('empty', 'single', 'many'):
        add('/v1/apps/enabled', uid)
        add('/v1/apps/tester/check', uid)
    for app in ('missing', 'malformed', 'deleted', 'locked'):
        add('/v1/apps/' + app, 'empty')
        add('/v1/apps/' + app + '/reviews')
    add('/v1/apps/locked', 'single')
    add('/v1/apps/enabled', 'deleted')
    for path in sorted({r['path'] for r in rows if r['headers']} | {'/v2/apps/search'}):
        add(path)
    add('/v2/apps', query={'capability': 'chat'})
    add('/v2/apps/capability/chat/grouped')
    add('/v2/apps/search', 'empty')
    for row in vectors['firmware']:
        if row['releases'] == 0 and not row['uid'] and not row['headers']:
            params = dict(row['params'])
            if row['route'] == 'latest':
                params.update(hardware_revision='1', manufacturer_name='Example')

            add('/v2/firmware/' + row['route'], query=params)
    for row in vectors['desktop']:
        if row['mode'] != 'primary' or row['pointers'] or vectors['release_sets'][row['releases']]:
            continue
        route = row['route']
        path = {
            'download_latest': 'download/latest',
            'download_windows': 'download/windows',
            'appcast': 'appcast.xml',
            'feed': 'update-feed/windows',
            'download_beta': 'download/beta',
        }[route]

        params = {k: v for k, v in row['params'].items() if v is not None}
        add('/v2/desktop/' + path, query=params)
    for path in ('download/beta', 'update-policy', 'previews/missing', 'previews/missing/bad', 'releases/missing'):
        add('/v2/desktop/' + path)
    return rows


def read_cases():
    cases = []
    routes = json.loads((out / 'manifest').read_text())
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
                '/v1/conversations': CAPTURE_POLL,
                '/v1/conversations/item0': DETAIL_POLL,
            }.get(path, {})
            if scenario == 'malformed' and query is not CAPTURE_POLL and query is not DETAIL_POLL:
                query = {}
            cases.append(dict(method='GET', path=path, query=query, headers=headers))
    return cases


# The Flutter capture screen's poll, the only list shape apid serves (SCA-9191).
CAPTURE_POLL = dict(include_discarded='false', limit='1', offset='0', statuses='in_progress')
# The detail status poll, the detail shape apid serves besides a source-constrained read (SCA-9191).
DETAIL_POLL = dict(status_poll='1')


def capture_cases():
    """Capture-poll owners, each stored through the Python write encoder as the listen path writes it."""
    import sys

    sys.path.insert(0, str(Path('../backend').resolve()))
    from database.conversations import encode_conversation_for_write
    from models.conversation import Conversation, ConversationStatus, Structured
    from models.transcript_segment import TranscriptSegment
    from utils.conversations.projection_payload import omit_null_processing_state

    base = datetime(2026, 3, 1, 9, 30, 15, 123456, tzinfo=timezone.utc)

    def capture(ident, at, level, **overrides):
        segments = [
            TranscriptSegment(id=f'{ident}-s{n}', text=f'Synthetic line {n}.', speaker=f'SPEAKER_0{n % 2}',
                              is_user=n % 2 == 0, start=n * 2.5, end=n * 2.5 + 2.0).model_dump(mode='json')
            for n in range(3)
        ]
        row = Conversation(
            id=ident, created_at=at, started_at=at, finished_at=at + timedelta(seconds=7), structured=Structured(),
            language='en', transcript_segments=[], photos=[], status=ConversationStatus.in_progress,
            private_cloud_sync_enabled=True, client_device_id='device-hash', client_platform='ios',
            external_data={'recording_origin_id': ident},
        )
        payload = omit_null_processing_state(row.model_dump())
        payload['transcript_segments'] = segments
        payload['data_protection_level'] = level
        payload.update(overrides)
        return payload

    def batch_wait(hours):
        pending = datetime.now(timezone.utc) - timedelta(hours=hours, minutes=10)
        return dict(
            transcript_segments=[],
            record_lane_owner='batch_live_v1',
            has_content=False,
            home_transcription_pending_at=pending,
            home_transcription_deadline_at=pending + timedelta(hours=2),
        )

    owners = {
        'none': [('done', dict(status='completed'))],
        'one': [('live', {})],
        # Two rows share created_at: Firestore breaks the tie by document id, descending.
        'tie': [('a-live', {}), ('b-live', {}), ('older', dict(created_at=base - timedelta(hours=1)))],
        'enhanced': [('live', {})],
        'empty': [('live', dict(transcript_segments=[]))],
        'recording': [('live', dict(recording=True))],
        'locked': [('live', dict(is_locked=True))],
        'derived': [('live', dict(v3_derived=True)), ('older', dict(created_at=base - timedelta(hours=1)))],
        'duplicate': [('live', dict(dream_duplicate_of='other'))],
        'deleted': [('live', dict(deleted=True)), ('older', dict(created_at=base - timedelta(hours=1)))],
        'bridge': [('live', dict(sync_bridge_pending={'expires_at': 4102444800.0}))],
        'discarded': [('live', dict(discarded=True))],
        'deleting': [('live', {})],
        # Server-batch captures with no speech yet: within the 2 h deadline, and past it (noise).
        'batch-live': [('live', batch_wait(hours=0))],
        'batch-stale': [('live', batch_wait(hours=3))],
    }
    cases = []
    for name, rows in owners.items():
        uid = 'capture-' + name
        user = db.collection('users').document(uid)
        user.set(dict(uid=uid, language='en', name='Fixture'))
        level = 'enhanced' if name == 'enhanced' else 'standard'
        for ident, overrides in rows:
            payload = capture(ident, base, level, **overrides)
            user.collection('conversations').document(ident).set(
                encode_conversation_for_write(uid, payload, level, allow_offload=False)
            )
        if name == 'deleting':
            db.document('account_deletions/' + uid).set(dict(wipe_status='pending'))
        headers = {'Authorization': 'Bearer ' + token(uid), 'X-Omi-Home-Ownership': '1'}
        cases.append(dict(method='GET', path='/v1/conversations', query=CAPTURE_POLL, headers=headers))
    for headers in ({}, {'Authorization': 'Bearer invalid'}):
        cases.append(dict(method='GET', path='/v1/conversations', query=CAPTURE_POLL, headers=headers))
    return cases


def generated_cases(tokens):
    import sys

    sys.path[:0] = [str(Path.cwd()), str(Path('../backend').resolve())]
    from models.conversation_enums import ConversationSource, ConversationStatus
    from parity.port_goldens.conv_cases import BASE, Owner

    routes = [
        r
        for r in json.loads((out / 'all').read_text())
        if r['method'] == 'GET' and r['mountable_in_mode'] and r['effect'] != 'mutation'
    ]
    inventory = map(json.loads, Path('cmd/apid/testdata/routes.jsonl').read_text().splitlines())
    expected = {(r['unit'], r['path']) for r in inventory if r['method'] == 'GET' and r['mountable_in_mode']}
    missing = expected - {(r['unit'], r['path']) for r in routes}
    if missing:
        raise SystemExit(f'mounted GETs absent from sweep: {sorted(missing)}')
    (out / 'manifest').write_text(json.dumps(routes))
    (out / 'units').write_text(','.join(sorted({r['unit'] for r in routes})))

    owner = Owner('parity-many')
    for i, source in enumerate(ConversationSource):
        owner.row(source.value, BASE - timedelta(minutes=i), source=source.value)
    for i, status in enumerate(ConversationStatus):
        owner.row(status.value, BASE - timedelta(hours=i + 1), status=status.value)
    for level in ('standard', 'enhanced'):
        owner.row(level, BASE, level=level)
        owner.multipart('parts-' + level, BASE, level=level)
    for name, fields in {
        'hidden': dict(home_hidden=True),
        'discarded': dict(discarded=True),
        'locked': dict(is_locked=True),
        'merged': dict(deleted=True, sync_merged_into='omi'),
        'deleted': dict(deleted=True),
        'future': dict(created_at=BASE.replace(year=2099)),
    }.items():
        owner.row(name, BASE, **fields)
    owner.put('users/parity-many/conversations/missing-fields', {'id': 'missing-fields'})
    for i in range(3):
        owner.row(f'many{i}', BASE - timedelta(days=i), source='omi')
    from read_goldens import fixture

    batch = db.batch()
    # The list limiter charges both processes on the same Redis instance.
    # Give each group of five pairs its own 12-request bucket.
    owners = [f'parity-probe-{i}' for i in range(24)]
    (out / 'probe-auth').write_text(json.dumps(['Bearer ' + token(u) for u in owners]))
    for user in owners:
        root = 'users/' + user
        batch.set(db.document(root), dict(uid=user))
        batch.set(
            db.document(root + '/action_items/many0'),
            dict(
                id='many0',
                description='Fixture',
                completed=False,
                created_at=BASE,
                updated_at=BASE,
                deleted=False,
            ),
        )
    (out / 'record-auth').write_text(json.dumps(['Bearer ' + token(f'parity-validator-{i}') for i in range(10)]))
    uid = 'parity-replay'
    (out / 'replay-auth').write_text('Bearer ' + token(uid))
    batch.set(db.document('users/' + uid), {'uid': uid})
    for path, fields in fixture().items():
        if path.startswith('import_jobs/'):
            fields.setdefault('uid', uid)
        else:
            path = 'users/' + uid + '/' + path
            for name in ('created_at', 'updated_at', 'started_at', 'finished_at'):
                if name in fields:
                    fields[name] = datetime.fromisoformat(fields[name])
        batch.set(db.document(path), fields)
    for variant in ('single', 'locked', 'deleted'):
        other = Owner('parity-' + variant)
        other.row(variant + '0', BASE, deleted=variant == 'deleted', is_locked=variant == 'locked')
        for path, data in other.docs.items():
            batch.set(db.document(path), data)
    for path, data in owner.docs.items():
        batch.set(db.document(path), data)
    batch.commit()
    revisions = {
        doc.id: doc.update_time.strftime('%Y-%m-%dT%H:%M:%S.%fZ')
        for doc in db.collection('users/parity-replay/conversations').stream()
    }
    (out / 'revisions').write_text(json.dumps(revisions))

    def request(variant, suffix='', **query):
        return dict(
            method='GET',
            path='/v1/conversations' + suffix,
            query=query,
            headers={'Authorization': 'Bearer ' + tokens[variant]},
        )

    cases = [request('many')]
    for path in owner.docs:
        if len(path.split('/')) == 4:
            cases.append(request('many', '/' + path.split('/')[-1]))
    cases.extend(
        [
            request('many', '/omi', status_poll=['0', '1']),
            request('many', '/omi', status_poll='0'),
            request('many', '/omi', status_poll='1', include_translations='false'),
            request('many', '/omi', source='friend'),
            request('many', '/discarded', include_discarded='true'),
            request('empty', '/omi'),
            request('many', limit='1', statuses='in_progress', offset='0'),
        ]
    )
    for variant in tokens:
        cases.extend([request(variant), request(variant, '/' + variant + '0', status_poll='1')])
        for path in (
            '/v1/action-items',
            '/v1/action-items/ids',
            '/v1/users/people',
            '/v1/users/daily-summaries',
            '/v2/desktop/prompts',
        ):
            cases.append(dict(request(variant), path=path))
    for status in ConversationStatus:
        cases.append(request('many', statuses=status.value))
    for source in ConversationSource:
        cases.append(request('many', sources=source.value))
    cases.append(request('many', statuses=','.join(['completed'] * 21)))
    cases.append(request('many', sources=','.join(['omi'] * 21), statuses='completed'))
    return cases


def full_cases():
    batch = db.batch()
    tokens = {}
    for variant, count in [('empty', 0), ('single', 1), ('many', 3), ('deleted', 1), ('locked', 1), ('malformed', 1)]:
        uid = 'parity-' + variant
        tokens[variant] = token(uid)
        user = db.collection('users').document(uid)
        batch.set(user, dict(uid=uid, language='en', name='Fixture'))
        for i in range(count):
            stamp = datetime(2026, 1, i + 1, 12, tzinfo=timezone.utc)
            ident = variant + str(i)
            row = dict(
                id=ident,
                created_at=stamp,
                updated_at=stamp,
                deleted=variant == 'deleted',
                is_locked=variant == 'locked',
            )
            docs = {
                'action_items': dict(description='Fixture', completed=False, conversation_id=ident),
                'conversations': dict(started_at=stamp, finished_at=stamp, status='completed'),
                'people': dict(name='Fixture', speech_samples=[]),
                'daily_summaries': dict(date=stamp.date().isoformat(), summary='Fixture'),
                'meetings': dict(title='Fixture', start_time=stamp, calendar_event_id=ident, duration_minutes=30),
                'channel_links': dict(channel='telegram', provider='telegram', external_id=ident, linked_at=stamp),
                'integrations': dict(connected=True),
                'frame_requests': dict(
                    uid=uid,
                    device_id='local',
                    dedupe_key=ident,
                    created_at=stamp,
                    expires_at=stamp + timedelta(minutes=5),
                ),
                'screen_activity': dict(timestamp=stamp.isoformat(), app_name='Fixture'),
                'screen_frames': dict(timestamp=stamp, conversation_id=ident),
                'focus_sessions': dict(
                    status='focused',
                    app_or_site='Fixture',
                    description='Fixture',
                    message='Fixture',
                    duration_seconds=60,
                ),
                'workstreams': dict(title='Fixture'),
                f'workstreams/{variant}0/artifact_refs': dict(
                    workstream_id=variant + '0',
                    logical_key=ident,
                    version=1,
                    kind='note',
                    uri='local:' + ident,
                    content_hash='0' * 64,
                    artifact_id=ident,
                    status='draft',
                    evidence_refs=[],
                    evidence_event_ids=[],
                ),
                f'workstreams/{variant}0/events': dict(
                    workstream_id=variant + '0',
                    event_id=ident,
                    sequence=i + 1,
                    kind='user_note',
                    summary='Fixture',
                    sensitivity='normal',
                    evidence_refs=[],
                ),
                f'workstreams/{variant}0/continuation_checkpoints': dict(
                    workstream_id=variant + '0',
                    checkpoint_id=ident,
                    runtime_id=ident,
                    last_event_sequence=i + 1,
                    context_summary='Fixture',
                    evidence_refs=[],
                ),
            }
            for collection, fields in docs.items():
                data = fields if collection == 'frame_requests' else row | fields
                if collection.startswith('workstreams/'):
                    data = dict(fields)
                    data['updated_at' if collection.endswith('checkpoints') else 'created_at'] = stamp
                if variant == 'malformed':
                    data.update(created_at='invalid', name=123, description=[])
                batch.set(user.collection(collection).document(ident), data)
            batch.set(
                db.collection('import_jobs').document(ident),
                dict(uid=uid, id=ident, status='completed', source_type='limitless', created_at=stamp.isoformat()),
            )
            batch.set(
                db.collection('plugins_data').document(ident),
                dict(
                    row,
                    uid=uid,
                    private=True,
                    approved=False,
                    author='Fixture',
                    name='Fixture',
                    category='other',
                    description='Fixture',
                    image='https://example.test/a',
                    capabilities=['chat'],
                ),
            )
    batch.commit()
    if os.environ["COHORT"] == "4":
        return generated_cases(tokens)
    routes = [
        r
        for r in json.loads((out / 'all').read_text())
        if r['unit'] in ('desktop', 'edge', 'appscatalog', 'updates')
        or (r['auth_activity'] == 'with_activity_hooks' and r['method'] == 'GET' and r['effect'] != 'mutation')
    ]
    if len(routes) != 83 or sum(r['method'] in ('GET', 'HEAD') for r in routes) != 77:
        raise SystemExit('review changed route inventory before running parity')
    routes.extend(r for r in json.loads((out / 'all').read_text()) if r['unit'] == 'searchtools')
    (out / 'manifest').write_text(json.dumps(routes))
    (out / 'units').write_text(','.join(sorted({r['unit'] for r in routes})))
    cases = []
    for route in routes:
        if route['method'] not in ('GET', 'HEAD'):
            continue
        for variant, bearer in tokens.items():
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
                    query = dict(
                        device_model='Omi',
                        firmware_revision='1.0.0',
                        hardware_revision='1.0',
                        manufacturer_name='Fixture',
                        version='1.0.0',
                    )
            cases.append(
                dict(method=route['method'], path=path, query=query, headers={'Authorization': 'Bearer ' + bearer})
            )
    return cases


if os.environ.get('PARITY_MAINTENANCE_NOTICE') == '1':
    flags = firestore.Client(
        project=os.environ['OMI_FLAGS_FIRESTORE_PROJECT'],
        database=os.environ['OMI_FLAGS_FIRESTORE_DATABASE'],
    )
    batch = flags.batch()
    batch.set(flags.collection('omi_flags_meta').document('state'), {'version': 1})
    batch.set(
        flags.collection('omi_flags').document('maintenance_notice'),
        {
            'active': True,
            'rollout_percentage': 100,
            'surfaces': ['backend'],
            'payload': json.dumps(
                {
                    'id': 'parity-maintenance-notice',
                    'title': 'Scheduled parity maintenance',
                    'body': 'Synthetic notice from the parity flag store.',
                    'show_until': (TODAY + timedelta(days=2)).isoformat(),
                }
            ),
        },
    )
    batch.commit()

def write_cases():
    from writes import UNITS

    routes = [
        r for r in json.loads((out / 'all').read_text())
        if (r['unit'] in UNITS or os.environ['COHORT'] == '6')
        and r['mountable_in_mode'] and r['method'] in ('POST','PATCH','PUT','DELETE')
    ]
    (out / 'manifest').write_text(json.dumps(routes))
    (out / 'units').write_text(','.join(sorted({r['unit'] for r in routes})))
    return {uid: token(uid) for uid in ('parity-write','parity-deleting')}


cases = {'1': public_cases, '2': lambda: read_cases() + capture_cases(), '3': full_cases, '4': full_cases, '5': write_cases, '6': write_cases}[os.environ['COHORT']]()
(out / 'cases').write_text(json.dumps(cases))

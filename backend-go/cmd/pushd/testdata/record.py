"""Run from backend-go with scripts/with-redis.sh scripts/with-firestore.sh and PYTHONPATH=.:../backend."""
import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import zlib
from datetime import datetime, timezone, timedelta

from objects import admission, codec, objects, repair, uploaded, pcm_limits, recovery
from parity.port_goldens.app import _Blocked, _hermetic_app, ProviderStub
from parity.port_goldens.snapshot import compact, loopback_emulator_host

HERE = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent
UID = 'uid-test-pushd'


def frame(op, body=''):
    if isinstance(body, dict):
        body = compact(body)
    if isinstance(body, str):
        body = body.encode()
    return struct.pack('<I', op) + body


def cases():
    query = 'uid=' + UID
    for name, suffix in [('rate-low', 'sample_rate=7999'), ('rate-high', 'sample_rate=48001'),
                         ('timeline', 'audio_timeline=1'), ('custody', 'audio_custody=2'),
                         ('bad-int', 'sample_rate=x'), ('bad-close', 'record_close_protocol=x')]:
        yield name, query + '&' + suffix, []
    for n, raw in enumerate(['8000.00','8_000','+8000','8000.1','8e3','0x1f40','8000.', '008000', '8__000',
                             '9223372036854775808', '１２３４５', '%20-0.00%20', '%2B8000', '8000.0_0']):
        yield f'number-{n}', query + '&sample_rate=' + raw, [frame(100), b'x']
    for option in ['audio_timeline=2.0', 'audio_custody=1.0', 'record_close_protocol=3.0']:
        yield option, query + '&' + option, [frame(100), b'x']
    yield 'no-owner', 'sample_rate=8000', []
    yield 'missing-auth', query, [b'x']
    yield 'wrong-auth', query, [b'x']
    yield 'no-buffer-conflict', query + '&audio_timeline=2', [
        frame(101, struct.pack('<d', 12.5) + b'AB' * 800),
        frame(101, struct.pack('<d', 12.55) + b'AB' * 800), b'x']
    yield 'repeated', query + '&sample_rate=1&sample_rate=48000', [frame(100), b'x']
    for i, keys in enumerate([[], [1], {'key': False}, {'key': None}, {'key': 'local'}]):
        yield f'keys-{i}', query, [frame(104, dict(byok_keys=keys)), frame(100), b'x']
    yield 'legacy', query, [frame(104, {'conversation_id': 'c'}), b'x']
    yield 'timeline-custody', query + '&audio_timeline=2&audio_custody=0', []
    yield 'timeline-only', query + '&audio_timeline=2', [b'x']
    yield 'text', query, [b'{}']
    yield 'bad-utf', query, [frame(102, b'\xff')]
    yield 'empty', query, [b'']
    yield 'unknown', query, [frame(999)]
    yield 'prestop', query, [frame(100)]
    yield 'heartbeat', query, [frame(100), frame(100), b'x']
    for op, body in [(101, b'xx'), (102, '['), (102, {'segments': [1]}), (103, b'\xff'),
                     (104, {'language': 9}), (104, {'dispatch_generation': True}),
                     (105, {'segment_ids': [None]}), (105, 'null')]:
        yield f'bad-{op}-{len(frame(op, body))}', query, [frame(op, body)]
    yield 'transcripts', query + '&client_kind=mobile', [
        frame(102, {'segments': []}), frame(103, 'first'),
        frame(102, {'segments': [{'text': 'one'}], 'memory_id': 'other'}),
        frame(102, {'segments': [{'text': 'two'}, {'text': '三'}]}),
        frame(103, 'second'), frame(102, {'segments': [{'text': 'four'}]}), b'x']
    yield 'large-transcript', query, [frame(102, {'segments': [{'i': i} for i in range(257)]}), frame(100, b''), b'x']
    yield 'overflow', query, [frame(102, {'segments': [{'i': i}]}) for i in range(53)] + [b'x']
    yield 'speakers', query, [frame(105, {}), frame(105, {'person_id': 'p', 'conversation_id': 'c',
                                                          'segment_ids': ['s1', 's2']}), b'x']
    yield 'external', query, [frame(104, {'conversation_id': 'c', 'finalization_route': 'external'}), b'x']
    yield 'close', query + '&record_close_protocol=1', [
        frame(104, {'conversation_id': 'c', 'record_close_only': True, 'request_id': 'r',
                    'phase': phase, 'watermark': 1}) for phase in ['prepare', 'abort', 'commit']] + [b'x']
    for v in ['', '&audio_timeline=2&audio_custody=1']:
        yield 'pcm' + v, query + '&sample_rate=8000' + v, [
            frame(101, struct.pack('<d', i) + bytes([i + 1]) * 16000) for i in [0, 0, 1, 2, 3]] + [b'x']


def controls(cid):
    def close(phase, n=0, rid='r', durable=False):
        return frame(104, dict(conversation_id=cid, record_close_only=True, request_id=rid,
                               phase=phase, watermark=n, source_tail_durable=durable))

    prepare = close('prepare')
    abort = close('abort', durable=True)
    commit = close('commit')
    audio = frame(101, struct.pack('<d', 12.5) + b'AB' * 800)
    start = frame(103, cid)
    if 'regional' in cid:
        return [start, audio, b'x']
    return {
        'private-conflict': [start, audio, frame(101, struct.pack('<d', 12.55) + b'xy' * 800)],
        'private-framed-conflict': [start, audio, frame(101, struct.pack('<d', 12.525) + b'xy' * 800)],
        'private-framed-hole': [start, audio, frame(101, struct.pack('<d', 12.57) + b'AB' * 800),
                                frame(101, struct.pack('<d', 12.54) + b'AB' * 1600)],
        'private-arrival': [start, audio, audio, frame(101, struct.pack('<d', 14.5) + b'xy' * 80)],
        'private-framed': [start, audio],
        'private-framed-gap': [start, audio, frame(101, struct.pack('<d', 14.5) + b'xy' * 80)],
        'private-framed-overlap': [start, audio, frame(101, struct.pack('<d', 12.525) + b'AB' * 800)],
        'private-framed-other-rate': [start, audio],
        'private-framed-limit': [start, frame(101, struct.pack('<d', 0.) + b'AB' * 480000),
                                 frame(101, struct.pack('<d', 30.) + b'xy' * 480001)],
        'private-write-error': [start, audio, frame(103, '')],
        'private-tail-error': [start, audio],
        'private-active-switch': [start, audio, frame(103, '')],
        'private-active-external': [start, audio, frame(104, dict(conversation_id=cid, finalization_route='external'))],
        'private-active-held': [start, audio, prepare, frame(103, '')],
        'private-active-blocked': [start, audio, frame(103, '')],
        'private-active-terminal': [start, audio, prepare, close('commit', 1600)],
        'private-zero': [start, frame(101, struct.pack('<d', 12.5))],
        'private-zero-first': [start, frame(101, struct.pack('<d', 12.5)), audio],
        'private-zero-last': [start, audio, frame(101, struct.pack('<d', 12.6))],
        'private-before-id': [audio, start, audio],
        'private-noack': [start, audio],
        'private-standard': [start, audio],
        'private-full': [start, audio],
        'private-reserve': [start, audio],
        'private-gap': [start, audio, frame(101, struct.pack('<d', 14.5) + b'xy' * 80), prepare, close('commit', 1760)],
        'private-overlap': [start, audio, frame(101, struct.pack('<d', 12.55) + b'AB' * 800),
                            prepare, close('commit', 3200)],
        'private-legacy': [start, audio, frame(104, dict(conversation_id=cid, finalization_route='external'))],
        'private-empty': [start, frame(104, dict(conversation_id=cid, finalization_route='external'))],
        'private-gone': [start, prepare],
        'private-rebind': [start, audio, prepare, frame(103, ''), close('commit', 1600)],
        'private-held': [start, audio, prepare, frame(103, '')],
        'private-odd': [start, frame(101, struct.pack('<d', 12.5) + b'x'), prepare, close('abort', 1, durable=True)],
        'private-pcm': [start, audio, audio, prepare, close('commit', 1600), close('commit', 3200)],
        'private-tail': [start, prepare, audio, close('commit', 1600), audio],
        'private-rollback': [start, prepare, audio, close('abort', 1600, durable=True)],
        'negotiated': [prepare, abort, commit],
        'private-prepare': [prepare, prepare, close('prepare', rid='other')],
        'private-commit': [close('commit'), prepare, close('commit', 1), close('commit', rid='other'),
                           commit, abort, commit],
        'private-abort': [prepare, close('abort'), close('abort', durable=1), abort, abort, commit, prepare],
        'private-missing': [prepare],
        'private-bad': [close('prepare', rid='')],
    }[cid] + [b'x']


async def record(app, p, name, query, frames, ref=None):
    from prometheus_client import REGISTRY

    def counters():
        return {
            '/'.join([metric.name, *metric.labels.values()]): metric.value
            for collector in REGISTRY.collect()
            for metric in collector.samples
            if metric.name in ('omi_pusher_http_requests_total', 'pusher_socket_frames_total', 'pusher_socket_closed_total',
                               'omi_pusher_trigger_auth_total', 'pusher_queue_drops_total', 'pusher_queue_dropped_bytes_total',
                               'omi_pusher_storage_pcm_refusals_total', 'omi_pusher_record_barrier_failures_total',
                               'omi_live_audio_unreceipted_sessions_total', 'omi_pusher_record_seal_refused_total',
                               'omi_audio_custody_commits_total', 'omi_audio_custody_failures_total',
                               'omi_audio_custody_would_drop_total', 'omi_journey_accepted_total',
                               'omi_audio_pcm_storage_total', 'omi_audio_pcm_storage_input_bytes_total',
                               'omi_audio_pcm_storage_saved_bytes_total', 'omi_audio_pcm_storage_seconds_count',
                               'omi_audio_pcm_storage_stage_seconds_count', 'omi_audio_timeline_replay_conflicts_total',
                               'omi_journey_terminal_total', 'omi_journey_latency_seconds_count',
                               'omi_journey_failure_reason_total', 'omi_pusher_http_response_seconds_count')
            and metric.labels.get('journey', 'pusher_session') == 'pusher_session'
        }

    before = counters()
    trace = {}
    result = asyncio.Event()
    messages = iter([{'type': 'websocket.connect'}] + [
        {'type': 'websocket.receive', 'bytes': data} for data in frames])

    async def receive():
        msg = next(messages)
        if name == 'text' and 'bytes' in msg:
            msg['text'] = msg.pop('bytes').decode()
        if name == 'prestop' and msg.get('bytes'):
            for event in p.PUSHER_DRAIN._acks.values():
                assert not event.is_set()
            for key in list(p.PUSHER_DRAIN._sockets):
                await p.PUSHER_DRAIN.close_registered(key)
        if name.startswith('private-active-') and msg.get('bytes') == b'x':
            blocked = name in ('private-active-held', 'private-active-blocked')
            await asyncio.sleep(1.25)
            for _ in range(100):
                current = ref.get().to_dict()
                if blocked or current.get('record_audio_closed'):
                    break
                await asyncio.sleep(.05)
            trace['active'] = dict(sealed='record_sealed_at' in current,
                                   tokens=len(current.get('record_upload_sessions', {})))
            assert trace['active'] == dict(sealed=not blocked, tokens=int(blocked)), trace['active']
        if (name == 'legacy' or name.startswith('job-') and name != 'job-external') and msg.get('bytes') == b'x':
            await asyncio.wait_for(result.wait(), 5)
        return msg

    async def send(message):
        if message['type'] == 'websocket.accept':
            trace['accepted'] = True
        elif message['type'] == 'websocket.send':
            result.set()
            data = message['bytes']
            trace.setdefault('replies', []).append([int.from_bytes(data[:4], 'little'), json.loads(data[4:])])
        elif message['type'] == 'websocket.close':
            trace['code'] = message['code'] if trace.get('accepted') else 403

    async def integration(uid, segments, memory_id, **kwargs):
        trace.setdefault('apps', []).append([memory_id or '', segments])

    async def webhook(uid, segments, **kwargs):
        trace.setdefault('hooks', []).append(segments)

    async def learn(**item):
        trace.setdefault('learn', []).append([item['person_id'], item['conversation_id'], item['segment_ids']])

    def audio(kind):
        async def capture(uid, rate, data):
            trace.setdefault('audio', []).append([kind, rate, hashlib.sha256(data).hexdigest()])
        return capture

    p.trigger_realtime_integrations = integration
    p.realtime_transcript_webhook = webhook
    p.run_authorized_person_learning = learn
    p.trigger_realtime_audio_bytes = audio('app')
    p.send_audio_bytes_developer_webhook = audio('webhook')
    secret = b'wrong' if name == 'wrong-auth' else b'local-test'
    await app({'type': 'websocket', 'path': '/v1/trigger/listen', 'query_string': query.encode(),
               'headers': [] if name == 'missing-auth' else [(b'x-pusher-secret', secret)],
               'scheme': 'ws', 'client': ('127.0.0.1', 1234)}, receive, send)
    assert 'code' in trace, trace
    trace['metrics'] = {k: v - before.get(k, 0) for k, v in counters().items() if v != before.get(k, 0)}
    return dict(name=name, query=query, frames=[base64.b64encode(zlib.compress(f)).decode() for f in frames], then=trace)


async def finalization(app, p, db):
    from database.conversation_finalization_schema import FINALIZATION_JOBS_COLLECTION

    for case, fields in {
        'missing': None, 'completed': dict(status='completed'),
        'fenced': dict(status='completed', finalization_outcome='fenced'),
        'dead': dict(status='dead_letter'), 'blocked': dict(status='blocked_byok'),
        'requires': dict(requires_byok=True), 'waiting': dict(finalization_waiting_on_owner=True),
        'leased': dict(status='leased', lease_expires_at=datetime(2100, 1, 1, tzinfo=timezone.utc)),
        'mismatch': dict(conversation_id='older'), 'stale': dict(dispatch_generation=3),
        'stale-v2': dict(dispatch_generation=3), 'other-engine': dict(finalization_engine='go'),
        'invalid-epoch': dict(finalization_engine='python', finalization_owner_epoch=0),
        'explicit': dict(status='completed', finalization_engine='python', finalization_owner_epoch=1),
        'external': {},
    }.items():
        name = 'job-' + case
        ref = db.collection(FINALIZATION_JOBS_COLLECTION).document(name)
        request = dict(conversation_id='c', finalization_job_id=name, dispatch_generation=2)
        if case == 'stale-v2':
            request['finalization_result_protocol'] = 2
        if case == 'external':
            request['finalization_route'] = 'external'
        job = {}
        if fields is not None:
            job = dict(uid='u', conversation_id='c', status='queued', dispatch_generation=2) | fields
            ref.set(job)
        before = ref.get().update_time
        row = await record(app, p, name, 'uid=u', [frame(104, request), b'x'])
        assert ref.get().update_time == before
        if 'lease_expires_at' in job:
            job['lease_expires_at'] = job['lease_expires_at'].isoformat()
        row['job'] = job
        yield row


def tokens():
    from database import notifications as n
    now = datetime(2024, 1, 1, tzinfo=timezone.utc)

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    n.datetime = Frozen
    refused = {}
    collection = n.db.collection('users').document(UID).collection('fcm_tokens')
    for code in ['NOT_FOUND', 'UNREGISTERED', 'INVALID_REGISTRATION_TOKEN']:
        for age in [0, 599, 600, 601, None]:
            token = f'{code}-{age}'
            refused[token] = code
            row = {'token': token}
            if age is not None:
                row['created_at'] = now - timedelta(seconds=age)
            collection.document(token).set(row)
    n.remove_bulk_tokens(refused)
    return sorted(doc.id for doc in collection.stream())


async def projection():
    from database import record_projection_rebuild as jobs
    from database._client import db
    from utils import pusher_audio_projection as audio
    from unittest.mock import patch

    owner = db.collection('users').document('u')
    owner.set({'private_cloud_sync_enabled': True})
    result = {'wakes': [], 'published': {}, 'attempt_ms': int(audio.MARKER_ATTEMPT_SECONDS * 1000)}
    assert await audio.PusherAudioProjection('u').defer_rebuild('marker')
    result['marker'] = db.collection(jobs.COLLECTION).document(jobs.marker_id('u', 'marker')).get().to_dict()
    assert isinstance(result['marker'].pop('requested_at'), datetime)
    state = audio.PusherAudioProjection('u')
    state.has_uploaded_paths = True

    def refresh(cid, *, force):
        assert force
        if cid == 'pending':
            return None
        file = {'uid': 'u', 'conversation_id': cid, 'id': 'part', 'duration': 1.0, 'chunk_timestamps': [1.0]}
        return jobs.apply_projection('u', cid, {'audio_files': [file]}, expected_audio_files=[])

    def wake(uid, cid):
        result['wakes'].append(f'{uid}/{cid}')

    # Replace object discovery and the downstream task, keeping the projection
    # transaction and the close-time decision to request a retry.
    with patch.object(audio, 'enabled', return_value=True), patch.object(state, 'refresh', refresh), patch.object(
        audio, 'schedule_person_voice_learning_retry', wake
    ):
        for cid in ['pending', 'refused', 'ready', 'later']:
            ref = owner.collection('conversations').document(cid)
            ref.set({'private_cloud_sync_enabled': cid != 'refused', 'audio_files': []})
            assert await state.finish_pending(cid, set(), set())
            result['published'][cid] = ref.get().to_dict()['audio_files']
    return result


async def private(app, p, owner, cid, suffix, bucket):
    from database import record_projection_rebuild as jobs
    from unittest.mock import patch
    from utils.other import storage
    from utils.pusher_playback_coordinator import coordinator
    from types import SimpleNamespace
    import uuid

    ref = owner.collection('conversations').document(cid)
    if cid != 'private-missing':
        ref.set({'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True})
    if cid == 'private-gone':
        ref.delete()
    # Fix only the socket root. Producer tokens are still minted by the barrier.
    root = SimpleNamespace(uuid4=lambda: uuid.UUID(int=1))
    admission = p.StoragePcmBudget(27 << 20)
    if cid in ('private-full', 'private-reserve'):
        assert admission.admit(admission.limit if cid == 'private-full' else admission.live_limit, tail=True)
    used = admission.used
    with patch.object(p, 'storage_pcm_budget', admission), patch.object(p, 'uuid', root), patch.object(storage, 'get_private_cloud_sync_bucket', return_value=bucket), \
            patch.object(p, 'upload_audio_chunks_batch', return_value=['test']), \
            patch.object(coordinator(), 'submit', return_value=False):
        percent = '100' if cid.startswith('private-framed') or cid == 'private-arrival' else '0'
        compression = cid != 'private-framed-limit'
        regional = 'regional' in cid
        ramp = '0' if cid.endswith('-zero') else '100'
        with patch.dict(os.environ, AUDIO_CUSTODY_FRAMED_PERCENT=percent,
                        BUCKET_AUDIO_CANONICAL_REGIONAL='regional',
                        AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED=str(regional),
                        AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT=ramp,
                        AUDIO_CUSTODY_PCM_COMPRESSION_ENABLED=str(compression)):
            row = await record(app, p, cid, 'uid=u' + suffix, controls(cid), ref)
        if regional:
            row['regional'] = ramp
            routes = {r.id: r.to_dict() for r in owner.collection('raw_live_routes').stream()
                      if r.get('conversation_id') == cid}
            assert len(routes) == 1, (cid, row)
            route = next(iter(routes.values()))
            assert ('receipt' in route) == (ramp != '0' and not cid.endswith('-error')), route
            row['then']['routes'] = routes
        row['framed'] = percent
        row['compression'] = compression
        if cid.startswith('private-framed'):
            receipts = [msg for op, msg in row['then']['replies'] if op == 203]
            assert len(receipts) == (2 if cid == 'private-framed-limit' else 1), cid
        assert admission.used == used
        row['occupied'] = used
        for _ in range(100):
            data = ref.get().to_dict() or {}
            sessions = list(data.get('record_upload_sessions', {}).values())
            if cid in ('private-prepare', 'private-held', 'private-active-held'):
                if sessions and 'abandoned_at' in sessions[0]:
                    break
            elif cid.endswith('-error') or cid in ('private-missing', 'private-bad', 'private-abort', 'private-gone', 'private-full') or data.get('record_audio_closed'):
                break
            await asyncio.sleep(.05)
        state = {k: data[k] for k in ['record_upload_revision', 'record_audio_closed', 'record_lane_owner'] if k in data}
        state.update(sealed='record_sealed_at' in data, admitted='record_admitted_at' in data,
                     sessions=sorted('abandoned_at' in value for value in sessions),
                     debt=jobs.pending('u', cid))
        row['then']['state'] = state
        print(cid, state, flush=True)
        return row


def negotiation():
    from config.pusher_record import close_notify_enabled
    from config.audio_custody import framed_pack
    from config.audio_outbox import enabled
    from unittest.mock import patch

    name = 'PUSHER_RECORD_CLOSE_NOTIFY_ENABLED'
    digest = hashlib.sha256(b'u').hexdigest().upper()
    rows = []
    for flags in [{}, {name: 'true'}, {name: 'on'}, {name: ' YES '}, {name: 'no'},
                  {name: '1', 'AUDIO_DURABLE_OUTBOX_ENABLED': 'FALSE'},
                  {name: 'true', name + '_SERVE_PERCENT': '0', name + '_SERVE_UID_SHA256S': 'x, ' + digest},
                  *[{name: '1', name + '_SERVE_PERCENT': v} for v in ('0', '50.5', '101', 'NaN', '', 'bad')]]:
        flags['AUDIO_CUSTODY_FRAMED_PERCENT'] = ['0', '10.5', '50', '101', 'NaN', 'bad', '100'][len(rows) % 7]
        with patch.dict(os.environ, flags, clear=True):
            rows.append(dict(env=flags, framed={uid: framed_pack(uid) for uid in ['', 'u', 'v', 'w', 'x', 'y', 'z']}, users={uid: close_notify_enabled(uid) and enabled()
                                               for uid in ['u', 'v', 'w', 'x', 'y', 'z']}))
    return rows


async def main():
    loopback_emulator_host()
    stub, blocked = ProviderStub([]), _Blocked()
    try:
        _hermetic_app('demo-pushd-frames', stub, blocked, 'pushd', {'PUSHER_SHARED_SECRET': 'local-test', 'PUSHER_SHARED_SECRET_REQUIRED': 'true', 'PUSHER_RECORD_CLOSE_NOTIFY_ENABLED': 'true'})
        from routers import pusher as p
        from fastapi import FastAPI
        from database import redis_db, apps
        from models.users import WebhookType
        import redis
        host, port = os.environ['REDIS_TEST_ADDR'].split(':')
        assert host == '127.0.0.1'
        redis_db.r = redis.Redis(host=host, port=int(port), password=os.environ['REDIS_TEST_PASSWORD'])
        from learning import learning
        (HERE / "recovery.json").write_text(recovery(apps.db))
        (HERE / 'codec.json').write_bytes(b'[\n' + b',\n'.join(map(compact, codec())) + b'\n]\n')
        (HERE / 'admission.json').write_bytes(compact(await admission()) + b'\n')
        (HERE / 'learning.json').write_bytes(b'[\n' + b',\n'.join(map(compact, await learning())) + b'\n]\n')
        from delivery import developer, applications, settings, cadence
        (HERE / "settings.json").write_bytes(b"[\n" + b",\n".join(map(compact, settings(redis_db, apps))) + b"\n]\n")
        (HERE / 'developer.json').write_bytes(json.dumps(await developer(redis_db), ensure_ascii=False, indent=2).encode() + b'\n')
        (HERE / 'apps.json').write_bytes(b'[\n' + b',\n'.join(map(compact, await applications(redis_db, apps))) + b'\n]\n')
        redis_db.enable_user_webhook_db(UID, WebhookType.audio_bytes)
        redis_db.set_user_webhook_db(UID, WebhookType.audio_bytes, 'http://127.0.0.1:9/hook,1')
        redis_db.r.sadd(f'users:{UID}:enabled_plugins', 'audio')
        apps.db.collection(apps.apps_collection).document('audio').set(
            {'id': 'audio', 'external_integration': {'triggers_on': 'audio_bytes'}}
        )
        apps.db.collection('users').document(UID).set({'private_cloud_sync_enabled': False})
        assert p.is_audio_bytes_app_enabled(UID) and p.get_audio_bytes_webhook_seconds(UID) == 1
        from utils.observability.pusher_http import PusherHTTPMetricsMiddleware
        app = FastAPI()
        app.add_middleware(PusherHTTPMetricsMiddleware)
        app.include_router(p.router)
        (HERE / "cadence.json").write_bytes(compact(await cadence(app, p, record, frame, UID)) + b"\n")
        rows = [await record(app, p, *case) for case in cases()]
        suffix = '&audio_timeline=2&audio_custody=1&record_close_protocol=3'
        rows.append(await record(app, p, 'negotiated', 'uid=' + UID + suffix, controls('negotiated')))
        owner = apps.db.collection('users').document('u')
        owner.set({'private_cloud_sync_enabled': False})
        rows.extend([row async for row in finalization(app, p, apps.db)])
        owner.set({'private_cloud_sync_enabled': True})
        repairs = {}
        for cid in ['private-regional', 'private-framed-regional', 'private-regional-zero',
                    'private-regional-standard', 'private-regional-error', 'private-prepare', 'private-commit', 'private-abort', 'private-missing', 'private-bad',
                    'private-pcm', 'private-tail', 'private-rollback', 'private-rebind', 'private-held',
                    'private-legacy', 'private-empty', 'private-gone', 'private-odd', 'private-full',
                    'private-zero', 'private-zero-first', 'private-zero-last', 'private-before-id', 'private-noack',
                    'private-standard', 'private-active-switch', 'private-active-held', 'private-active-external', 'private-active-blocked',
                    'private-active-terminal', 'private-reserve', 'private-gap', 'private-overlap', 'private-write-error', 'private-tail-error',
                    'private-conflict', 'private-framed-conflict', 'private-framed-hole', 'private-arrival', 'private-framed', 'private-framed-gap', 'private-framed-overlap',
                    'private-framed-other-rate', 'private-framed-limit']:
            with objects(reject=cid.endswith('-error')) as (bucket, saved):
                opts = suffix
                if cid in ('private-legacy', 'private-empty', 'private-active-switch', 'private-active-external'):
                    opts = suffix.split('&record')[0]
                if cid == 'private-arrival':
                    opts = '&audio_custody=1&sample_rate=16000'
                if cid == 'private-framed-other-rate':
                    opts += '&sample_rate=8000'
                elif cid.startswith('private-framed'):
                    opts += '&sample_rate=16000'
                if cid == 'private-noack':
                    opts = '&audio_timeline=2'
                level = 'standard' if cid.endswith('-standard') else 'enhanced'
                owner.update({'data_protection_level': level})
                row = await private(app, p, owner, cid, opts, bucket)
                row['then']['objects'] = uploaded(saved)
                row['encrypted'] = level == 'enhanced'
                if cid in ('private-empty', 'private-framed-gap', 'private-framed-regional'):
                    repairs[cid] = repair(owner, cid, bucket)
                rows.append(row)
        (HERE / 'repair.json').write_bytes(compact(repairs) + b'\n')
        (HERE / 'negotiation.json').write_bytes(b'[\n' + b',\n'.join(map(compact, negotiation())) + b'\n]\n')
        (HERE / 'pcm.json').write_bytes(b'[\n' + b',\n'.join(map(compact, pcm_limits())) + b'\n]\n')
        proj, kept = await projection(), tokens()
        assert not blocked.attempts, blocked.attempts
        (HERE / 'frames.json').write_bytes(b'[\n' + b',\n'.join(map(compact, rows)) + b'\n]\n')
        (HERE / 'projection.json').write_bytes(compact(proj) + b'\n')
        (HERE / 'tokens.json').write_bytes(compact(kept) + b'\n')
    finally:
        stub.close()


asyncio.run(main())

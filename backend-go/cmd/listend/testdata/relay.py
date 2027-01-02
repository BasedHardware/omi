"""Record Python directly, then replay through the default listen relay."""
import asyncio
import hashlib
import json
import os
import re
import socket
import sys
from datetime import datetime
from unittest.mock import patch

os.environ.update(HOSTED_PUSHER_API_URL='', SUBSCRIPTION_LAUNCH_DATE='2020-01-01',
                  STT_SERVICE_MODELS='soniox', SONIOX_API_KEY='unused', LIVE_CAPTURE_WINDOW_MERGE_UNION='true',
                  END_CHECKPOINT_ENABLED='true')
from admission import (changed_documents, Emulator, loopback_emulator_host, app, cid, compact, here, project, transcribe,
                       uvicorn, mobile, web, LISTEN_DRAIN)
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from websockets.exceptions import ConnectionClosed
from websockets.legacy.client import connect as dial
from websockets.legacy.server import serve
from database import conversations, redis_db
from utils.encryption import decrypt
from utils.stt import soniox
from parity.port_goldens.app import _Cost, _count_query_shape
from testing.firestore_operation_meter import install_firestore_meter, measure, suspend_meter

end_id = '123e4567-e89b-42d3-a456-426614174000'
pcm = b'\x10\x00' * 16000
url_path = ('?language=en&source=phone&sample_rate=16000&codec=pcm16&include_speech_profile=false'
            '&client_conversation_id=' + cid)


def seed(uid):
    Emulator(loopback_emulator_host(), project).seed({
        'users/' + uid: {'fields': {
            'uid': {'stringValue': uid}, 'data_protection_level': {'stringValue': 'enhanced'},
            'private_cloud_sync_enabled': {'booleanValue': False},
            'subscription': {'mapValue': {'fields': {
                'plan': {'stringValue': 'unlimited_v2'}, 'status': {'stringValue': 'active'},
                'current_period_end': {'integerValue': '2000000000'}}}},
            'transcription_preferences': {'mapValue': {'fields': {'single_language_mode': {'booleanValue': True}}}},
        }},
    })


def snapshot(db, uid):
    root = db.document('users/' + uid)
    data = root.collection('conversations').document(cid).get().to_dict()
    for key in ['transcript_segments', 'user_corrections']:
        data[key] = conversations._reveal_json_value(data[key], uid, True)
    data['home_display'] = json.loads(decrypt(data['home_display'], uid))
    session = root.collection('recording_sessions').document(cid).get().to_dict()
    links = {doc.id: doc.to_dict() for doc in root.collection('episode_links').stream()}
    recovery = root.collection('conversation_recovery_state').document('stale_in_progress').get().to_dict()
    quiet_id = 'quiet-' + hashlib.sha256((uid + '\0' + cid).encode()).hexdigest()
    quiet = db.collection('conversation_finalization_jobs').document(quiet_id).get().to_dict()
    return dict(conversation=data, session=session, links=links, quiet=quiet, recovery=recovery)


async def side_effects(uid, before, after):
    # The decrypted session documents are checked by snapshot. Cover the
    # remaining writes, including unexpected documents, with the emulator dump.
    extra = {}
    for path, doc in changed_documents(before, after).items():
        assert doc is not None
        fields = doc['fields']
        if path.startswith('batch_pipeline_privacy/'):
            assert re.fullmatch('[a-f0-9]{32}', fields['memo_token']['stringValue'])
            fields['memo_token']['stringValue'] = 'token'
            assert 'privacy' not in extra
            extra['privacy'] = fields
            continue
        if path.startswith('conversation_finalization_jobs/quiet-'):
            assert fields['uid']['stringValue'] == uid
            assert path.endswith(hashlib.sha256((uid + '\0' + cid).encode()).hexdigest())
            continue
        assert path.startswith('users/' + uid + '/'), path
        _, _, collection, key = path.split('/')
        if collection in ('conversations', 'recording_sessions'):
            assert key == cid
            continue
        if collection == 'episode_links':
            assert key in (cid, 'home_feed_control')
            continue
        if collection == 'conversation_recovery_state':
            assert key == 'stale_in_progress'
            continue
        if collection == 'hourly_usage':
            stamp = datetime.strptime(key, '%Y-%m-%d-%H')
            assert fields.pop('id')['stringValue'] == key
            for part in ('year', 'month', 'day', 'hour'):
                assert int(fields.pop(part)['integerValue']) == getattr(stamp, part)
        elif collection == 'monthly_usage_totals':
            days = fields['days']['mapValue']['fields']
            day, = days
            days['day'] = days.pop(day)
        elif collection == 'sync_content_ledger':
            assert re.fullmatch('live-usage-[a-f0-9]{32}-1', key)
        for value in fields.values():
            if 'timestampValue' in value:
                value['timestampValue'] = 'time'
        assert collection not in extra
        extra[collection] = fields
    redis = await redis_db.get_async_redis_client()
    keys = {}
    async for key in redis.scan_iter(match='*' + uid + '*'):
        value = await redis.get(key)
        if key.endswith(':generation'):
            assert re.fullmatch('[a-f0-9]{32}', value)
            value = 'generation'
        elif key.startswith('end_checkpoint:'):
            value = json.loads(value)
        keys[key.replace(uid, 'owner')] = value
    return dict(documents=extra, redis=keys)


async def record(db, url, uid, mode, controls):
    receipt_id = '2' + end_id[1:] if mode == 'resume' else end_id
    if mode != 'resume':
        seed(uid)
    emulator = Emulator(loopback_emulator_host(), project)
    before = emulator.dump()
    frames, legs = [], []
    done, audio = asyncio.Event(), asyncio.Event()
    retired = asyncio.Event()
    tokens = [dict(text='Test', start_ms=10, end_ms=180, is_final=True, speaker='1'),
              dict(text='<end>', is_final=True)]

    async def provider(peer):
        wire = []
        legs.append(wire)
        async for frame in peer:
            if isinstance(frame, bytes):
                assert frame == pcm
                wire.append('pcm')
                audio.set()
                if mode == 'provider' and len(legs) == 1:
                    await peer.close(code=1011)
                    retired.set()
                    return
                await peer.send(json.dumps(dict(tokens=tokens)))
            elif not frame:
                wire.append('')
                await peer.send('{"finished":true}')
                return
            else:
                wire.append(json.loads(frame))
                if 'finalize' in frame:
                    await peer.send('{"tokens":[{"text":"<fin>","is_final":true}]}')

    run = transcribe.run_listen_session

    async def observe(request):
        try:
            assert not request.listen_edge
            return await run(request)
        finally:
            done.set()

    async with serve(provider, '127.0.0.1', 0) as stub:
        async def connect(*args, **kwargs):
            return await dial('ws://127.0.0.1:' + str(stub.sockets[0].getsockname()[1]))

        with patch.object(soniox, 'connect_soniox', connect), patch.object(transcribe, 'run_listen_session', observe):
            token = os.environ['ADMIN_KEY'] + uid
            browser = web in url
            headers = {} if browser else {'Authorization': 'Bearer ' + token}
            async with dial(url, extra_headers=headers, compression=None, max_queue=1, close_timeout=1) as ws:
                if browser:
                    await ws.send(json.dumps(dict(type='auth', token=token)))
                if mode == 'slow':
                    await asyncio.sleep(.5)
                retry = mode == 'normal'
                while True:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), 8)
                    except ConnectionClosed:
                        break
                    assert isinstance(raw, str)
                    frames.append(raw if raw == 'ping' else json.loads(raw))
                    if '"status":"ready"' in raw:
                        for message in controls:
                            await ws.send(message)
                        if mode in ('oversize', 'single'):
                            try:
                                await ws.send(bytes((16 << 20) + 1) if mode == 'single' else [bytes(16 << 20), bytes(1)])
                            except ConnectionClosed as exc:
                                assert exc.code == 1009
                                break
                            continue
                        await ws.send(pcm)
                        await asyncio.wait_for(audio.wait(), 4)
                        if mode == 'provider':
                            await asyncio.wait_for(retired.wait(), 4)
                            await ws.send(pcm)
                    if 'Test' in raw:
                        await ws.send(json.dumps(dict(type='end_checkpoint', version=1, end_id=receipt_id)))
                    if 'end_checkpoint_ack' in raw:
                        if retry:
                            retry = False
                            await ws.send(json.dumps(dict(type='end_checkpoint', version=1, end_id=receipt_id)))
                        elif mode == 'shutdown':
                            await LISTEN_DRAIN._close_all(0)
                        else:
                            await ws.close(code=4000 if mode == 'reconnect' else 1000, reason='done')
                await asyncio.wait_for(done.wait(), 10)
    with suspend_meter():
        end = snapshot(db, uid)
        end.update(await side_effects(uid, before, emulator.dump()))
    # websockets validates HTTP 101 and Sec-WebSocket-Accept on connect.
    headers = {k.lower(): v.lower() for k, v in ws.response_headers.raw_items()
               if k.lower() in ('upgrade', 'connection', 'sec-websocket-protocol', 'sec-websocket-extensions')}
    return dict(headers=headers, frames=frames, legs=legs, end=end, close=[ws.close_code, ws.close_reason])


def normalize(trace, uid):
    end = trace['end']
    words = end['conversation']['transcript_segments']
    if words:
        events = [frame for frame in trace['frames'] if isinstance(frame, list)]
        sent = events[-1]
        assert len(sent) == len(words)
        origin = end['conversation']['started_at'].timestamp()
        scopes = [segment['speaker_id_scope'] for segment in words]
        assert end['conversation']['recording_speaker_scopes'] == sorted(scopes)
        for i, (segment, line) in enumerate(zip(words, sent)):
            assert all(segment[key] == value for key, value in line.items())
            assert len(segment['id']) == 36 and len(scopes[i]) == 34
            for side in ('start', 'end'):
                capture = 'audio_capture_' + side
                absolute = origin + segment[side]
                if i == (0 if side == 'start' else len(words)-1):
                    assert abs(absolute - end['conversation']['recorded_' + side].timestamp()) < .000002
                assert abs(absolute - segment[capture] - 1) < .000002
                segment[capture] = round(segment[capture] - origin - line['start'], 5)
            for item in [line, segment]:
                item['id'] = 'word' + (str(i) if i else '')
                item['end'] = round(item['end'] - item['start'], 5)
                item['start'] = 0
        for i, scope in enumerate(scopes):
            trace = replace(trace, scope, 'scope' + (str(i) if i else ''))
        trace['end']['conversation']['recording_speaker_scopes'].sort()
    end = trace['end']
    doc, session, quiet = end['conversation'], end['session'], end['quiet']
    assert session['uid'] == quiet['uid'] == uid
    assert (session['lease_expires_at'] - session['updated_at']).total_seconds() == 300
    assert quiet['due_at'] == quiet['reconcile_after_at']
    assert (quiet['due_at'] - doc['started_at']).total_seconds() == quiet['quiet_timeout_seconds']
    assert doc['home_sort_at'] == doc['home_started_at'] == doc['started_at']
    if doc['transcript_segments']:
        assert doc['last_activity_at'] == doc['last_speech_at'] == doc['recorded_end']
    else:
        assert doc['recorded_start'] == doc['recorded_end'] == doc['started_at']
    for field in ['home_source_version', 'home_display_version']:
        assert len(doc[field]) == 32
        doc[field] = 'version'
    end['links']['home_feed_control']['generation'] = 'generation'
    if 'owner_recognition_diagnostics' in doc:
        for diag in doc['owner_recognition_diagnostics']['live']:
            assert len(diag['socket']) == 36
            diag['socket'] = 'socket'
    for row in (session, doc, quiet, end['recovery'] or {}):
        for key, value in row.items():
            if isinstance(value, datetime):
                row[key] = 'time'
    return replace(trace, uid, 'owner')


def replace(data, old, new):
    if isinstance(data, list):
        return [replace(v, old, new) for v in data]
    if isinstance(data, dict):
        return {k: replace(v, old, new) for k, v in data.items()}
    return new if data == old else data


async def main():
    db = firestore.Client(project=project, credentials=AnonymousCredentials())
    direct = sys.argv[2] == '--record'
    if direct:
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        origin = 'ws://127.0.0.1:' + str(sock.getsockname()[1])
    else:
        sock = socket.socket(fileno=3)
        origin = sys.argv[2]
    assert re.fullmatch(r'ws://127[.]0[.]0[.]1:[0-9]+', origin)
    server = uvicorn.Server(uvicorn.Config(app, lifespan='off', log_level='error', proxy_headers=False))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        while not server.started:
            if task.done():
                await task
                raise RuntimeError('server exited')
            await asyncio.sleep(.01)
        controls = ['{', '[]', 'null', '{}', '{"type":"client_state"}']
        for version, identifier in [('1', end_id), (False, end_id), (2, end_id), (1, None),
                                    (1, end_id.replace('42d3', '12d3')), (1, end_id.replace('a456', '1456')),
                                    (1, end_id.replace('-', '')), (1, end_id.replace('123', 'zzz'))]:
            controls.append(json.dumps(dict(type='end_checkpoint', version=version, end_id=identifier)))
        meter = _Cost()
        install_firestore_meter()
        _count_query_shape(meter)
        rows = {}
        for mode in ('normal', 'reconnect', 'resume', 'slow', 'provider', 'single', 'oversize', 'shutdown'):
            uid = 'uid-test-' + project + '-' + ('reconnect' if mode == 'resume' else mode)
            path = (web if mode in ('reconnect', 'resume', 'slow') else mobile) + url_path
            messages = controls if mode == 'normal' else []
            meter.counts.clear()
            with measure(meter):
                trace = await asyncio.wait_for(record(db, origin + path, uid, mode, messages), 22)
            print(mode, meter.summary(), flush=True)
            trace['cost'] = meter.summary()
            if mode == 'reconnect':
                prior = trace['end']['conversation']['started_at']
            if mode == 'resume':
                assert trace['end']['conversation']['started_at'] == prior
            rows[mode] = dict(path=path, controls=messages, **normalize(trace, uid))
        common = {}
        for name in ('end', 'conversation'):
            items = [r['end'] if name == 'end' else r['end']['conversation'] for r in rows.values()]
            for key, value in list(items[0].items()):
                if key != 'conversation' and all(key in item and compact(item[key]) == compact(value) for item in items):
                    common.setdefault(name, {})[key] = value
                    for item in items:
                        del item[key]
        rows['common'] = common
        path = here / 'relay.json'
        if direct:
            path.write_bytes(compact(rows) + b'\n')
        else:
            expected = json.loads(path.read_bytes())
            assert rows.keys() == expected.keys()
            # A single large write stalls uvicorn shutdown on direct TCP.
            # The baseline relay closes as soon as it reads the frame header.
            # Pin both traces, including the direct-only provider controls.
            for name, row in rows.items():
                want = expected[name]
                assert row.keys() == want.keys()
                if name == 'single':
                    wire, = row['legs']
                    assert len(wire) == 1
                    assert compact(want['legs']) == compact([wire + [{'type': 'keepalive'}, {'type': 'finalize'}]])
                    # Direct teardown makes its last read or not, depending on timing.
                    assert want['cost']['firestore_reads'] - row['cost']['firestore_reads'] in (2, 3)
                    assert compact(row['cost']) == compact(dict(want['cost'], firestore_reads=37))
                for key, value in row.items():
                    if name == 'single' and key in ('legs', 'cost'):
                        continue
                    assert compact(value) == compact(want[key]), (name, key, value)
    finally:
        server.should_exit = True
        await task
        await (await redis_db.get_async_redis_client()).aclose()


asyncio.run(main())

"""Drive the complete browser session against loopback providers, Redis and Firestore."""
import asyncio
import hashlib
import json
import os
import socket
from datetime import datetime, timezone
from unittest.mock import patch

os.environ.update(HOSTED_PUSHER_API_URL='', SUBSCRIPTION_LAUNCH_DATE='2020-01-01')
from sessions import (Emulator, loopback_emulator_host, app, cid, compact, here, project, transcribe,
                      uvicorn, web, websockets, AnonymousCredentials, firestore, conversations,
                      redis_db, soniox, end_id, checkpoint, controls)
from utils.encryption import decrypt
from utils.stt import streaming
from utils.listen_session_bootstrap import load_listen_connect_base

pcm = b'\x10\x00' * 16000
url_path = (web + '?language=en&source=phone&sample_rate=16000&codec=pcm16&include_speech_profile=false'
            '&client_conversation_id=' + cid)


def seed(uid, cloud=False):
    Emulator(loopback_emulator_host(), project).seed({
        'users/' + uid: {'fields': {
            'uid': {'stringValue': uid}, 'data_protection_level': {'stringValue': 'enhanced'},
            'private_cloud_sync_enabled': {'booleanValue': cloud},
            'subscription': {'mapValue': {'fields': {
                'plan': {'stringValue': 'unlimited_v2'}, 'status': {'stringValue': 'active'},
                'current_period_end': {'integerValue': '2000000000'}}}},
            'transcription_preferences': {'mapValue': {'fields': {'single_language_mode': {'booleanValue': True}}}},
        }},
    })


async def snapshot(db, uid, receipt_id, cid=cid, rid=cid):
    root = db.document('users/' + uid)
    data = root.collection('conversations').document(cid).get().to_dict()
    for key in ['transcript_segments', 'user_corrections']:
        data[key] = conversations._reveal_json_value(data[key], uid, True)
    data['home_display'] = json.loads(decrypt(data['home_display'], uid))
    session = root.collection('recording_sessions').document(rid).get().to_dict()
    links = {doc.id: doc.to_dict() for doc in root.collection('episode_links').stream()}
    recovery = root.collection('conversation_recovery_state').document('stale_in_progress').get().to_dict()
    quiet_id = 'quiet-' + hashlib.sha256((uid + '\0' + cid).encode()).hexdigest()
    quiet = db.collection('conversation_finalization_jobs').document(quiet_id).get().to_dict()
    redis = await redis_db.get_async_redis_client()
    pointer = await redis.get(f'users:{uid}:in_progress_memory_id')
    receipt = await redis.get(f'end_checkpoint:{uid}:{receipt_id}')
    return dict(conversation=data, session=session, links=links, quiet=quiet, recovery=recovery,
                pointer=pointer, receipt=json.loads(receipt) if receipt else None)


async def record(db, url, i, control, mode, *, cloud=False, platform=None, prelude=(), device=None, vocabulary=None, after_text=False):
    uid = f'uid-test-live-{i}'
    receipt_id = end_id
    next_id = '223e4567-e89b-42d3-a456-426614174000'
    rollover = mode in ('rollover', 'continue')
    if mode == 'resume':
        receipt_id = next_id
    else:
        seed(uid, cloud)
    if mode == 'custom':
        db.document('users/' + uid).update({'transcription_preferences.uses_custom_stt': True})
    if vocabulary is not None:
        db.document('users/' + uid).update({'transcription_preferences.vocabulary': vocabulary})
    end_frame = checkpoint.replace(end_id, receipt_id)
    if mode in ('basic', 'plus'):
        user = db.document('users/' + uid)
        user.update({'subscription.plan': mode})
        now = datetime.now(timezone.utc)
        key = now.strftime('%Y-%m-01-00')
        user.collection('hourly_usage').document(key).set(dict(
            id=key, year=now.year, month=now.month, transcription_seconds=18000 if mode == 'basic' else 90000))
        base = await load_listen_connect_base(uid, source='phone', use_custom_stt=False)
        assert not base.user_has_credits
    frames, legs, closed = [], [], []
    done, audio, changed, retired = (asyncio.Event() for _ in range(4))
    delivered = asyncio.Event()
    tokens = [] if mode in ('silence', 'idle', 'rollover') else [
        dict(text='Test', start_ms=10, end_ms=180, is_final=True, speaker='1'),
        dict(text='<end>', is_final=True)]
    if mode in ('continue', 'multiple'):
        tokens[0].update(start_ms=1010, end_ms=1180)
    reply = json.dumps(dict(tokens=tokens))
    if mode in ('switch','velma'):
        reply = json.dumps(dict(type='utterance', utterance=dict(
            text='Test', start_ms=10, duration_ms=170, speaker=2, language='en')))
    error = {'switch': 429, 'failure': 429, 'retry': 500}.get(mode)

    async def provider(peer):
        nonlocal reply
        wire = []
        legs.append(dict(path=peer.path, wire=wire))
        first = len(legs) == 1
        if not first and mode in ('recover', 'dropped'):
            retired.set()
        if peer.path.startswith('/v3/stream?'):
            if mode != 'dropped':
                reply = json.dumps(dict(text='Test', start=.01, end=.18, speaker='SPEAKER_01',
                                        is_user=False, person_id=None))
            await peer.send('{"type":"ready"}')
            wire.append('ready')
        async for frame in peer:
            if isinstance(frame, bytes):
                assert frame == pcm
                wire.append('pcm')
                if first and after_text and wire.count('pcm') == 1:
                    if mode == 'recover':
                        first_message = dict(type='utterance', utterance=dict(
                            text='First', start_ms=10, duration_ms=170, speaker=2, language='en'))
                    else:
                        first_message = dict(tokens=[dict(tokens[0], text='First', start_ms=10, end_ms=180), tokens[1]])
                    legs[0]['prefix'] = json.dumps(first_message)
                    await peer.send(legs[0]['prefix'])
                    audio.set()
                    await asyncio.wait_for(delivered.wait(), 4)
                    await asyncio.sleep(1)
                    if mode == 'multiple':
                        retired.set()
                        continue
                if first and mode == 'dropped':
                    legs[0]['close'] = 1011
                    audio.set()
                    await peer.close(code=1011)
                    return
                if mode == 'deletion':
                    Emulator(loopback_emulator_host(), project).seed({
                        'account_deletions/' + uid: {'fields': {'wipe_status': {'stringValue': 'pending_deletion'}}}})
                    changed.set()
                elif first and mode == 'reopen' or rollover and wire.count('pcm') == 1:
                    await peer.send('{"tokens":[]}')
                elif first and mode == 'recover':
                    await peer.send('{"type":"error","error":"Internal server error"}')
                elif first and error:
                    await peer.send(json.dumps(dict(error_code=error)))
                else:
                    await peer.send(reply)
                audio.set()
            elif peer.path.startswith('/v3/stream?'):
                wire.append(frame)
                if frame == 'finalize':
                    return
                assert frame == 'flush'
                await peer.send('{"type":"flushed"}')
            elif not frame:
                wire.append('')
                retired.set()
                await peer.send('{"finished":true}' if peer.path == '/' else '{"type":"done"}')
                return
            elif 'finalize' in frame:
                wire.append(json.loads(frame))
                await peer.send('{"tokens":[{"text":"<fin>","is_final":true}]}')
            else:
                wire.append(json.loads(frame))

    run = transcribe.run_listen_session

    async def observe(*args, **kwargs):
        try:
            return await run(*args, **kwargs)
        finally:
            done.set()

    dial = websockets.connect
    async with websockets.serve(provider, '127.0.0.1', 0) as stub:
        origin = 'ws://127.0.0.1:' + str(stub.sockets[0].getsockname()[1])

        async def connect(*args, **kwargs):
            return await dial(origin)

        def redirect(uri, **kwargs):
            if mode in ('parakeet', 'dropped', 'choice'):
                assert uri.startswith(origin + '/v3/stream?')
                return dial(uri, **kwargs)
            assert mode in ('switch', 'velma', 'recover') and uri.startswith('wss://modulate-developer-apis.com/')
            path = uri.split('.com', 1)[1].replace('api_key=unused&', '')
            assert 'api_key' not in path
            return dial(origin + path, **kwargs)

        models = ['soniox']
        settings = {}
        if mode in ('switch', 'velma', 'recover', 'cooldown'):
            models.append('modulate-velma-2')
            if mode != 'switch':
                models.reverse()
            settings.update(MODULATE_API_KEY='unused', STT_SERVICE_MODELS=','.join(models),
                            STT_ROUTING_TARGETS_JSON=json.dumps([
                                dict(id='soniox', family='soniox', cost_per_audio_hour=.0754),
                                dict(id='modulate-velma-2', family='modulate', cost_per_audio_hour=.055)]))
        if mode in ('parakeet', 'dropped', 'choice'):
            models = ['parakeet']
            targets = [dict(id='parakeet', family='parakeet', cost_per_audio_hour=.05)]
            if mode in ('dropped', 'choice'):
                models.append('soniox')
                targets.append(dict(id='soniox', family='soniox', cost_per_audio_hour=.0754))
            if mode == 'choice':
                models.reverse()
                targets.reverse()
            settings.update(STT_STREAMING_PARAKEET_SLOT_ENABLED='true',
                            HOSTED_PARAKEET_API_URL=origin.replace('ws:', 'http:'),
                            STT_SERVICE_MODELS=','.join(models), STT_ROUTING_TARGETS_JSON=json.dumps(targets))
        with (patch.object(soniox, 'connect_soniox', connect), patch.object(transcribe, 'run_listen_session', observe),
              patch('routers.listen.runtime.send_credit_limit_notification') as notify,
              patch.object(transcribe, '_wait_for_account_deletion_recheck', changed.wait),
              patch.object(streaming, 'stt_service_models', models), patch.dict(os.environ, settings),
              patch.object(websockets, 'connect', redirect)):
            token = os.environ['ADMIN_KEY'] + uid
            headers = {}
            if platform:
                headers = {'Authorization': 'Bearer ' + token, 'X-App-Platform': platform, 'X-Device-Id-Hash': 'ABCDe012'}
            async with dial(url, extra_headers=headers) as ws:
                if not platform:
                    message = dict(type='auth', token=token)
                    if device is not None:
                        message.update(device_id_hash=device, platform='android')
                    await ws.send(json.dumps(message))
                while True:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), 15 if mode == 'idle' else 8)
                    except websockets.ConnectionClosed as end:
                        assert after_text or mode in ('failure', 'deletion', 'image', 'idle', 'empty')
                        closed = [end.code, end.reason]
                        break
                    frames.append(raw if raw == 'ping' else json.loads(raw))
                    if '"status":"ready"' in raw:
                        start = await snapshot(db, uid, receipt_id)
                        if mode == 'empty':
                            continue
                        for message in prelude:
                            await ws.send(message)
                        if mode == 'custom':
                            await asyncio.sleep(.3)
                        await ws.send(control)
                        if mode == 'custom':
                            if not json.loads(control).get('segments'):
                                await ws.send(end_frame)
                            continue
                        if mode == 'image':
                            continue
                        await ws.send(pcm)
                        await asyncio.wait_for(audio.wait(), 4)
                        if after_text:
                            continue
                        if mode in ('retry', 'switch', 'reopen', 'recover', 'dropped'):
                            await asyncio.wait_for(retired.wait(), 20 if mode == 'reopen' else 6)
                            await ws.send(pcm)
                        if rollover or not tokens and mode != 'idle':
                            await ws.send(end_frame)
                    if rollover and 'conversation_session' in raw and len(frames) > 7:
                        new = json.loads(raw)
                        if not tokens:
                            await ws.send(end_frame.replace(end_id, next_id))
                    if 'First' in raw and not delivered.is_set():
                        delivered.set()
                        await asyncio.wait_for(retired.wait(), 6)
                        if mode != 'retry':
                            await ws.send(pcm)
                    if 'Test' in raw:
                        await ws.send(end_frame.replace(end_id, next_id) if rollover else end_frame)
                    if 'end_checkpoint_ack' in raw:
                        if rollover and end_id in raw:
                            await ws.send(pcm)
                        else:
                            break
            await asyncio.wait_for(done.wait(), 10)
            if mode == 'plus':
                notify.assert_awaited_once_with(uid)
            else:
                notify.assert_not_awaited()
    if mode == 'custom':
        assert not legs
        reply = None
    if cloud:
        for _ in range(100):
            if not db.document(f'users/{uid}/conversations/{cid}').get().to_dict()['listen_audio_writers']:
                break
            await asyncio.sleep(.05)
    end = await snapshot(db, uid, receipt_id)
    result = dict(start=start, frames=frames, legs=legs, reply=reply, end=end, closed=closed, error=error)
    if rollover:
        result['successor'] = await snapshot(db, uid, next_id, new['conversation_id'], new['recording_session_id'])
    return result


def normalize(trace, uid, reopen=False):
    start = trace['start']
    end = trace['end']
    words = end['conversation']['transcript_segments']
    if words:
        events = [frame for frame in trace['frames'] if isinstance(frame, list)]
        sent = events[-1]
        merged = len(events) == 2 and len(sent) == 1
        if merged:
            first, = events[0]
            assert first['id'] == sent[0]['id'] and first['start'] == sent[0]['start']
            assert first['speaker_id_scope'] == sent[0]['speaker_id_scope']
            first.update(id='word', end=round(first['end'] - first['start'], 5), start=0)
            deletion, = [f for f in trace['frames'] if isinstance(f, dict) and f['type'] == 'segments_deleted']
            removed, = deletion['segment_ids']
            assert len(removed) == 36 and removed != sent[0]['id']
            key = 'live_transcript_replay_receipt'
            receipt = conversations._reveal_json_value(end['conversation'][key], uid, True)
            assert receipt == {'commits': [[removed]]}
            deletion['segment_ids'] = ['removed']
            end['conversation'][key] = replace(receipt, removed, 'removed')
        elif len(events) > 1:
            assert len(events) == 2 and events[0] == sent[:1]
            assert abs(sent[1]['start'] - sent[0]['start'] - 1) < .000002
        assert len(sent) == len(words)
        assert start['conversation']['transcript_segments'] == words[:len(start['conversation']['transcript_segments'])]
        origin = end['conversation']['started_at'].timestamp()
        scopes = [segment['speaker_id_scope'] for segment in words]
        assert end['conversation']['recording_speaker_scopes'] == sorted(scopes)
        for i, (segment, line) in enumerate(zip(words, sent)):
            assert all(segment[key] == value for key, value in line.items())
            assert len(segment['id']) == 36 and len(scopes[i]) == 34
            capture_start = segment.get('audio_capture_start')
            for side in ('start', 'end'):
                capture = 'audio_capture_' + side
                absolute = origin + segment[side]
                if i == (0 if side == 'start' else len(words)-1):
                    assert abs(absolute - end['conversation']['recorded_' + side].timestamp()) < .000002
                if end['conversation']['uses_custom_stt']:
                    assert capture not in segment
                    continue
                if reopen:
                    # The new wire starts one sample-second after the first one.
                    # Capture time includes the 14s idle retirement and the new frame duration.
                    assert 1 <= line['start'] < 3 and 11.95 < segment[capture] - absolute < 14
                    segment[capture] = round(segment[capture] - capture_start, 5)
                else:
                    assert abs(absolute - segment[capture] - 1) < .000002
                    segment[capture] = round(segment[capture] - origin - line['start'], 5)
            for item in [line, segment]:
                item['id'] = 'word' + (str(i) if i else '')
                item['end'] = round(item['end'] - item['start'], 5)
                item['start'] = 0
        if not merged and len(events) > 1:
            events[0][:] = sent[:1]
        start['conversation']['transcript_segments'] = words[:len(start['conversation']['transcript_segments'])]
        for i, scope in enumerate(scopes):
            trace = replace(trace, scope, 'scope' + (str(i) if i else ''))
        trace['end']['conversation']['recording_speaker_scopes'].sort()
    for state in [trace['start'], trace['end']]:
        doc, session, quiet = state['conversation'], state['session'], state['quiet']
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
        state['links']['home_feed_control']['generation'] = 'generation'
        if 'owner_recognition_diagnostics' in doc:
            for diag in doc['owner_recognition_diagnostics']['live']:
                assert len(diag['socket']) == 36
                diag['socket'] = 'socket'
        for row in (session, doc, quiet, state['recovery'] or {}):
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


async def record_sessions(db, url):
    inputs = [('silence' if i % 3 == 1 else 'speech', control) for i, control in enumerate(controls)]
    inputs += [('speech', json.dumps(msg)) for msg in [
        dict(type='client_state', mobile_batch_capability_v1=True),
        dict(type='speaker_assigned', segment_ids=['absent'])]]
    inputs.append(('image', json.dumps(dict(type='image_chunk', index=-1))))
    inputs += [(mode, '{}') for mode in ('basic', 'plus', 'retry', 'deletion', 'failure', 'switch', 'velma', 'recover')]
    inputs.extend([('silence', '{}'), ('resume', '{}')])
    await record_cases(db, url, inputs, 'live.json')


def write_cases(filename, path, cases, examples, states):
    def shared(rows):
        values = {k: v for k, v in rows[0].items() if k != 'conversation' and
                  all(k in row and compact(row[k]) == compact(v) for row in rows[1:])}
        for row in rows:
            for k in values:
                del row[k]
        return values

    common = shared(states)
    fields = shared([state['conversation'] for state in states])
    result = dict(path=path, cases=cases, examples=examples, common=common, fields=fields, states=states)
    (here / filename).write_bytes(compact(result) + b'\n')


async def record_cases(db, url, inputs, filename, languages=None, preludes=None, devices=None, vocabularies=None, timeouts=None, after_text=False, preferences=None):
    cases, examples, states = [], [], []
    for i, (mode, control) in enumerate(inputs):
        print('case', i, mode, flush=True)
        owner = i - 1 if mode == 'resume' else i
        endpoint = url.replace('language=en', 'language=' + languages[i]) if languages else url
        platform, preference = preferences[i] if preferences else (None, '')
        if preference:
            endpoint += '&stt_service=' + preference
        if platform:
            endpoint = endpoint.replace('/web/', '/')
        if mode == 'custom':
            endpoint += '&custom_stt=enabled'
        if timeouts:
            endpoint += '&conversation_timeout=' + str(timeouts[i])
        raw = await record(db, endpoint, owner, control, mode, platform=platform, prelude=preludes[i] if preludes else (),
                           device=devices[i] if devices else None,
                           vocabulary=vocabularies[i] if vocabularies else None, after_text=after_text)
        if mode == 'resume':
            assert raw['start']['conversation']['started_at'] == prior_start
            assert raw['start']['quiet'] == prior_job
        if mode in ('idle', 'reopen'):
            delay = raw['end']['recovery']['not_before'] - raw['start']['conversation']['started_at']
            assert 66 < delay.total_seconds() < 69, delay
        prior_start = raw['end']['conversation']['started_at']
        prior_job = raw['end']['quiet'].copy()
        trace = normalize(raw, f'uid-test-live-{owner}', mode == 'reopen')
        if mode == 'deletion':
            trace['end']['conversation'].pop('owner_recognition_diagnostics', None)
        reason = trace['end']['conversation']['external_data'].pop('conversation_finalization_reason', '')
        for phase in ('start', 'end'):
            if trace[phase] not in states:
                states.append(trace[phase])
            trace[phase] = states.index(trace[phase])
        if trace not in examples:
            examples.append(trace)
        cases.append(dict(mode=mode, control=control, reason=reason, example=examples.index(trace)))
        if languages:
            cases[-1]['language'] = languages[i]
        if devices:
            cases[-1]['device'] = devices[i]
        if preferences:
            cases[-1].update(preference=preference, platform=platform or '')
        if timeouts:
            cases[-1]['timeout'] = str(timeouts[i])
        if vocabularies:
            cases[-1]['vocabulary'] = vocabularies[i]
        if preludes:
            cases[-1]['prelude'] = preludes[i]
    write_cases(filename, url_path, cases, examples, states)


async def main(runner=record_sessions):
    db = firestore.Client(project=project, credentials=AnonymousCredentials())
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    url = 'ws://127.0.0.1:' + str(sock.getsockname()[1]) + url_path
    server = uvicorn.Server(uvicorn.Config(app, lifespan='off', log_level='error', proxy_headers=False))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        while not server.started:
            await asyncio.sleep(.01)
        await runner(db, url)
    finally:
        server.should_exit = True
        await task
        await (await redis_db.get_async_redis_client()).aclose()


if __name__ == "__main__":
    asyncio.run(main())

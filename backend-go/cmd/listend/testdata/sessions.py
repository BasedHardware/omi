"""Record the phone replay seams with a local Soniox transport and real stores."""
import asyncio
import json
import os
import socket
from datetime import datetime, timezone
from unittest.mock import patch

os.environ.update(STT_SERVICE_MODELS='soniox', SONIOX_API_KEY='unused', LIVE_CAPTURE_WINDOW_MERGE_UNION='true')
from admission import Emulator, loopback_emulator_host, ListenSessionRuntime, app, cid, compact, here, project, transcribe, uvicorn, web, websockets
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from database import conversations, live_producer, recording_sessions, redis_db
from models.transcript_segment import TranscriptSegment, transcript_segment_for_client
from utils.audio_timeline import CaptureTimeline, ProviderEpochTranslator
from utils.conversations.end_checkpoint_receipt import key
from utils.stt import soniox
from utils.stt.speaker_identity import ConversationSpeakerIdAllocator, SpeakerProviderEpoch

origin = datetime(2026, 12, 21, tzinfo=timezone.utc)
end_id = '123e4567-e89b-42d3-a456-426614174000'
checkpoint = json.dumps(dict(type='end_checkpoint', version=1, end_id=end_id))
pcm = bytes(32000)
reasons = ['user_stop', 'finish_and_continue', 'meeting_started', 'meeting_ended', 'max_duration_rotation',
           'crash_recovery', 'retry', 'unknown']
controls = [json.dumps(dict(type='finalization_reason', reason=r)) for r in reasons] + [
    '{', '[]', 'null', '{"type":"unknown"}', '{"type":"listen_idle_v1"}', '{"type":"client_state"}',
    '{"type":"capture_evidence_frame"}', '{"type":"end_checkpoint","version":1,"end_id":"invalid"}',
    '{"type":"end_checkpoint","version":2}', '{"type":"suggested_transcript"}',
    '{"type":"start_onboarding"}', '{"type":"skip_question"}', '{"type":"background_socket_health"}',
    '{"type":"local_preview_engine_unavailable"}',
]


class Wire:
    def __init__(self, reply):
        self.reply = reply
        self.audio = asyncio.Event()
        self.final = asyncio.Event()
        self.end = asyncio.Event()
        self.frames = []

    async def send(self, frame):
        if isinstance(frame, bytes):
            assert frame == pcm
            self.audio.set()
            self.frames.append('pcm')
        elif frame:
            self.frames.append(frame)
            self.final.set()
        else:
            self.frames.append('')
            self.end.set()

    async def __aiter__(self):
        await self.audio.wait()
        yield self.reply
        await self.final.wait()
        yield '{"tokens":[{"text":"<fin>","is_final":true}]}'
        await self.end.wait()
        yield '{"finished":true}'

    async def close(self):
        pass


def commit(db, uid, producer, batch):
    timeline = CaptureTimeline(16000)
    timeline.accept(pcm, origin.timestamp() + 1, 1.0)
    translator = ProviderEpochTranslator(timeline, 16000)
    translator.note_accepted(0, 16000)
    mapped = translator.translate(batch)
    SpeakerProviderEpoch('mobile').stamp(mapped, 'soniox')
    raw, = mapped
    ConversationSpeakerIdAllocator().assign(raw)
    proof = raw.pop('_capture_merge_proof')
    raw.pop('_capture_word_ranges')
    raw['audio_capture_start'], raw['audio_capture_end'] = proof.window
    raw['start'] -= origin.timestamp()
    raw['end'] -= origin.timestamp()
    segment = TranscriptSegment(**raw, id='word')
    segment.capture_merge_proof = proof
    fresh = [segment.model_dump()]
    result = conversations.update_conversation_segments(
        uid, cid, fresh, live_segments=fresh, live_producer=producer, firestore_client=db,
        live_capture_proofs={'word': proof}, audio_timeline={'version': 2}, started_at=origin,
        invalidate_client_processing=False,
    )
    return [transcript_segment_for_client(s) for s in result.segments]


def snapshot(db, uid):
    root = db.document('users/' + uid)
    data = root.collection('conversations').document(cid).get().to_dict()
    if 'transcript_segments' in data:
        data['transcript_segments'] = conversations._reveal_json_value(data['transcript_segments'], uid, True)
        data['arrival_at'] = 'arrival'
    if 'home_source_version' in data:
        data['home_source_version'] = 'version'
    session = root.collection('recording_sessions').document('recording').get().to_dict()
    session['uid'] = 'owner'
    session['live_producer_token'] = 'token'
    for field in ['created_at', 'updated_at', 'lease_expires_at']:
        session[field] = (session[field] - origin).total_seconds()
    for field in ['recorded_start', 'recorded_end', 'started_at']:
        if field in data:
            data[field] = data[field].timestamp()
    links = {doc.id: doc.to_dict() for doc in root.collection('episode_links').stream()}
    if links:
        links['home_feed_control']['generation'] = 'generation'
    return dict(session=session, conversation=data, links=links)


async def trace(db, url, i, control, first):
    uid = f'uid-test-session-{i}'
    Emulator(loopback_emulator_host(), project).seed({
        'users/' + uid: {'fields': {
            'uid': {'stringValue': uid}, 'data_protection_level': {'stringValue': 'enhanced'},
            'private_cloud_sync_enabled': {'booleanValue': True},
            'subscription': {'mapValue': {'fields': {'plan': {'stringValue': 'basic'}, 'status': {'stringValue': 'active'}}}},
            'transcription_preferences': {'mapValue': {'fields': {'single_language_mode': {'booleanValue': True}}}},
        }},
        'users/' + uid + '/conversations/' + cid: {'fields': {
            'id': {'stringValue': cid}, 'live_producer_version': {'integerValue': '1'},
            'status': {'stringValue': 'in_progress'}, 'started_at': {'timestampValue': origin.isoformat()},
            'data_protection_level': {'stringValue': 'enhanced'}, 'client_processing': {'booleanValue': True},
        }},
    })
    tokens = [] if i % 3 == 0 else [
        dict(text='Test', start_ms=10, end_ms=180, is_final=True, speaker='1'),
        dict(text='<end>', is_final=True)]
    wire = Wire(json.dumps(dict(tokens=tokens)))
    redis = await redis_db.get_async_redis_client()
    done = asyncio.Event()

    async def session(request):
        host = ListenSessionRuntime(request)
        assert await host._admit() and await host._bootstrap()
        assert host.user_has_credits and host.stt_service.value == 'soniox' and host.stt_language == 'en'
        producer = live_producer.LiveProducer(uid, cid, 'recording')
        with patch.object(recording_sessions, '_now', return_value=origin):
            recording_sessions.create_or_get_recording_session(uid, 'recording', cid, firestore_client=db, live_producer=producer)
        host.state.current_conversation_id = cid
        receiver = host.receiver
        batches = []
        receiver.stt_socket = soniox.SafeSonioxSocket(wire, batches.append, asyncio.get_running_loop(), 0)
        receiver.capture_timeline = CaptureTimeline(16000)
        ws = request.websocket
        await receiver._handle_text(await ws.receive_text(), bytearray())
        packet = await ws.receive_bytes()
        receiver.capture_timeline.accept(packet, origin.timestamp() + 1, 1.0)
        assert receiver.stt_socket.send(packet)
        await wire.audio.wait()
        if tokens:
            while not batches:
                await asyncio.sleep(0.001)
            await ws.send_json(commit(db, uid, producer, batches.pop()))
        for _ in range(2):
            await receiver._handle_text(await ws.receive_text(), bytearray())
        await receiver.stt_socket.drain_and_close()
        if host.state.finalization_reason:
            assert conversations.update_conversation(
                uid, cid, {'external_data.conversation_finalization_reason': host.state.finalization_reason})
        done.set()

    with patch.object(transcribe, 'run_listen_session', session), patch.object(live_producer, '_now', return_value=origin):
        async with websockets.connect(url) as ws:
            await ws.send(json.dumps(dict(type='auth', token=os.environ['ADMIN_KEY'] + uid)))
            frames = [json.loads(await ws.recv())]
            await ws.send(control)
            await ws.send(pcm)
            if tokens:
                frames.append(json.loads(await ws.recv()))
            for message in (first, checkpoint):
                await ws.send(message)
                frames.append(json.loads(await ws.recv()))
            await done.wait()
    stored = snapshot(db, uid)
    receipt = json.loads(await redis.get(key(uid, end_id)))
    assert receipt['status'] == 'drained'
    return dict(control=control, reply=wire.reply, wire=wire.frames, frames=frames, stored=stored, receipt=receipt)


async def main():
    db = firestore.Client(project=project, credentials=AnonymousCredentials())
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    url = 'ws://127.0.0.1:' + str(sock.getsockname()[1]) + web + '?language=en&source=phone&client_conversation_id=' + cid
    url += '&sample_rate=16000&codec=pcm16&include_speech_profile=false'
    server = uvicorn.Server(uvicorn.Config(app, lifespan='off', log_level='error', proxy_headers=False))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        while not server.started:
            if task.done():
                await task
                raise RuntimeError('server exited')
            await asyncio.sleep(0.01)
        inputs = [(control, checkpoint) for control in controls]
        for bad, version, good, valid_version in [
            (end_id, '1', end_id, True),
            (end_id, False, end_id.upper(), 1.0),
            (end_id.replace('42d3', '12d3'), 1, end_id.replace('123e4567-', '123e-4567'), 1),
            (end_id.replace('a456', '1456'), 1, end_id, 1),
            (end_id.replace('-', ''), 1, end_id, 1),
            (end_id.replace('123', 'zzz'), 1, end_id, 1),
        ]:
            inputs.append((json.dumps(dict(type='end_checkpoint', version=version, end_id=bad)),
                           json.dumps(dict(type='end_checkpoint', version=valid_version, end_id=good))))
        rows = [await asyncio.wait_for(trace(db, url, i, *pair), 12) for i, pair in enumerate(inputs)]
        cases, examples = [], []
        for row, (_, first) in zip(rows, inputs):
            control = row.pop('control')
            reason = row['stored']['conversation']['external_data'].pop('conversation_finalization_reason', None)
            if row not in examples:
                examples.append(row)
            cases.append(dict(control=control, reason=reason, example=examples.index(row)))
            if first != checkpoint:
                cases[-1]['first'] = first
        here.joinpath('sessions.json').write_bytes(compact(dict(cases=cases, examples=examples)) + b'\n')
    finally:
        await (await redis_db.get_async_redis_client()).aclose()
        server.should_exit = True
        await task


if __name__ == "__main__":
    asyncio.run(main())

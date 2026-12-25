"""Synthetic loopback-only differential. Never import this from a server."""

import asyncio
import base64
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

fixture = json.loads(sys.stdin.readline())
project = sys.argv[1]
redis_addr = os.environ['REDIS_TEST_ADDR']
if not re.fullmatch(r'demo-[a-z0-9-]+', project) or not all(
    re.fullmatch(r'(127[.]0[.]0[.]1|localhost):[0-9]+', endpoint)
    for endpoint in (redis_addr, os.environ['FIRESTORE_EMULATOR_HOST'])
):
    raise RuntimeError('local emulators required')
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'backend'))
os.environ.update(
    ENCRYPTION_SECRET=fixture.pop('secret'),
    FIRESTORE_PROJECT=project,
    GOOGLE_CLOUD_PROJECT=project,
    REDIS_DB_HOST=redis_addr.split(':')[0],
    REDIS_DB_PORT=redis_addr.split(':')[1],
    REDIS_DB_PASSWORD=os.environ['REDIS_TEST_PASSWORD'],
    LIVE_CAPTURE_WINDOW_MERGE_UNION='true',
    LISTEN_LIFECYCLE_EPOCH='on',
    OMI_ENV_STAGE='local',
)

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import conversation_epoch, conversations, live_producer, recording_sessions
from models.transcript_segment import TranscriptSegment, transcript_segment_for_client
from routers.listen.lifecycle_epoch import fingerprint
from utils.audio_timeline import CaptureTimeline, ProviderEpochTranslator
from utils.stt import soniox
from utils.stt.speaker_identity import ConversationSpeakerIdAllocator, SpeakerProviderEpoch

pcm = base64.b64decode(fixture['audio'], validate=True)
origin = datetime(2026, 12, 21, tzinfo=timezone.utc)


class Replay:
    def __init__(self):
        self.sent = []
        self.checkpoint = asyncio.Event()
        self.delivered = asyncio.Event()
        self.done = asyncio.Event()

    async def send(self, data):
        self.sent.append(data)
        if isinstance(data, str) and data:
            self.checkpoint.set()
        if data == '':
            self.done.set()

    async def __aiter__(self):
        await self.checkpoint.wait()
        for msg in fixture['responses'][:-1]:
            yield json.dumps(msg)
        self.delivered.set()
        await self.done.wait()
        yield json.dumps(fixture['responses'][-1])

    async def close(self):
        pass


async def python_callbacks():
    wire = Replay()
    batches = []

    async def connect(config, url, emit, preseconds):
        assert config.pop('api_key') == 'unused'
        assert config == fixture['config']
        return soniox.SafeSonioxSocket(wire, emit, asyncio.get_running_loop(), preseconds)

    with patch.object(soniox, '_open_soniox', connect), patch.object(
        soniox, 'idle_close_seconds', return_value=0
    ), patch.dict(os.environ, SONIOX_API_KEY='unused'):
        socket = await soniox.process_audio_soniox(batches.append, 16000, 'en')
        assert socket.send(pcm[:1]) and socket.send(pcm[1:])
        socket.finalize()
        await asyncio.wait_for(wire.delivered.wait(), timeout=4)
        await asyncio.wait_for(socket.drain_and_close(), timeout=4)
    assert len(wire.sent) == 3 and wire.sent[0] == pcm and wire.sent[2] == ''
    assert json.loads(wire.sent[1]) == fixture['finalize']
    assert socket._finalizes_acked == 1
    return json.loads(json.dumps(batches))


def normalize(row, owner):
    row = dict(row)
    for key in (
        'arrival_at',
        'recorded_start',
        'recorded_end',
        'started_at',
        'created_at',
        'updated_at',
        'lease_expires_at',
    ):
        if isinstance(row.get(key), str):
            row[key] = datetime.fromisoformat(row[key])
    for key in ('transcript_segments', 'live_transcript_replay_receipt'):
        if key in row:
            assert isinstance(row[key], str)
            row[key] = conversations._reveal_json_value(row[key], owner, True)
    return row


def flush(client, owner, cid, fresh, producer, **kwargs):
    # Observe actual transactional lookups, without substituting a fake store.
    get = firestore.DocumentReference.get
    reads = []

    def counted(ref, *args, **kw):
        if kw.get('transaction') is not None:
            reads.append(ref.parent.id)
        return get(ref, *args, **kw)

    with patch.object(firestore.DocumentReference, 'get', counted):
        result = conversations.update_conversation_segments(
            owner, cid, fresh, live_segments=fresh, live_producer=producer, firestore_client=client, **kwargs
        )
    expected = ['conversations', 'recording_sessions'] if producer else ['conversations']
    assert reads == expected, reads
    return result


def compare_home(client, owner, step, suffix, changed):
    for name in ('replay', 'home_feed_control'):
        ref = client.document(f'users/{owner}/episode_links/{name}')
        py = ref.get().to_dict()
        go = dict(step[name])
        if name == 'home_feed_control':
            assert go['ready'] == py['ready'] == (not changed)
            if changed:
                for row in (go, py):
                    assert re.fullmatch('[a-f0-9]{12}4[a-f0-9]{3}[89ab][a-f0-9]{15}', row.pop('generation'))
            else:
                assert py['generation'] == suffix
        else:
            assert go['home_dirty'] == py['home_dirty'] == changed
        assert go == py


def persist(client, owner, batches):
    cid = 'replay'
    ref = client.document(f'users/{owner}/conversations/{cid}')
    ref.set(
        dict(
            id=cid,
            live_producer_version=1,
            status='in_progress',
            started_at=origin,
            arrival_at=origin,
            data_protection_level='enhanced',
            client_processing={'stale': True},
        )
    )
    before = fingerprint(ref.get().to_dict())
    conversation_epoch.observe(owner, cid)
    epoch = conversation_epoch.observe(owner, cid)
    assert epoch.value and not epoch.error and not epoch.pending
    native = fixture['native']
    uid = native['uid']
    producer = live_producer.LiveProducer(owner, cid, 'recording')
    with patch.object(recording_sessions, '_now', side_effect=[origin, origin + timedelta(seconds=1)]):
        recording_sessions.create_or_get_recording_session(
            owner, 'recording', cid, firestore_client=client, live_producer=producer
        )
        assert recording_sessions.renew_recording_session_lease(
            owner, 'recording', cid, firestore_client=client, live_producer=producer
        )
    binding = client.document(f'users/{owner}/recording_sessions/recording').get().to_dict()
    go_session = normalize(native['session'], uid)
    assert re.fullmatch('[a-f0-9]{32}', go_session['live_producer_token'])
    assert go_session == dict(binding, uid=uid, live_producer_token=go_session['live_producer_token'])
    assert binding['live_producer_token'] == producer.token
    live_epoch = conversation_epoch.observe(uid, cid)
    assert live_epoch.value == 'synthetic:17' and not live_epoch.pending and not live_epoch.error
    previous_versions = (None, None)
    assert len(native['steps']) == len(batches)
    timeline = CaptureTimeline(16000)
    timeline.accept(pcm, origin.timestamp() + len(pcm) / 32000, 1.0)
    translator = ProviderEpochTranslator(timeline, 16000)
    translator.note_accepted(0, len(pcm) // 2)
    speakers = SpeakerProviderEpoch('replay')
    allocator = ConversationSpeakerIdAllocator()
    proofs = {}
    persisted = []
    delivered = []
    evidence = []
    for index, batch in enumerate(batches):
        mapped = translator.translate(batch)
        assert len(mapped) == len(batch)
        speakers.stamp(mapped, 'soniox')
        allocator.hydrate(persisted)
        fresh = []
        for number, raw in enumerate(mapped):
            allocator.assign(raw)
            proof = raw.pop('_capture_merge_proof')
            assert proof.matches((raw['start'], raw['end']))
            evidence.append(raw.pop('_capture_word_ranges'))
            raw['audio_capture_start'], raw['audio_capture_end'] = proof.window
            raw['start'] -= origin.timestamp()
            raw['end'] -= origin.timestamp()
            segment = TranscriptSegment(**raw, id=f'word-{index}-{number}')
            segment.capture_merge_proof = proof
            assert segment.capture_merge_proof is not None
            proofs[segment.id] = proof
            fresh.append(segment.model_dump())
        suffix = str(index)
        client.document(f'users/{owner}/episode_links/replay').set(dict(home_dirty=False, episode_id='retained'))
        client.document(f'users/{owner}/episode_links/home_feed_control').set(
            dict(ready=True, generation=suffix, policy_epoch='kept', policy_dirty=True)
        )
        result = flush(
            client,
            owner,
            cid,
            fresh,
            producer,
            live_capture_proofs=proofs,
            audio_timeline={'version': 2},
            started_at=origin,
            invalidate_client_processing=False,
        )
        compare_home(client, owner, native['steps'][index], suffix, index != 2)
        proofs = result.capture_proofs
        stored = ref.get().to_dict()
        assert fingerprint(stored) == before and 'client_processing' not in stored
        assert isinstance(stored['transcript_segments'], str) and 'Hello' not in stored['transcript_segments']
        persisted = conversations._decode_transcript_segments_strict(
            owner,
            stored['transcript_segments'],
            bool(stored.get('transcript_segments_compressed')),
            require_decryption=True,
        )
        assert persisted == result.segments
        if index == 1:
            assert persisted[0]['text'] == 'Hello world'
            assert persisted[0]['audio_capture_start'] == origin.timestamp() + 0.01
            assert persisted[0]['audio_capture_end'] == origin.timestamp() + 0.38
            # Replaying an absorbed ID must leave the encrypted merge unchanged.
            repeat = flush(client, owner, cid, fresh, producer)
            assert repeat.segments == persisted
            # Preserve the real encrypted Python row for a native resume. Do
            # not copy a receiver proof or use the finalized control row.
            client.document(f'users/{owner}/conversations/resume').set(
                dict(stored, id='resume', external_data={'recording_session_id': 'resumed'})
            )
            incumbent = live_producer.LiveProducer(owner, 'resume', 'resumed')
            client.document(f'users/{owner}/recording_sessions/resumed').set(
                dict(
                    binding,
                    conversation_id='resume',
                    recording_session_id='resumed',
                    live_producer_token=incumbent.token,
                )
            )
            client.document(f'users/{owner}').set(
                dict(data_protection_level='enhanced', private_cloud_sync_enabled=True)
            )
        delta = [transcript_segment_for_client(seg) for seg in persisted if seg['id'] in result.updated_ids]
        assert delta and all('audio_capture_start' not in seg and 'audio_capture_end' not in seg for seg in delta)
        delivered.append((delta, result.removed_ids))
        step = native['steps'][index]
        actual = normalize(step['row'], uid)
        expected = normalize(stored, owner)
        versions = (actual.pop('home_source_version'), expected.pop('home_source_version'))
        assert all(re.fullmatch('[a-f0-9]{32}', version) for version in versions)
        assert (versions[0] == previous_versions[0]) == (versions[1] == previous_versions[1])
        previous_versions = versions
        assert actual == expected, [
            key for key in actual.keys() | expected.keys() if actual.get(key) != expected.get(key)
        ]
        assert step['frame'] == delta and step['removed'] == result.removed_ids
    native_row = client.document(f'users/{uid}/conversations/{cid}').get().to_dict()
    assert fingerprint(native_row) == before
    assert (
        conversations._decode_transcript_segments_strict(
            uid, native_row['transcript_segments'], True, require_decryption=True
        )
        == persisted
    )
    # A live text append changes no watched field and must not take a
    # lifecycle writer token. Check a real status change as a positive control.
    assert conversation_epoch.observe(owner, cid) == epoch
    with conversation_epoch.bump_conversation_epoch(
        owner, cid, writer=conversation_epoch.EpochWriter.STATUS_TRANSITION
    ):
        assert conversation_epoch.observe(owner, cid).pending
        ref.update({'status': 'completed'})
    after = conversation_epoch.observe(owner, cid)
    assert after.value != epoch.value and not after.pending
    # The last speaker returns behind the tail. Python reuses their speaker ID
    # and discards the unproven union across the intervening speaker.
    assert [s['text'] for s in persisted] == ['Hello world Again', 'Nice!']
    assert [s['speaker_id'] for s in persisted] == [0, 1]
    assert persisted[0].get('audio_capture_start') is None
    assert persisted[0].get('audio_capture_end') is None
    assert evidence == [((160, 2880),), ((3840, 6080),), ((6400, 9600),), ((11360, 14880),)]
    ref.update({'record_projection_revision': 1})
    assert (
        conversations.update_conversation_segments(owner, cid, fresh, live_segments=fresh, firestore_client=client)
        is False
    )
    # No marker leaves the legacy writer and its read budget unchanged.
    legacy = client.document(f'users/{owner}/conversations/legacy')
    legacy.set(dict(id='legacy', status='in_progress', started_at=origin, data_protection_level='enhanced'))
    assert flush(client, owner, 'legacy', fresh, None).segments
    assert not flush(client, owner, 'resume', fresh, None)
    return incumbent, fresh


def contest(client, incumbent, fresh):
    owner, cid, rid = incumbent.uid, incumbent.conversation_id, incumbent.recording_session_id
    # Synchronize with the Go writer using a private inherited pipe. Trial
    # overlap is ordered by handshakes, never by timing or a lease timeout.
    with os.fdopen(3, 'wb', buffering=0) as ready:
        ready.write(b'R')
        assert sys.stdin.readline().strip() == 'race'
        assert not flush(client, owner, cid, fresh, incumbent)
        assert not conversations.materialize_translation(
            owner, cid, 'word-0-0', 'Hello world', 'es', 'hola', firestore_client=client, live_producer=incumbent
        )
        assert not conversations.update_conversation_segments(
            owner, cid, fresh, segment_update_fields=('person_id',), live_producer=incumbent, firestore_client=client
        )
        assert not recording_sessions.renew_recording_session_lease(
            owner, rid, cid, firestore_client=client, live_producer=incumbent
        )
        try:
            recording_sessions.create_or_get_recording_session(
                owner, rid, cid, firestore_client=client, live_producer=incumbent
            )
        except ValueError as exc:
            assert str(exc) == 'live producer fenced'
        else:
            raise AssertionError('late retry reclaimed ownership')
        assert sys.stdin.readline().strip() == 'takeover'
        session = client.document(f'users/{owner}/recording_sessions/{rid}').get().to_dict()
        successor = live_producer.LiveProducer(owner, cid, rid, predecessor=session['live_producer_token'])
        recording_sessions.create_or_get_recording_session(
            owner, rid, cid, firestore_client=client, live_producer=successor
        )
        assert flush(client, owner, cid, fresh, successor).segments
        assert not flush(client, owner, cid, fresh, incumbent)


reference = asyncio.run(python_callbacks())
assert reference == fixture['batches'], (reference, fixture['batches'])
client = firestore.Client(project=project, credentials=AnonymousCredentials())
try:
    with patch.object(live_producer, '_now', return_value=origin + timedelta(seconds=2)):
        contest(client, *persist(client, 'python', reference))
finally:
    client.close()

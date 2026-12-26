"""Loopback GCS JSON insert, metadata and pinned readback for the Python recorder."""
import base64
from contextlib import contextmanager
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
from urllib.parse import parse_qs, unquote, urlsplit

from google.auth.credentials import AnonymousCredentials
from google.cloud.storage import Client
import google_crc32c


@contextmanager
def objects(reject=False):
    saved = {}

    class Handler(BaseHTTPRequestHandler):
        def reply(self, body):
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            headers = f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode()
            parts = BytesParser().parsebytes(headers + self.rfile.read(int(self.headers['Content-Length'])))
            if reject:
                self.send_error(400)
                return
            metadata, data = [part.get_payload(decode=True) for part in parts.get_payload()]
            obj = json.loads(metadata)
            name = obj['name']
            assert name not in saved and 'ifGenerationMatch=0' in self.path
            obj.update(bucket=self.path.split('/b/')[1].split('/')[0], size=str(len(data)), generation=str(1733800000000001 + len(saved)),
                       crc32c=base64.b64encode(google_crc32c.Checksum(data).digest()).decode())
            saved[name] = (json.dumps(obj).encode(), data)
            self.reply(saved[name][0])

        def do_GET(self):
            url = urlsplit(self.path)
            bucket = url.path.split('/b/')[1].split('/')[0]
            if url.path.endswith('/o'):
                prefix = parse_qs(url.query).get('prefix', [''])[0]
                items = [json.loads(saved[key][0]) for key in sorted(saved) if key.startswith(prefix)
                         and json.loads(saved[key][0])['bucket'] == bucket]
                self.reply(json.dumps({'items': items}).encode())
                return
            key = unquote(url.path.split('/o/')[1])
            if key not in saved or json.loads(saved[key][0])['bucket'] != bucket:
                self.send_error(404)
                return
            meta, data = saved[key]
            self.reply(data if 'alt=media' in url.query else meta)

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            client = Client(project='demo-pushd-frames', credentials=AnonymousCredentials(),
                            client_options={'api_endpoint': f'http://127.0.0.1:{server.server_port}'})
            yield client.bucket('private'), saved
        finally:
            server.shutdown()
            thread.join()


def codec():
    import subprocess
    from contextlib import ExitStack
    import hashlib
    from unittest.mock import patch
    from utils.other import audio_pcm_storage as storage

    rows = []
    for mode in ['disabled', 'ineligible', 'busy', 'encoder_error', 'deadline', 'flac', 'not_smaller']:
        pcm = b'AB' * (15999 if mode == 'ineligible' else 16000)
        if mode == 'not_smaller':
            pcm = hashlib.shake_256(b'noise').digest(len(pcm))
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, AUDIO_CUSTODY_PCM_COMPRESSION_ENABLED=str(mode != 'disabled')))
            if mode == 'busy':
                stack.enter_context(storage._ENCODERS)
            if mode == 'encoder_error':
                stack.enter_context(patch.dict(os.environ, PATH=''))
            if mode == 'deadline':
                stack.enter_context(patch.object(storage, '_TOTAL_BUDGET_SECONDS', 0))
            if mode in ('not_smaller', 'flac'):
                stack.enter_context(patch.object(storage, '_TOTAL_BUDGET_SECONDS', 5))
            counter = storage.DECISIONS.labels(mode)._value
            before = counter.get()
            raw, representation = storage.compact_pcm(pcm, 16000, 1)
            assert counter.get() == before + 1, mode
            if mode == 'flac':
                decoded = subprocess.check_output(
                    ['ffmpeg', '-v', 'error', '-f', 'flac', '-i', '-', '-f', 's16le', '-'], input=raw, timeout=5
                )
                assert decoded == pcm, 'FLAC round trip'
            rows.append(dict(mode=mode, size=len(pcm), stored=len(raw), representation=representation,
                             sha256=hashlib.sha256(raw).hexdigest()))
    return rows

def uploaded(saved):
    from utils.other import storage
    from parity.port_goldens.snapshot import compact, sha256_hex

    result = []
    for name, (document, payload) in saved.items():
        obj = json.loads(document)
        metadata = obj['metadata']
        clear = storage.encryption.decrypt_audio_file(payload, 'u') if metadata['encrypted'] == 'true' else payload
        assert sha256_hex(clear) == metadata['sha256']
        result.append(sha256_hex(compact([obj['bucket'], name, metadata, len(payload), obj['generation']])))
    return result


async def admission():
    import asyncio
    from unittest.mock import patch
    from utils import pusher_record_barrier as barrier

    owner = barrier.PusherRecordBarrier('u')
    owner.keep_close_pending = True
    release = threading.Event()
    counters = [barrier._CLOSE_REFUSAL_COUNTERS['admission'], barrier._CLOSE_REFUSAL_COUNTERS['outstanding'],
                barrier.RECORD_CLOSE_OUTSTANDING_REFUSALS, barrier._CLOSE_DEADLINE_COUNTER,
                barrier.RECORD_CLOSE_ABANDONED_OUTSTANDING]
    baseline = [int(c._value.get()) for c in counters]
    rows = []

    def observe():
        rows.append([int(c._value.get()) - n for c, n in zip(counters, baseline)])

    async def hold():
        try:
            await owner._close_metadata('c', release.wait, 10)
        except barrier._CloseAdmissionRefused:
            return 'refused'
        except TimeoutError:
            return 'deadline'
        raise AssertionError('expired latch')

    try:
        with patch.object(barrier, 'CLOSE_METADATA_DEADLINE_SECONDS', .25):
            for _ in range(3):
                assert await asyncio.gather(*(hold() for _ in range(5))) == ['deadline'] * 4 + ['refused']
                observe()
            assert await hold() == 'refused'
            observe()
    finally:
        release.set()
    for _ in range(200):
        if counters[-1]._value.get() == baseline[-1]:
            break
        await asyncio.sleep(.01)
    observe()
    assert await owner._close_metadata('c', release.is_set)
    return dict(deadline=barrier.CLOSE_METADATA_DEADLINE_SECONDS, counts=rows)


def repair(owner, cid, bucket):
    from unittest.mock import patch
    from utils.other import storage
    from utils.batch_pipeline.record_projection_rebuild import rebuild

    with patch.object(storage, 'get_private_cloud_sync_bucket', return_value=bucket), \
            patch.object(storage, '_get_storage_client', return_value=bucket.client), \
            patch.object(storage, 'private_cloud_sync_bucket', bucket.name):
        with patch.dict(os.environ, BUCKET_AUDIO_CANONICAL_REGIONAL='regional',
                        AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED=str('regional' in cid)):
            result = rebuild('u', cid)
    row = owner.collection('conversations').document(cid).get().to_dict()
    files = row.get('audio_files', [])
    for file in files:
        file['started_at'] = file['started_at'].isoformat()
    return dict(result=result, files=files)


def pcm_limits():
    from utils.pusher_storage_budget import StoragePcmBudget, storage_pcm_budget_bytes
    from unittest.mock import patch

    rows = []
    for raw in ['0', '-1', '1', '26', '27', ' 32 ', '512', '4.5', 'NaN', 'invalid']:
        with patch.dict(os.environ, PUSHER_STORAGE_PCM_BUDGET_MB=raw):
            b = StoragePcmBudget(storage_pcm_budget_bytes())
        steps = []
        for size, tail in [(20 << 20, False), (1 << 20, False), (1 << 20, True),
                           (6 << 20, True), (1, True), (-(20 << 20), False), (1, False)]:
            if size < 0:
                b.settle(-size)
                ok = True
            else:
                ok = b.admit(size, tail=tail)
            steps.append(dict(size=size, tail=tail, ok=ok, used=b.used))
        rows.append(dict(raw=raw, limit=b.limit, steps=steps))
    return rows


def recovery(db):
    """Run the producer transaction twice, preserving the pinned admission policy."""
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from unittest.mock import patch
    from config.policy import resolve_batch_policy
    from config.record_audio import record_identity
    from database import record_audio
    from database.batch_pipeline_record_lease_recovery import recovery_segment
    from utils.sync.stage import current_stage

    import uuid

    uid = 'owner'
    producer = dict(pod='pushd-test', producer_engine='pushd', process_started_at=9900.0)
    owner = db.collection('users').document(uid)
    owner.set({})
    jobs = db.collection(f'batch_pipeline_{current_stage()}_jobs')
    policy = resolve_batch_policy(uid, flags={}).to_dict()
    cases = []
    for cid, mode, fields in [
        ('disabled', 'off', {}), ('shadow', 'shadow', {}), ('completed', 'serve', {}),
        ('leased', 'serve', {'state': 'leased'}), ('pending', 'serve', {'state': 'record_pending'}),
        ('current', 'serve', {'record_input_upload_revision': 3}),
        ('previous', 'serve', {'record_input_upload_revision': 2}),
        ('partial', 'serve', {'partial_coordinator': True}), ('retired', 'serve', {'state': 'partial_retired'}),
    ]:
        _, segment = record_identity(uid, cid)
        original = jobs.document(segment)
        pending = jobs.document(recovery_segment(uid, cid))
        ref = owner.collection('conversations').document(cid)
        ref.set(dict(id=cid, record_lane_owner='batch_live_v1', record_audio_closed=True, private_cloud_sync_enabled=True,
                     finished_at=datetime.fromtimestamp(9800, timezone.utc), record_upload_revision=2))
        ref.update({'home_source_version': 'initial', 'home_list_transcript': 'cached',
                    'home_list_transcript_source_version': 'initial'})
        receipt = owner.collection('episode_links').document(cid)
        control = owner.collection('episode_links').document('home_feed_control')
        receipt.set({'home_dirty': False, 'episode_id': 'e'})
        control.set({'generation': 'initial', 'ready': True, 'schema': 1})
        seed = dict(owner_id=uid, conversation_id=cid, segment_id=segment, state='committed')
        seed.update(fields)
        original.set(dict(seed, policy=policy))
        late = {}
        with patch.dict(os.environ, RECORD_TOKEN_LEASE_MODE=mode, RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT='100',
                        RECORD_TOKEN_LEASE_SECONDS='3600'), patch.object(record_audio, 'time', SimpleNamespace(time=lambda: 10000.0)):
            versions = []
            for _ in range(2):
                assert record_audio.set_record_upload_pending(uid, cid, 't', True, producer=producer,
                                                            firestore_client=db, late_observation=late)
                versions.append((ref.get().get('home_source_version'), control.get().get('generation')))
        assert versions[0] == versions[1]
        stored = [r.get().to_dict() for r in (ref, original, pending, receipt, control)]
        for row, field in [(stored[0], 'home_source_version'), (stored[4], 'generation')]:
            assert uuid.UUID(hex=row[field]).version == 4, row
            row[field] = '<uuid4>'
        for job in stored[1:3]:
            if job is not None:
                assert job.pop('policy') == policy
        cases.append(dict(cid=cid, mode=mode, seed=seed, late=late['late'], stored=stored))
    assert cases[2]['stored'][2]
    return json.dumps(dict(policy=policy, cases=cases), default=lambda v: v.strftime('%Y-%m-%dT%H:%M:%SZ'),
                      sort_keys=True, ensure_ascii=False, indent=1) + '\n'

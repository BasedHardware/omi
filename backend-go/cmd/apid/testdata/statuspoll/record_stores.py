"""Run from backend-go with scripts/with-firestore.sh scripts/with-redis.sh
env PYTHONPATH=. ../backend/.venv/bin/python cmd/apid/testdata/statuspoll/record_stores.py.
"""

from contextlib import contextmanager
import base64
import datetime
import io
import tempfile
import wave
import hashlib
import time
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

import redis
from fastapi.testclient import TestClient
from parity.port_goldens import app as parity

HERE = Path(__file__).resolve().parent
UID = 'uid-test-sync'
USER = 'users/' + UID
AUTH = 'batch_pipeline_privacy/' + hashlib.sha256(UID.encode()).hexdigest()
LEDGER = USER + '/sync_content_ledger_dev/'
INTAKE = 'batch_pipeline_dev_intakes/'
JOB = 'batch_pipeline_dev_jobs/'
COUNTER = 'rl:dev:sync_job_poll:' + UID
RESULT = dict(new_memories=['one'], updated_memories=[], total_segments=1, failed_segments=0, errors=[])


HELD_COUNTER = 'rl:sync:held_local_replay:' + UID


def originals(storage):
    from database.record_wal_handoff import identity, ORIGINAL_ONLY
    from utils import encryption
    from utils.other import storage as backend_storage
    from utils.other.record_wal_readback import retained_pcm

    backend_storage.private_cloud_sync_bucket = 'archive'
    backend_storage.chunk_source_bucket = storage.bucket
    raw = bytes.fromhex('03000000f8fffe')
    start = 1750000000
    entry = dict(
        name=f'frame_{start}.bin',
        sample_rate=16000,
        capture_start=start,
        sample_count=320,
        size=len(raw),
        sha256=hashlib.sha256(raw).hexdigest(),
        codec='opus',
    )
    key = identity([ORIGINAL_ONLY, UID, 'two', 1, entry])
    job = 'bp_wh_' + key
    address = INTAKE + job
    first, target, card = [USER + '/conversations/' + c for c in ('one', 'two', 'card')]
    stamp = datetime.datetime.fromtimestamp(start, datetime.timezone.utc)
    a = dict(
        id='one',
        status='completed',
        record_lane_owner='batch_live_v1',
        private_cloud_sync_enabled=True,
        source='omi',
        client_device_id='phone',
        started_at=stamp - datetime.timedelta(seconds=500),
        finished_at=stamp - datetime.timedelta(seconds=100),
    )
    b = dict(
        a,
        id='two',
        started_at=stamp,
        finished_at=stamp + datetime.timedelta(seconds=10),
        record_upload_revision=2,
        record_wal_original_v1=1,
        record_wal_original_ids_v1=[job],
        external_data=dict(recording_session_id='sid', recording_origin_id='origin'),
    )
    reservation = 'f' * 32
    path = f"record-wal/{UID}/two/{key}/{reservation}/{entry['sha256']}.bin"
    for level in ('enhanced', 'standard'):
        encrypted = level == 'enhanced'
        name = path + ('.enc' if encrypted else '')
        blob = storage.bucket('archive').blob(name)
        meta = dict(
            custody_schema='audio_custody_v1',
            conversation_id='two',
            format='omi-wal-uint32le-opus-v1',
            wal_file_id=key,
            wal_size=str(len(raw)),
            sha256=entry['sha256'],
            codec='opus',
            sample_rate='16000',
            channels='1',
            encrypted=str(encrypted).lower(),
        )
        blob.metadata = meta
        payload = encryption.encrypt_audio_chunk(raw, UID) if encrypted else raw
        blob.upload_from_string(payload)
        os.utime(blob.path, ns=(7, 7))
        uri = f'gs://archive/{name}#7'
        receipt = dict(
            file_id=key,
            name=entry['name'],
            size=len(raw),
            sha256=entry['sha256'],
            generation='7',
            stored_size=len(payload),
            crc32c=blob.crc32c,
            uri=uri,
        )
        row = dict(
            schema=ORIGINAL_ONLY,
            version=1,
            purpose=ORIGINAL_ONLY,
            settlement=ORIGINAL_ONLY,
            kind='record_wal_file',
            job_id=job,
            owner_id=UID,
            state='accepted',
            files=[entry],
            settled_at=1,
            first_conversation_id='one',
            conversation_id='two',
            privacy_generation=1,
            source='omi',
            client_device_id='phone',
            data_protection_level=level,
            file_id=key,
            original_card_id='two',
            recording_session_id='sid',
            recording_origin_id='origin',
            upload_revision=2,
            reservation_id=reservation,
            archive_bucket='archive',
            uri=uri,
            receipt=receipt,
        )
        assert len(retained_pcm(row)) == 640
        docs = {first: a, target: b, USER: dict(data_protection_level=level), AUTH: dict(generation=1), address: row}
        obj = dict(name=name, data=base64.b64encode(payload).decode(), metadata=meta, crc32c=blob.crc32c)
        yield 'original-' + level, job, docs, '', '', obj
        if encrypted:
            continue
        derived = dict(
            id='card',
            status='completed',
            v3_derived=True,
            v3_recording_ids=['two'],
            recording_pieces=[dict(recording_id='two')],
            record_wal_projected_original_ids_v1=[job],
        )
        v3 = {
            target: dict(b, recording=True, claims=[dict(conversation_id='card')]),
            card: derived,
            address: dict(row, original_card_id='card'),
        }
        for label, changes in [
            ('card', v3),
            ('hidden', v3 | {card: dict(derived, home_hidden=True)}),
            ('unlinked', v3 | {card: dict(derived, recording_pieces=[])}),
            ('other', {address: dict(row, owner_id='other')}),
            ('revoked', {AUTH: dict(generation=2)}),
            ('missing', {address: dict(row, receipt=None)}),
            ('metadata', {address: dict(row, receipt=dict(receipt, stored_size=9))}),
            ('changed', {address: dict(row, receipt=dict(receipt, generation='8'))}),
            ('binding', {target: dict(b, record_upload_revision=3)}),
            ('locked', {target: dict(b, is_locked=True)}),
            ('expired', {target: dict(b, record_wal_original_ids_v1=[])}),
            ('overlap', {first: dict(a, finished_at=stamp)}),
            ('deleted', {USER + '/deleted_conversations/one': dict(deleted=True)}),
            ('deleting', {'account_deletions/' + UID: dict(wipe_status='pending')}),
            ('inactive', {USER: dict(data_protection_level=level, private_cloud_sync_enabled=False)}),
            ('partial', {address: dict(row, purpose='')}),
            ('corrupt', {}),
        ]:
            if label == 'corrupt':
                blob.upload_from_string(raw[:-1] + b'0')
                os.utime(blob.path, ns=(7, 7))
                obj = dict(obj, data=base64.b64encode(blob.download_as_bytes()).decode(), crc32c=blob.crc32c)
            yield 'original-' + label, job, docs | changes, '', '', obj


def downloads(storage):
    from utils.batch_pipeline.artifact_policy import artifacts_for
    from utils.batch_pipeline.artifacts import ProtectionContext
    from utils.batch_pipeline.contracts import WorkItem
    from routers.held_local_replay import _store

    artifacts = artifacts_for(_store('batch_pipeline_dev'), storage_client=storage)
    name = artifacts.owner_prefix(UID) + 'audio/a/' + 'a' * 32 + '.enc'
    blob = storage.bucket('fixture').blob(name)
    job = dict(
        owner_id=UID,
        segment_id='a',
        capture_at=100.0,
        duration_seconds=0.001,
        priority=2,
        audio_uri=f'gs://fixture/{name}#7',
        state='allowance_held',
        privacy_generation=1,
    )
    docs = {
        USER: dict(active=True),
        AUTH: dict(generation=1, memo_schema=1, memo_token='c' * 32, blocked=False, purging=False, memo_blocked=False),
    }
    target = USER + '/conversations/one'
    tomb = USER + '/deleted_conversations/one'
    data = io.BytesIO()
    with wave.open(data, 'wb') as wav:
        wav.setparams((1, 2, 16000, 0, 'NONE', ''))
        wav.writeframes(bytes(range(32)))
    for label, update, extra in [
        ('plain', {}, {}),
        ('standard', dict(capture_at=100), {USER: dict(data_protection_level='standard')}),
        ('target', dict(conversation_id='one'), {target: dict(id='one')}),
        ('locked', dict(conversation_id='one'), {target: dict(is_locked=True)}),
        ('deleted', dict(conversation_id='one'), {target: dict(deleted=True)}),
        ('tomb', dict(conversation_id='one'), {tomb: dict(deleted=True)}),
        ('capture', dict(capture_source_conversation_id='one'), {tomb: dict(deleted=True)}),
        ('sources', dict(source_conversation_ids=['two', 'one']), {tomb: dict(deleted=True)}),
        (
            'redirect',
            dict(conversation_id='one'),
            {target: dict(deleted=True, sync_merged_into='two'), USER + '/conversations/two': dict(id='two')},
        ),
        (
            'private',
            dict(conversation_id='one'),
            {target: dict(record_lane_owner='batch_live_v1', private_cloud_sync_enabled=False)},
        ),
        ('other', dict(owner_id='other'), {}),
        ('processed', dict(state='committed'), {}),
        ('absent', {}, {}),
        ('deleting', {}, {'account_deletions/' + UID: dict(wipe_status='pending')}),
        ('unauthenticated', {}, {}),
        ('throttled', {}, {}),
        ('oversize', {}, {}),
        ('bad-uri', dict(audio_uri='gs://other/file#7'), {}),
        ('generation', dict(privacy_generation=0), {}),
        ('corrupt', {}, {}),
        ('malformed', {}, {}),
    ]:
        row = job | update
        level = 'standard' if label == 'standard' else 'enhanced'
        sealed = artifacts._seal(WorkItem.from_dict(row), 'audio', ProtectionContext(level, 1), data.getvalue())
        if label == 'corrupt':
            sealed = sealed[:-1]
        if label == 'malformed':
            del row['priority']
        blob.upload_from_string(sealed)
        os.utime(blob.path, ns=(7, 7))
        segment = 'a' * 129 if label == 'oversize' else 'a'
        seed = {} if label == 'absent' else {JOB + 'a': row}
        yield 'wav-' + label, f'held-audio/{segment}/audio', docs | extra | seed, '', '', sealed
        assert blob.download_as_bytes() == sealed


def retained_downloads(storage):
    from utils import encryption
    from utils.batch_pipeline.artifact_policy import artifacts_for
    from utils.batch_pipeline.artifacts import ProtectionContext
    from utils.batch_pipeline.contracts import WorkItem
    from utils.batch_pipeline.source_audio import MAGIC, decode_source
    from routers.held_local_replay import _store

    artifacts = artifacts_for(_store('batch_pipeline_dev'), storage_client=storage)
    name = artifacts.owner_prefix(UID) + 'audio/a/' + 'a' * 32 + '.enc'
    blob = storage.bucket('fixture').blob(name)
    job = dict(
        owner_id=UID,
        segment_id='a',
        capture_at=100.0,
        duration_seconds=0.001,
        priority=2,
        audio_uri=f'gs://fixture/{name}#7',
        state='allowance_held',
        privacy_generation=1,
        conversation_id='one',
    )
    docs = {
        USER: dict(active=True),
        AUTH: dict(generation=1, memo_schema=1, memo_token='c' * 32, blocked=False, purging=False, memo_blocked=False),
        JOB + 'a': job,
        USER + '/conversations/one': dict(id='one'),
    }
    for label in [
        'pcm',
        'encrypted',
        'live',
        'pcm8',
        'stereo',
        'stereo8',
        'stereo-rate',
        'opus',
        'opus-8k',
        'opus-48k',
        'opus-count',
        'chunk',
        'chunk-hash',
        'chunk-trim',
        'chunk-encrypted',
        'chunk-truncated',
        'chunk-metadata',
        'chunk-digest',
        'chunk-size',
        'chunk-plain',
        'resample',
        'two',
        'digest',
        'owner',
        'target',
        'bucket',
        'path',
        'bad-generation',
        'bad-source',
        'empty',
        'overlap',
        'out-of-bounds',
        'malformed',
        'short',
        'checksum',
    ]:
        live = label in {'live', 'pcm8', 'checksum'} or label.startswith(('stereo', 'opus'))
        payload = bytes(range(64))
        metadata = {}
        path = f'chunks/{UID}/one/0.pcm'
        if live:
            path = f'raw-live/{UID}/one/pack'
            fmt = 'pcm16le'
            if label.startswith('opus'):
                fmt = 'omi-wal-uint32le-opus-v1'
                payload = bytes.fromhex('03000000f8fffe')
            if label in {'pcm8', 'stereo8'}:
                fmt = 'pcm8-u8'
            metadata = dict(format=fmt, sample_rate='16000', channels='1', sha256=hashlib.sha256(payload).hexdigest())
            if label.startswith('stereo'):
                metadata['channels'] = '2'
            if label in ('opus-8k', 'stereo-rate'):
                metadata['sample_rate'] = '8000'
            if label == 'opus-48k':
                metadata['sample_rate'] = '48000'
        if label.startswith('chunk'):
            path = f'chunks/{UID}/one/0.opus'
            payload = bytes.fromhex('02000000000000000300f8fffe0300f8fffe')
            if label == 'chunk-trim':
                payload = payload[:4] + (750).to_bytes(4, 'little') + payload[8:]
            if label not in ('chunk-plain', 'chunk-encrypted'):
                metadata = dict(
                    sha256=hashlib.sha256(payload).hexdigest(), v2_samples='375' if label == 'chunk-trim' else '640'
                )
            if label == 'chunk-encrypted':
                path += '.enc'
                payload = encryption.encrypt_audio_chunk(payload, UID)
        if label == 'encrypted':
            path += '.enc'
            payload = encryption.encrypt_audio_chunk(payload[:32], UID) + encryption.encrypt_audio_chunk(
                payload[32:], UID
            )
        ref = dict(
            bucket='omi-private-cloud-sync',
            path=path,
            generation='8',
            start_frame=1,
            offset_frame=1,
            frames=12,
            sample_rate=8000 if label == 'resample' else 16000,
        )
        pcm = decode_source(payload, dict(ref, metadata=metadata), artifacts.key_for_owner(UID))
        ref['pcm_sha256'] = hashlib.sha256(pcm).hexdigest()
        if label == 'chunk-hash':
            ref['raw_sha256'] = hashlib.sha256(payload).hexdigest()
        if label == 'chunk-digest':
            ref['raw_sha256'] = '0' * 64
        if label == 'chunk-size':
            metadata['v2_samples'] = '639'
        if label == 'chunk-truncated':
            payload = payload[:-1]
        if label == 'opus-count':
            metadata['sequence_count'] = '2'
        if label in ('checksum', 'chunk-metadata'):
            metadata['sha256'] = 'a' * 64
        if label == 'short':
            payload = b'abc'
        source = storage.bucket(ref['bucket']).blob(path)
        source.upload_from_string(payload)
        source.metadata = metadata
        source.patch()
        os.utime(source.path, ns=(8, 8))
        refs = [ref]
        manifest = dict(
            owner_id=UID,
            conversation_id='one',
            capture_at=100.0,
            references=refs,
            context=dict(name='áé漢', offset=0.0),
        )
        if label == 'digest':
            ref['pcm_sha256'] = '0' * 64
        if label == 'owner':
            manifest['owner_id'] = 'other'
        if label == 'target':
            manifest['conversation_id'] = 'other'
        if label == 'bucket':
            ref['bucket'] = 'other'
        if label == 'path':
            ref['path'] = 'chunks/other/one/0.pcm'
        if label == 'bad-generation':
            ref['generation'] = '-1'
        if label == 'bad-source':
            ref['generation'] = '9'
        if label == 'empty':
            refs.clear()
        if label == 'two':
            refs.append(dict(ref, start_frame=14, offset_frame=25, frames=2))
        if label == 'overlap':
            refs.append(dict(ref, start_frame=5))
        if label == 'out-of-bounds':
            ref['offset_frame'] = 90
        body = MAGIC + (b'{' if label == 'malformed' else json.dumps(manifest).encode())
        sealed = artifacts._seal(WorkItem.from_dict(job), 'audio', ProtectionContext('enhanced', 1), body)
        blob.upload_from_string(sealed)
        os.utime(blob.path, ns=(7, 7))
        obj = dict(name=path, data=base64.b64encode(payload).decode(), metadata=metadata)
        yield 'wav-source-' + label, 'held-audio/a/audio', docs, '', '', sealed, obj
        assert source.download_as_bytes() == payload


DEADLINES = {
    'deadline-wal': ('bp_wh_missing', '1e-9'),
    'deadline-digest': ('bp_' + '1' * 64, '1e-9'),
    'deadline-legacy': ('missing', '1e-9'),
    'deadline-view': ('bp_go_old', '1e-9'),
    'deadline-queued': ('bp_job', '1e-9'),
    'deadline-subnano': ('bp_job', '1e-12'),
    'deadline-spaces': ('bp_job', ' 1e-9 '),
    'deadline-disabled': ('bp_job', '0'),
    'deadline-invalid': ('bp_job', '-1'),
    'deadline-limit': ('bp_job', '30'),
    'deadline-nan': ('bp_job', 'nan'),
    'deadline-read': ('bp_job', '1'),
    'deadline-read-wal': ('bp_wh_missing', '1'),
}


def cases(storage):
    yield from retained_downloads(storage)
    from utils.sync.content_id import sync_content_id_from_claims

    claim = dict(name='frame_1750000000.bin', sha256='c' * 64)
    content = sync_content_id_from_claims(UID, [(claim['name'], claim['sha256'])])
    for item in originals(storage):
        yield item
        label, job, docs, _, _, obj = item
        ledger = {LEDGER + content: dict(dispatch_protocol='batch_v1', job_id=job)}
        yield 'probe-' + label, 'probe', docs | ledger, '', '', obj, dict(conversation_id='target', files=[claim])
    yield from downloads(storage)
    from config.record_audio import record_identity
    from database.record_wal_handoff import identity

    job = 'bp_' + record_identity(UID, 'one')[0]
    key = INTAKE + 'wal_duplicate_terminal_' + job
    cid = USER + '/conversations/one'
    end = datetime.datetime(2025, 6, 1, 0, 10, 12, 345000, tzinfo=datetime.timezone.utc)
    record = dict(
        record_lane_owner='batch_live_v1',
        private_cloud_sync_enabled=True,
        status='completed',
        record_audio_closed=True,
        finished_at=end,
        record_upload_revision=2,
        source='omi',
        client_device_id='ios_f0123abc',
        external_data=dict(recording_session_id='rec'),
        wal_duplicate_settled_v1=True,
    )
    terminal = dict(
        owner_id=UID,
        conversation_id='one',
        kind='wal_duplicate_terminal_v1',
        privacy_generation=1,
        scope='a' * 64,
        expires_at=end.replace(year=2099),
        binding=identity([2, end.isoformat(), 'omi', 'ios_f0123abc', 'rec', 'enhanced']),
        reply=dict(
            job_id=job, status='completed', result=RESULT, total_segments=1, successful_segments=1, poll_after_ms=0
        ),
    )
    terminal_docs = {USER: dict(private_cloud_sync_enabled=True), AUTH: dict(generation=1), cid: record, key: terminal}
    for name, change in [
        ('valid', {}),
        ('expired', {key: dict(terminal, expires_at=end)}),
        ('other', {key: dict(terminal, owner_id='other')}),
        ('revoked', {AUTH: dict(generation=2)}),
        ('changed', {cid: dict(record, record_upload_revision=3)}),
        ('partial', {cid: dict(record, record_audio_partial=True)}),
        ('unsettled', {cid: dict(record, wal_duplicate_settled_v1=False)}),
        ('deleted', {USER + '/deleted_conversations/one': dict(deleted=True)}),
        (
            'retained',
            {
                cid: dict(record, deleted=True, sync_merged_into='two', wal_duplicate_merge_target_v1='two'),
                USER
                + '/conversations/two': dict(private_cloud_sync_enabled=True, wal_duplicate_retained_donors_v1=['one']),
            },
        ),
    ]:
        yield 'witness-' + name, job, terminal_docs | change
    held = dict(
        owner_id=UID,
        owner_key=hashlib.sha256(UID.encode()).hexdigest(),
        state='allowance_held',
        capture_at=100.0,
        duration_seconds=2.5,
    )
    jobs = {
        JOB + 'a': dict(held, segment_id='a', overflow_language='es', conversation_id='hidden'),
        JOB
        + 'b': dict(
            held,
            segment_id='b',
            conversation_id='target',
            projection_binding=dict(record_origin=True, job_id='bp_example', language='fr'),
        ),
        JOB + 'c': dict(held, segment_id='c', owner_id='other'),
        JOB + 'd': dict(held, segment_id='d', state='superseded'),
        JOB + 'e': dict(held, segment_id='e', capture_at=101.25, policy=dict(source_role='upload')),
    }
    for name, query, docs in [
        ('empty', '', {}),
        ('one', '', {JOB + 'a': jobs[JOB + 'a']}),
        ('many', '', jobs),
        ('limit', '?limit=2', jobs),
        ('next', '?limit=1&cursor=100.0:b', jobs),
        ('filtered', '?limit=1&cursor=100.0:c', jobs),
        ('duplicate', '?limit=50&limit=1', jobs),
        ('invalid', '?cursor=broken', {}),
        ('high', '?limit=101', {}),
        ('negative', '?limit=0', {}),
        ('type', '?limit=x', {}),
        ('unauthenticated', '', {}),
        ('deleting', '', {'account_deletions/' + UID: dict(wipe_status='pending')}),
        ('throttled', '', {}),
    ]:
        yield 'held-' + name, 'held-audio' + query, docs
    yield 'empty', 'missing', {}
    yield 'unauthenticated', 'missing', {}
    yield 'deleting', 'missing', {'account_deletions/' + UID: dict(wipe_status='pending')}
    yield 'limit', 'missing', {}
    yield 'invalid', 'missing?surface_open=maybe', {}
    yield 'oversize', 'bp_' + 'x' * 126, {}
    yield 'missing-wal', 'bp_wh_missing', {}
    yield 'missing-batch', 'bp_' + '1' * 64, {}
    wal = dict(
        job_id='bp_wh_test', owner_id=UID, state='accepted', files=[{}, {}], version=1, schema='record_wal_handoff_v1'
    )
    for name, update in [
        ('wal-pending', {}),
        ('wal-settled', dict(settled_at=1)),
        ('wal-other', dict(owner_id='other')),
        ('wal-version', dict(version=2)),
    ]:
        yield name, 'bp_wh_test', {INTAKE + 'bp_wh_test': wal | update}
    strict = '{"bpp_status_skip":0}'
    for name, row in [
        ('inactive', dict(wal, state='pending')),
        ('schema', dict(wal, schema='unknown')),
        ('version-string', dict(wal, version='1')),
        ('version-number', dict(wal, version=1.0)),
        ('version-bool', dict(wal, version=True)),
        ('empty', dict(wal, files=[])),
        ('null', dict(wal, files=None)),
        ('number', dict(wal, files=1)),
        ('text', dict(wal, files='one')),
        ('mapping', dict(wal, files={'one': {}})),
        ('missing-files', {k: v for k, v in wal.items() if k != 'files'}),
        ('missing-id', {k: v for k, v in wal.items() if k != 'job_id'}),
        ('settled-zero', dict(wal, settled_at=0)),
        ('settled-time', dict(wal, settled_at=1750000010.5)),
        ('strict-missing', wal),
        ('strict-generation', dict(wal, conversation_id='target')),
        ('strict-source', dict(wal, privacy_generation=0)),
        ('strict-valid', dict(wal, conversation_id='target', privacy_generation=0)),
    ]:
        levers = strict if name.startswith('strict-') else ''
        docs = {USER: dict(active=True), INTAKE + 'bp_wh_test': row}
        yield 'handoff-' + name, 'bp_wh_test', docs, '', levers
        ledger = {LEDGER + content: dict(dispatch_protocol='batch_v1', job_id='bp_wh_test')}
        yield 'probe-handoff-' + name, 'probe', docs | ledger, '', levers, None, dict(
            conversation_id='target', files=[claim]
        )
    yield 'missing-view', 'bp_go_short', {}
    yield 'corrupt', 'legacy', {}, '{'
    for label, raw in [
        ('list', [1]),
        ('empty', {}),
        ('uid-missing', dict(job_id='legacy', status='queued')),
        ('handle-missing', dict(uid=UID, status='queued')),
        ('status-missing', dict(uid=UID, job_id='legacy')),
        ('minimal', dict(uid=UID, job_id='legacy', status='queued')),
    ]:
        yield 'legacy-' + label, 'legacy', {}, json.dumps(raw, separators=(',', ':'))
    base = dict(
        uid=UID,
        job_id='legacy',
        status='processing',
        result=RESULT,
        error='hidden',
        total_files=5,
        total_segments=2,
        processed_segments=1,
        retry_after=3,
        recording_age_seconds=4,
    )
    for name, fields in [
        ('one', {}),
        (
            'legacy-coerce',
            dict(
                total_segments='4',
                successful_segments=True,
                failed_segments='2.0',
                processed_segments=' 3 ',
                recording_age_seconds='007',
                retry_after='-1',
            ),
        ),
        ('legacy-custom', dict(status='future', lane='other', reason_code='x')),
        ('legacy-empty-state', dict(status='')),
        ('legacy-empty-reason', dict(reason_code='')),
        ('legacy-bad-state', dict(status=7)),
        ('legacy-null-lane', dict(lane=None)),
        ('legacy-null-count', dict(total_segments=None)),
        ('legacy-fractional', dict(retry_after=1.2)),
        ('legacy-bad-reason', dict(reason_code=1)),
        ('legacy-bad-result', dict(status='completed', result=['x'])),
        (
            'legacy-counts',
            dict(status='completed', result=dict(held_audio='no', total_segments='1', speech_detected_no_text=0)),
        ),
        ('legacy-null-errors', dict(status='completed', result=dict(errors=None))),
        (
            'legacy-hidden',
            dict(status='queued', error=7, result=[True], poll_after_ms=100, total_files='bad', speech_seconds=1),
        ),
        ('legacy-extra', dict(status='completed', result=dict(other=1), completed_at=12, error=None, speech_seconds=8)),
        (
            'legacy-null',
            dict(status='completed', result=dict(held_audio=None, speech_detected_no_text=None), error=False),
        ),
        ('legacy-bad-error', dict(status='failed', error=1)),
        ('leased-running', dict(dispatch_mode='cloud_tasks', updated_at=1)),
        ('leased-queued', dict(dispatch_mode='cloud_tasks', status='queued', updated_at=1)),
        (
            'leased-deferred',
            dict(dispatch_mode='cloud_tasks', status='queued', attempt=1, deferred_until=1, updated_at=1),
        ),
        (
            'deferred-future',
            dict(dispatch_mode='cloud_tasks', status='queued', deferred_until=4102444800, updated_at=1),
        ),
        ('attempted', dict(dispatch_mode='cloud_tasks', status='queued', attempt=1, updated_at=1)),
        ('inline-old', dict(dispatch_mode='inline', updated_at=1)),
        ('wrong-owner', dict(uid='uid-test-other')),
        ('complete', dict(status='completed')),
        ('failed', dict(status='failed')),
        ('failed-backfill', dict(status='failed', lane='backfill')),
        ('partial-backfill', dict(status='partial_failure', lane='backfill')),
        ('partial', dict(status='partial_failure', failed_segments=1)),
        ('held', dict(reason_code='batch_unit_held')),
        ('queued', dict(status='queued', lane='backfill')),
        ('false', dict(status='completed', result=dict(RESULT, speech_detected_no_text=False))),
        ('true', dict(status='completed', result=dict(RESULT, speech_detected_no_text=True))),
        ('empty-lane', dict(status='queued', lane='')),
        ('failed-empty', dict(status='failed', result={}, error='')),
        ('stalled', dict(status='processing', reason_code='batch_artifact_missing')),
        ('open', dict(reason_code='source_alignment_pending')),
    ]:
        query = {'open': '?surface_open=on', 'queued': '?surface_open=no', 'one': '?surface_open=0&surface_open=1'}
        yield name, 'legacy' + query.get(name, ''), {}, json.dumps(base | fields, separators=(',', ':'))
    archive = {
        'sync_retired_handles_dev/archive': dict(uid=UID, job_id='archive', content_id='c'),
        'sync_retired_handle_owners_dev/' + UID: dict(enabled=True),
        USER: dict(active=True),
    }
    yield 'retired', 'archive', archive
    yield 'blocked-retired', 'archive', archive | {AUTH: dict(blocked=True)}
    view = dict(status='completed', total_segments=1, successful_segments=1, result=RESULT)
    row = dict(engine='go', job_id='bp_go_old', engine_epoch=1, privacy_generation=4, batch_go=dict(status=view))
    docs = {
        USER: dict(active=True),
        AUTH: dict(generation=4, memo_token='1' * 32, memo_schema=1, blocked=False, purging=False),
        'batch_pipeline_privacy_global/epoch': dict(frozen=False),
        LEDGER + 'a': row,
    }
    for label, status in [
        ('invalid-retry', dict(view, retry_at='x')),
        ('bool-retry', dict(view, retry_at=True)),
        ('string-retry', dict(view, retry_at='200')),
        ('empty-reason', dict(view, reason_code='')),
        ('empty-error', dict(view, error='')),
        (
            'numeric',
            dict(
                view,
                total_files='1',
                retry_after=' 5 ',
                poll_after_ms='1000.0',
                total_segments='2',
                successful_segments=False,
            ),
        ),
        ('malformed', dict(view, status=7)),
        ('empty', dict(view, status='')),
        ('null-count', dict(view, total_files=None)),
        ('null-lane', dict(view, lane=None)),
        ('null-list', dict(view, result=dict(RESULT, errors=None))),
        ('missing', dict(view, status='failed', reason_code='batch_artifact_missing')),
        ('empty-result', dict(view, result={})),
        ('strings', dict(view, result=dict(RESULT, held_audio='on', speech_detected_no_text='no'))),
        ('missing-privacy', dict(view, privacy_blocked=True)),
        ('mismatched-id', dict(view, job_id='old')),
        ('redacted', dict(view, completed_at=123, errors=['a'], speech_seconds=3.5)),
        ('custom', dict(view, status='future', error='an error')),
        ('allowance', dict(view, status='processing', reason_code='allowance_held', poll_after_ms=3000)),
        ('source', dict(view, status='processing', reason_code='source_alignment_pending', poll_after_ms=2000)),
    ]:
        yield 'view-' + label, 'bp_go_old', docs | {LEDGER + 'a': dict(row, batch_go=dict(status=status))}
    for label, status in [
        ('bad-result', dict(view, result=['a'])),
        ('bad-retry', dict(view, retry_at='x')),
        ('no-count', dict(status='failed')),
    ]:
        yield 'view-cancel-' + label, 'bp_go_old', docs | {
            LEDGER + 'a': dict(row, status='owner_cancelled', batch_go=dict(status=status))
        }
    for name, change in [
        ('view', {}),
        ('view-retry', {LEDGER + 'a': dict(row, batch_go=dict(status=dict(view, retry_at=1.5)))}),
        ('view-memo-null', {AUTH: dict(docs[AUTH], memo_blocked=None)}),
        ('view-frozen', {'batch_pipeline_privacy_global/epoch': dict(frozen=True)}),
        ('view-pending', {LEDGER + 'a': dict(row, batch_go=dict(status=dict(view, privacy_blocked=1)))}),
        ('ambiguous', {LEDGER + 'b': row}),
        ('blocked', {AUTH: dict(blocked=True)}),
        ('cancelled', {LEDGER + 'a': dict(row, status='owner_cancelled')}),
        ('pending', {LEDGER + 'a': dict(row, batch_go={})}),
        ('other-engine', {LEDGER + 'a': dict(row, engine='python')}),
        (
            'subject',
            {
                LEDGER + 'a': dict(row, batch_go=dict(status=view, status_subjects=['one'])),
                USER + '/deleted_conversations/one': dict(deleted=True),
            },
        ),
    ]:
        yield name, 'bp_go_old', docs | change
    frame = dict(capture_root='root', clock_epoch=0, start=2, end=8, status='text')
    framed = dict(view, result=dict(RESULT, frame_outcomes_v1=[frame]))
    for label in ('frames-view', 'baseline-view'):
        yield label, 'bp_go_old', docs | {LEDGER + 'a': dict(row, batch_go=dict(status=framed))}
    intake = dict(owner_id=UID, content_id='a', lane='fresh', total_files=1, segment_ids=['s'])
    docs = {USER: dict(active=True), INTAKE + 'bp_job': intake, JOB + 's': dict(state='queued')}
    for name, (path, _) in DEADLINES.items():
        yield name, path, docs if path == 'bp_job' else {}
    for label, suffix in [
        ('true', 'true'),
        ('false', 'false'),
        ('on', 'on'),
        ('off', 'off'),
        ('one', '1'),
        ('zero', '0'),
        ('empty', ''),
        ('last-valid', 'bad&surface_open=true'),
        ('last-invalid', 'true&surface_open=bad'),
    ]:
        yield 'surface-' + label, 'bp_job?surface_open=' + suffix, docs
    yield 'intake-cancel-minimal', 'bp_job', docs | {INTAKE + 'bp_job': dict(owner_id=UID, owner_cancelled_at=1)}
    for field in intake:
        for label, row in [
            ('absent', {key: value for key, value in intake.items() if key != field}),
            ('null', intake | {field: None}),
        ]:
            yield 'intake-' + field + '-' + label, 'bp_job', docs | {INTAKE + 'bp_job': row}
    for name, change in [
        ('files-string', dict(total_files='3')),
        ('files-number', dict(total_files=2.0)),
        ('files-fraction', dict(total_files=2.5)),
        ('files-boolean', dict(total_files=True)),
        ('files-negative', dict(total_files=-1)),
        ('files-text', dict(total_files='no')),
        ('lane-empty', dict(lane='')),
        ('lane-other', dict(lane='other')),
        ('lane-number', dict(lane=1)),
        ('content-empty', dict(content_id='')),
        ('segments-empty', dict(segment_ids=[])),
        ('segments-absent-job', dict(segment_ids=['unknown'])),
        ('segments-scalar', dict(segment_ids='s')),
        ('segments-repeat', dict(segment_ids=['s', 's'])),
        ('segments-invalid', dict(segment_ids=[None])),
        ('segments-number', dict(segment_ids=1)),
    ]:
        yield 'intake-' + name, 'bp_job', docs | {INTAKE + 'bp_job': intake | change}
    restricted = docs | {AUTH: dict(blocked=True)}
    for label, pct in [('off', 0), ('on', 100), ('invalid', True), ('low', 1), ('high', 99)]:
        yield 'lever-' + label, 'bp_job', restricted, '', json.dumps({'bpp_status_skip': pct})
    yield 'lever-json', 'bp_job', restricted, '', '{'
    strict = '{"bpp_status_skip":0}'
    for name, change in [
        ('allowed', {}),
        ('blocked', {AUTH: dict(blocked=True)}),
        ('generation', {AUTH: dict(generation=3)}),
        ('deleted', {USER + '/deleted_conversations/one': dict(deleted=True)}),
    ]:
        authority = {USER: dict(active=True), AUTH: dict(generation=1)} | change
        fields = dict(conversation_id='one', privacy_generation=1)
        yield 'strict-wal-' + name, 'bp_wh_test', authority | {INTAKE + 'bp_wh_test': wal | fields}, '', strict
        yield 'strict-batch-' + name, 'bp_job', docs | authority | {
            JOB + 's': dict(state='queued', **fields)
        }, '', strict
    from utils.batch_pipeline import backlog_release

    for state in ['open', 'closed', 'stale', 'bad', 'fresh']:
        backlog_release._observed.clear()
        gate = dict(
            state=state if state in ('closed', 'open') else 'open',
            tokens_used=0,
            rate_per_hour=100,
            reach_seconds=0,
            window=0,
            updated_at=int(time.time()) if state != 'stale' else 1,
        )
        if state == 'bad':
            gate['extra'] = True
        yield 'heartbeat-' + state, 'bp_job', docs | {
            JOB + 's': dict(state='result_ready', stt_route=dict(stt_route='provider'), fresh_capture=state == 'fresh'),
            'batch_pipeline_dev_backlog_release/gate': gate,
        }
    complete = {JOB + 's': dict(state='committed'), LEDGER + 'a': dict(status='completed', result=RESULT)}
    from utils.batch_pipeline.repair_lineage import lineage_record

    claim = dict(capture_root='root', clock_epoch=0, source_frame_start=2, frame_count=8)
    runs = [['root', 0, 2, 10, 100, 20]]
    text = {'s': {'0': dict(of=1, uri='fixture', spans=[102, 140, 180, 201])}}
    evidence = dict(
        intake,
        repair_lineage=lineage_record(dict(capture_evidence_claims={'a': claim})),
        frame_outcome_runs_v1=json.dumps({'s': runs}),
        frame_outcome_text_v1=text,
    )
    unit = dict(state='committed', segment_id='s', result=dict(outcome='success', result_uri='fixture'))
    for name, job_change, row_change in [
        ('baseline', {}, {}),
        ('frames-text', {}, {}),
        ('frames-silence', dict(result=dict(outcome='silence')), {}),
        ('frames-unknown', dict(result=dict(outcome='unknown')), {}),
        ('frames-shadow', dict(shadow=True), {}),
        ('frames-operator', dict(speech_redrive=dict(state='pending')), {}),
        ('frames-recovered', dict(recovery_state='recovered'), {}),
        ('frames-missing', {}, dict(frame_outcome_text_v1={})),
        ('frames-wrong', {}, dict(frame_outcome_text_v1={'s': {'0': dict(of=1, uri='old', spans=[0, 500])}})),
        ('frames-malformed', {}, dict(frame_outcome_runs_v1='{')),
        ('frames-claim', {}, dict(repair_lineage='{}')),
        ('frames-overlap', {}, dict(frame_outcome_runs_v1=json.dumps({'s': runs * 2}))),
        ('frames-outside', {}, dict(frame_outcome_runs_v1=json.dumps({'s': [['root', 0, 2, 11, 100, 20]]}))),
        (
            'frames-split',
            {},
            dict(
                frame_outcome_runs_v1=json.dumps(
                    {
                        's': [
                            ['root', 0, 6, 10, 180, 20],
                            ['root', 0, 2, 6, 100, 20],
                        ]
                    }
                )
            ),
        ),
    ]:
        yield name, 'bp_job', docs | complete | {INTAKE + 'bp_job': evidence | row_change, JOB + 's': unit | job_change}
    member = dict(
        intake,
        coalesce_group='g',
        job_id='bp_job',
        conversation_id='one',
        privacy_generation=0,
        original_units=1,
        files=2,
    )
    group = dict(owner_id=UID, content_id='b', lane='backfill', total_files=4, segment_ids=['x', 'y'])
    admitted = dict(dispatch_protocol='batch_v1', job_id='bp_job', status='processing')
    probe = dict(conversation_id='target', files=[dict(name='frame_1750000000.bin', sha256='c' * 64)])
    plain = dict(intake, content_id=content)
    for label, row in [
        ('missing-owner', {k: v for k, v in plain.items() if k != 'owner_id'}),
        ('missing-content', {k: v for k, v in plain.items() if k != 'content_id'}),
        ('missing-lane', {k: v for k, v in plain.items() if k != 'lane'}),
        ('missing-files', {k: v for k, v in plain.items() if k != 'total_files'}),
        ('lane-null', dict(plain, lane=None)),
        ('lane-number', dict(plain, lane=1)),
        ('files-text', dict(plain, total_files='3')),
        ('files-bool', dict(plain, total_files=True)),
        ('files-float', dict(plain, total_files=2.5)),
        ('files-null', dict(plain, total_files=None)),
        ('segments-null', dict(plain, segment_ids=None)),
        ('segments-scalar', dict(plain, segment_ids='s')),
        ('canceled', dict(owner_id=UID, owner_cancelled_at=1)),
    ]:
        data = docs | {LEDGER + content: admitted, INTAKE + 'bp_job': row}
        yield 'probe-intake-' + label, 'probe', data, '', '', None, probe
    for n in (125, 126):
        job_id = 'bp_' + 'Ω' * n
        data = {USER: docs[USER], LEDGER + content: dict(admitted, job_id=job_id), INTAKE + job_id: plain}
        yield 'utf8-' + str(n), job_id, data
        yield 'probe-utf8-' + str(n), 'probe', data, '', '', None, probe
    ready = docs | {
        INTAKE + 'bp_job': dict(member, content_id=content, coalesce_target='bp_group', original_units=3),
        INTAKE + 'bp_group': group,
        LEDGER + content: admitted,
        LEDGER + 'b': dict(status='completed', result=dict(RESULT, total_segments=2), completed_at=1750000020.0),
        JOB + 'x': dict(state='committed'),
        JOB + 'y': dict(state='committed'),
    }
    for label, extra in [
        ('complete', {}),
        ('simple', {LEDGER + 'b': dict(status='completed', result=RESULT)}),
        (
            'empty',
            {
                LEDGER
                + 'b': dict(status='completed', result=dict(RESULT, new_memories=[], speech_detected_no_text=False))
            },
        ),
        ('invalid-prior', {LEDGER + content: dict(admitted, status='completed', result={})}),
        (
            'deleted-result',
            {
                LEDGER + 'b': dict(status='completed', result=dict(RESULT, new_memories=['removed'])),
                USER + '/deleted_conversations/removed': dict(deleted=True),
            },
        ),
        ('frames', {INTAKE + 'bp_group': dict(evidence, content_id='b'), JOB + 's': unit}),
        ('frames-off', {INTAKE + 'bp_group': dict(evidence, content_id='b'), JOB + 's': unit}),
        ('archived', {LEDGER + content: dict(admitted, status='completed', result=RESULT)}),
        ('cancelled', {LEDGER + content: dict(admitted, status='owner_cancelled')}),
        ('blocked', {AUTH: dict(blocked=True)}),
        ('deleted', {USER + '/deleted_conversations/one': dict(deleted=True)}),
        ('other', {INTAKE + 'bp_group': dict(group, owner_id='other')}),
        ('missing', {INTAKE + 'bp_group': {}}),
        ('deleting', {'account_deletions/' + UID: dict(wipe_status='pending')}),
        ('pending', {LEDGER + 'b': {}, JOB + 'x': dict(state='leased')}),
    ]:
        yield 'probe-group-' + label, 'probe', ready | extra, '', '', None, probe
    for name, change in [
        ('absent', {}),
        ('running', {INTAKE + 'bp_group': group, JOB + 'x': dict(state='leased')}),
        ('other', {INTAKE + 'bp_group': dict(group, owner_id='other')}),
        ('failed', {INTAKE + 'bp_group': group, JOB + 'y': dict(state='quarantined')}),
        (
            'held',
            {INTAKE + 'bp_group': group, JOB + 'y': dict(state='allowance_held'), JOB + 'x': dict(state='committed')},
        ),
        ('blocked', {INTAKE + 'bp_group': group, JOB + 'x': dict(audio_erased_at=1)}),
    ]:
        yield 'group-' + name, 'bp_job', docs | {
            INTAKE + 'bp_job': dict(member, coalesce_target='bp_group', original_units=3)
        } | change
    for name, update in [
        ('record-off', dict(private_cloud_sync_enabled=False)),
        ('record-custom', dict(uses_custom_stt=True)),
        ('record-discarded', dict(discarded=True)),
    ]:
        yield name, 'bp_job', docs | complete | {
            USER: dict(private_cloud_sync_enabled=False),
            USER + '/conversations/one': dict(record_lane_owner='batch_live_v1', private_cloud_sync_enabled=True)
            | update,
        }
    yield 'member', 'bp_job', docs | {INTAKE + 'bp_job': member}
    yield 'member-settled', 'bp_job', docs | complete | {INTAKE + 'bp_job': member}
    yield 'member-blocked', 'bp_job', docs | {INTAKE + 'bp_job': member, AUTH: dict(blocked=True)}
    for name, change in [
        ('batch', {}),
        ('other', {INTAKE + 'bp_job': dict(intake, owner_id='uid-test-other')}),
        ('many', {INTAKE + 'bp_job': dict(intake, segment_ids=['s', 't']), JOB + 't': dict(state='leased')}),
        ('locked', {AUTH: dict(purging=True)}),
        ('generation', {JOB + 's': dict(privacy_generation=3)}),
        ('erased', {JOB + 's': dict(audio_erased_at=1)}),
        ('cancel', {INTAKE + 'bp_job': dict(intake, owner_cancelled_at=1)}),
        ('result-blocked', complete | {AUTH: dict(blocked=True)}),
        ('result-generation', complete | {JOB + 's': dict(state='committed', privacy_generation=42)}),
        ('result-purging', complete | {AUTH: dict(purging=True)}),
        ('success', complete),
        (
            'result-false',
            complete | {LEDGER + 'a': dict(status='completed', result=dict(RESULT, speech_detected_no_text=False))},
        ),
        (
            'result-revoked',
            complete
            | {
                USER: dict(private_cloud_sync_enabled=False),
                USER + '/conversations/one': dict(record_lane_owner='batch_live_v1', private_cloud_sync_enabled=True),
            },
        ),
        (
            'result-malformed',
            complete | {LEDGER + 'a': dict(status='completed', result=dict(RESULT, failed_segments=1))},
        ),
        (
            'result-explicit-empty',
            complete
            | {
                LEDGER
                + 'a': dict(
                    status='completed',
                    result=dict(RESULT, outcome='expected_silence', total_segments=0, new_memories=[]),
                )
            },
        ),
        (
            'allowance-committed',
            {
                INTAKE + 'bp_job': dict(intake, segment_ids=['s', 't']),
                JOB + 's': dict(state='committed'),
                JOB + 't': dict(state='allowance_held'),
            },
        ),
        ('held-open', {JOB + 's': dict(state='quarantine_parked', speech_redrive=dict(state='prepared'))}),
        (
            'held-sibling',
            {INTAKE + 'bp_job': dict(intake, segment_ids=['s', 't']), JOB + 's': dict(state='quarantine_parked')},
        ),
        ('held-terminal', {JOB + 's': dict(state='dead', dead_letter_reason='held_expired')}),
        ('repair-missing', {JOB + 's': dict(artifact_disposition=dict(state='missing'))}),
        (
            'expired-client',
            {JOB + 's': dict(state='dead', dead_letter_reason='input_expiring', input_expiring_leg='gpu')},
        ),
        ('deleted', complete | {USER + '/deleted_conversations/one': dict(deleted=True)}),
        ('allowance', {JOB + 's': dict(state='allowance_held')}),
        ('parked', {JOB + 's': dict(state='quarantine_parked')}),
        ('quarantine', {JOB + 's': dict(state='quarantined')}),
        ('recovering', {JOB + 's': dict(state='quarantined', recovery_state='running')}),
        ('missing', {JOB + 's': dict(artifact_disposition=dict(state='missing'))}),
        ('repair', {JOB + 's': dict(state='dead', dead_letter_reason='input_expiring')}),
        (
            'held-partial',
            {
                LEDGER
                + 'a': dict(
                    status='partial', result=dict(RESULT, outcome='partial', failed_segments=1, held_segments=1)
                )
            },
        ),
    ]:
        yield name, 'bp_job', docs | change


@contextmanager
def backend(**env):
    host = os.environ['FIRESTORE_EMULATOR_HOST']
    addr, port = os.environ['REDIS_TEST_ADDR'].split(':')
    assert host.startswith('127.0.0.1:') and addr == '127.0.0.1' and not os.getenv('GOOGLE_APPLICATION_CREDENTIALS')
    store = redis.Redis(host=addr, port=int(port), password=os.environ['REDIS_TEST_PASSWORD'])
    sys.path.insert(0, str(parity.E2E_DIR))
    from fakes import redis as harness

    harness.setup_fake_redis = lambda: store
    harness.get_fake_redis = lambda: store
    project = 'demo-sync-poll'
    emulator = parity.Emulator(host, project)
    stub = parity.ProviderStub([])
    blocked = parity._Blocked()
    try:
        api, _ = parity._hermetic_app(project, stub, blocked, 'synchttp', {'OMI_ENV_STAGE': 'dev', **env})
        yield TestClient(api, raise_server_exceptions=False), emulator, store
        assert not blocked.attempts and not stub.calls
    finally:
        stub.close()


def seed_docs(emulator, docs):
    from google.cloud.firestore_v1._helpers import encode_dict
    from google.cloud.firestore_v1.types import Document

    emulator.seed(
        {key: json.loads(Document.to_json(Document(fields=encode_dict(value)))) for key, value in docs.items()}
    )


def commits():
    from utils.sync.held_local_replay import owner_key_for, deterministic_conversation_id

    owner = owner_key_for(UID)
    hold = 'batch_pipeline_dev_allowance_holds/' + owner
    job = dict(
        owner_id=UID,
        owner_key=owner,
        state='allowance_held',
        capture_at=1750000000.0,
        duration_seconds=2.5,
        privacy_generation=1,
        segment_id='a',
    )
    docs = {
        USER: dict(data_protection_level='standard'),
        JOB + 'a': job,
        hold: dict(active=True, held_count=1),
        AUTH: dict(generation=1, blocked=False, purging=False, memo_schema=1, memo_token='b' * 32, memo_blocked=False),
    }
    seg = dict(text='  first words ', start=0.0, end=1.5)
    body = dict(segment_ids=['a'], segments=[seg], client_session_id='session')
    linked = dict(job, conversation_id='one', projection_binding=dict(record_origin=True))
    replay = dict(linked, state='privacy_blocked', local_replay_conversation_id='one')
    target = USER + '/conversations/one'
    tomb = USER + '/deleted_conversations/one'
    cid = deterministic_conversation_id(UID, 'session')
    row = dict(
        id='one',
        status='completed',
        data_protection_level='standard',
        transcript_segments=[],
        transcript_segments_compressed=False,
        structured=dict(title='', overview=''),
        language='en',
    )
    pending = {JOB + 'a': linked, target: row}
    done = {JOB + 'a': replay, target: dict(row, local_replay_unit_ids=['a'])}
    two = dict(
        body,
        segment_ids=['b', 'a', 'a'],
        segments=[
            dict(seg, text='second', start=2, end=3),
            seg,
            dict(seg, text='FIRST  WORDS', start=0.001),
            dict(seg, text='   '),
        ],
        language='de',
    )
    jobs = {JOB + 'b': dict(job, segment_id='b', capture_at=1750000003.0), hold: dict(active=True, held_count=3)}
    for label, request, changes in [
        ('create', body, {}),
        ('enhanced', body, {USER: dict(data_protection_level='enhanced')}),
        ('many', two, jobs),
        (
            'time',
            dict(
                body,
                started_at='2026-04-05T06:08:00-07:00',
                finished_at='2026-04-05T13:10:00Z',
                segments=[
                    dict(
                        seg,
                        text='你好 世界',
                        start=0.1,
                        end=1.0,
                        speaker_id=2,
                        speaker='Ann',
                        is_user=True,
                        stt_provider='mini',
                        extra=1,
                    )
                ],
            ),
            {},
        ),
        ('no-bounds', body, {JOB + 'a': dict(job, capture_at=None)}),
        ('disabled-cloud', body, {USER: dict(data_protection_level='standard', private_cloud_sync_enabled=False)}),
        ('current-session', body, {USER + '/conversations/' + cid: dict(row, id=cid, local_replay_unit_ids=['z'])}),
        ('default-level', body, {USER: dict(private_cloud_sync_enabled=True)}),
        ('unversioned', body, {JOB + 'a': {k: v for k, v in job.items() if k != 'privacy_generation'}}),
        ('live-unversioned', body, pending | {JOB + 'a': dict(linked, privacy_generation=None)}),
        (
            'unversioned-many',
            two,
            jobs
            | {
                JOB + 'a': dict(job, privacy_generation=None),
                JOB + 'b': dict(jobs[JOB + 'b'], privacy_generation=None),
            },
        ),
        ('generation', body, {JOB + 'a': dict(job, privacy_generation=9)}),
        ('stale-target', body, pending | {JOB + 'a': dict(linked, privacy_generation=9)}),
        (
            'old-source',
            body,
            pending
            | {target: dict(row, structured=dict(title='Mine', overview='Hello', foo=3), local_replay_unit_ids=['z'])},
        ),
        ('retained', body, pending | {target: dict(row, retained_without_transcription_at=1)}),
        (
            'corrupt',
            body,
            pending | {target: dict(row, transcript_segments='oops', transcript_segments_compressed=True)},
        ),
        ('enhanced-rejoin', body, pending | {target: dict(row, data_protection_level='enhanced')}),
        ('no-hold', body, {hold: dict(active=False, held_count=0)}),
        ('partial-receipt', two, jobs | done),
        ('zero-span', dict(body, segments=[dict(seg, start=2, end=2)]), {}),
        (
            'loose-types',
            dict(body, segments=[dict(seg, start='1', end='2', speaker_id='1', person_id='abc', is_user='false')]),
            {},
        ),
        ('null-segment', dict(body, segments=[None]), {}),
        ('invalid-date', dict(body, started_at='bad'), {}),
        ('target', dict(body, target_conversation_id='one'), {target: row}),
        ('live', body, pending),
        (
            'voice-expired',
            body,
            pending | {target: dict(row, transcript_segments=[dict(seg, text='past', recurring_voice_id='past')])},
        ),
        (
            'voice-opt-out',
            body,
            pending
            | {
                USER: dict(data_protection_level='standard', save_other_voice_profiles=False),
                target: dict(row, transcript_segments=[dict(seg, text='past', recurring_voice_id='past')]),
            },
        ),
        (
            'voice-empty',
            body,
            pending | {target: dict(row, transcript_segments=[dict(seg, text='past', recurring_voice_id=None)])},
        ),
        ('rejoin', two, pending | jobs | {target: dict(row, transcript_segments=[dict(seg, text='past', start=0.2)])}),
        ('locked', body, pending | {target: dict(row, is_locked=True)}),
        ('corrected', body, pending | {target: dict(row, has_transcript_corrections=True)}),
        ('merged', body, pending | {target: dict(row, sync_merged_into='x')}),
        ('busy', body, pending | {target: dict(row, status='processing')}),
        ('other-target', body, pending | {target: dict(row, owner_id='other')}),
        ('deleted', body, pending | {target: dict(row, deleted=True)}),
        ('missing-target', body, {JOB + 'a': linked}),
        ('tomb', body, pending | {tomb: dict(deleted=True)}),
        ('tomb-create', body, {USER + '/deleted_conversations/' + cid: dict(deleted=True)}),
        ('missing-explicit', dict(body, target_conversation_id='missing'), {}),
        ('other', body, {JOB + 'a': dict(job, owner_id='other')}),
        ('absent', dict(body, segment_ids=['absent']), {}),
        ('already', body, done),
        ('already-lost', body, done | {target: row}),
        ('already-deleted', body, done | {tomb: dict(deleted=True)}),
        ('already-mismatch', dict(body, target_conversation_id='two'), done),
        ('processed', body, {JOB + 'a': dict(job, state='committed', conversation_id='one')}),
        ('not-held', body, {JOB + 'a': dict(job, state='ready')}),
        ('mixed', two, pending | {JOB + 'b': dict(linked, segment_id='b', conversation_id='two')}),
        ('mismatch', dict(body, target_conversation_id='two'), pending),
        ('empty', {}, {}),
        ('empty-ids', dict(body, segment_ids=[]), {}),
        ('empty-text', dict(body, segments=[dict(seg, text='')]), {}),
        ('blank', dict(body, segments=[dict(seg, text='   ')]), {}),
        ('empty-segments', dict(body, segments=[]), {}),
        ('missing-end', dict(body, segments=[dict(text='a', start=0)]), {}),
        ('negative', dict(body, segments=[dict(seg, start=-1)]), {}),
        ('too-many', dict(body, segment_ids=['a'] * 101), {}),
        ('long-session', dict(body, client_session_id='a' * 129), {}),
        ('invalid-id', dict(body, segment_ids=['..']), {}),
        ('invalid-target', dict(body, target_conversation_id='__bad__'), {}),
        ('bad-type', dict(body, segment_ids=[42]), {}),
        ('extra', dict(body, extra=True), {}),
        ('deleting', body, {'account_deletions/' + UID: dict(wipe_status='pending')}),
        ('throttled', body, {}),
        ('unauthenticated', body, {}),
    ]:
        yield 'commit-' + label, 'held-audio/commit', docs | changes, '', '', request


def record_commits():
    instant = datetime.datetime.fromtimestamp(1800000100, datetime.timezone.utc)
    parity.freeze_clock(instant)
    parity.seed_ids(1)
    answers = []
    with backend(ENCRYPTION_SECRET='a' * 32) as (client, emulator, store):
        from database._client import db
        from database.redis_db import _generic_cache_key

        cache = _generic_cache_key('batch_held_audio_summary:' + UID)
        for name, path, docs, _, _, body in commits():
            emulator.clear()
            people = f'people_stats:v1:{UID}:generation'
            protection = f'user:{UID}:data_protection_level'
            store.delete(HELD_COUNTER, people, protection)
            store.set(cache, 'summary')
            if name == 'commit-throttled':
                store.set(HELD_COUNTER, 120, ex=60)
            seed_docs(emulator, docs)
            before = emulator.dump()
            headers = (
                {} if name.endswith('unauthenticated') else {'Authorization': 'Bearer ' + parity.TEST_ADMIN_KEY + UID}
            )
            with parity._request_clock(instant):
                response = client.post('/v2/sync-local-files/' + path, headers=headers, json=body)
            changed = parity.changed_documents(before, emulator.dump())
            after = {key: db.document(key).get().to_dict() for key in changed}
            answer = dict(
                name=name,
                path=path,
                docs=docs,
                input=body,
                status=response.status_code,
                headers=parity._response_headers(response),
                body=parity._response_body(response),
                counter=int(store.get(HELD_COUNTER) or 0),
                changed=after,
                cache=bool(store.get(cache)),
                people=bool(store.get(people)),
                protection=(store.get(protection) or b"").decode(),
            )
            print(name, answer['status'], answer['body'], list(changed), flush=True)
            answers.append(answer)
    HERE.joinpath('commits.json').write_text(
        '[\n'
        + ',\n'.join(
            json.dumps(
                row,
                default=lambda x: (
                    {'$timestamp': x.isoformat()}
                    if hasattr(x, 'isoformat')
                    else {'$bytes': base64.b64encode(x).decode()}
                ),
                separators=(',', ':'),
                sort_keys=True,
            )
            for row in answers
        )
        + '\n]\n'
    )


def main():
    with backend(BUCKET_BATCH_PIPELINE='fixture', SYNC_CONTENT_ID_SECRET='fixture', ENCRYPTION_SECRET='a' * 32) as (
        client,
        emulator,
        store,
    ), tempfile.TemporaryDirectory() as root:
        from utils.other.local_storage import LocalStorageClient
        from utils.batch_pipeline import artifact_policy

        storage = LocalStorageClient(Path(root))
        artifact_policy.create_storage_client = lambda: storage
        answers = []
        for name, path, docs, *seed in cases(storage):
            emulator.clear()
            counter = HELD_COUNTER if path.startswith('held-audio') else COUNTER
            slot = 'dev:sync_backfill:inflight:' + UID
            lease = 'dev:sync_job_lock:legacy'
            store.delete(counter, 'dev:sync_job:legacy', slot, lease)
            if name.startswith('leased-'):
                store.set(lease, 'active-worker')
            if name == 'partial-backfill':
                store.set(slot, 'next-job')
            if name in ('held-throttled', 'wav-throttled'):
                store.set(counter, 120, ex=60)
            if seed and seed[0]:
                store.set('dev:sync_job:legacy', seed[0])
            if name == 'limit':
                store.set(COUNTER, 40, ex=20)
            seed_docs(emulator, docs)
            before = emulator.dump()
            headers = (
                {} if name.endswith('unauthenticated') else {'Authorization': 'Bearer ' + parity.TEST_ADMIN_KEY + UID}
            )
            if name.startswith('repair'):
                headers['X-Omi-Custody-Repair-Protocol'] = '1'
            levers = seed[1] if len(seed) > 1 else ''
            experiments = 'batch_frame_outcomes' if name.startswith('frames-') or name == 'probe-group-frames' else ''
            with patch.dict(
                os.environ,
                FIRESTORE_READ_LEVERS=levers,
                OMI_RELIABILITY_EXPERIMENTS=experiments,
                SYNC_STATUS_READ_DEADLINE_SECONDS=DEADLINES[name][1] if name in DEADLINES else '8',
            ):
                if path == 'probe':
                    headers['X-Omi-Wal-Receipt'] = 'lookup'
                    with parity._request_clock(datetime.datetime.fromtimestamp(1800000100, datetime.timezone.utc)):
                        response = client.put('/v2/sync-local-files', headers=headers, json=seed[3])
                elif name.startswith('deadline-read'):
                    from routers import sync

                    admit = sync.admit_sync_job_poll

                    def slow_admit(uid):
                        allowed = admit(uid)
                        time.sleep(1.1)
                        return allowed

                    with patch.object(sync, 'admit_sync_job_poll', slow_admit):
                        response = client.get('/v2/sync-local-files/' + path, headers=headers)
                else:
                    response = client.get('/v2/sync-local-files/' + path, headers=headers)
            assert store.get(lease) == (b'active-worker' if name.startswith('leased-') else None)
            assert store.get(slot) == (b"next-job" if name == "partial-backfill" else None)
            changed = parity.changed_documents(before, emulator.dump())
            assert not changed or name.startswith('probe-group-'), (name, changed)
            answer = dict(
                name=name,
                path=path,
                docs=docs,
                seed=seed[0] if seed else '',
                status=response.status_code,
                headers=parity._response_headers(response),
                body=parity._response_body(response),
                counter=int(store.get(counter) or 0),
            )
            if path == 'probe':
                if changed:
                    from database._client import db

                    answer['changed'] = {key: db.document(key).get().to_dict() for key in changed}
                answer['input'] = seed[3]
                if 'x-omi-wal-receipt' in response.headers:
                    answer['headers']['x-omi-wal-receipt'] = response.headers['x-omi-wal-receipt']
            if name.startswith('original-') or path == 'probe':
                answer['object'] = seed[2]
            if name.startswith('probe-original-'):
                original = answers[-1]
                assert 'probe-' + original['name'] == name and original['object'] == answer['object']
                del answer['object']
                assert original['docs'].items() <= docs.items()
                answer['docs'] = {k: v for k, v in docs.items() if k not in original['docs']}
            if name.startswith('wav-'):
                if len(seed) > 3:
                    answer['object'] = seed[3]
                answer['sealed'] = base64.b64encode(seed[2]).decode()
                if response.status_code == 200:
                    answer['wav'] = base64.b64encode(response.content).decode()
                    del answer['body']
            if experiments:
                answer['experiments'] = experiments
            if name in DEADLINES:
                answer['deadline'] = DEADLINES[name][1]
            if levers:
                answer['levers'] = levers
            print(name, answer['status'], answer.get('body'), answer['counter'], flush=True)
            answers.append(answer)
        HERE.joinpath('stores.json').write_text(
            '[\n'
            + ',\n'.join(
                json.dumps(
                    row, default=lambda stamp: {'$timestamp': stamp.isoformat()}, separators=(',', ':'), sort_keys=True
                )
                for row in answers
            )
            + '\n]\n'
        )


if __name__ == '__main__':
    record_commits() if '--commits' in sys.argv else main()

"""From backend-go run scripts/with-firestore.sh scripts/with-redis.sh env
PYTHONPATH=. ../backend/.venv/bin/python cmd/apid/testdata/syncupload/record.py.
"""

import asyncio
import base64
import datetime
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

from parity.port_goldens import app as parity

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'statuspoll'))
from record_stores import backend, seed_docs

UID = 'fixture-owner'
USER = 'users/' + UID
HASH = hashlib.sha256(UID.encode()).hexdigest()
OWNER = 'batch_pipeline_dev_owners/' + HASH
BASE = {
    USER: dict(private_cloud_sync_enabled=True, data_protection_level='enhanced', new_free_transcription_grant=True),
    OWNER: dict(batch_engine='go', batch_engine_epoch=2, go_batch_external=True),
    'batch_pipeline_privacy/' + HASH: dict(generation=1, go_batch_custody=True),
}
NAME = 'audio_omimobilebatch_pcm16_16000_1800000000.bin'
TIMES = '?audio_start_seconds=1800000000&audio_end_seconds=1800000065.25'
TARGET = TIMES + '&conversation_id=target'
PATH = '/v2/sync-local-files'
COUNTER = 'rl:dev:sync_job_poll:' + UID
DOC = {USER + '/conversations/target': dict(id='target', owner_id=UID, private_cloud_sync_enabled=True)}
RAW = b'\x08\x00\x00\x00\xff\xff\x22\x00\xc8\x00\xbb\xfd'


def cases():
    v1 = '/v1/sync-local-files'
    yield 'retired', dict(path=v1)
    yield 'retired-unauthenticated', dict(path=v1)
    yield 'retired-deleting', dict(path=v1, docs={'account_deletions/' + UID: dict(wipe_status='pending')})
    yield 'retired-files', dict(path=v1, files=[(NAME, RAW)], query=TARGET)
    yield 'retired-query', dict(path=v1, query='?audio_end_seconds=bad')

    yield 'empty-body', dict()
    yield 'empty', dict(files=[('invalid', b'')])
    yield 'torn-header', dict(files=[('invalid', b'1234')], query=TIMES)
    yield 'empty-repair', dict(files=[('invalid', b'1234')], query='?repair_job_id=')
    yield 'unauthenticated', dict(files=[(NAME, RAW)], query=TIMES)
    yield 'deleting', dict(
        files=[(NAME, RAW)], query=TARGET, docs={'account_deletions/' + UID: dict(wipe_status='pending')}
    )
    yield 'bad-timing', dict(files=[(NAME, RAW)], query='?audio_start_seconds=oops')
    yield 'both-invalid', dict(files=[(NAME, RAW)], query='?audio_start_seconds=X&audio_end_seconds=Y')
    yield 'too-many', dict(files=[(f'test_{1800000000+i}.bin', RAW) for i in range(21)])
    yield 'duplicate', dict(files=[(NAME, RAW), (NAME, RAW)])
    yield 'path', dict(files=[('dir/' + NAME, RAW)])
    yield 'wrong-kind', dict(files=[('test_1800000000.wav', RAW)])
    yield 'bad-clock', dict(files=[('test_bad.bin', RAW)])
    yield 'paused', dict(files=[(NAME, RAW)], query=TIMES, env={'SYNC_BACKFILL_ENABLED': 'false'})
    yield 'standby', dict(files=[(NAME, RAW)], query=TIMES, env={'SYNC_LEDGER_FENCE_MODE': 'standby'})
    fixtures = json.loads((HERE.parents[3] / 'internal/adapters/syncintake/testdata/uploads.json').read_text())
    for fixture in fixtures['uploads']:
        files = [(k, base64.b64decode(v)) for k, v in fixture['files'].items()]
        yield fixture['case'], dict(files=files, query=TIMES)
    yield 'invalid-rate', dict(files=[('t_pcm16_800_1800000000.bin', RAW)], query=TIMES)
    yield 'invalid-frame', dict(files=[('t_fs123_1800000000.bin', RAW)], query=TIMES)
    yield 'millis', dict(files=[(NAME.replace('1800000000', '1800000000000'), RAW)], query=TIMES)
    yield 'with-session', dict(files=[(NAME, RAW)], query=TARGET + '&recording_session_id=rec', docs=DOC)
    yield 'target-locked', dict(
        files=[(NAME, RAW)], query=TARGET, docs={USER + '/conversations/target': dict(id='target', is_locked=True)}
    )
    yield 'target-deleted', dict(
        files=[(NAME, RAW)], query=TARGET, docs={USER + '/deleted_conversations/target': dict(deleted=True)}
    )
    yield 'target-missing', dict(files=[(NAME, RAW)], query=TARGET)
    yield 'start', dict(files=[(NAME, RAW)], query='?audio_start_seconds=1800000000')
    yield 'end', dict(files=[(NAME, RAW)], query='?audio_end_seconds=1800000045')
    yield 'target', dict(files=[(NAME, RAW)], query=TARGET, docs=DOC)
    yield 'with-headers', dict(
        files=[(NAME, RAW)],
        query=TARGET,
        docs=DOC,
        headers={'X-Omi-Wal-Coverage': '1', 'X-Omi-Upload-Journal-Recovery': 'fresh', 'X-Omi-Upload-Recovered': '0'},
    )
    device = {'X-App-Platform': 'ios', 'X-Device-Id-Hash': 'f0123abc', 'X-App-Version': '3.0.1'}
    for label, platform in [
        ('platform', '  iOS '),
        ('desktop', 'linux'),
        ('unknown-platform', 'Fixture'),
        ('long-platform', 'x' * 65),
    ]:
        yield label, dict(files=[(NAME, RAW)], query=TIMES, headers={'X-App-Platform': platform})
    for label, enabled in [('v3', 'on'), ('v3-off', 'off')]:
        yield label, dict(
            files=[(NAME, RAW)],
            query=TARGET,
            docs=DOC,
            headers={'X-App-Platform': 'android'},
            env={'CONVERSATIONS_V3_STAGE': 'all', 'CONVERSATIONS_V3': enabled, 'CONVERSATIONS_V3_HOLDOUT': 'off'},
            redis={'conversations_v3:client_capable:' + UID: '1'},
        )
    yield 'device', dict(
        files=[(NAME, RAW)],
        query=TARGET,
        docs=DOC,
        headers=device
        | {
            'X-Omi-Wal-Coverage': '1',
            'X-Omi-Upload-Trace': 'phone',
            'X-Omi-Upload-Hold': 'released',
            'X-Omi-Upload-Hold-Age-Ms': '1200',
        },
    )
    mobile = device | {
        'X-Omi-Wal-Coverage': '1',
        'X-Omi-Device-Model': 'local',
        'X-Omi-Firmware-Version': '1.0',
        'X-Omi-Upload-Hold': 'fg60',
        'X-Omi-Upload-Measurement-Seal-Age-Ms': '250',
        'X-Omi-Upload-Wal-Seal-Age-Ms': '251',
        'X-Omi-Upload-Journal-Recovery': 'fresh',
        'X-Omi-Upload-Recovered': '0',
    }
    for label, extra in [
        ('mobile-combined', {}),
        ('mobile-control', {'X-Omi-Batch-Silence-Arm': 'control'}),
        ('mobile-treatment', {'X-Omi-Batch-Silence-Arm': 'treatment'}),
        ('python-mobile-phone', {'X-Omi-Phone-First': '1'}),
        ('python-mobile-manifest', {'X-Omi-Sync-Capture-Manifest': 'bad', 'X-Omi-Wal-Retry': '1'}),
    ]:
        yield label, dict(files=[(NAME, RAW)], query=TARGET, docs=DOC, headers=mobile | extra)
    place = dict(google_place_id='synthetic', latitude=0.0, longitude=0.0)
    for label, location in [
        ('minimal', place),
        (
            'full',
            dict(
                place,
                id=0,
                address='test',
                location_type='test',
                accuracy=1.5,
                altitude=-2.0,
                capture_source='last_known_position',
                captured_at='2026-01-01T01:00:00.123456Z',
            ),
        ),
        ('manual', dict(place, latitude=-90, longitude=180, capture_source='manual')),
        ('invalid-latitude', dict(place, latitude=91)),
        ('invalid-source', dict(place, capture_source='test')),
        ('negative', dict(place, accuracy=-1)),
    ]:
        prefix = 'python-' if label in ('invalid-latitude', 'invalid-source', 'negative') else ''
        yield prefix + 'geo-' + label, dict(
            files=[(NAME, RAW)],
            query=TARGET,
            docs=DOC,
            headers=(
                {'X-Omi-Conversation-Geolocation': json.dumps(location), 'X-App-Platform': 'ios'}
                if not prefix
                else {'X-Omi-Conversation-Geolocation': json.dumps(location)}
            ),
        )
    for label, key, value in [
        ('phone-off', 'Phone-First', '0'),
        ('device-model', 'Device-Model', 'local'),
        ('firmware', 'Firmware-Version', '1.0'),
    ]:
        yield label, dict(files=[(NAME, RAW)], query=TARGET, docs=DOC, headers={'X-Omi-' + key: value})
    for label, key, value in [
        ('phone', 'Phone-First', '1'),
        ('journal', 'Upload-Journal-Recovery', 'recovered'),
        ('recovered', 'Upload-Recovered', '1'),
        ('manifest', 'Sync-Capture-Manifest', 'bad'),
        ('evidence', 'Capture-Evidence', 'bad'),
        ('repair', 'Wal-Retry', 'bad'),
        ('coverage-recovery', 'Wal-Coverage-Recovery', 'bad'),
        ('location', 'Conversation-Geolocation', 'bad'),
        ('silence-arm', 'Batch-Silence-Arm', '1'),
    ]:
        yield 'python-header-' + label, dict(
            files=[(NAME, RAW)], query=TARGET, docs=DOC, headers={'X-Omi-' + key: value}
        )
    for label, query in [
        ('session-empty', 'recording_session_id='),
        ('end-id', 'end_id=end'),
        ('end-empty', 'end_id='),
        ('end-alias', 'capture_end_id=end'),
        ('extra', 'future_key=1'),
        ('bad-target', 'conversation_id=bad%2Fid'),
        ('no-target', 'conversation_id='),
        ('epoch', 'audio_start_seconds=0'),
    ]:
        yield 'python-query-' + label, dict(files=[(NAME, RAW)], query=TIMES + '&' + query)
    for label, headers in [('phone', {'X-Omi-Phone-First': '1'}), ('server', {})]:
        yield 'python-allowance-' + label, dict(
            files=[(NAME, RAW)],
            query=TIMES,
            headers=headers,
            env={'CLOUD_ADMISSION_GATE_ENABLED': 'true', 'OMI_FLAGS_FIRESTORE_PROJECT': 'demo-sync-poll'},
            docs={
                USER: dict(BASE[USER], new_free_transcription_grant=False),
                'omi_flags/cloud_admission_gate': dict(active=True, allow_uids=[UID]),
            },
        )
    for label, stamp in [('early', '1500000000'), ('future', '1850000000')]:
        yield 'python-clock-' + label, dict(files=[(NAME.replace('1800000000', stamp), RAW)], query=TARGET, docs=DOC)
    yield 'edge-count', dict(files=[(f'test_pcm16_16000_{1800000000+i}.bin', RAW) for i in range(20)], query=TIMES)
    yield 'reversed', dict(files=[(NAME, RAW)], query='?audio_end_seconds=1&audio_start_seconds=12')
    yield 'outside', dict(files=[(NAME.replace('1800000000', '1789999900'), RAW)], query=TIMES)
    yield 'non-finite', dict(files=[(NAME, RAW)], query='?audio_end_seconds=NaN')
    yield 'repair-id', dict(files=[(NAME, RAW)], query='?repair_job_id=bp_missing')
    for fmt in ['pcm8_8000', 'pcm8_16000', 'pcm16_8000', 'pcm16_12000', 'pcm16_24000', 'pcm16_48000']:
        yield fmt, dict(files=[(NAME.replace('pcm16_16000', fmt), RAW)], query=TIMES)
    yield 'retry', dict(files=[(NAME, RAW)], query=TIMES)
    yield 'retry-target', dict(
        files=[(NAME, RAW)], query=TARGET, docs=DOC, env={'GO_BATCH_SESSION_RECEIPT_LOOKUP': 'on'}
    )
    yield 'collision', dict(files=[(NAME[:-4] + '_u2.bin', RAW)], query=TIMES)
    yield 'mixed', dict(files=[('invalid', b'1234'), (NAME, RAW)], query=TIMES)
    claim = dict(name=NAME, sha256=hashlib.sha256(RAW).hexdigest())
    probe = dict(conversation_id='target', files=[claim])
    for name, body in [
        ('plain', probe),
        ('fields', {}),
        ('empty', dict(probe, files=[])),
        ('pattern', dict(probe, files=[dict(claim, sha256='bad')])),
    ]:
        yield 'put-' + name, dict(method='PUT', body=body)
    for value in ['lookup', 'prepare']:
        yield 'put-recovery-' + value, dict(method='PUT', body=probe, headers={'X-Omi-Wal-Coverage-Recovery': value})
    from utils.sync.content_id import sync_content_id_from_claims

    content = sync_content_id_from_claims(UID, [(NAME, claim['sha256'])])
    from utils.sync.capture_manifest import issue_coverage_ticket, issue_retry_handle

    owner = 'a' * 64
    key = 'b' * 64
    ticket = issue_coverage_ticket(UID, 'ios_f0123abc', 'target', content, owner, key, len(RAW), 1800000170)
    with parity._request_clock(datetime.datetime.fromtimestamp(1800000100, datetime.timezone.utc)):
        handle = issue_retry_handle(UID, 'ios_f0123abc', 'target', [claim])
    memo = 'cache:' + base64.b64encode(f'sync:record_wait:v1:{UID}:target'.encode()).decode()
    for name, extra, seed in [
        ('ticket', {'X-Omi-Wal-Coverage': ticket}, {'sync:record_coverage_wait:v2:' + key: '1'}),
        ('ticket-miss', {'X-Omi-Wal-Coverage': ticket}, {}),
        ('reservation', {'X-Omi-Wal-Retry': handle}, {memo: '{"reason":"reservation_pending"}'}),
        (
            'empty-coverage',
            {'X-Omi-Wal-Retry': handle, 'X-Omi-Wal-Coverage': ''},
            {memo: '{"reason":"reservation_pending"}'},
        ),
        ('bad-handle', {'X-Omi-Wal-Retry': 'bad'}, {memo: '{"reason":"reservation_pending"}'}),
    ]:
        yield 'put-' + name, dict(
            method='PUT',
            body=probe,
            docs=DOC,
            headers=device | extra,
            redis=seed,
            env={'SYNC_RECORD_COVERAGE_PRECHECK_PERCENT': '100', 'RECORD_WAL_HANDOFF_ENABLED': 'false'},
        )
    for engine in ('python', 'to_go', 'to_python'):
        yield 'lookup-' + engine, dict(
            method='PUT',
            body=probe,
            headers={'X-Omi-Wal-Receipt': 'lookup'},
            docs={OWNER: dict(batch_engine=engine, batch_engine_epoch=2, go_batch_external=engine != 'python')},
        )
    ledger = USER + '/sync_content_ledger_dev/' + content
    job = 'bp_lookup'
    intake = {
        'owner_id': UID,
        'job_id': job,
        'segment_ids': ['seg'],
        'content_id': content,
        'total_files': 1,
        'lane': 'backfill',
    }
    cold = {OWNER: dict(batch_engine='python', batch_engine_epoch=2)}
    yield 'python-cold-staged', dict(
        files=[(NAME, RAW)],
        query=TIMES,
        docs=BASE | cold,
        env={'BATCH_PIPELINE_PERCENT': '100', 'BUCKET_BATCH_PIPELINE': 'fixture', 'ENCRYPTION_SECRET': 'a' * 32},
    )
    yield 'python-cold', dict(files=[(NAME, RAW)], query=TIMES, docs=cold, env={'BATCH_PIPELINE_PERCENT': '100'})
    for state in ('queued', 'owner_cancelled', 'missing', 'held', 'active', 'completed'):
        prior = dict(
            status=state if state in ('owner_cancelled', 'completed') else 'processing',
            dispatch_protocol='batch_v1',
            job_id=job,
        )
        if state == 'completed':
            prior['result'] = dict(
                new_memories=['existing'], updated_memories=[], total_segments=1, failed_segments=0, errors=[]
            )
        docs = {
            OWNER: dict(batch_engine='python', batch_engine_epoch=2),
            ledger: prior,
        }
        if state != 'missing':
            docs['batch_pipeline_dev_intakes/' + job] = intake
            docs['batch_pipeline_dev_jobs/seg'] = dict(
                state={'held': 'allowance_held', 'completed': 'committed', 'active': 'leased'}.get(state, 'queued'),
                privacy_generation=1,
            )
        if state == 'queued':
            yield 'python-mobile-prior', dict(
                files=[(NAME, RAW)], query=TIMES, headers=mobile, docs=docs, env={'BATCH_PIPELINE_PERCENT': '100'}
            )
            yield 'python-warming', dict(files=[(NAME, RAW)], query=TIMES, docs=docs)
        yield 'python-' + state, dict(
            files=[(NAME, RAW)], query=TIMES, docs=docs, env={'BATCH_PIPELINE_PERCENT': '100'}
        )
    yield 'python-repeated', dict(files=[(NAME, RAW)], query=TIMES + '&audio_end_seconds=1800000010')
    yield 'python-extra', dict(files=[(NAME, RAW)], query=TIMES, headers={'X-Omi-Upload-Future': '1'})
    for name, change in [
        ('found', {}),
        ('cancelled', dict(status='owner_cancelled')),
        ('missing', dict(artifact_missing_units=['seg'])),
        ('other', {}),
        ('held', {}),
        ('failed', {}),
    ]:
        docs = {
            ledger: dict(dispatch_protocol='batch_v1', job_id=job, **change),
            'batch_pipeline_dev_intakes/' + job: dict(intake, owner_id='another' if name == 'other' else UID),
            'batch_pipeline_dev_jobs/seg': dict(
                state={'held': 'allowance_held', 'failed': 'quarantined'}.get(name, 'leased')
            ),
        }
        yield 'lookup-' + name, dict(method='PUT', body=probe, headers={'X-Omi-Wal-Receipt': 'lookup'}, docs=docs)
    result = dict(new_memories=['visible'], updated_memories=[], failed_segments=0, total_segments=1, errors=[])
    for name, row, unit, extra in [
        ('complete', dict(status='completed', result=result), dict(state='committed'), {}),
        (
            'deleted-result',
            dict(status='completed', result=result),
            dict(state='committed'),
            {USER + '/deleted_conversations/visible': dict(deleted=True)},
        ),
        (
            'partial',
            dict(status='partial', result=dict(result, failed_segments=1, held_segments=1, outcome='partial')),
            dict(state='quarantine_parked'),
            {},
        ),
        ('missing-input', {}, dict(state='dead', dead_letter_reason='input_expiring'), {}),
        ('missing-row', {}, None, {}),
        ('wrong-protocol', dict(dispatch_protocol='legacy'), dict(state='queued'), {}),
        ('long', dict(job_id='bp_' + 'a' * 126), dict(state='queued'), {}),
        ('invalid', dict(job_id='legacy'), dict(state='queued'), {}),
        (
            'deleted-source',
            dict(status='in_progress', result=dict(result, failed_segments=1)),
            dict(state='leased', conversation_id='visible'),
            {USER + '/conversations/visible': dict(deleted=True)},
        ),
        ('erased', {}, dict(state='committed', audio_erased_at=1), {}),
    ]:
        docs = {
            ledger: dict(dispatch_protocol='batch_v1', job_id=job) | row,
            'batch_pipeline_dev_intakes/' + job: intake,
        } | extra
        if unit is not None:
            docs['batch_pipeline_dev_jobs/seg'] = unit
        yield 'probe-' + name, dict(method='PUT', body=probe, headers={'X-Omi-Wal-Receipt': 'lookup'}, docs=docs)
    for pct in (0, 100):
        yield 'lookup-lever-' + str(pct), dict(
            method='PUT',
            body=probe,
            headers={'X-Omi-Wal-Receipt': 'lookup'},
            env={'FIRESTORE_READ_LEVERS': json.dumps({'bpp_status_skip': pct})},
            docs={
                ledger: dict(dispatch_protocol='batch_v1', job_id=job),
                'batch_pipeline_dev_intakes/' + job: intake,
                'batch_pipeline_dev_jobs/seg': dict(state='queued', privacy_generation=2),
            },
        )
    for name, files in [
        ('invalid', [dict(claim, name='dir/file')]),
        ('absent', [claim]),
        ('repeat', [claim, claim]),
        ('limit', [claim]),
    ]:
        yield 'lookup-' + name, dict(
            method='PUT', body=dict(probe, files=files), headers={'X-Omi-Wal-Receipt': 'lookup'}
        )

    ramp = {
        'rollout_cohorts/go-batch-intake': dict(schema_version=1, environment='prod', open=True),
        'rollout_cohorts/_ramp': dict(
            schema_version=1,
            revision=1,
            envs=dict(
                prod=dict(
                    legacy_sync='dark',
                    percents={'go-batch-bucket-percent': 100, 'batch-pipeline': 100, 'legacy-sync': 100},
                )
            ),
        ),
        'batch_pipeline_prod_owners/' + HASH: BASE[OWNER],
    }
    for label, query in [('published', TIMES), ('processing', TIMES), ('target', TARGET)]:
        yield 'external-' + label, dict(
            files=[(NAME, RAW)],
            query=query,
            docs=ramp | (DOC if query == TARGET else {}),
            env={
                'GO_BATCH_SESSION_RECEIPT_LOOKUP': 'on',
                'GO_BATCH_SESSION_UID_ALLOWLIST': 'protected-owner',
                'OMI_ENV_STAGE': 'prod',
            },
        )


def boundaries(client, emu, rc):
    answers = []
    headers = {
        'Authorization': 'Bearer ' + parity.TEST_ADMIN_KEY + UID,
        'Content-Type': 'multipart/form-data; boundary=wal',
    }
    for name, count, size in [
        ('files', 1000, 0),
        ('files-over', 1001, 0),
        ('body-over', 1, 64 * 1024 * 1024 + 1),
        ('part', 1, 200 * 1024 * 1024),
        ('part-over', 1, 200 * 1024 * 1024 + 1),
    ]:
        emu.clear()
        seed_docs(emu, BASE)
        rc.delete(COUNTER)
        before = emu.dump()
        prefix = b'--wal\r\nContent-Disposition: form-data; name="files"; filename="audio_pcm16_16000_1800000000.bin"\r\n\r\n'
        body = (prefix + bytes(size) + b'\r\n') * count + b'--wal--\r\n'
        response = client.post(PATH + TIMES, headers=headers, content=body)
        assert not parity.changed_documents(before, emu.dump()) and not rc.get(COUNTER)
        print('BOUNDARY', name, response.status_code, response.text[:130], flush=True)
        answers.append(
            dict(
                name=name,
                count=count,
                size=size,
                path=PATH + TIMES,
                sha256=hashlib.sha256(body).hexdigest(),
                headers=parity._response_headers(response),
                status=response.status_code,
                body=parity._response_body(response),
            )
        )
        del body, response
    HERE.joinpath('limits.json').write_text(json.dumps(answers, sort_keys=True, separators=(',', ':')) + '\n')


def batch_readback(client, emu, rc, headers, response, storage):
    from utils.encryption import decrypt_audio_chunk

    assert response.status_code == 202, response.text
    job = response.json()['job_id']
    archive = list(storage.bucket('archive').list_blobs(prefix=f'raw-mobile-batch/{UID}/{NAME}'))
    assert len(archive) == 1 and decrypt_audio_chunk(archive[0].download_as_bytes(), UID)[0] == RAW
    assert list(storage.bucket('fixture').list_blobs())
    before = emu.dump()
    prior = client.post(PATH + TIMES, headers=headers, files=[('files', (NAME, RAW))])
    assert prior.status_code == 202 and prior.json()['job_id'] == job, prior.text
    answers = []
    for path in (job, 'probe'):
        rc.delete(COUNTER)
        probe = {}
        if path == 'probe':
            body = dict(conversation_id='-', files=[dict(name=NAME, sha256=hashlib.sha256(RAW).hexdigest())])
            probe = dict(input=body)
            result = client.put(PATH, headers=headers | {'X-Omi-Wal-Receipt': 'lookup'}, json=body)
        else:
            result = client.get(PATH + '/' + job, headers=headers)
        assert result.status_code in (200, 202) and result.json()['job_id'] == job
        answers.append(
            dict(
                name='readback-' + path,
                path=path,
                status=result.status_code,
                headers=parity._response_headers(result),
                body=parity._response_body(result),
                counter=int(rc.get(COUNTER) or 0),
                **probe,
            )
        )
    changes = parity.changed_documents(before, emu.dump())
    assert not changes, list(changes)
    rc.delete(COUNTER)
    return answers


def main(root):
    instant = datetime.datetime.fromtimestamp(1800000100, datetime.timezone.utc)
    parity.freeze_clock(instant)
    parity.seed_ids(1)
    with backend(
        GO_BATCH_SESSION_UID_ALLOWLIST=UID,
        GO_BATCH_SESSION_EDGE_KEY='x' * 32,
        GO_BATCH_WORKERD_URL='https://127.0.0.1',
        GO_BATCH_WORKERD_AUDIENCE='loopback',
        SYNC_CONTENT_ID_SECRET='fixture',
        SYNC_LEDGER_FENCE_MODE='active',
        BATCH_PIPELINE_ENABLED='true',
        SYNC_BACKFILL_ENABLED='true',
        FAIR_USE_ENABLED='false',
    ) as (client, emu, rc):
        from google.cloud.firestore_v1._helpers import decode_dict
        from google.cloud.firestore_v1.types import Document
        from utils import omi_flags
        from utils.conversations.v3 import client_capability
        from utils.batch_pipeline import artifact_policy, go_session
        from utils.other import storage
        from utils.other.local_storage import LocalStorageClient
        from utils.sync.content_id import sync_content_id_from_claims
        from utils.sync.upload_names import canonical_sync_upload_filenames

        os.chdir(root)
        local = LocalStorageClient(Path(root))
        storage.storage_client = local
        storage.private_cloud_sync_bucket = 'archive'
        artifact_policy.create_storage_client = lambda: local

        calls = []
        previous = None
        probes = []

        def workerd(method, path, uid, payload=None, **kwargs):
            if path == '/internal/batch/session-receipt':
                request = json.loads(payload)
                assert (
                    uid == UID
                    and request['epoch'] == 2
                    and request['content_id']
                    == sync_content_id_from_claims(uid, [(NAME, hashlib.sha256(RAW).hexdigest())])
                )
                probes.append(request)
                return dict(version=1, receipt=previous, **request)
            assert method == 'POST' and path == go_session.ADMISSION_PATH and uid == UID, (method, path)
            wire = json.loads(payload)
            by_key = {
                go_session.chunk_key(uid.encode(), base64.b64decode(chunk['wav']), chunk['capture_at']): chunk
                for chunk in wire['chunks']
            }
            wire['chunks'] = [by_key[key] for key in wire['chunk_keys']]
            for chunk in wire['chunks']:
                chunk['digest'] = hashlib.sha256(base64.b64decode(chunk.pop('wav'))).hexdigest()
            if kwargs.get('capture'):
                wire['capture'] = json.loads(kwargs['capture'])
            calls.append(wire)
            return dict(
                version=1,
                disposition='cache_hit' if len(calls) > 1 else 'accepted',
                upload_id=go_session.upload_handle(wire['chunk_keys']),
            )

        boundaries(client, emu, rc)
        from testing.firestore_operation_meter import install_firestore_meter, measure

        install_firestore_meter()
        answers = []
        for name, case in cases():
            omi_flags._cache.reset()
            client_capability.reset_for_tests()
            emu.clear()
            rc.delete(COUNTER, f'users:{UID}:platform_write:mobile', f'users:{UID}:client_device_write:ios_f0123abc')
            if name == 'lookup-limit':
                rc.set(COUNTER, 40, ex=20)
            for k, v in case.get('redis', {}).items():
                rc.set(k, v, ex=60)
            docs = BASE | case.get('docs', {})
            seed_docs(emu, docs)
            before = emu.dump()
            readback = []
            calls.clear()
            probes.clear()
            previous = None
            again = None
            headers = case.get('headers', {}).copy()
            if not name.endswith('unauthenticated'):
                headers['Authorization'] = 'Bearer ' + parity.TEST_ADMIN_KEY + UID
            files = case.pop('files', [])
            path = case.get('path', PATH) + case.get('query', '')
            method = case.get('method', 'POST')
            cost = parity._Cost()
            with measure(cost), patch.dict(os.environ, case.get('env', {})), patch.object(
                go_session, '_call', workerd
            ), parity._request_clock(instant):
                if name.startswith('external-'):
                    from utils.rollout import runtime_percent

                    runtime_percent.configure_runtime_percent()
                    asyncio.run(runtime_percent.warm_go_intake())
                response = client.request(
                    method, path, headers=headers, files=[('files', (k, v)) for k, v in files], json=case.get('body')
                )
                if name in ('joined', 'retry', 'retry-target', 'silence'):
                    assert response.status_code == 202
                    retry = client.request(method, path, headers=headers, files=[('files', (k, v)) for k, v in files])
                    again = parity._response_body(retry)
                    assert retry.status_code == 202 and parity._response_headers(response) == parity._response_headers(
                        retry
                    )
                    assert len(calls) == 2 and calls[0] == calls[1], (name, len(calls))
                    calls.pop()
                if name.startswith('external-'):
                    assert response.status_code == 202
                    previous = dict(
                        response.json(),
                        status='processing' if name == 'external-processing' else 'completed',
                        poll_after_ms=3000 if name == 'external-processing' else 0,
                    )
                    retry = client.request(method, path, headers=headers, files=[('files', (k, v)) for k, v in files])
                    again = parity._response_body(retry)
                    print('REPLAY', name, retry.status_code, again, len(probes), flush=True)
                    assert retry.status_code == 202 and parity._response_headers(response) == parity._response_headers(
                        retry
                    )
                    assert len(probes) == (0 if name == 'external-target' else 2)
                    if len(calls) == 2 and calls[0] == calls[1]:
                        calls.pop()
                if name == 'python-cold-staged':
                    readback = batch_readback(client, emu, rc, headers, response, local)
            for key, value in case.get('redis', {}).items():
                assert rc.get(key) == value.encode()
                rc.delete(key)
            delta = parity.changed_documents(before, emu.dump())
            print('READS', name, cost.summary()['firestore_reads'])
            print('CASE', name, response.status_code, response.text[:180], len(calls), list(delta), flush=True)
            claims = [(k, hashlib.sha256(v).hexdigest()) for k, v in files if len(v) > 4]
            names = canonical_sync_upload_filenames([k for k, _ in claims])
            answers.append(
                dict(
                    name=name,
                    **(dict(readback=readback) if readback else {}),
                    **(dict(again=again) if again else {}),
                    method=method,
                    path=path,
                    files=[[k, base64.b64encode(v).decode()] for k, v in files],
                    input=case.get('body'),
                    redis=case.get('redis', {}),
                    request=case.get('headers', {}),
                    docs=case.get('docs', {}),
                    env=case.get('env', {}),
                    status=response.status_code,
                    headers=parity._response_headers(response),
                    body=parity._response_body(response),
                    calls=calls.copy(),
                    content=(
                        sync_content_id_from_claims(UID, [(k, v) for k, (_, v) in zip(names, claims)])
                        if calls
                        else None
                    ),
                    changed={
                        path: decode_dict(Document.from_json(json.dumps(row)).fields, None)
                        for path, row in delta.items()
                    },
                    counter=int(rc.get(COUNTER) or 0),
                )
            )
        HERE.joinpath('uploads.json').write_text(
            '[\n'
            + ',\n'.join(
                json.dumps(
                    a,
                    default=lambda v: {'$timestamp': v.isoformat()} if a.get('readback') else v.isoformat(),
                    separators=(',', ':'),
                    sort_keys=True,
                )
                for a in answers
            )
            + '\n]\n'
        )


def record_polls(log):
    """Use sessionstore.Status from the admitted Postgres uploads as workerd's reply."""
    workers = {}
    for line in Path(log).read_text().splitlines():
        if 'session-wire ' in line:
            key, wire = line.split('session-wire ', 1)[1].split(' ', 1)
            workers[key] = json.loads(wire)
    assert set(workers) == {'joined', 'split', 'pcm', 'target', 'silence', 'external-processing', 'retry-target'}
    instant = datetime.datetime.fromtimestamp(1800000100, datetime.timezone.utc)
    parity.freeze_clock(instant)
    with backend() as (client, emu, rc):
        from google.cloud.firestore_v1._helpers import decode_dict
        from google.cloud.firestore_v1.types import Document
        from utils.batch_pipeline import go_session

        emu.clear()
        seed_docs(emu, BASE)
        answers = {}
        for name, worker in workers.items():
            before = emu.dump()
            rc.delete(COUNTER, f'users:{UID}:platform_write:mobile', f'users:{UID}:client_device_write:ios_f0123abc')
            request = {}
            if name == 'target':
                request = {'X-App-Platform': 'ios', 'X-Device-Id-Hash': 'f0123abc', 'X-App-Version': '3.0.1'}
            handle = worker['job_id']
            with patch.object(go_session, '_call', return_value=worker) as call, parity._request_clock(instant):
                response = client.get(
                    PATH + '/' + handle, headers={'Authorization': 'Bearer ' + parity.TEST_ADMIN_KEY + UID, **request}
                )
                call.assert_called_once_with('GET', '/internal/batch/session-status/' + handle, UID)
            assert response.status_code == 200 and response.json()['job_id'] == handle
            answers[name] = dict(
                worker=worker,
                path=handle,
                headers=parity._response_headers(response),
                body=parity._response_body(response),
                status=response.status_code,
                counter=int(rc.get(COUNTER) or 0),
            )
            delta = parity.changed_documents(before, emu.dump())
            if request:
                assert set(delta) == {USER, USER + '/client_devices/ios_f0123abc'}
                answers[name]['request'] = request
                answers[name]['activity'] = {
                    path: decode_dict(Document.from_json(json.dumps(row)).fields, None) for path, row in delta.items()
                }
            else:
                assert not delta
    HERE.joinpath('polls.json').write_text(
        '{\n'
        + ',\n'.join(
            json.dumps(k)
            + ':'
            + json.dumps(v, default=lambda stamp: stamp.isoformat(), separators=(',', ':'), sort_keys=True)
            for k, v in sorted(answers.items())
        )
        + '\n}\n'
    )


if __name__ == '__main__':
    if '--polls' in sys.argv:
        record_polls(sys.argv[-1])
    else:
        with tempfile.TemporaryDirectory() as root:
            main(root)

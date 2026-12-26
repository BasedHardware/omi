"""Run from backend with PYTHONPATH=../backend-go under with-postgres.sh and with-firestore.sh."""

import json
import os
import uuid
import tempfile
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import psycopg
from psycopg_pool import ConnectionPool

from parity.port_goldens import app as harness
from parity.port_goldens.snapshot import Emulator, loopback_emulator_host

UID = 'uid-test-purge'
KEY = sha256(UID.encode()).hexdigest()
JOB = 'conversation_batch_purge_jobs/task'
TOMB = f'users/{UID}/deleted_conversations/c'
GATE = f'legal_hold_deletion_gates/{UID}'
NOW = '2024-01-01T00:00:00Z'
PATH = '/v1/conversations/deletion-batch-purges/run'
NS = 'batch_pipeline_dev'
TARGET = Path(__file__).with_suffix('.json')


@contextmanager
def postgres():
    url = os.environ['TEST_DATABASE_URL']
    if urlsplit(url).hostname != '127.0.0.1' or urlsplit(url).query != 'sslmode=disable':
        raise ValueError('use with-postgres.sh')
    db = 'purge_' + uuid.uuid4().hex
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute('CREATE DATABASE ' + db)
        try:
            with ConnectionPool(url, kwargs={'dbname': db}) as pool:
                with pool.connection() as conn:
                    conn.execute(Path('database/jobstore/migrations/0001_doc_mode_store.sql').read_text())
                yield pool
        finally:
            admin.execute('DROP DATABASE ' + db)


def cases():
    job = dict(uid=UID, conversation_id='c', generation=1)
    base = {JOB: job, TOMB: {'deleted': True}}
    task = {'job_id': 'task', 'generation': 1}
    for name, body in [
        ('invalid', []),
        ('null_body', None),
        ('missing_generation', {'job_id': 'task'}),
        ('nonstr', dict(task, job_id=3)),
        ('empty_id', dict(task, job_id='')),
        ('wrongtype', dict(task, generation='1')),
        ('negative', dict(task, generation=-1)),
        ('unhashable', dict(task, kind=[])),
        ('zero', dict(task, generation=0)),
        ('null', dict(task, kind=None)),
        ('unknown', dict(task, kind='other')),
        ('float', dict(task, generation=1.0)),
        ('case', {'JOB_ID': 'task', 'generation': 1}),
        ('boolean', dict(task, generation=True)),
        ('audio', dict(task, kind='session_audio')),
        ('accepted', dict(task, kind='erasure')),
    ]:
        yield name, {}, body
    audio = dict(task, kind='session_audio')
    key = 'session_audio_purge_jobs/task'
    job_audio = dict(uid=UID, generation=1, armed_at=NOW, conversation_ids=['c'])
    conv = f'users/{UID}/conversations/c'
    yield 'chunks_live', {key: job_audio, conv: {'title': 'unrelated'}}, audio
    yield 'chunks_missing', {key: job_audio}, audio
    yield 'chunks_day', {
        key: dict(job_audio, armed_at='2023-12-31T00:00:00Z'),
        conv: {'deleted': True},
        TOMB: {'deleted': True},
    }, audio
    yield 'chunks_claims', {
        key: job_audio,
        conv: {'deleted': True, 'claims': ['recording']},
        TOMB: {'deleted': True},
    }, audio
    yield 'chunks_held', {
        key: job_audio,
        f'legal_holds/{UID}': dict(schema_version='legal_hold.v1', issuer='admin', active=True),
    }, audio
    yield 'chunks_redirect', {
        key: job_audio,
        conv: {'deleted': True, 'sync_merged_into': 'other', 'v3_audio_erased': True},
        f'users/{UID}/conversations/other': {'deleted': False},
    }, audio
    yield 'chunks_mixed', {
        key: dict(job_audio, conversation_ids=['other', 'c'], armed_at='2023-12-31T22:59:59Z'),
        conv: {'v3_backfill_run': 'current'},
    }, audio
    yield 'chunks_merge', {
        key: job_audio,
        conv: {'deleted': True, 'sync_merged_into': 'gone', 'v3_audio_erased': True},
    }, audio
    yield 'chunks_pending', {
        key: job_audio,
        conv: {'deleted': True, 'v3_pending': True},
        TOMB: {'deleted': True},
    }, audio
    yield 'chunks_target', {
        key: job_audio,
        conv: {'wal_duplicate_merge_target_v1': 'other'},
        TOMB: {'deleted': True},
    }, audio
    erasure = dict(task, kind='erasure')
    accepted = 'conversation_erasure_jobs/task'
    yield 'cascade_deleted', {accepted: job}, erasure
    yield 'cascade_held', {
        accepted: job,
        TOMB: {'deleted': True},
        f'legal_holds/{UID}': dict(schema_version='legal_hold.v1', issuer='admin', active=True),
    }, erasure
    yield 'cascade_locked', {accepted: dict(job, lease_until='2024-01-01T00:01:00Z')}, erasure
    yield 'missing', {}, task
    yield 'superseded', {JOB: dict(job, generation=2)}, task
    yield 'locked', {JOB: dict(job, lease_until='2024-01-01T00:01:00Z')}, task
    yield 'deleted', {JOB: job}, task
    yield 'held', {
        **base,
        f'legal_holds/{UID}': dict(schema_version='legal_hold.v1', issuer='admin', active=True),
    }, task
    yield 'malformed', {**base, f'legal_holds/{UID}': {'active': False}}, task
    yield 'empty', base, task
    yield 'noauth', {}, task
    row = dict(owner_key=KEY, conversation_id='c')
    one = {
        **base,
        NS + '_projections/p': row,
        NS + '_artifacts/a': row,
        NS + '_projections/other': dict(row, conversation_id='other'),
        NS + '_projections/foreign': dict(row, owner_key=sha256(b'foreign').hexdigest()),
    }
    delayed = dict(job, post_window=True, post_window_started_at='2023-12-30T23:00:00Z', progress={'ns': 0})
    yield 'delayed', {**one, JOB: delayed}, task
    yield 'early', {**one, JOB: dict(delayed, post_window_started_at=NOW)}, task
    yield 'delayed_held', {
        **base,
        JOB: delayed,
        f'legal_holds/{UID}': dict(schema_version='legal_hold.v1', issuer='admin', active=True),
    }, task
    yield 'delayed_deleted', {JOB: delayed}, task
    yield 'stale_cursor', {
        **one,
        JOB: dict(
            job, progress={'ns': 2}, arm_revision='after', progress_arm={'armed_at': None, 'arm_revision': 'before'}
        ),
    }, task
    yield 'parked', {
        **base,
        NS + '_artifacts/parked': dict(owner_id=UID, conversation_id='c', erasure_requested=True),
    }, task
    yield 'without_tombstone', {
        JOB: job,
        JOB
        + '/segments/'
        + sha256((NS + '\x00orphan').encode()).hexdigest()[:40]: dict(namespace=NS, segment_id='orphan'),
        NS + '_artifacts/keep': row,
    }, task
    yield 'one', one, dict(task, kind='batch_purge')
    yield 'interrupt', {**one, 'batch_pipeline_prod_projections/p': row}, task
    yield 'concurrent', one, task
    yield 'rearm', one, task
    yield 'expired', {**one, JOB: dict(job, lease_until='2023-12-31T23:59:59Z', run_token='previous')}, task
    gate = dict(
        uid=UID,
        kind='retention_cleanup',
        token='a' * 32,
        state='running',
        started_at=NOW,
        schema_version='legal_hold_deletion_gate.v1',
    )
    for name in ('gate_release', 'gate_timeout'):
        yield name, {**one, GATE: dict(gate, kind='explicit_memory_deletion')}, task
    yield 'busy', {**one, GATE: gate}, task
    yield 'stale_gate', {
        **one,
        GATE: dict(gate, expires_at='2023-12-31T23:59:59Z', started_at='2023-12-31T23:59:49Z'),
    }, task
    yield 'mixed', {
        **base,
        NS + '_owners/' + KEY: {'projection_watermark': 'before'},
        NS + '_results/s': dict(row, segment_id='s', previous_segment_id='before'),
        NS + '_jobs/keep': dict(row, conversation_id='keep', duration_seconds=42),
        NS
        + '_intakes/upload': dict(
            owner_key=KEY,
            segment_ids=['s', 'keep'],
            record_ranges=[1, 2],
            repair_languages={'s': 'en', 'keep': 'es'},
            language_receipts={'s': 'gone'},
            record_partial_parent='s',
            frame_outcome_runs_v1='{"s":[1],"keep":[2]}',
        ),
    }, task
    yield 'upload', {k: v for k, v in one.items() if k != NS + '_artifacts/a'}, task
    yield 'group', {
        **base,
        NS + '_coalesce_groups/g': dict(row, owner_id=UID),
        NS + '_coalesce_quota/global': {'groups': 2, 'owners': {KEY: 1, 'other': 1}},
    }, task
    yield 'large', {**one, **{f'{NS}_projections/p{i:03}': row for i in range(105)}}, task
    yield 'bindings', {
        **base,
        NS + '_owners/' + KEY: {'projection_watermark': 'before'},
        NS + '_jobs/s': dict(row, priority=1, state='result_ready'),
        NS + '_results/s': dict(owner_key=KEY, segment_id='s', previous_segment_id='before', body='gone'),
        NS + '_artifacts/a': dict(owner_key=KEY, segment_id='s'),
    }, task


def pg_state(pool):
    with pool.connection() as conn:
        return {
            f'{ns}/{table}/{key}': doc
            for ns, table, key, doc in conn.execute(
                "SELECT namespace,tbl,key,doc FROM docs UNION ALL SELECT namespace,'jobs',key,doc FROM jobs "
                "UNION ALL SELECT namespace,'results',key,doc FROM results UNION ALL SELECT namespace,'control',key,doc FROM control"
            )
        }


def record(pool, emulator, client, db, cost, name, seed, task):
    from google.cloud.firestore_v1._helpers import decode_dict
    from google.cloud.firestore_v1.types import Document
    from testing.firestore_operation_meter import measure
    from utils.other import storage, local_storage

    bucket = storage.get_private_cloud_sync_bucket()
    assert isinstance(bucket, local_storage.LocalBucket)

    def objects():
        return sorted(blob.name for blob in bucket.list_blobs())

    for blob in bucket.list_blobs():
        blob.delete()
    if name.startswith('chunks_'):
        for path in [
            f'chunks/{UID}/c/1',
            f'chunks/{UID}/c/2',
            f'chunks/{UID}/other/1',
            f'audio/{UID}/c/1',
            'chunks/other/c/1',
        ]:
            bucket.blob(path).upload_from_string(b'fixture')

    from database import legal_holds
    from database import batch_pipeline_conversation_purge as purge
    from database import batch_pipeline_conversation_purge_scans as scans

    def dump():
        docs = {k: decode_dict(Document.from_json(json.dumps(v)).fields, db) for k, v in emulator.dump().items()}
        for path, field in [
            (f'batch_pipeline_privacy/{KEY}', 'memo_token'),
            (f'users/{UID}/episode_links/home_feed_control', 'generation'),
        ]:
            if path in docs:
                assert len(docs[path][field]) == 32
                docs[path][field] = '<' + field + '>'
        if GATE in docs:
            assert len(docs[GATE]['token']) == 32
            docs[GATE]['token'] = '<token>'
        return docs

    emulator.clear()
    batch = db.batch()
    for path, data in seed.items():
        batch.set(
            db.document(path),
            {
                k: (
                    harness.parse_instant(v)
                    if k
                    in (
                        'post_window_started_at',
                        'armed_at',
                        'lease_until',
                        'write_pending_until',
                        'started_at',
                        'expires_at',
                    )
                    else v
                )
                for k, v in data.items()
            },
        )
    batch.commit()
    with pool.connection() as conn:
        conn.execute('TRUNCATE docs, jobs, results, control')
        if name == 'interrupt':
            conn.execute(
                "INSERT INTO docs VALUES ('batch_pipeline_prod','artifacts','a',jsonb_build_object('owner_id',%s::text))",
                (UID,),
            )
        if name in ('bindings', 'mixed'):
            conn.execute(
                "INSERT INTO results (namespace,key,doc) VALUES (%s,'s',jsonb_build_object('owner_key',%s::text,'state','old'))",
                (NS, KEY),
            )
            conn.execute(
                "INSERT INTO jobs (namespace,key,doc) VALUES (%s,'s',jsonb_build_object('owner_key',%s::text))",
                (NS, KEY),
            )
        if name == 'mixed':
            conn.execute(
                "INSERT INTO docs VALUES (%s,'intakes','upload',jsonb_build_object('owner_key',%s::text))", (NS, KEY)
            )
        for key, owner in [('a', UID), ('foreign', 'different')]:
            conn.execute(
                "INSERT INTO docs VALUES (%s,'artifacts',%s,jsonb_build_object('owner_id',%s::text))", (NS, key, owner)
            )
    case = dict(name=name, seed=dump(), pg=pg_state(pool), task=task, steps=[])
    case['objects'] = objects()
    waits = []
    original = purge.conversation_objects
    run = scans.run_job

    polls = []

    def pause(seconds):
        polls.append(round(seconds * 1000))
        if name == 'gate_release' and len(polls) == 2:
            db.document(GATE).update({'state': 'completed'})

    def request():
        response = client.post(PATH, json=task, headers={} if name == 'noauth' else {'Authorization': 'Bearer parity'})
        return dict(status=response.status_code, body=response.json(), media=response.headers['content-type'])

    def interrupt(*args, **kwargs):
        if name == 'upload' and 'upload' not in case:
            data = dict(
                owner_key=KEY,
                conversation_id='c',
                write_pending_until=harness.parse_instant('2024-01-01T00:02:00Z'),
                expires_at=1,
            )
            path = NS + '_artifacts/a'
            db.document(path).set(data)
            case['upload'] = {path: data}
        if name == 'rearm' and 'upload' not in case:
            data = dict(seed[JOB], arm_revision='second')
            db.document(JOB).update(data)
            case['upload'] = {JOB: data}
        if name == 'concurrent' and 'peer' not in case:
            case['peer'] = request()
        return original(*args, **kwargs)

    def run_counted(*args):
        return run(*args, sleep=waits.append)

    def step():
        cost.counts.clear()
        waits.clear()
        with measure(cost):
            reply = request()
        case['steps'].append(
            dict(
                reply=reply,
                objects=objects(),
                docs=dump(),
                pg=pg_state(pool),
                yields=len(waits),
                reads=cost.summary()['firestore_reads'],
            )
        )
        print(name, reply, cost.summary(), len(waits), flush=True)

    with patch.object(scans, 'run_job', run_counted):
        if name == 'interrupt':
            with pool.connection() as conn:
                conn.execute(
                    "CREATE FUNCTION fail() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'interrupted'; END $$"
                )
                conn.execute(
                    "CREATE TRIGGER stop BEFORE DELETE ON docs FOR EACH ROW WHEN (OLD.key='a') EXECUTE FUNCTION fail()"
                )
        with patch.object(purge, 'conversation_objects', interrupt), patch.object(
            legal_holds, '_gate_wait_clock', lambda: sum(polls) / 1000
        ), patch.object(legal_holds, '_gate_wait_sleep', pause), patch.object(
            legal_holds, '_gate_wait_jitter', lambda: 0.05
        ):
            step()
            if polls:
                case['polls'] = polls
        if name == 'interrupt':
            with pool.connection() as conn:
                conn.execute('DROP TRIGGER stop ON docs')
                conn.execute('DROP FUNCTION fail()')
            step()
        if name in ('one', 'rearm'):
            step()
        if name == 'upload':
            later = harness.parse_instant('2024-01-01T00:04:00Z')
            with patch.object(harness._dt.datetime, 'now', lambda tz=None: later.astimezone(tz)):
                step()
    return case


def statuses(db, client, emulator):
    marker = f'account_deletions/{UID}'
    held = f'users/{UID}/stt_cap_hold_summary/current'
    backlog = f'users/{UID}/processing_backlog/current'
    pending = dict(wipe_status='pending_deletion', wipe_due_at=harness.parse_instant('2026-12-29T04:00:00.123456Z'))
    for name, docs in [
        ('empty', {}),
        ('one', {marker: pending}),
        ('iso', {marker: dict(pending, wipe_due_at='2026-12-30T01:20:30.125+01:00')}),
        ('null due', {marker: dict(pending, wipe_due_at=None)}),
        ('cancelled', {marker: dict(pending, wipe_status='cancelled')}),
        ('many', {marker: pending, held: dict(count=2, seconds=12.5), backlog: dict(count=3, seconds=8)}),
        ('deleted', {marker: dict(wipe_status='completed')}),
        ('locked', {marker: dict(wipe_status='running')}),
        ('other', {'account_deletions/other': pending}),
        ('malformed', {held: dict(count='abc', seconds=-1), backlog: dict(count=True, seconds='23.5')}),
        ('missing auth', {}),
    ]:
        emulator.clear()
        for path, data in docs.items():
            db.document(path).set(data)
        before = emulator.dump()
        headers = {} if name == 'missing auth' else {'Authorization': 'Bearer ' + harness.TEST_ADMIN_KEY + UID}
        response = client.get('/v1/users/deletion-status', headers=headers)
        assert emulator.dump() == before
        yield dict(
            name=name,
            seed=docs,
            status=response.status_code,
            body=response.json(),
            media=response.headers['content-type'],
        )


def main(root):
    from testing.firestore_operation_meter import install_firestore_meter

    install_firestore_meter()
    cost = harness._Cost()
    harness._count_query_shape(cost)
    clock = harness.parse_instant(NOW)
    harness.freeze_clock(clock)
    project = 'demo-purge-' + uuid.uuid4().hex[:10]
    emulator = Emulator(loopback_emulator_host(), project)
    stub = harness.ProviderStub([])
    blocked = harness._Blocked()
    app, _ = harness._hermetic_app(
        project,
        stub,
        blocked,
        'deletion',
        {
            'SYNC_TASKS_INVOKER_SA': 'parity@example.test',
            'ACCOUNT_DELETION_HANDLER_URL': 'http://127.0.0.1/wipe',
            'CONVERSATION_BATCH_PURGE_COALESCING_ENABLED': '',
            'OMI_HARNESS_STATE_ROOT': root,
            'OMI_LOCAL_STORAGE_ROOT': root + '/objects',
            'BUCKET_PRIVATE_CLOUD_SYNC': 'demo-private',
            'BATCH_JOBSTORE_MODE': 'firestore',
        },
    )
    from database._client import get_firestore_client
    from database.jobstore import dual_store, postgres_store
    from fastapi.testclient import TestClient
    from utils import cloud_tasks

    db = get_firestore_client()
    claims = dict(email='parity@example.test', email_verified=True)
    with postgres() as pool, patch.object(cloud_tasks.id_token, 'verify_oauth2_token', return_value=claims):
        for ns in ('batch_pipeline_prod', NS):
            shadow = postgres_store.PostgresStore(ns, pool=pool, customer_client=db)
            dual_store._SHADOWED[ns] = dual_store.DualStore(dual_store._ErasurePrimary(ns), shadow, inline=True)
        client = TestClient(app)
        result = [record(pool, emulator, client, db, cost, *args) for args in cases()]
        status = list(statuses(db, client, emulator))
        TARGET.with_name('deletion_status.json').write_text(
            json.dumps(status, default=lambda t: t.isoformat().replace('+00:00', 'Z'), indent=1, sort_keys=True) + '\n'
        )
    stub.close()
    assert not blocked.attempts, blocked.attempts
    lines = [
        json.dumps(case, default=lambda t: t.isoformat().replace('+00:00', 'Z'), separators=(',', ':'), sort_keys=True)
        for case in result
    ]
    TARGET.write_text('[\n' + ',\n'.join(lines) + '\n]\n')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as root:
        main(root)

"""Run from backend under with-postgres.sh, with-firestore.sh and with-redis.sh. See userstailstore."""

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
    for name in (
        'single',
        'late',
        'hold',
        'rearm',
        'gone',
        'changed',
        'refused',
        'retry',
        'quota',
        'lost',
        'uncertain',
    ):
        yield 'versions_' + name, {key: job_audio}, audio
    yield 'versions_many', {key: dict(job_audio, conversation_ids=['other', 'c'])}, audio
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
    follower = JOB.replace('/task', '/follower')
    pair = {
        **one,
        follower: dict(job, conversation_id='second', generation=4_000_000_000_000_000),
        TOMB[:-1] + 'second': {'deleted': True},
        NS + '_projections/q': dict(row, conversation_id='second'),
        NS + '_owners/' + KEY: {'projection_watermark': 'previous'},
        NS + '_results/both': dict(owner_key=KEY, segment_id='both', conversation_ids=['c', 'second']),
        NS + '_projections/journal': dict(owner_key=KEY, segment_id='both'),
    }
    epoch, token = 'e' * 32, 'b' * 32
    assigned = dict(scan_leader='task', scan_epoch=epoch, run_token=token, lease_until='2023-12-31T23:59:59Z')
    members = {
        k: dict(
            conversation_id=pair[path]['conversation_id'],
            generation=pair[path]['generation'],
            armed_at=None,
            arm_revision=None,
        )
        for k, path in [('task', JOB), ('follower', follower)]
    }
    scan = dict(uid=UID, epoch=epoch, token=token, members=members, position={})
    lead = dict(job, **assigned, owner_scan=scan, lease_generation=1)
    second = dict(pair[follower], **assigned, lease_generation=pair[follower]['generation'])
    delivery = dict(task, job_id='follower', generation=second['generation'])
    delegated = {**pair, JOB: lead, follower: second}
    active = '2024-01-01T00:05:00Z'
    yield 'takeover_active', {**delegated, JOB: dict(lead, lease_until=active)}, delivery
    yield 'takeover_expired', delegated, delivery
    yield 'takeover_missing', {k: v for k, v in delegated.items() if k != JOB}, delivery
    yield 'takeover_leader', delegated, task
    yield 'takeover_generation', {**delegated, JOB: dict(lead, generation=2)}, dict(task, generation=2)
    yield 'takeover_rearm', {**delegated, follower: dict(second, arm_revision='new')}, task
    yield 'takeover_new_claim', {**delegated, follower: dict(second, run_token='a' * 32, lease_until=active)}, task
    yield 'takeover_cooling', {
        **delegated,
        follower: dict(second, last_outcome='throttled', lease_generation=None, lease_until=active),
    }, delivery
    yield 'takeover_progress', {**delegated, JOB: dict(lead, progress={'ns': 1})}, task
    yield 'sealed', pair, task
    yield 'sealed_concurrent', pair, task
    yield 'sealed_rearm', pair, task
    yield 'sealed_upload', pair, task
    yield 'sealed_held', {
        **pair,
        f'legal_holds/{UID}': dict(schema_version='legal_hold.v1', issuer='admin', active=True),
    }, task
    yield 'no_follower_intent', {**one, follower: pair[follower]}, task
    yield 'partial_follower', {**pair, follower: dict(pair[follower], progress={'ns': 1})}, task
    delayed = dict(job, post_window=True, post_window_started_at='2023-12-30T23:00:00Z', progress={'ns': 0})
    lead = dict(delayed, generation=1, post_window_due_at=NOW)
    other = dict(lead, conversation_id='second', generation=4_000_000_000_000_000)
    delayed_pair = {**pair, JOB: lead, follower: other}
    resume = dict(job, progress={'ns': 1, 'phase': 'discover'}, progress_arm=dict(armed_at=None, arm_revision=None))
    yield 'budget_empty', base, task
    yield 'budget_sealed', pair, task
    yield 'budget_delayed', delayed_pair, task
    yield 'budget_bindings', {
        **one,
        JOB: resume,
        NS + '_owners/' + KEY: {'projection_watermark': 'before'},
        NS + '_jobs/s': dict(row, priority=1, state='result_ready'),
        NS + '_results/s': dict(owner_key=KEY, segment_id='s', previous_segment_id='before', body='gone'),
    }, task
    yield 'budget_midway', {**one, JOB: resume, NS + '_jobs/s': row, NS + '_results/s': dict(row, segment_id='s')}, task
    yield 'budget_progress', {**one, JOB: dict(resume, progress={'ns': 1, 'phase': 'dependents'})}, task
    for outcome in ('ok', 'wrong_success', 'retry', 'redirect'):
        yield 'notice_' + outcome, one, task
    yield 'notice_group', delayed_pair, task
    yield 'notice_partial', delayed_pair, task
    yield 'notice_sealed', pair, task
    yield 'notice_no_tombstone', {JOB: job}, task
    yield 'later_pair', delayed_pair, task
    yield 'later_waiting', {**delayed_pair, follower: dict(other, post_window_due_at='2024-01-01T00:05:00Z')}, task
    yield 'later_leased', {**delayed_pair, follower: dict(other, lease_until='2024-01-01T00:05:00Z')}, task
    yield 'later_no_intent', {k: v for k, v in delayed_pair.items() if k != TOMB[:-1] + 'second'}, task
    arm = dict(armed_at=None, arm_revision=None)
    saved = {'follower': dict(arm, conversation_id='second')}
    yield 'later_resume', {
        **delayed_pair,
        JOB: dict(lead, progress={'ns': 1}, progress_arm=arm, owner_batch=saved),
    }, task
    yield 'later_already_gone', {
        k: v
        for k, v in {**delayed_pair, JOB: dict(lead, progress={'ns': 1}, progress_arm=arm, owner_batch=saved)}.items()
        if k != TOMB
    }, task
    yield 'later_rearmed', {
        **delayed_pair,
        JOB: dict(lead, progress={'ns': 1}, progress_arm=arm, owner_batch=saved),
        follower: dict(other, arm_revision='again'),
    }, task
    yield 'later_conflict', {**delayed_pair, follower: dict(other, progress={'ns': 1}, progress_arm=arm)}, task
    folding = {
        **delayed_pair,
        JOB: dict(lead, progress={'ns': 1}, progress_arm=arm),
        follower: dict(other, progress={'ns': 1}, progress_arm=arm),
    }
    yield 'later_fold', folding, task

    def segment(parent, namespace, id):
        key = sha256((namespace + '\x00' + id).encode()).hexdigest()[:40]
        return {parent + '/segments/' + key: dict(namespace=namespace, segment_id=id)}

    rewind = {
        **folding,
        **segment(follower, NS, 'outstanding'),
        **segment(follower, 'batch_pipeline_prod', 'pending'),
        **segment(JOB + '-other', NS, 'separate'),
        NS + '_results/outstanding': dict(owner_key=KEY, segment_id='outstanding', conversation_id='second'),
    }
    yield 'fold_journals', rewind, task
    yield 'fold_busy', {**rewind, follower: dict(rewind[follower], lease_until=active)}, task
    yield 'fold_old_arm', {**rewind, follower: dict(rewind[follower], arm_revision='new')}, task
    yield 'fold_without_cursor', {**rewind, JOB: lead}, task
    yield 'fold_saved', {
        **rewind,
        follower: dict(rewind[follower], owner_batch={'other': dict(arm, conversation_id='third')}),
    }, task
    yield 'later_upload', delayed_pair, task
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
    for kind in ('explicit_memory_deletion', 'retention_cleanup', 'audio_conversation_deletion', 'account_deletion'):
        yield 'cascade_gate_' + kind, {
            accepted: dict(job, audio_source_ids=['donor']),
            TOMB: {'deleted': True},
            GATE: dict(gate, kind=kind),
        }, erasure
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
    uri = f'gs://demo-private/syncing/{UID}/a#1704067200000000000'
    for name, target in [
        ('object_pinned', uri),
        ('object_live', uri.split('#')[0]),
        ('object_mismatch', uri[:-1] + '1'),
        ('object_other', uri.replace(UID, 'other')),
        ('object_bucket', uri.replace('demo-private', 'other-bucket')),
        ('object_missing', uri.replace('/a#', '/missing#')),
        ('object_uncertain', uri),
        ('object_resolved', uri),
    ]:
        yield name, {**base, NS + '_artifacts/a': dict(row, uri=target)}, task
    yield 'object_projection', {**base, NS + '_projections/x': dict(row, audio_uri=uri)}, task
    yield 'object_binding', {
        **base,
        NS + '_owners/' + KEY: {'projection_watermark': 'before'},
        NS + '_results/s': dict(row, segment_id='s', previous_segment_id='before', result={'result_uri': uri}),
    }, task
    yield 'object_wal', one, task
    yield 'object_insert', one, task
    yield 'object_recovery', {
        **one,
        GATE: dict(
            gate,
            kind='explicit_memory_deletion',
            remote_inflight=True,
            remote_inflight_at='2023-12-31T23:58:00Z',
            remote_target=uri,
        ),
    }, task
    queue_key = '1_' + KEY
    scheduler = f'scheduler_{int(KEY[:8], 16) % 64:02}'
    for prefix in (NS, 'batch_pipeline_prod'):
        yield 'mirror_' + prefix.split('_')[-1], {
            **base,
            prefix + '_control/' + scheduler: {'rings': {'0': ['unchanged']}},
            prefix + '_pull_claims/' + scheduler: {'worker': 'assigned'},
            prefix + '_gpus/reserved': {'segment_id': 'unchanged'},
        }, task
    yield 'mirror_recopy', {
        **base,
        NS
        + '_artifacts/a': {
            'owner_id': UID,
            'conversation_id': 'keep',
            'repair_lineage': {'old': True},
            'started_at': NOW,
        },
        NS + '_merge_holds/' + KEY: {'repair_lineage': {'old': True}},
        NS + '_owners/' + KEY: {'active': 4, 'labels': ['unchanged']},
    }, task
    yield 'mirror_pages', base, task
    yield 'mirror_late', one, task
    yield 'mirror_late_keep', {**one, NS + '_results/late': dict(row, conversation_id='keep', state='current')}, task
    yield 'mirror_late_group', pair, task
    control = {NS + '_control/' + scheduler: dict(rings={'1': ['guard', queue_key, queue_key], '2': ['keep']})}
    ready = dict(row, priority=1, state='ready')
    neighbor = dict(ready, conversation_id='neighbor')
    for name, head, tail, following, extra in [
        ('only', 's', 's', '', {}),
        ('first', 's', 'next', 'next', {NS + '_jobs/next': dict(neighbor, next='')}),
        ('last', 'prev', 's', '', {NS + '_jobs/prev': dict(neighbor, next='s')}),
        (
            'middle',
            'prev',
            'next',
            'next',
            {NS + '_jobs/prev': dict(neighbor, next='s'), NS + '_jobs/next': dict(neighbor, next='')},
        ),
    ]:
        yield 'fifo_' + name, {
            **base,
            **control,
            **extra,
            NS + '_jobs/s': dict(ready, next=following),
            NS + '_queues/' + queue_key: dict(owner_key=KEY, head=head, tail=tail),
        }, task
    for count in (1, 3):
        yield 'allowance_' + str(count), {
            **base,
            NS + '_jobs/s': dict(ready, state='allowance_held'),
            NS + '_allowance_holds/' + KEY: dict(held_count=count, active=True),
        }, task
    ledger = 'batch_pipeline_prod_intakes/wal_capacity_'
    charge = dict(schema='record_wal_capacity_v1', bytes=1024, files=1)
    receipt = dict(row, owner_id=UID, kind='record_wal_file', quota_bytes=1024)
    for name, counts in [
        ('release', charge),
        ('retain', dict(charge, bytes=4096, files=3)),
        ('imbalance', dict(charge, bytes=2048)),
        ('insufficient', dict(charge, bytes=1)),
    ]:
        yield 'capacity_' + name, {
            **base,
            NS + '_intakes/reservation': receipt,
            ledger + 'global_v1': dict(charge, bytes=20480, files=12),
            ledger + 'owner_' + KEY: counts,
        }, task
    yield 'capacity_legacy', {
        **base,
        NS + '_intakes/reservation': dict(row, owner_id=UID, kind='record_wal_reservation'),
    }, task
    yield 'capacity_missing', {**base, NS + '_intakes/reservation': receipt}, task
    from utils.sync.capture import chunk_identity

    for name, device, locked, timestamp in [
        ('basic', None, False, 123),
        ('unicode', 'é🤝', True, 1.23e-5),
        ('fraction', 'phone', False, 1700000000.25),
    ]:
        cid = chunk_identity(UID, 'omi', device, locked, timestamp)
        binding = dict(owner_id=UID, client_device_id=device, is_locked=locked)
        yield 'capture_' + name, {
            JOB: dict(job, conversation_id=cid),
            TOMB[:-1] + cid: {'deleted': True},
            NS
            + '_jobs/drop': dict(
                owner_key=KEY, priority=1, state='result_ready', projection_binding=binding, capture_at=timestamp
            ),
            NS + '_artifacts/keep': dict(owner_key=KEY, projection_binding=binding, capture_at=timestamp + 1),
            NS + '_projections/drop': dict(owner_key=KEY, projection_binding=binding, capture_at=timestamp),
            NS + '_artifacts/ref': dict(owner_key=KEY, segment_id='drop'),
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


@contextmanager
def notices(name, calls):
    if not name.startswith('notice_'):
        yield
        return
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from database import batch_go_privacy
    from google.oauth2 import id_token

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.path == '/internal/batch/privacy/conversation-delete'
            assert self.headers['Authorization'] == 'Bearer parity'
            calls.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            code = 204
            if name == 'notice_retry' and len(calls) == 1 or name == 'notice_partial' and len(calls) == 2:
                code = 503
            if name == 'notice_wrong_success':
                code = 200
            if name == 'notice_redirect':
                code = 307
            self.send_response(code)
            if code == 307:
                self.send_header('Location', '/other')
            self.end_headers()

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        url = f'http://127.0.0.1:{server.server_port}' + batch_go_privacy.PATH
        try:
            with patch.object(batch_go_privacy, '_target', return_value=(url, 'parity')), patch.object(
                id_token, 'fetch_id_token', return_value='parity'
            ):
                yield
        finally:
            server.shutdown()
            worker.join()


@contextmanager
def audio_storage(name, bucket, deletes, db):
    """Run the real GCS generation path against a loopback service backed by the fixture directory."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from urllib.parse import parse_qs, unquote
    from google.cloud.storage.client import Client
    from google.auth.credentials import AnonymousCredentials
    from utils.other import storage

    if not name.startswith('versions_'):
        yield
        return

    class Handler(BaseHTTPRequestHandler):
        def respond(self, code, data=None):
            body = json.dumps(data).encode() if data is not None else b''
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            args = parse_qs(urlsplit(self.path).query)
            assert args['versions'][0].lower() == 'true'
            prefix = args['prefix'][0]
            self.respond(
                200,
                {
                    'items': [
                        dict(name=blob.name, bucket=bucket.name, generation=str(blob.generation), metageneration="1")
                        for blob in bucket.list_blobs(prefix=prefix)
                    ]
                },
            )

        def do_DELETE(self):
            args = parse_qs(urlsplit(self.path).query)
            key = unquote(urlsplit(self.path).path.split('/o/')[1])
            blob = bucket.blob(key)
            generation = 1704067200000000000
            assert args["ifGenerationMatch"] == args["generation"] == [str(generation)]
            assert args["ifMetagenerationMatch"] == ["1"]
            deletes.append([key, generation, 1])
            if key.endswith('/1'):
                if name in ('versions_lost', 'versions_gone') and len(deletes) == 1:
                    blob.delete()
                if (
                    name in ('versions_retry', 'versions_lost', 'versions_uncertain', 'versions_quota')
                    and len(deletes) == 1
                ):
                    code = 429 if name == 'versions_quota' else 503
                    self.respond(code, {'error': {'code': code, 'message': 'retry'}})
                    return
                if name in (
                    'versions_lost',
                    'versions_gone',
                    'versions_changed',
                    'versions_refused',
                    'versions_uncertain',
                ):
                    code, reason = {
                        'versions_changed': (412, 'conditionNotMet'),
                        'versions_refused': (403, 'forbidden'),
                        'versions_uncertain': (403, 'forbidden'),
                    }.get(name, (404, 'notFound'))
                    self.respond(code, {'error': {'code': code, 'message': 'conflict', 'errors': [{'reason': reason}]}})
                    return
            if name == 'versions_hold' and key.endswith('/1'):
                self.respond(
                    403, {'error': {'code': 403, 'message': 'hold', 'errors': [{'reason': 'objectUnderActiveHold'}]}}
                )
                return
            blob.delete()
            if name == 'versions_late' and len(deletes) == 1:
                bucket.blob(f'chunks/{UID}/c/late').upload_from_string(b'late')
            if name == 'versions_rearm' and len(deletes) == 1:
                db.document('session_audio_purge_jobs/task').update({'conversation_ids': ['c', 'new']})
            self.respond(204)

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        endpoint = 'http://127.0.0.1:' + str(server.server_port)
        client = Client(
            project='demo-purge', credentials=AnonymousCredentials(), client_options={'api_endpoint': endpoint}
        )
        try:
            with patch.object(
                storage, 'get_private_cloud_sync_bucket', return_value=client.bucket(bucket.name)
            ), patch.dict(os.environ, {'OMI_LOCAL_STORAGE_ROOT': '', 'BUCKET_CANONICAL_AUDIO': ''}):
                yield
        finally:
            server.shutdown()
            worker.join()
            client.close()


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

    def put(path):
        blob = bucket.blob(path)
        blob.upload_from_string(b'fixture')
        os.utime(blob.path, ns=(1704067200000000000, 1704067200000000000))

    if name.startswith('object_'):
        for path in [f'syncing/{UID}/a', 'syncing/other/a', f'record-wal/{UID}/other/a', 'record-wal/other/c/a']:
            put(path)
        if name in ('object_wal', 'object_insert'):
            put(f'record-wal/{UID}/c/first')
            put(f'record-wal/{UID}/c/second')
    deletes = []
    delete = local_storage.LocalBlob.delete

    def remove(blob, *args, **kwargs):
        if name.startswith("versions_"):
            return delete(blob, *args, **kwargs)
        deletes.append([blob.name, kwargs.get('if_generation_match')])
        if name == 'object_uncertain' or (name == 'object_resolved' and len(deletes) == 1):
            raise TimeoutError('test transport')
        delete(blob, *args, **kwargs)
        if name == 'object_insert' and len(deletes) == 1:
            put(f'record-wal/{UID}/c/new')

    if name.startswith(('chunks_', 'versions_')):
        for path in [
            f'chunks/{UID}/c/1',
            f'chunks/{UID}/c/2',
            f'chunks/{UID}/other/1',
            f'audio/{UID}/c/1',
            'chunks/other/c/1',
        ]:
            put(path)

    from database import legal_holds, home_feed_writer
    from database import batch_pipeline_conversation_purge as purge
    from database import batch_pipeline_conversation_purge_scans as scans

    def dump(*, initial=False):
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
        scan = docs.get(JOB, {}).get('owner_scan')
        if scan and not initial:
            for field, key in [('token', 'run_token'), ('epoch', 'scan_epoch')]:
                assert len(scan[field]) == 32
                for member in scan['members']:
                    data = docs[JOB.replace('/task', '/' + member)]
                    assert data[key] == scan[field]
                    data[key] = '<' + field + '>'
                scan[field] = '<' + field + '>'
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
                        'post_window_due_at',
                        'armed_at',
                        'lease_until',
                        'write_pending_until',
                        'remote_inflight_at',
                        'started_at',
                        'expires_at',
                    )
                    else v
                )
                for k, v in data.items()
            },
        )
    versions = iter(range(1, 500))
    with patch.object(home_feed_writer, 'uuid4', lambda: uuid.UUID(int=next(versions), version=4)):
        batch.commit()
    with pool.connection() as conn:
        conn.execute('TRUNCATE docs, jobs, results, control')
        if name in ('mirror_dev', 'mirror_prod'):
            prefix = 'batch_pipeline_' + name.split('_')[-1]
            shard = f'scheduler_{int(KEY[:8], 16) % 64:02}'
            conn.execute("INSERT INTO control (namespace,key,doc) VALUES (%s,%s,'{}')", (prefix, shard))
            conn.execute(
                "INSERT INTO docs VALUES (%s,'pull_claims',%s,'{}'),(%s,'gpus','reserved','{}')",
                (prefix, shard, prefix),
            )
        if name == 'mirror_pages':
            conn.execute(
                "INSERT INTO docs SELECT %s,'artifacts',i::text,jsonb_build_object('owner_key',%s::text) FROM generate_series(1,201) AS i",
                (NS, KEY),
            )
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
    case = dict(name=name, seed=dump(initial=True), pg=pg_state(pool), task=task, steps=[])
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
        if name in ('upload', 'sealed_upload', 'later_upload') and 'upload' not in case:
            data = dict(
                owner_key=KEY,
                conversation_id='c',
                write_pending_until=harness.parse_instant('2024-01-01T00:02:00Z'),
                expires_at=1,
            )
            path = NS + '_artifacts/a'
            db.document(path).set(data)
            case['upload'] = {path: data}
        if name in ('rearm', 'sealed_rearm') and 'upload' not in case:
            data = dict(seed[JOB], arm_revision='second')
            db.document(JOB).update(data)
            case['upload'] = {JOB: data}
        if name in ('concurrent', 'sealed_concurrent') and 'peer' not in case:
            case['peer'] = request()
        return original(*args, **kwargs)

    from database.jobstore import dual_store
    from types import SimpleNamespace

    settle_ms = []

    def settle(delay):
        settle_ms.append(round(delay * 1000))
        if name.startswith('mirror_late') and len(settle_ms) == 2:
            with pool.connection() as conn:
                for owner, key in [(KEY, 'late'), ('other', 'preserve')]:
                    conn.execute(
                        "INSERT INTO results (namespace,key,doc) VALUES (%s,%s,jsonb_build_object('owner_key',%s::text,'state','old'))",
                        (NS, key, owner),
                    )

    scheduler = SimpleNamespace(monotonic=dual_store.time.monotonic, sleep=settle)

    def run_counted(*args):
        if name.startswith('budget_') and not case['steps']:
            return run(*args, sleep=waits.append, budget_seconds=0)
        return run(*args, sleep=waits.append)

    calls = []

    def step():
        cost.counts.clear()
        waits.clear()
        settle_ms.clear()
        with notices(name, calls), audio_storage(name, bucket, deletes, db), patch.object(
            dual_store, 'time', scheduler
        ), measure(cost):
            reply = request()
        case['steps'].append(
            dict(
                reply=reply,
                objects=objects(),
                docs=dump(),
                pg=pg_state(pool),
                yields=len(waits),
                settle_ms=settle_ms.copy(),
                reads=cost.summary()['firestore_reads'],
            )
        )
        if name.startswith('notice_'):
            case['steps'][-1]['notices'] = calls.copy()
        assert all(t == 0.6 for t in waits)
        print(name, reply, cost.summary(), len(waits), settle_ms, flush=True)

    with patch.object(scans, 'run_job', run_counted), patch.object(local_storage.LocalBlob, 'delete', remove):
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
        if name in ('one', 'rearm', 'notice_retry', 'notice_partial') or name.startswith('budget_'):
            step()
        if name in ('upload', 'sealed_upload', 'later_upload'):
            later = harness.parse_instant('2024-01-01T00:04:00Z')
            with patch.object(harness._dt.datetime, 'now', lambda tz=None: later.astimezone(tz)):
                step()
    if name.startswith(("object_", "versions_")):
        case["deletes"] = deletes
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
        ('epoch', {marker: dict(pending, wipe_due_at=1704067200)}),
        ('epoch-ms', {marker: dict(pending, wipe_due_at=1704067200123)}),
        ('epoch-string', {marker: dict(pending, wipe_due_at='1704067200.125')}),
        ('iso-date', {marker: dict(pending, wipe_due_at='2024-05-02')}),
        ('iso-naive', {marker: dict(pending, wipe_due_at='2024-05-02T01:02:03.12345')}),
        ('iso-utc', {marker: dict(pending, wipe_due_at='2024-05-02T01:02:03Z')}),
        ('iso-space', {marker: dict(pending, wipe_due_at='2024-05-02 01:02:03')}),
        ('iso-minute', {marker: dict(pending, wipe_due_at='2024-05-02T01:02')}),
        ('legacy state', {marker: dict(pending, wipe_status='pending')}),
        ('empty state', {marker: dict(pending, wipe_status='')}),
        ('feedback only', {marker: dict(reason='note')}),
        ('failed billing', {marker: dict(pending, wipe_status='billing_failed')}),
        ('inputs', {held: dict(count=' 12 ', seconds='-10.5'), backlog: dict(count=False, seconds='1.12e3')}),
        ('nonnumeric', {held: dict(count=[], seconds={'s': 1}), backlog: dict(count='Infinity', seconds='NaN')}),
        ('large count', {held: dict(count='1e20', seconds='1_234'), backlog: dict(count='9.99', seconds=1234.99)}),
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
            timestamp=hasattr(docs.get(marker, {}).get('wipe_due_at'), 'isoformat'),
            status=response.status_code,
            body=response.json(),
            media=response.headers['content-type'],
        )


def account_cases():
    marker = f'account_deletions/{UID}'
    job = dict(wipe_job_id='task', wipe_status='pending')
    pending = dict(
        job,
        wipe_status='pending_deletion',
        wipe_due_at=harness.parse_instant('2024-01-02T00:00:00Z'),
        grace_actions_complete=True,
    )
    now = harness.parse_instant(NOW)
    hold = {f'legal_holds/{UID}': dict(active=True, issuer='admin', schema_version='legal_hold.v1')}
    task = {'job_id': 'task'}
    for name, body in [
        ('invalid', []),
        ('empty', {}),
        ('blank', {'job_id': ''}),
        ('integer', {'job_id': 1}),
        ('missing', task),
        ('noauth', task),
    ]:
        yield 'wipe', name, {}, body
    for name, docs, token in [
        ('evidence_missing', {}, 'unknown'),
        ('evidence_completed', {marker: dict(job, wipe_status='completed')}, 'unknown'),
        ('evidence_future', {marker: pending}, 'unknown'),
        ('evidence_unset', {marker: pending}, ''),
        ('evidence_invalid', {marker: pending}, ['bad']),
        ('evidence_ambiguous', {marker: job, 'account_deletions/other': job}, 'unknown'),
    ]:
        yield 'wipe', name, docs, dict(task, speaker_evidence_verification=token)
    for state in ['pending', 'retrying', 'failed', 'billing_failed', 'running', 'pending_deletion']:
        yield 'wipe', 'locked_' + state, {marker: dict(job, wipe_status=state)}, task
    for state in ['completed', 'cancelled', 'deleting_auth', 'blocked_operational_hold', 'unknown']:
        yield 'wipe', state, {marker: dict(job, wipe_status=state)}, task
    for name, docs in [
        ('ambiguous', {marker: job, 'account_deletions/another': job}),
        ('different', {marker: dict(job, wipe_job_id='other')}),
        ('locked', {marker: job}),
        ('grace', {marker: pending}),
        ('incomplete', {marker: dict(pending, wipe_due_at=now, grace_actions_complete=False)}),
        ('malformed', {marker: dict(pending, wipe_due_at='tomorrow')}),
        ('active', {marker: dict(job, wipe_status='running', wipe_running_at=now)}),
        ('protected', {marker: dict(job, wipe_status='running', wipe_running_at=now, go_queue_erase_armed_at=now)}),
        (
            'parked',
            {
                **hold,
                marker: dict(
                    job,
                    wipe_status='failed',
                    wipe_blocked_at=now,
                    wipe_failed_at=now,
                    wipe_blocked_class='LegalHoldActive',
                ),
            },
        ),
        ('held', {**hold, marker: job}),
        (
            'lease_boundary',
            {marker: dict(job, wipe_status='running', wipe_running_at=harness.parse_instant('2023-12-31T23:15:00Z'))},
        ),
        (
            'protected_boundary',
            {
                marker: dict(
                    job,
                    wipe_status='running',
                    wipe_running_at=harness.parse_instant('2023-12-31T23:56:00Z'),
                    go_queue_erase_armed_at=now,
                )
            },
        ),
        (
            'protected_receipt',
            {
                marker: dict(
                    job,
                    wipe_status='running',
                    wipe_running_at=harness.parse_instant('2023-12-31T23:40:00Z'),
                    go_queue_erase_armed_at=now,
                    go_queue_erase_receipt_at=now,
                )
            },
        ),
        ('unknown_job', {marker: dict(wipe_job_id='task')}),
        ('missing_due', {marker: dict(job, wipe_status='pending_deletion', grace_actions_complete=True)}),
        ('blocked', {marker: dict(job, wipe_status='blocked_operational_hold', wipe_hold_had_approval=True)}),
        ('due', {marker: dict(pending, wipe_due_at=now)}),
        (
            'stale',
            {marker: dict(job, wipe_status='running', wipe_running_at=harness.parse_instant('2023-12-31T23:00:00Z'))},
        ),
        ('billing_failed', {marker: dict(job, wipe_status='billing_failed')}),
        ('terminal', {marker: dict(job, wipe_status='failed')}),
    ]:
        yield 'wipe', name, docs, task
    for name, docs, body in [
        ('noauth', {}, {}),
        ('bad_grace', {}, {}),
        ('invalid_body', {}, []),
        ('bad_reason', {}, dict(reason=2)),
        ('bad_bool', {}, dict(erase_now='bad')),
        ('held', hold, {}),
        ('invalid_hold', {f'legal_holds/{UID}': dict(active=False)}, {}),
        ('running', {marker: dict(job, wipe_status='running')}, {}),
        ('pending', {marker: job}, {}),
        ('completed', {marker: dict(job, wipe_status='completed')}, {}),
        ('malformed', {marker: dict(wipe_status=2)}, {}),
        ('cannot_join', {marker: pending}, {}),
        ('erase_now', {marker: pending}, dict(erase_now=True)),
        ('grace', {}, {}),
        (
            'grace_existing',
            {
                'batch_pipeline_privacy/'
                + KEY: dict(generation=23, blocked=False, purging=False, account_epoch=13, extra='keep'),
                'batch_pipeline_privacy/' + KEY + '/account_authority/head': dict(account_epoch=27),
            },
            {},
        ),
        (
            'grace_bad_epoch',
            {'batch_pipeline_privacy/' + KEY: dict(account_epoch='bad', generation=0, blocked=False, purging=False)},
            {},
        ),
        (
            'grace_head',
            {'batch_pipeline_privacy/' + KEY + '/account_authority/head': dict(account_epoch=12, tag='keep')},
            {},
        ),
        (
            'grace_invalid_head',
            {'batch_pipeline_privacy/' + KEY + '/account_authority/head': dict(account_epoch=-1)},
            {},
        ),
        (
            'grace_bool_epoch',
            {'batch_pipeline_privacy/' + KEY: dict(account_epoch=True, generation=0, blocked=False, purging=False)},
            {},
        ),
        ('grace_nulls', {}, dict(reason=None, reason_details=None)),
        ('grace_reason', {}, dict(reason='  reason  ', extra='ignored')),
        ('grace_details', {}, dict(reason_details='details')),
        ('grace_disabled', {}, {}),
        ('grace_duplicate', {}, {}),
        ('grace_y', {}, dict(erase_now='Y')),
        ('grace_n', {}, dict(erase_now='N')),
        ('grace_float', {}, dict(erase_now=0.5)),
        ('grace_number', {}, dict(erase_now=2)),
        ('grace_unexpected', {}, dict(erase_now={})),
        ('grace_revoke_failure', {}, {}),
        ('grace_credentials_failure', {}, {}),
        ('immediate_revoke_failure', {}, {}),
        ('immediate_credentials_failure', {}, {}),
        ('immediate_cancelled', {marker: dict(job, wipe_status='cancelled')}, dict(reason='detail')),
        ('immediate_billing', {marker: dict(job, wipe_status='billing_failed')}, {}),
        ('invalid_query_and_body', {}, dict(erase_now='bad')),
        ('blank_query', {}, {}),
        ('wrong_model', {}, 'value'),
        ('grace_false', {}, dict(erase_now='false')),
        ('grace_immediate', {}, dict(erase_now=1)),
        ('grace_zero', {}, dict(erase_now=0)),
        ('grace_null', {}, dict(erase_now=None)),
        ('grace_many_errors', {}, dict(erase_now=[], reason=False, reason_details=123)),
        ('grace_feedback', {}, dict(reason='test', reason_details='detail')),
        ('grace_cancelled', {marker: dict(job, wipe_status='cancelled')}, {}),
        ('grace_billing', {marker: dict(job, wipe_status='billing_failed')}, {}),
        ('grace_fail', {}, {}),
        ('immediate', {}, None),
        ('immediate_failure', {}, {}),
        ('dispatch_failed', {}, {}),
        ('other', {'account_deletions/other': pending}, {}),
    ]:
        yield 'delete', name, docs, body
    for name, docs in [
        ('noauth', {}),
        ('missing', {}),
        ('other', {'account_deletions/other': pending}),
        ('running', {marker: dict(job, wipe_status='running')}),
        ('cancelled', {marker: dict(job, wipe_status='cancelled')}),
        ('pending', {marker: job}),
        ('deleted', {marker: dict(job, wipe_status='completed')}),
        ('restored', {marker: pending}),
        ('held', {marker: pending, **hold}),
        ('missing_due', {marker: dict(job, wipe_status='pending_deletion', grace_actions_complete=True)}),
        ('expired_retry', {marker: dict(pending, wipe_due_at=now, grace_actions_complete=False)}),
        ('expired_held', {marker: dict(pending, wipe_due_at=now), **hold}),
        ('revoke_failure', {marker: dict(pending, grace_actions_complete=False)}),
        ('credentials_failure', {marker: dict(pending, grace_actions_complete=False)}),
        ('expired', {marker: dict(pending, wipe_due_at=now)}),
        ('bad_due', {marker: dict(pending, wipe_due_at='tomorrow')}),
        ('incomplete', {marker: dict(pending, grace_actions_complete=False)}),
        ('failed', {marker: dict(pending, grace_actions_complete=False)}),
        ('missing_job', {marker: dict(wipe_status='pending_deletion')}),
    ]:
        yield 'restore', name, docs, None


def actions(db, client, emulator, locks):
    from database import sync_jobs, users, account_deletion_grace, batch_account_authority
    from types import SimpleNamespace
    from services.users import account_deletion as service
    from google.cloud.firestore_v1._helpers import decode_dict
    from google.cloud.firestore_v1.types import Document
    from contextlib import ExitStack
    from testing.firestore_operation_meter import measure

    def dump():
        docs = {k: decode_dict(Document.from_json(json.dumps(v)).fields, db) for k, v in emulator.dump().items()}
        for k in list(docs):
            if k.startswith('batch_privacy_late_sweeps/'):
                assert len(k.split('/')[1]) == 32
                row = docs.pop(k)
                assert hasattr(row['changed_at'], 'isoformat')
                row['changed_at'] = '<commit>'
                docs['batch_privacy_late_sweeps/receipt'] = row
            if k.startswith('batch_pipeline_privacy/') and 'memo_token' in docs[k]:
                assert len(docs[k]['memo_token']) == 32
                docs[k]['memo_token'] = '<memo_token>'
                if 'go_revision' in docs[k]:
                    assert hasattr(docs[k]['go_revision'], 'isoformat')
                    docs[k]['go_revision'] = '<commit>'
        return docs

    key = sync_jobs._key(f'sync_job_lock:account-deletion:{UID}')
    for kind, name, seed, body in account_cases():
        emulator.clear()
        for path, data in seed.items():
            db.document(path).set(data)
        assert not locks.exists(key)
        if name.startswith('locked'):
            locks.set(key, 'peer', ex=1800)
        before = dump()
        calls = []

        def effect(label):
            def run(*args, **kwargs):
                assert args[0] == UID
                calls.append(label)
                if (
                    (label == 'billing' and (kind == 'wipe' or name in ('grace_fail', 'immediate_failure', 'failed')))
                    or name.endswith(label + '_failure')
                    or (label == 'enqueue' and name == 'dispatch_failed')
                ):
                    raise RuntimeError('local failure')

            return run

        path = {'wipe': 'account-deletion-wipes/run', 'delete': 'delete-account', 'restore': 'restore-account'}[kind]
        query = (
            '?grace=on'
            if name.startswith('grace') or name in ('cannot_join', 'erase_now')
            else '?grace=bad' if name == 'bad_grace' else ''
        )
        query = {
            'grace_disabled': '?grace=off',
            'grace_duplicate': '?grace=off&grace=on',
            'invalid_query_and_body': '?grace=x',
            'blank_query': '?grace=',
        }.get(name, query)
        token = 'parity' if kind == 'wipe' else harness.TEST_ADMIN_KEY + UID
        headers = {} if name == 'noauth' else {'Authorization': 'Bearer ' + token}
        if name == 'terminal':
            headers['X-CloudTasks-TaskRetryCount'] = '99'
        cost = harness._Cost()
        with ExitStack() as stack:
            stack.enter_context(patch.object(sync_jobs, 'r', locks))
            # Deterministic job IDs and operation digests, separate from lock tokens.
            sequence = iter(range(100, 130))
            stack.enter_context(patch.object(batch_account_authority, 'uuid4', lambda: uuid.UUID(int=next(sequence))))
            for module in (users, account_deletion_grace):
                stack.enter_context(
                    patch.object(
                        module,
                        'uuid',
                        SimpleNamespace(uuid4=lambda sequence=iter(range(1, 30)): uuid.UUID(int=next(sequence))),
                    )
                )
            for obj, method, label in [
                (service, '_cancel_subscription_for_account_deletion', 'billing'),
                (service.firebase_auth, 'revoke_refresh_tokens', 'revoke'),
                (service, 'delete_account_credentials', 'credentials'),
                (service, 'enqueue_deletion_wipe', 'enqueue'),
            ]:
                stack.enter_context(patch.object(obj, method, effect(label)))
            with measure(cost):
                response = client.request(
                    'DELETE' if kind == 'delete' else 'POST', '/v1/users/' + path + query, json=body, headers=headers
                )
        lock = locks.get(key)
        assert lock == (b'peer' if name.startswith('locked') else None), (lock, key)
        if lock:
            locks.delete(key)
        print(kind, name, response.status_code, response.json(), calls, flush=True)
        yield dict(
            kind=kind,
            name=name,
            seed=before,
            query=query,
            body=body,
            calls=calls,
            docs=dump(),
            status=response.status_code,
            reply=response.json(),
            media=response.headers['content-type'],
            retry=response.headers.get('retry-after'),
            reads=cost.summary()['firestore_reads'],
        )


def main(root):
    from redis import Redis

    host, port = os.environ['REDIS_TEST_ADDR'].split(':')
    assert host == '127.0.0.1'
    locks = Redis(host=host, port=int(port), password=os.environ['REDIS_TEST_PASSWORD'])
    assert locks.ping()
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
            'BUCKET_BATCH_PIPELINE': 'demo-private',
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
        account = list(actions(db, client, emulator, locks))
        TARGET.with_name('deletion_actions.json').write_text(
            '[\n'
            + ',\n'.join(
                json.dumps(
                    x, default=lambda t: t.isoformat().replace('+00:00', 'Z'), separators=(',', ':'), sort_keys=True
                )
                for x in account
            )
            + '\n]\n'
        )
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

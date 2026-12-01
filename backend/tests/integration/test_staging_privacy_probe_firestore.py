"""Exercise the scoped staging probe and real lease certification on loopback Firestore."""

from dataclasses import replace
import os
from types import SimpleNamespace
import time
from uuid import uuid4

import fakeredis
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from config.batch_pipeline import Priority, scheduler_control_key
from database import batch_privacy_write_authority as authority, batch_privacy_write_cache as cache
from database.batch_pipeline_store import FirestoreStore, FirestoreTransaction
from utils.batch_pipeline import staging_privacy_probe as harness
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.scheduler import owner_key

pytestmark = pytest.mark.integration


def ref(store: FirestoreStore, table: str, key: str):
    return store.client.collection(f'{store.namespace}_{table}').document(key)


def manifest_for(uid: str) -> harness.Manifest:
    key = owner_key(uid)
    return harness.Manifest(uid, f'{int(Priority.FRESH)}_{key}', f'{uid}-ready', scheduler_control_key(key))


def draw_manifest() -> harness.Manifest:
    return manifest_for(f'sca3508-synthetic-{uuid4().hex}')


def test_manifest_rejects_noncanonical_owner_and_foreign_refs():
    manifest = draw_manifest()
    for field, value in {
        'owner_id': 'ordinary-user',
        'queue_id': f'{int(Priority.FRESH)}_{owner_key("foreign")}',
        'job_id': 'foreign-job',
        'shard': 'scheduler_invalid',
    }.items():
        with pytest.raises(ValueError, match='manifest'):
            replace(manifest, **{field: value})


def test_entry_requires_real_exact_staging_client_and_dedicated_redis(monkeypatch):
    manifest = draw_manifest()
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.delenv('OMI_DEPLOYMENT', raising=False)
    monkeypatch.delenv('REDIS_DB_HOST', raising=False)
    with pytest.raises(RuntimeError, match='real named staging'):
        harness._staging_store(manifest)

    monkeypatch.setenv('OMI_DEPLOYMENT', 'staging')
    monkeypatch.setattr(harness, 'assert_staging_isolation', lambda *, force: None)
    monkeypatch.setenv('BPP_WRITE_REDIS_HOST', 'shared-redis.staging.svc.cluster.local')
    with pytest.raises(RuntimeError, match='dedicated staging Redis'):
        harness._staging_store(manifest)

    monkeypatch.setenv('BPP_WRITE_REDIS_HOST', harness.DEDICATED_REDIS)
    monkeypatch.setenv('BPP_WRITE_REDIS_PORT', '6379')
    monkeypatch.setenv('BPP_WRITE_REDIS_PASSWORD', 'synthetic-secret-for-test')
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"bpp_tokenless_write_shadow":100}')
    client = SimpleNamespace(_database_string='projects/based-hardware/databases/(default)', _emulator_host=None)
    monkeypatch.setattr(harness, 'FirestoreStore', lambda namespace: SimpleNamespace(client=client))
    with pytest.raises(RuntimeError, match='not bound'):
        harness._staging_store(manifest)
    client._database_string = harness.EXPECTED_DATABASE
    assert harness._staging_store(manifest).client is client
    with monkeypatch.context() as flags:
        flags.setenv('FIRESTORE_READ_LEVERS', '{"bpp_tokenless_write_shadow":100,"bpp_generation_memo":100}')
        with pytest.raises(RuntimeError, match='sampled write-shadow owner'):
            harness._staging_store(manifest)
    monkeypatch.setenv('REDIS_DB_HOST', 'shared-redis.staging.svc.cluster.local')
    with pytest.raises(RuntimeError, match='dedicated staging Redis'):
        harness._staging_store(manifest)
    monkeypatch.delenv('REDIS_DB_HOST')
    monkeypatch.setenv('FIRESTORE_EMULATOR_HOST', '127.0.0.1:8080')
    with pytest.raises(RuntimeError, match='real named staging'):
        harness._staging_store(manifest)


@pytest.fixture
def world(monkeypatch):
    host = os.getenv('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback emulator required')
    client = firestore.Client(project=f'demo-sca3508-{uuid4().hex[:12]}', credentials=AnonymousCredentials())
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"bpp_tokenless_write_shadow":100}')
    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic-cache-proof-signing-key')
    redis = fakeredis.FakeRedis()
    monkeypatch.setattr(cache, '_redis', lambda: redis)
    monkeypatch.setattr(cache, 'available', lambda _: True)  # Exercise the real cache path on loopback only.
    monkeypatch.setattr(authority, 'ttl_disabled', lambda: False)
    store = FirestoreStore('batch_pipeline_prod', firestore_client=client)
    manifest = draw_manifest()
    for _ in range(1024):
        sentinel = draw_manifest()
        if sentinel.shard == manifest.shard:
            break
    else:
        pytest.fail('failed to find a same-shard sentinel')

    now = time.time()
    for scope in (manifest, sentinel):
        client.collection('users').document(scope.owner_id).set({'data_protection_level': 'standard'})
        key = owner_key(scope.owner_id)
        client.collection('batch_pipeline_privacy').document(key).set(
            {'generation': 0, 'blocked': False, 'purging': False}
        )
        item = WorkItem(
            scope.job_id,
            scope.owner_id,
            now,
            'gs://synthetic-fixture/no-audio',
            1,
            Priority.FRESH,
            privacy_generation=0,
            requires_compute_admission=True,
        )
        ref(store, 'jobs', scope.job_id).set(
            dict(
                item.to_dict(),
                owner_key=key,
                state='ready',
                token='',
                attempt=0,
                available_at=now,
                priority=int(item.priority),
                next='',
            )
        )
        ref(store, 'queues', scope.queue_id).set(
            {'head': scope.job_id, 'tail': scope.job_id, 'deficit': 0.0, 'continuing': False}
        )
    ref(store, 'control', manifest.shard).set({'rings': {str(int(Priority.FRESH)): [sentinel.queue_id]}})
    ref(store, 'control', 'scheduler').set({'rings': {}})
    ref(store, 'pull_claims', manifest.shard).set({'token': 'sentinel', 'expires_at': now + 30})
    yield store, manifest, sentinel
    redis.close()
    client.close()


def test_run_compares_both_sites_and_only_leases_the_manifest_job(world, monkeypatch):
    store, manifest, sentinel = world
    untouched = [
        ref(store, 'jobs', sentinel.job_id),
        ref(store, 'queues', sentinel.queue_id),
        ref(store, 'control', manifest.shard),
        ref(store, 'control', 'scheduler'),
        ref(store, 'pull_claims', manifest.shard),
    ]
    before = [(snapshot.to_dict(), snapshot.update_time) for snapshot in (ref.get() for ref in untouched)]
    flush = FirestoreTransaction.flush
    writes = []

    def record_flush(view):
        writes.append(set(view.writes) | set(view.patches))
        assert not view.external
        return flush(view)

    monkeypatch.setattr(FirestoreTransaction, 'flush', record_flush)
    receipt = harness._run_scoped(store, manifest)
    assert receipt['lease_count'] == receipt['attempt'] == 1
    assert receipt['shadow_matches'] == {'probe': 1, 'lease': 1}
    assert writes == [set(), {('queues', manifest.queue_id), ('jobs', manifest.job_id)}]
    job = ref(store, 'jobs', manifest.job_id).get().to_dict()
    assert job['state'] == 'leased' and job['attempt'] == 1 and job['token']
    assert ref(store, 'queues', manifest.queue_id).get().to_dict()['head'] == ''
    assert [(snapshot.to_dict(), snapshot.update_time) for snapshot in (ref.get() for ref in untouched)] == before
    with pytest.raises(ValueError, match='exactly its ready job'):
        harness._run_scoped(store, manifest)


@pytest.mark.parametrize('foreign', ['head', 'owner', 'tail', 'linked', 'discovered'])
def test_foreign_or_advertised_rows_fail_before_probe(world, monkeypatch, foreign):
    store, manifest, sentinel = world
    queue = ref(store, 'queues', manifest.queue_id)
    job = ref(store, 'jobs', manifest.job_id)
    if foreign in {'head', 'tail'}:
        queue.update({foreign: sentinel.job_id})
    elif foreign == 'owner':
        job.update({'owner_id': sentinel.owner_id})
    elif foreign == 'linked':
        job.update({'next': sentinel.job_id})
    else:
        ref(store, 'control', manifest.shard).set({'rings': {str(int(Priority.FRESH)): [manifest.queue_id]}})

    def unexpected_probe(*args):
        pytest.fail('foreign data reached the probe site')

    monkeypatch.setattr(FirestoreTransaction, 'probe_write_privacy', unexpected_probe)
    with pytest.raises(ValueError, match='manifest|scheduler discovery'):
        harness._run_scoped(store, manifest)
    assert job.get().to_dict()['state'] == ref(store, 'jobs', sentinel.job_id).get().to_dict()['state'] == 'ready'


def test_lease_transaction_rechecks_the_head_after_warming(world, monkeypatch):
    store, manifest, sentinel = world
    run = store.run
    calls = []

    def replace_head(body):
        result = run(body)
        calls.append(body.__name__)
        if calls == ['warm']:
            ref(store, 'queues', manifest.queue_id).update({'head': sentinel.job_id})
        return result

    monkeypatch.setattr(store, 'run', replace_head)
    with pytest.raises(ValueError, match='exactly its ready job'):
        harness._run_scoped(store, manifest)
    assert calls == ['warm']
    assert ref(store, 'jobs', manifest.job_id).get().to_dict()['state'] == 'ready'

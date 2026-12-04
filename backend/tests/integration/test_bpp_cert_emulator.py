"""SCA-3508 (c'): the shared owner certificate against a loopback Firestore emulator.

Real SDK transactions, real server read_time, the installed Commit fence (token
rotation and the certificate commit budget) and real SDK retries. Redis is
fakeredis. Run under ``firebase emulators:exec --only firestore``; no cloud fallback.
"""

import os
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

pytestmark = pytest.mark.integration


@pytest.fixture
def w(monkeypatch):
    host = os.getenv('FIRESTORE_EMULATOR_HOST', '')
    if not host:
        pytest.skip('explicit loopback Firestore emulator required')
    assert host.startswith(('127.0.0.1:', 'localhost:')), 'no cloud fallback'
    from google.auth.credentials import AnonymousCredentials
    from google.cloud import firestore
    import fakeredis

    from database import _client  # noqa: F401  installs the Commit fence
    from database import batch_pipeline_privacy as privacy
    from database import batch_privacy_cert as cert
    from database import batch_privacy_owner_cache as storage

    client = firestore.Client(project='demo-sca3508-cert', credentials=AnonymousCredentials())
    uid = 'cert-' + uuid4().hex
    owner = privacy.privacy_owner_key(uid)
    user = client.document(f'users/{uid}')
    for cid in ('source', 'other'):
        user.collection('conversations').document(cid).set(
            {'id': cid, 'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True}
        )
    user.set({'data_protection_level': 'standard', 'private_cloud_sync_enabled': True})
    client.document(f'batch_pipeline_privacy/{owner}').set(
        {'generation': 7, 'blocked': False, 'purging': False, 'memo_token': uuid4().hex, 'memo_schema': 1}
    )
    epoch = client.document(f'{cert.EPOCH_COLLECTION}/{cert.EPOCH_DOCUMENT}')
    epoch.set({'value': uuid4().hex, 'seq': 1, 'frozen': False})

    redis = fakeredis.FakeRedis()
    monkeypatch.setattr(storage, '_redis', lambda: redis)
    # The production guard refuses Redis for emulator clients; this proof opts in.
    monkeypatch.setattr(storage, 'available', lambda _client: True)
    monkeypatch.setattr(privacy, 'ttl_disabled', lambda: False)
    for name in ('_epochs', '_epoch_floors', '_accepted', '_ambiguous', '_inflight', '_exported_epoch'):
        monkeypatch.setattr(cert, name, {})
    monkeypatch.setattr(cert, '_exported_inflight', set())
    monkeypatch.setattr(cert, 'parallel_sample', lambda _uid: False)
    monkeypatch.setenv('BPP_CERT_MODE', 'on')
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"bpp_shared_owner_cache":100}')
    walks = []
    original_walk = privacy._assert_batch_write_allowed_live

    def counting_walk(*args, **kwargs):
        walks.append(1)
        return original_walk(*args, **kwargs)

    monkeypatch.setattr(privacy, '_assert_batch_write_allowed_live', counting_walk)
    scratch = client.document(f'cert_scratch/{uid}')

    def check(ids=('source',), site='store_post_intake', *, pause=0.0, attempts=None):
        seen = []

        @firestore.transactional
        def authorize(tx):
            seen.append(tx._id)
            generation = privacy.assert_batch_write_allowed(
                client, tx, uid, conversation_ids=list(ids), expected_generation=7, cert_site=site
            )
            if pause:
                time.sleep(pause)
            tx.set(scratch, {'n': len(seen)})
            return generation

        transaction = client.transaction() if attempts is None else client.transaction(max_attempts=attempts)
        return authorize(transaction), seen

    def entry():
        return storage.read_certificate(client, owner)

    def rewrite(**changes):
        current = entry()
        fields = {**current.__dict__, **changes}
        storage.store_certificate(client, owner, storage.Certificate(**fields), ttl_seconds=960)

    yield SimpleNamespace(
        client=client,
        uid=uid,
        owner=owner,
        user=user,
        epoch=epoch,
        check=check,
        entry=entry,
        rewrite=rewrite,
        walks=walks,
        cert=cert,
        privacy=privacy,
        storage=storage,
        redis=redis,
    )
    redis.close()


def test_mint_uses_server_read_time_and_then_serves_with_one_token_read(w):
    before = time.time()
    assert w.check()[0] == 7
    issued = w.entry().issued_at
    assert before - 60 < issued < time.time() + 60  # server time, sanity bound only
    w.walks.clear()
    assert w.check()[0] == 7
    assert w.walks == []


def test_retry_that_crosses_expiry_walks_in_that_attempt(w, monkeypatch):
    """Attempt 1 accepts, runs past the 20 s commit budget (shrunk here) and aborts at
    the Commit boundary; the SDK retry reads a new token whose server read_time is
    past issued_at + L - S, so it walks live in that attempt and commits."""
    w.check()
    lifetime, _ = w.cert.SITES['store_post_intake']
    # Leave 1 s of acceptance window from now (server time ~= local time on loopback).
    w.rewrite(issued_at=time.time() - (lifetime - w.cert.TRANSACTIONAL_MARGIN_SECONDS) + 1.0)
    monkeypatch.setattr(w.cert, 'COMMIT_BUDGET_SECONDS', 0.5)
    budget = w.cert.FALLBACKS.labels('store_post_intake', 'commit_budget')._value.get()
    expired = w.cert.FALLBACKS.labels('store_post_intake', 'expired')._value.get()
    w.walks.clear()
    generation, attempts = w.check(pause=2.0)
    assert generation == 7
    assert len(attempts) == 2 and attempts[0] != attempts[1], 'a new transaction id per attempt'
    assert w.cert.FALLBACKS.labels('store_post_intake', 'commit_budget')._value.get() == budget + 1
    assert w.cert.FALLBACKS.labels('store_post_intake', 'expired')._value.get() == expired + 1
    assert len(w.walks) == 1, 'only the retry walked'


def test_real_fenced_policy_write_rotates_and_invalidates(w):
    w.check()
    w.user.update({'store_recording_permission': True})  # USER_POLICY_FIELDS: the fence rotates the token
    w.walks.clear()
    assert w.check()[0] == 7
    assert len(w.walks) == 1


def test_real_fenced_tombstone_refuses_at_the_next_check(w):
    w.check()
    w.user.collection('deleted_conversations').document('source').set({'deleted_at': 1})
    with pytest.raises(w.privacy.BatchPrivacyBlocked, match='conversation_deleted'):
        w.check()


def test_scope_widening_walks_then_covers_the_union(w):
    w.check(ids=('source',))
    w.walks.clear()
    w.check(ids=('source', 'other'))
    assert len(w.walks) == 1
    w.walks.clear()
    w.check(ids=('other',))
    assert w.walks == []


@pytest.mark.parametrize('state', ['missing', 'frozen', 'malformed'])
def test_missing_frozen_or_malformed_epoch_never_mints_or_accepts(w, state):
    w.check()
    if state == 'missing':
        w.epoch.delete()
    elif state == 'frozen':
        w.epoch.set({'value': uuid4().hex, 'seq': 2, 'frozen': True})
    else:
        w.epoch.set({'value': 12, 'frozen': 'no'})
    w.cert._epochs.clear()
    w.redis.flushall()
    w.walks.clear()
    w.check()
    w.check()
    assert len(w.walks) == 2 and w.entry() is None


def test_unreadable_epoch_never_mints_or_accepts(w, monkeypatch):
    from google.api_core import exceptions as google_errors
    from google.cloud.firestore_v1.document import DocumentReference

    w.check()
    original = DocumentReference.get

    def get(self, *args, **kwargs):
        if self.path == f'{w.cert.EPOCH_COLLECTION}/{w.cert.EPOCH_DOCUMENT}':
            raise google_errors.ServiceUnavailable('synthetic')
        return original(self, *args, **kwargs)

    monkeypatch.setattr(DocumentReference, 'get', get)
    w.cert._epochs.clear()
    w.walks.clear()
    w.check()
    assert len(w.walks) == 1, 'an existing certificate is not accepted'
    w.redis.flushall()
    w.check()
    assert w.entry() is None, 'and the fallback walk does not mint'


def test_new_epoch_value_invalidates_every_certificate(w):
    w.check()
    w.epoch.set({'value': uuid4().hex, 'seq': 2, 'frozen': False})
    w.cert._epochs.clear()
    w.walks.clear()
    w.check()
    assert len(w.walks) == 1


def test_postgres_store_check_never_consults_a_certificate(w, monkeypatch):
    from database.jobstore.postgres_store import PostgresStore

    w.check()
    reads = []
    monkeypatch.setattr(w.storage, 'read_certificate', lambda *a, **k: reads.append(a))
    store = SimpleNamespace(customer_client=w.client)
    try:
        PostgresStore.check_privacy_for(store, w.uid, ['source'], 7)
    except ValueError:
        pass  # an unbegun customer transaction may be refused; either way no certificate
    assert reads == []


class _ProcessFleet:
    """This test process as the whole fleet: its own drain gauges, scraped on every read."""

    def __init__(self, w, clock, env):
        self.w, self.clock, self.env = w, clock, env

    def _samples(self, gauge):
        from scripts import bpp_cert_epoch as ops

        return [
            ops.Sample(dict(sample.labels), sample.value, self.clock.now())
            for metric in gauge.collect()
            for sample in metric.samples
        ]

    def epoch_seen(self):
        return self._samples(self.w.cert.EPOCH_SEEN)

    def inflight(self):
        return self._samples(self.w.cert.INFLIGHT)

    def revisions(self):
        from scripts import bpp_cert_epoch as ops

        service, revision, pod = self.w.cert.process_labels()
        return [ops.Revision(service, revision, 1, dict(self.env), 'sha256:new')]

    def pods(self):
        return []


class _Clock:
    """Script time: starts at wall time, sleeps instantly, runs a check on every poll."""

    def __init__(self, on_sleep):
        self.t, self.on_sleep = time.time(), on_sleep

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds or 1.0
        self.on_sleep()


def test_epoch_operator_script_console_edit_and_restore(w, tmp_path, monkeypatch):
    from scripts import bpp_cert_epoch as ops

    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.setenv('K_REVISION', 'backend-sync-00042-abc')
    receipts = ops.Receipts(tmp_path / 'receipts.jsonl')
    env = {'BPP_CERT_MODE': 'on'}

    def poll():
        w.cert._epochs.clear()  # the 60 s cache would expire in real time; the next check refreshes
        w.check()

    clock = _Clock(poll)
    fleet = _ProcessFleet(w, clock, env)

    def run(action, apply=True):
        return ops.run(
            w.client,
            action,
            'drill',
            apply,
            fleet=fleet,
            clock=clock,
            receipts=receipts,
            options=ops.Options(poll_seconds=5.0),
        )

    w.epoch.delete()
    w.cert._epochs.clear()
    assert run('provision', apply=False)['applied'] is False
    assert not w.epoch.get().exists, 'dry run writes nothing'
    w.check()
    assert w.entry() is None, 'no epoch: the walk does not mint'

    provisioned = run('provision')['seq']
    with pytest.raises(SystemExit):
        run('provision')
    with pytest.raises(SystemExit):
        run('unfreeze')
    w.cert._epochs.clear()
    w.walks.clear()
    w.check()
    w.check()
    assert len(w.walks) == 1, 'provisioned epoch: mint, then a hit'

    # Console edit. A transaction accepted before the freeze is in flight and counted.
    held = w.client.transaction()
    held._begin()
    w.cert._epochs.clear()
    w.privacy.assert_batch_write_allowed(
        w.client, held, w.uid, conversation_ids=['source'], expected_generation=7, cert_site='store_post_intake'
    )
    assert w.cert.inflight('txn') == 1
    held._rollback()  # it ends; the drain still waits the full server lifetime
    assert w.cert.inflight('txn') == 0
    result = run('freeze')
    assert result['seq'] == provisioned + 1 and ops.status(w.client)['frozen'] is True
    receipt = result['receipt']
    assert receipt['txn_drained_at'] >= receipt['converged_at'] + ops.TXN_DRAIN_SECONDS
    w.walks.clear()
    w.check()
    assert len(w.walks) == 1, 'frozen: the certificate is not accepted'
    assert run('unfreeze')['seq'] == provisioned + 2
    w.cert._epochs.clear()
    w.walks.clear()
    w.check()
    assert len(w.walks) == 1, 'unfrozen with a new value: the old certificate is never accepted'

    # Restore: modes off everywhere, drain, restore an older doc, fresh epoch above the log.
    with pytest.raises(SystemExit, match='modes are not off'):
        run('restore-prepare')
    env['BPP_CERT_MODE'] = 'off'
    monkeypatch.setenv('BPP_CERT_MODE', 'off')
    run('restore-prepare')
    w.epoch.set({'value': uuid4().hex, 'seq': provisioned, 'frozen': False})  # the restored doc
    restored = run('restore-finish')['seq']
    assert restored > provisioned + 2 and ops.status(w.client) == {
        'exists': True,
        'seq': restored,
        'frozen': False,
        'reason': 'drill',
    }
    monkeypatch.setenv('BPP_CERT_MODE', 'on')
    w.cert._epochs.clear()
    w.redis.flushall()
    w.walks.clear()
    w.check()
    w.check()
    assert len(w.walks) == 1, 'a fresh walk under the restored epoch mints, then serves'

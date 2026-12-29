"""Exercise overlapping usage deliveries with the local Firestore and Redis test servers."""

from datetime import datetime, timezone
import os
from uuid import uuid4

from google.cloud import firestore
import pytest
from redis import Redis

from utils.batch_pipeline import go_usage

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)


@pytest.fixture
def delivery(monkeypatch):
    address = os.getenv('REDIS_TEST_ADDR', '')
    if not address and os.getenv('REDIS_DB_PORT'):
        # The emulator workflow starts a private Redis per shard.
        address = '127.0.0.1:' + os.environ['REDIS_DB_PORT']
    if not address.startswith('127.0.0.1:') or not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(
        ('127.0.0.1:', 'localhost:')
    ):
        pytest.skip('run under backend-go/scripts/with-firestore.sh and with-redis.sh')
    monkeypatch.setenv('OMI_HERMETIC_ALLOW_FAKE_REDIS', '1')
    client = firestore.Client(project='demo-usage-delivery')
    redis = Redis(host='127.0.0.1', port=int(address.split(':')[1]), password=os.getenv('REDIS_TEST_PASSWORD'))
    uid = 'usage-' + uuid4().hex
    owner = client.collection('users').document(uid)
    owner.set({'test': True})
    owner.collection('go_usage_cursor').document('start').set({'followed_at': NOW})
    monkeypatch.setenv('BATCH_GO_USAGE_PUBLISH_ENABLED', 'true')
    monkeypatch.setattr(go_usage.llm_usage, 'resolve_usage_plan_id', lambda *a, **kw: 'basic')
    monkeypatch.setattr(go_usage.fair_use, 'FAIR_USE_ENABLED', True)
    monkeypatch.setattr(go_usage.fair_use, 'redis_client', redis)

    def publish(seconds, claimed=0):
        reply = {'periods': {'2026-12': seconds}, 'metered': {'2026-12': claimed}}
        return go_usage.publish_owner(uid, now=NOW, client=client, usage=lambda _: reply)

    def metered():
        key = go_usage.fair_use._bucket_key(uid, 'sync_backfill')
        return sum(map(int, redis.hvals(key)))

    yield publish, metered, owner.collection('monthly_usage_totals').document('2026-12')
    redis.close()
    client.close()


def test_counter_restart_keeps_new_meter_steps_distinct(delivery):
    publish, metered, _ = delivery
    assert publish(100) == 100
    assert publish(10) == 0
    assert publish(40) == 30
    assert publish(40) == 0
    assert metered() == 130000


def test_slow_acknowledgement_preserves_the_next_pending_step(delivery, monkeypatch):
    publish, metered, _ = delivery
    record = go_usage.fair_use.record_speech_ms

    def delayed(*args, **kwargs):
        record(*args, **kwargs)
        with monkeypatch.context() as other:
            other.setattr(go_usage.fair_use, 'record_speech_ms', interrupt_second)
            with pytest.raises(ConnectionError):
                publish(150)

    def interrupt_second(*args, **kwargs):
        if kwargs['idempotency_key'].endswith(':2:rest'):
            raise ConnectionError
        record(*args, **kwargs)

    with monkeypatch.context() as slow:
        slow.setattr(go_usage.fair_use, 'record_speech_ms', delayed)
        assert publish(100) == 100
    assert publish(150) == 0
    assert metered() == 150000


def test_a_concurrent_debit_cannot_replace_an_unmetered_step(delivery, monkeypatch):
    publish, metered, _ = delivery
    commit = go_usage.backfill_usage.publish

    def interleave(client, uid, write):
        slow.setattr(go_usage.backfill_usage, 'publish', commit)
        with monkeypatch.context() as other:
            other.setattr(go_usage, '_record_fair_use', lambda *args: None)
            assert publish(100) == 100
        return commit(client, uid, write)

    with monkeypatch.context() as slow:
        slow.setattr(go_usage.backfill_usage, 'publish', interleave)
        assert publish(150) == 50
    assert publish(150) == 0
    assert metered() == 150000


def test_paused_publication_follows_a_metered_second_even_if_total_is_flat(delivery, monkeypatch):
    publish, metered, month = delivery
    assert publish(100.3, claimed=0.8) == 100
    with monkeypatch.context() as paused:
        paused.setenv('BATCH_GO_USAGE_PUBLISH_ENABLED', 'false')
        assert publish(100.9, claimed=1.4) == 0
    # Only funded audio arrived after resuming. It cannot restore a free second.
    assert publish(101.9, claimed=1.4) == 1
    assert metered() == 101000
    assert month.get().to_dict().get('go_published_seconds', 0) == 0

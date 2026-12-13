"""Writer-side epoch bumps and the socket's re-read decision under Redis faults (SCA-6366).

Fault matrix from the design: failed pre, failed post, both failed, post delayed,
commit slower than the pending TTL, key deleted (eviction), FLUSHALL (restart),
key recreated with a new nonce (reuse), counter rolled back (restore), a read error
and a Redis that serves reads but refuses writes (probe). Each must lead to a re-read
or a pod degrade within one iteration, except a lost pre and post, which the 30 s
fallback bounds.
"""

from datetime import datetime, timedelta, timezone

import fakeredis
import pytest
import redis

from config import listen_lifecycle_epoch as config
from database import conversation_epoch as epoch
from routers.listen import lifecycle_epoch

UID, CID = 'uid-1', 'conv-1'
T0 = datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc)


class _FaultyRedis:
    """fakeredis with per-command failures: ``fail`` holds command names that raise."""

    def __init__(self) -> None:
        self.server = fakeredis.FakeServer()
        self.inner = fakeredis.FakeRedis(server=self.server)
        self.fail: set[str] = set()
        self._script = self.inner.register_script(epoch._BUMP_SCRIPT)

    def _check(self, name: str) -> None:
        if name in self.fail:
            raise redis.exceptions.ResponseError('OOM command not allowed when used memory > maxmemory')

    def set(self, *args, **kwargs):
        self._check('set')
        return self.inner.set(*args, **kwargs)

    def pipeline(self, transaction=False):
        return _Pipe(self, self.inner.pipeline(transaction=transaction))

    def script(self, keys, args):
        self._check('script')
        return self._script(keys=keys, args=args)


class _Pipe:
    """Reads (``GET``/``SCARD``) fail under ``read``; ``SET`` fails under ``set``."""

    def __init__(self, owner: _FaultyRedis, inner) -> None:
        self.owner, self.inner = owner, inner

    def get(self, *args, **kwargs):
        self.owner._check('read')
        self.inner.get(*args, **kwargs)
        return self

    def scard(self, *args, **kwargs):
        self.owner._check('read')
        self.inner.scard(*args, **kwargs)
        return self

    def set(self, *args, **kwargs):
        self.owner._check('set')
        self.inner.set(*args, **kwargs)
        return self

    def execute(self):
        return self.inner.execute()


@pytest.fixture
def fake(monkeypatch):
    client = _FaultyRedis()
    monkeypatch.setattr(epoch, '_redis', lambda: client)
    monkeypatch.setattr(epoch, '_bump_script', lambda: client.script)
    monkeypatch.setenv(config.LISTEN_LIFECYCLE_EPOCH_ENV, 'on')
    epoch.POD_PROBE.reset()
    yield client
    epoch.POD_PROBE.reset()


def _bound(observation=None, at=T0):
    observation = observation or epoch.observe(UID, CID)
    return lifecycle_epoch.bound(CID, observation, at, {'id': CID, 'status': 'in_progress'})


def _reason(state, at):
    return lifecycle_epoch.reread_reason(state, CID, epoch.tick(UID, CID), at)


def _sample(name, **labels):
    from prometheus_client import REGISTRY

    return REGISTRY.get_sample_value(name, labels) or 0.0


@pytest.mark.parametrize(
    ('raw', 'expected'),
    [('', 'off'), ('off', 'off'), ('shadow', 'shadow'), (' ON ', 'on'), ('serve', 'off'), ('true', 'off')],
)
def test_mode_unknown_and_unset_mean_off(raw, expected):
    assert config.mode({config.LISTEN_LIFECYCLE_EPOCH_ENV: raw}) == expected


def test_bump_wraps_the_commit_with_pending_and_two_increments(fake):
    state = _bound()
    with epoch.bump_conversation_epoch(UID, CID, writer=epoch.EpochWriter.STATUS_TRANSITION):
        during = epoch.observe(UID, CID)
        assert during.pending
        assert lifecycle_epoch.reread_reason(state, CID, during, T0 + timedelta(seconds=5)) == 'epoch'
    after = epoch.observe(UID, CID)
    assert not after.pending
    assert after.value.endswith(':2')
    assert after.value.split(':')[0] == state.seen.split(':')[0]


def test_unchanged_epoch_uses_the_cache_until_the_fallback(fake):
    state = _bound()
    assert _reason(state, T0 + timedelta(seconds=5)) is None
    assert _reason(state, T0 + timedelta(seconds=config.FALLBACK_SECONDS - 1)) is None
    assert _reason(state, T0 + timedelta(seconds=config.FALLBACK_SECONDS)) == 'fallback'


def test_failed_pre_bump_is_still_detected_by_the_post_bump(fake):
    state = _bound()
    fake.fail.add('script')
    before = _sample('omi_listen_epoch_bump_total', writer='producer_claim', phase='pre', outcome='error')
    with epoch.bump_conversation_epoch(UID, CID, writer=epoch.EpochWriter.PRODUCER_CLAIM):
        fake.fail.clear()  # the commit lands; the post-bump reaches Redis
    assert _sample('omi_listen_epoch_bump_total', writer='producer_claim', phase='pre', outcome='error') == before + 1
    assert _reason(state, T0 + timedelta(seconds=5)) == 'epoch'


def test_failed_post_bump_is_detected_by_the_pre_bump(fake):
    state = _bound()
    with epoch.bump_conversation_epoch(UID, CID, writer=epoch.EpochWriter.PRODUCER_CLAIM):
        fake.fail.add('script')
    fake.fail.clear()
    assert _reason(state, T0 + timedelta(seconds=5)) == 'epoch'


def test_post_delayed_past_the_next_iteration_keeps_the_socket_rereading(fake):
    state = _bound()
    with epoch.bump_conversation_epoch(UID, CID, writer=epoch.EpochWriter.FINALIZATION_ADMISSION):
        assert _reason(state, T0 + timedelta(seconds=5)) == 'epoch'
        # The socket re-read and recorded the pre-bump value; the writer has not committed yet.
        state = _bound(epoch.observe(UID, CID), T0 + timedelta(seconds=5))
        assert _reason(state, T0 + timedelta(seconds=10)) == 'pending'
    assert _reason(state, T0 + timedelta(seconds=15)) == 'epoch'


def test_both_bumps_lost_is_bounded_by_the_fallback(fake):
    state = _bound()
    fake.fail.add('script')
    with epoch.bump_conversation_epoch(UID, CID, writer=epoch.EpochWriter.USER_DELETE):
        pass
    fake.fail.clear()
    assert _reason(state, T0 + timedelta(seconds=25)) is None
    assert _reason(state, T0 + timedelta(seconds=config.FALLBACK_SECONDS)) == 'fallback'


def test_commit_slower_than_the_pending_ttl_is_bounded_by_the_fallback(fake):
    state = _bound()
    with epoch.bump_conversation_epoch(UID, CID, writer=epoch.EpochWriter.USER_DELETE):
        assert _reason(state, T0 + timedelta(seconds=5)) == 'epoch'
        state = _bound(epoch.observe(UID, CID), T0 + timedelta(seconds=5))  # re-read before the commit
        fake.inner.delete(epoch.pending_key(UID, CID))  # pending expired; the commit lands later
        fake.fail.add('script')  # and its post-bump is lost
    fake.fail.clear()
    assert _reason(state, T0 + timedelta(seconds=10)) is None
    assert _reason(state, T0 + timedelta(seconds=5 + config.FALLBACK_SECONDS)) == 'fallback'


def test_evicted_key_means_reread_and_is_recreated(fake):
    state = _bound()
    fake.inner.delete(epoch.epoch_key(UID, CID))
    observation = epoch.observe(UID, CID)
    assert observation.missing and observation.value
    assert lifecycle_epoch.reread_reason(state, CID, observation, T0 + timedelta(seconds=5)) == 'missing'
    assert fake.inner.get(epoch.epoch_key(UID, CID)) is not None


def test_flushall_then_writer_recreates_with_a_new_nonce_means_reset(fake):
    state = _bound()
    fake.inner.flushall()
    with epoch.bump_conversation_epoch(UID, CID, writer=epoch.EpochWriter.STATUS_TRANSITION):
        pass
    observation = epoch.observe(UID, CID)
    assert not observation.missing
    # Counter 2 again but under a writer's fresh nonce: any difference re-reads.
    assert lifecycle_epoch.reread_reason(state, CID, observation, T0 + timedelta(seconds=5)) == 'reset'


def test_counter_rolled_back_by_a_restore_means_reset(fake):
    with epoch.bump_conversation_epoch(UID, CID, writer=epoch.EpochWriter.STATUS_TRANSITION):
        pass
    state = _bound()
    nonce = state.seen.split(':')[0]
    fake.inner.set(epoch.epoch_key(UID, CID), f'{nonce}:1')
    assert _reason(state, T0 + timedelta(seconds=5)) == 'reset'


def test_read_error_means_reread_and_unknown_seen(fake):
    state = _bound()
    fake.fail.add('read')
    observation = epoch.observe(UID, CID)
    assert observation.error
    assert lifecycle_epoch.reread_reason(state, CID, observation, T0 + timedelta(seconds=5)) == 'error'
    assert lifecycle_epoch.bound(CID, observation, T0, None).seen is None


def test_redis_refusing_writes_degrades_the_pod_while_reads_look_quiet(fake):
    state = _bound()
    fake.fail.add('set')
    fake.fail.add('script')
    # Every bump fails, the epoch read still answers "unchanged": only the probe can tell.
    with epoch.bump_conversation_epoch(UID, CID, writer=epoch.EpochWriter.USER_DELETE):
        pass
    observation = epoch.tick(UID, CID)
    assert observation.pod_degraded
    assert lifecycle_epoch.reread_reason(state, CID, observation, T0 + timedelta(seconds=5)) == 'degraded'
    fake.fail.clear()
    # The degrade holds for DEGRADE_SECONDS even once writes succeed again.
    assert epoch.POD_PROBE.degraded() is True


def test_writers_do_not_bump_when_off(fake, monkeypatch):
    monkeypatch.setenv(config.LISTEN_LIFECYCLE_EPOCH_ENV, 'off')
    with epoch.bump_conversation_epoch(UID, CID, writer=epoch.EpochWriter.USER_DELETE):
        pass
    assert fake.inner.get(epoch.epoch_key(UID, CID)) is None


def test_rows_known_after_the_commit_get_a_mark_without_releasing_pending(fake):
    with epoch.bump_conversation_epochs(UID, ['a'], writer=epoch.EpochWriter.SYNC) as bump:
        fake.inner.sadd(epoch.pending_key(UID, 'b'), 'other')  # another writer is mid-commit on b
        bump.add('b')
    assert fake.inner.smembers(epoch.pending_key(UID, 'b')) == {b'other'}
    assert fake.inner.get(epoch.epoch_key(UID, 'b')).endswith(b':1')
    assert fake.inner.get(epoch.pending_key(UID, 'a')) is None


def test_bump_never_runs_inside_the_retried_transaction_function(fake, monkeypatch):
    from database import listen_batch_reconnect

    events: list[str] = []
    real_bump = epoch._bump
    monkeypatch.setattr(epoch, '_bump', lambda *args: (events.append(args[3]), real_bump(*args))[1])

    def run_transactional(_client, commit):
        events.append('commit:1')
        events.append('commit:2')  # a contention retry re-runs only the transaction function
        return 'claimed'

    monkeypatch.setattr(listen_batch_reconnect.config, 'enabled', lambda: True)
    monkeypatch.setattr(listen_batch_reconnect, 'run_transactional', run_transactional)
    monkeypatch.setattr(listen_batch_reconnect, 'get_firestore_client', lambda: _Client())
    result = listen_batch_reconnect.claim(
        UID, CID, 'session', token='t', origin_id='o', source='omi', device_id='d', now=T0, timeout=120
    )
    assert result == 'claimed'
    assert events == ['pre', 'commit:1', 'commit:2', 'post']


class _Client:
    def collection(self, *_args):
        return self

    def document(self, *_args):
        return self

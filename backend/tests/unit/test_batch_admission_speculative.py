"""SCA-5987 PR B: the speculative authorize-compute path never writes.

Runs on the real Firestore SDK over the synthetic read-only transport from the snapshot
suite: its begin_transaction asserts a read-only transaction and its transport has no
commit, so any seal would fail loudly. Funding, fair-use and backfill writers raise.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from tests.unit.test_batch_admission_snapshot import snapshot  # noqa: F401
from utils import fair_use
from utils.batch_pipeline import admission
from utils.sync import backfill


def speculative(snapshot, leases):
    return admission.authorize(snapshot.store, leases, now=1, speculative=True)


@pytest.fixture(autouse=True)
def no_writers(monkeypatch, snapshot):
    def refuse(*args, **kwargs):
        raise AssertionError('speculative admission wrote')

    monkeypatch.setattr(snapshot.store, 'run', Mock(side_effect=refuse))
    monkeypatch.setattr(admission, 'get_hard_restriction_status', lambda *_, **__: (False, None))
    monkeypatch.setattr(admission, 'reserve_backfill_speech', refuse)
    monkeypatch.setattr(fair_use.fair_use_db, 'update_fair_use_state', refuse)
    monkeypatch.setattr(fair_use.fair_use_db, 'update_fair_use_state_if_unchanged', refuse)


async def test_sealed_lease_is_allowed_with_an_echo_and_no_observation(snapshot):
    result = await speculative(snapshot, [snapshot.lease('a'), snapshot.lease('b')])
    assert result == {
        'speculative': True,
        'allowed': ['a', 'b'],
        'sync_required': [],
        'retry_after': {},
        'held_reason': {},
    }
    assert snapshot.observe.await_count == 0
    assert snapshot.calls.count('begin') == snapshot.calls.count('rollback') == 2
    admission.batch_admission.assert_called()
    for call in admission.batch_admission.call_args_list:
        assert call.kwargs['ready_usage_only'] is True


async def test_unsealed_lease_needs_the_synchronous_seal(snapshot):
    lease = snapshot.lease('a')
    snapshot.rows['batch_pipeline_dev_jobs/a'].pop('compute_admission_token')
    result = await speculative(snapshot, [lease, snapshot.lease('b')])
    assert result['allowed'] == ['b'] and result['sync_required'] == ['a']
    snapshot.store.run.assert_not_called()


@pytest.mark.parametrize(
    'denial',
    ['funding', 'restricted', 'ceiling', 'restriction_write', 'privacy', 'lease_lost', 'unavailable'],
)
async def test_every_non_allow_is_sync_required_never_a_hold(snapshot, monkeypatch, denial):
    lease = snapshot.lease('a')
    if denial == 'funding':
        monkeypatch.setattr(admission, 'batch_admission', Mock(return_value=(False, 'allowance_exhausted')))
    elif denial == 'restricted':
        monkeypatch.setattr(admission, 'get_hard_restriction_status', lambda *_, **__: (True, 600))
    elif denial == 'ceiling':
        monkeypatch.setattr(admission, 'is_daily_audio_ceiling_exceeded', lambda *_: True)
    elif denial == 'restriction_write':

        def needs_write(uid, **kwargs):
            assert kwargs == {'write_free': True}
            raise fair_use.RestrictionWriteRequired('restrict')

        monkeypatch.setattr(admission, 'get_hard_restriction_status', needs_write)
    elif denial == 'privacy':
        snapshot.rows['users/owner/deleted_conversations/source'] = {}
    elif denial == 'lease_lost':
        snapshot.rows['batch_pipeline_dev_jobs/a']['token'] = 'replaced'
    else:
        monkeypatch.setattr(admission, 'batch_admission', Mock(side_effect=LookupError('usage unavailable')))
    result = await speculative(snapshot, [lease])
    assert result == {
        'speculative': True,
        'allowed': [],
        'sync_required': ['a'],
        'retry_after': {},
        'held_reason': {},
    }
    snapshot.store.run.assert_not_called()
    assert snapshot.observe.await_count == 0


@pytest.mark.parametrize('reserved', [True, False])
async def test_backfill_lane_only_reads_an_existing_reservation(snapshot, monkeypatch, reserved):
    lease = snapshot.lease('a', intake='old')
    snapshot.rows['batch_pipeline_dev_intakes/old'] = {'lane': 'backfill', 'total_audio_seconds': 30}
    snapshot.rows['batch_pipeline_dev_jobs/a']['projection_binding'] = {'job_id': 'old', 'content_id': 'content'}
    snapshot.rows['batch_pipeline_dev_jobs/a']['priority'] = 2
    keys = []
    monkeypatch.setattr(admission, 'backfill_speech_reserved', lambda key: keys.append(key) or reserved)
    result = await speculative(snapshot, [lease])
    assert keys == ['content']
    assert result['allowed'] == (['a'] if reserved else [])
    assert result['sync_required'] == ([] if reserved else ['a'])


def test_backfill_reservation_read_is_write_free(monkeypatch):
    redis = Mock()
    redis.exists.return_value = 0
    monkeypatch.setattr(backfill, 'redis_client', redis)
    monkeypatch.setattr(backfill, '_admission_limits_enabled', lambda: False)
    assert backfill.backfill_speech_reserved('content') is True
    redis.exists.assert_not_called()
    monkeypatch.setattr(backfill, '_admission_limits_enabled', lambda: True)
    assert backfill.backfill_speech_reserved('content') is False
    redis.exists.return_value = 1
    assert backfill.backfill_speech_reserved('content') is True
    assert redis.method_calls == [
        ('exists', (backfill._key('sync_backfill:reservation:content'),), {}),
        ('exists', (backfill._key('sync_backfill:reservation:content'),), {}),
    ]


NOW = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    'state',
    [
        {'stage': 'restrict', 'restrict_until': NOW - timedelta(hours=1)},  # expired
        {'stage': 'restrict', 'restrict_until': 'not-a-timestamp'},  # malformed
        {'stage': 'warning', 'warning_until': NOW - timedelta(hours=1)},  # warning decay
        {'stage': 'throttle', 'throttle_until': NOW - timedelta(hours=1)},  # throttle decay
        {'stage': 'warning'},  # legacy warning: first read writes its deadline
    ],
)
def test_write_free_restriction_read_refuses_every_transition(monkeypatch, state):
    monkeypatch.setattr(fair_use, 'FAIR_USE_THROTTLE_DECAY_ENABLED', True)

    def refuse(*args, **kwargs):
        raise AssertionError('fair-use write')

    monkeypatch.setattr(fair_use.fair_use_db, 'update_fair_use_state', refuse)
    monkeypatch.setattr(fair_use.fair_use_db, 'update_fair_use_state_if_unchanged', refuse)
    with pytest.raises(fair_use.RestrictionWriteRequired):
        fair_use.normalize_expired_restriction_state('uid', state, now=NOW, write_free=True)


@pytest.mark.parametrize(
    'state',
    [
        {'stage': 'none'},
        {'stage': 'restrict', 'restrict_until': NOW + timedelta(hours=1)},
        {'stage': 'warning', 'warning_until': NOW + timedelta(hours=1)},
        {'stage': 'throttle', 'throttle_until': NOW + timedelta(hours=1)},
    ],
)
def test_write_free_restriction_read_passes_states_that_need_no_write(monkeypatch, state):
    monkeypatch.setattr(fair_use, 'FAIR_USE_THROTTLE_DECAY_ENABLED', True)
    monkeypatch.setattr(fair_use.fair_use_db, 'update_fair_use_state', Mock(side_effect=AssertionError))
    monkeypatch.setattr(fair_use.fair_use_db, 'update_fair_use_state_if_unchanged', Mock(side_effect=AssertionError))
    assert fair_use.normalize_expired_restriction_state('uid', state, now=NOW, write_free=True) == state


def test_ready_usage_only_reaches_the_funded_allowance(monkeypatch):
    from types import SimpleNamespace

    from utils import stt_cap_dispatch

    seen = []
    monkeypatch.setattr(stt_cap_dispatch, 'offline_admission_enabled', lambda uid, lane: True)
    from utils import funded_processing

    monkeypatch.setattr(funded_processing, 'consent_allows', lambda uid: True)

    def funded_allowance(uid, **kwargs):
        seen.append(kwargs)
        return SimpleNamespace(managed=False, reason='allowance_unavailable')

    monkeypatch.setattr(stt_cap_dispatch, 'funded_allowance', funded_allowance)
    allowed, _ = stt_cap_dispatch.sync_admission('uid', 1, 'parakeet', lane='batch', ready_usage_only=True)
    assert not allowed
    assert seen[-1]['ready_usage_only'] is True
    stt_cap_dispatch.sync_admission('uid', 1, 'parakeet', lane='batch')
    assert seen[-1]['ready_usage_only'] is False

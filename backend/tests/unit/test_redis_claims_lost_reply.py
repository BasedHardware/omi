"""A claim whose Redis reply is lost must belong to the caller that made it, and to nobody else."""

import fakeredis
import pytest
import redis

from database import (
    first_week_silence_push_claims,
    redis_claims,
    redis_db,
    silent_device_push_claims,
    skip_day_silence_push_claims,
    summary_ready_push_claims,
    sync_jobs,
    wear_reactivation_state,
)
from tests.support.lost_reply import lose_reply
from utils import monthly_switch, offer_redemption

UID = 'synthetic-owner'

CLAIMS = {
    'daily recap lock': lambda: redis_db.try_acquire_daily_summary_lock(UID, '2026-02-07'),
    'payment recovery push': lambda: redis_db.claim_payment_recovery_notification(UID, 'in_1'),
    'trial ending push': lambda: redis_db.claim_trial_ending_notification(UID, 'sub_1', 1_700_000_000)[0] == 'claimed',
    'shared tasks accept': lambda: redis_db.try_accept_task_share('share-1', UID),
    'AI profile refresh lock': lambda: redis_db.try_acquire_ai_profile_refresh_lock(UID),
    'conversation goals lock': lambda: redis_db.try_acquire_conversation_goal_lock(UID, 'conversation-1'),
    'screen frame approval': lambda: redis_db.try_consume_screen_frame_jti('approval-1'),
    'screen frame attempt': lambda: (
        redis_db.reserve_screen_frame_adjudication_attempt(UID, 'notes', 'attempt-1', 'print-1') is None
    ),
    'summary ready push': lambda: summary_ready_push_claims.claim_conversation(UID, 'conversation-1'),
    'summary ready slot': lambda: summary_ready_push_claims.claim_slot(UID, 0),
    'silent device push': lambda: silent_device_push_claims.claim_account(UID, 3600),
    'first week push': lambda: first_week_silence_push_claims.claim_today(UID),
    'skipped day push': lambda: skip_day_silence_push_claims.claim_today(UID),
    'wear again push': lambda: wear_reactivation_state.claim_today(UID),
    'task run lock': lambda: sync_jobs.try_acquire_job_run_lock('audio-merge:1') is not None,
    'sync job run lock': lambda: sync_jobs.try_acquire_sync_job_run_lock('job-1') is not None,
    'monthly switch lock': lambda: monthly_switch.try_acquire_lock(UID, 'token-1'),
    'offer redemption lock': lambda: offer_redemption.acquire_lock('cus_1') is not None,
}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(redis_db, 'r', client)
    monkeypatch.setattr(sync_jobs, 'r', client)
    return client


@pytest.mark.parametrize('name', CLAIMS)
@pytest.mark.parametrize('error', [redis.TimeoutError('no reply'), redis.ConnectionError('closed')], ids=type)
def test_a_lost_reply_leaves_the_claim_with_the_caller_that_made_it(client, name, error):
    with lose_reply(client, 'execute_command', error=error) as lost:
        assert CLAIMS[name]() is True
    assert len(lost) == 1
    assert client.keys()
    if name != 'monthly switch lock':  # The same token is the same switch.
        assert CLAIMS[name]() is False, 'a second caller took a held claim'


@pytest.mark.parametrize('name', CLAIMS)
def test_a_lost_reply_never_takes_a_claim_from_its_holder(client, name):
    assert CLAIMS[name]() is True
    if name == 'monthly switch lock':
        client.set(monthly_switch.lock_key(UID), 'another-switch')
    held = {key: client.get(key) for key in client.keys() if client.type(key) == b'string'}
    held.pop(b'sync_job_lock_epoch:job-1', None)
    with lose_reply(client, 'execute_command', error=redis.TimeoutError('no reply')):
        assert CLAIMS[name]() is False
    assert {key: client.get(key) for key in held} == held


def test_an_error_that_persists_is_raised_as_it_was(client):
    with lose_reply(client, 'execute_command', error=redis.TimeoutError('down'), times=9):
        with pytest.raises(redis.TimeoutError, match='down'):
            redis_claims.claim_key(client, 'key', 60)
        with pytest.raises(redis.TimeoutError, match='down'):
            sync_jobs.try_acquire_sync_job_run_lock('job-1')


def test_the_sync_lock_epoch_still_grows_after_a_lost_reply(client):
    with lose_reply(client, 'execute_command', error=redis.TimeoutError('no reply')):
        first = sync_jobs.try_acquire_sync_job_run_lock('job-1')
    sync_jobs.release_job_run_lock('job-1', first)
    second = sync_jobs.try_acquire_sync_job_run_lock('job-1')
    epochs = [sync_jobs.get_sync_job_run_lock_epoch(token) for token in (first, second)]
    assert 0 < epochs[0] < epochs[1]

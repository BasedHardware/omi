"""A check that ran out of time runs once more with more of it, so that the file of a long record gets an answer."""

import json
import threading
import time
from types import SimpleNamespace

import pytest

from tests.unit.test_sync_record_coverage_wait_memo import strict_coverage_rollback, world  # noqa: F401
from utils.batch_pipeline import live_upload, record_wal_metrics, record_wal_packet_diff as pd

OLD = 1_700_000_000  # A capture that is long past the hour in which a miss is answered with 'later'.
ALIAS = 'record_content_id'


@pytest.fixture
def checks(monkeypatch):
    """The answers of the first and of the long check, and the time each run had."""
    seconds = []
    answers = SimpleNamespace(short='timed_out', long='matched', seconds=seconds, during=lambda: None)

    def verdict(*args, **_kwargs):
        left = args[6].deadline - time.monotonic()
        seconds.append(round(left))
        if left <= pd.DEADLINE_SECONDS:
            return pd.PacketDiff(answers.short)
        answers.during()
        return pd.PacketDiff(answers.long)

    monkeypatch.setattr(pd, 'verdict', verdict)
    monkeypatch.setattr(live_upload, 'packet_diff_mode', lambda _uid: 'enforce')
    return answers


def aliases(world):  # noqa: F811
    return [row for (kind, _), row in world.store.rows.items() if kind == 'content' and ALIAS in row]


def free(slot):
    if not slot.acquire(blocking=False):
        return False
    slot.release()
    return True


async def test_a_file_whose_first_check_ran_out_of_time_is_answered_by_the_long_one(world, checks):  # noqa: F811
    assert (await world.upload(audio_end_seconds=OLD)).status_code == 200
    assert checks.seconds == [pd.DEADLINE_SECONDS, pd.LONG_DEADLINE_SECONDS]
    assert len(aliases(world)) == 1 and world.counts['decode'] == 0


@pytest.mark.parametrize('state', ['partial', 'unmatched', 'over_limit', 'no_live_packets', 'authority_refused'])
async def test_a_miss_of_the_long_check_is_later_and_never_a_final_refusal(world, checks, state):  # noqa: F811
    checks.long = state
    for tries in (1, 2):
        response = await world.upload(audio_end_seconds=OLD)
        assert response.status_code == 503 and response.headers['retry-after'].endswith(' GMT')
        assert json.loads(response.body)['code'] == 'record_capture_pending'
        # Each upload is checked again: a memo would answer the next one with the final refusal.
        assert len(checks.seconds) == 2 * tries and world.redis.writes == 0
        # The wait still says why, so that the recovery of a record with a gap can take the file.
        assert response.wait_reason == 'audio_coverage_unproven' and response.coverage_checked
    assert not aliases(world) and world.bad.exists()


@pytest.mark.parametrize('state', ['partial', 'unmatched', 'over_limit'])
async def test_a_miss_in_the_first_time_is_answered_as_before(world, checks, state):  # noqa: F811
    checks.short = state
    response = await world.upload(audio_end_seconds=OLD)
    assert response.status_code == 409 and not json.loads(response.body)['retryable']
    assert checks.seconds == [pd.DEADLINE_SECONDS] and world.redis.writes == 1


@pytest.mark.parametrize('state', ['timed_out', 'check_failed'])
async def test_a_long_check_without_an_answer_is_later(world, checks, state):  # noqa: F811
    checks.long = state
    response = await world.upload(audio_end_seconds=OLD)
    assert response.status_code == 503 and response.wait_reason == 'coverage_check_failed'
    assert len(checks.seconds) == 2 and world.redis.writes == 0 and not aliases(world)
    checks.long = 'matched'
    assert (await world.upload(audio_end_seconds=OLD)).status_code == 200


@pytest.mark.parametrize('state', ['matched', 'check_failed', 'partial', 'over_limit', 'authority_refused'])
async def test_only_a_check_that_ran_out_of_time_starts_again(world, checks, state):  # noqa: F811
    checks.short = state
    await world.upload()
    assert checks.seconds == [pd.DEADLINE_SECONDS]


async def test_the_sound_itself_still_releases_the_file_after_a_long_miss(world, checks):  # noqa: F811
    checks.long = 'partial'
    assert (await world.upload(world.good, audio_end_seconds=OLD)).status_code == 200
    assert len(checks.seconds) == 2 and len(aliases(world)) == 1


async def test_one_long_check_at_a_time_and_the_next_file_is_told_later(world, checks):  # noqa: F811
    before = record_wal_metrics.packet_diff.labels('enforce', 'skipped_busy')._value.get()
    assert pd._long_slot.acquire(blocking=False)
    try:
        response = await world.upload(audio_end_seconds=OLD)
    finally:
        pd._long_slot.release()
    assert response.status_code == 503 and response.wait_reason == 'coverage_check_failed'
    assert checks.seconds == [pd.DEADLINE_SECONDS] and world.redis.writes == 0
    assert record_wal_metrics.packet_diff.labels('enforce', 'skipped_busy')._value.get() == before + 1
    assert (await world.upload(audio_end_seconds=OLD)).status_code == 200


async def test_a_long_check_leaves_the_slot_of_the_short_ones_free(world, checks):  # noqa: F811
    seen = []
    checks.during = lambda: seen.append((free(pd._slot), free(pd._long_slot)))
    assert (await world.upload()).status_code == 200
    assert seen == [(True, False)]
    assert free(pd._slot) and free(pd._long_slot)


async def test_a_count_that_answers_nobody_gets_no_more_time(checks):
    result = await pd.evaluate(mode='shadow', uid='u', cid='c', source='omi', device='d', paths=[], store=None)
    assert (result.state, result.long, checks.seconds) == ('timed_out', False, [pd.DEADLINE_SECONDS])


async def test_the_receipt_of_a_match_and_its_equality_do_not_know_which_check_it_was(checks):
    result = await pd.evaluate(mode='enforce', uid='u', cid='c', source='omi', device='d', paths=[], store=None)
    assert result.long and result == pd.PacketDiff('matched')
    assert result.receipt() == pd.PacketDiff('matched').receipt()


def test_the_two_limits_fit_into_the_wait_of_a_phone():
    # The app gives an upload 300 seconds; decoding the sound comes after both checks.
    assert pd.DEADLINE_SECONDS + pd.LONG_DEADLINE_SECONDS <= 30
    assert isinstance(pd._long_slot, type(threading.BoundedSemaphore())) and pd._long_slot is not pd._slot

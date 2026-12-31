import struct
import numpy as np
from concurrent.futures import Future
from datetime import datetime, timezone
import inspect
import os
from pathlib import Path
from time import time
from unittest.mock import MagicMock
import fakeredis
import pytest
from config import batch_pipeline_refused_speech as config
from database import sync_record_wait_cache
from tests.unit.test_record_wal_handoff import CID, UID


from tests.unit.test_record_wal_settle import voice
from utils.batch_pipeline import refused_speech as measure
from utils.sync.segment_split import _cleanup_files

ORIGIN = 'first'


def packed(samples):
    pcm = np.asarray(samples, dtype='<i2').tobytes()
    return b''.join(struct.pack('<I', 320) + pcm[i : i + 320] for i in range(0, len(pcm), 320))


def totals():
    named = [((), metric) for metric in (measure.seconds, measure.files)]
    named += [((), metric) for metric in (measure.go_seconds, measure.go_files, measure.go_refusals)]
    named += [(('unproven',), metric) for metric in (measure.unproven_seconds, measure.unproven_files)]
    return {
        (*name, *sample.labels.values()): sample.value
        for name, metric in named
        for sample in next(iter(metric.collect())).samples
        if sample.name.endswith('_total') and sample.value
    }


def added(before):
    return {key: round(value - before.get(key, 0), 2) for key, value in totals().items() if value != before.get(key)}


def test_redis_limits_distinct_samples_per_day(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr(sync_record_wait_cache, '_marker_client', lambda: client)
    client.set.side_effect = [True, False, True]
    pipe = client.pipeline.return_value.__enter__.return_value
    pipe.execute.side_effect = [(3000, True), (3001, True)]
    assert sync_record_wait_cache.claim_refused_speech_marker('last')
    assert not sync_record_wait_cache.claim_refused_speech_marker('last')
    assert sync_record_wait_cache.claim_refused_speech_marker('over') is None
    client.delete.assert_called_once()  # tomorrow's retry may still be measured
    assert pipe.incr.call_count == 2
    assert config.MAX_DAILY_SAMPLES * config.MAX_DOCUMENT_READS == 60_000


def test_only_group_totals_leave_redis_and_their_end_never_moves(monkeypatch):
    redis = fakeredis.FakeRedis()
    monkeypatch.setattr(sync_record_wait_cache, '_marker_redis', redis)
    monkeypatch.setattr(sync_record_wait_cache, 'GO_MIN_ACCOUNTS', 2)
    end = int(time()) + 86400
    monkeypatch.setattr(sync_record_wait_cache, 'GO_ENDS_AT', end)
    claim = sync_record_wait_cache.claim_refused_speech_marker('first', phone_sums=True)

    def add(*args):
        return sync_record_wait_cache.refused_speech_accounts(*args, claim)

    assert add('one', 'same', 60, 0) == {}  # one account is not a group
    assert add('one', 'same', 30, 0) == {}  # reported within the last ten minutes
    redis.delete('sync:refused_speech:accounts:v1:same:reported')
    found = add('two', 'same', 10, 5)
    assert (found['accounts'], found['audio_seconds']) == (2, 100)
    assert (found['largest_share'], found['speech_share']) == (0.9, 0.05)
    # Residuals are -4.5 and 4.5 seconds: sqrt(2 * 40.5) / 100.
    assert found['error'] == pytest.approx(0.09)
    for key in ('sync:refused_speech:accounts:v1:same:audio', 'sync:refused_speech:accounts:v1:same:speech'):
        assert not any(b'one' in field or b'two' in field for field in redis.hkeys(key))
        assert redis.expiretime(key) == end
    assert datetime.fromtimestamp(config.GO_ENDS_AT, timezone.utc) == datetime(2027, 1, 9, tzinfo=timezone.utc)
    monkeypatch.setattr(redis, 'eval', MagicMock(side_effect=ConnectionError))
    assert add('one', 'same', 1, 0) == {}


def test_phone_sums_expire_within_a_week_without_renewal(monkeypatch):
    redis = fakeredis.FakeRedis()
    cache = sync_record_wait_cache
    monkeypatch.setattr(cache, '_marker_redis', redis)
    monkeypatch.setattr(cache, 'GO_ENDS_AT', int(time()) + 14 * 86400)
    assert cache.claim_refused_speech_marker('no-account') is True
    assert not redis.exists(cache.SPEECH_GENERATION)
    claim = cache.claim_refused_speech_marker('first', phone_sums=True)
    for phone in ('same', 'changed'):
        cache.refused_speech_accounts('one', phone, 30, 2, claim)
    for key in cache.SPEECH_SUMS:
        assert 0 < redis.pttl(key) <= 7 * 86400 * 1000
        redis.pexpire(key, 15000)
    ends = [redis.pexpiretime(key) for key in cache.SPEECH_SUMS]
    for phone in ('same', 'changed'):
        cache.refused_speech_accounts('two', phone, 30, 2, claim)
    assert [redis.pexpiretime(key) for key in cache.SPEECH_SUMS] == ends
    assert all(redis.hlen(key) == 2 for key in cache.SPEECH_SUMS)


@pytest.mark.parametrize('end', ['dropped', 'raised', 'refused', 'unlinkable'])
def test_links_and_slot_are_released_exactly_once(tmp_path, monkeypatch, end):
    assert not inspect.iscoroutinefunction(measure.launch)  # no await, so no cancellation inside it
    monkeypatch.chdir(tmp_path)
    content_id = next(key for key in map(str, range(10000)) if config.refused_speech_selected(key))
    job = Path('syncing', UID, 'job')
    job.mkdir(parents=True)
    staged = job / f'audio_omi_pcm16_16000_1_fs160_{int(time())}.bin'
    staged.write_bytes(packed(voice(1.0, seed=4)))
    submitted, future = [], Future()

    def submit(executor, fn, *args):
        submitted.append(Path(args[-1][0]))
        if end == 'refused':
            raise RuntimeError('pool is full')
        return future

    monkeypatch.setattr(measure, 'submit_with_context', submit)
    # The second link to one name fails after the first was made.
    paths = [str(staged)] * (2 if end == 'unlinkable' else 1)
    before = totals()
    measure.launch(
        store=None,
        uid=UID,
        sid=ORIGIN,
        cid=CID,
        source='omi',
        device='d',
        content_id=content_id,
        paths=paths,
        clock=('1', 1),
    )
    links = config.refused_speech_dir(os.getpid())
    if end in ('dropped', 'raised'):
        assert submitted[0].samefile(staged)  # a link, not a copy
        _cleanup_files(paths)
        job.rmdir()  # the original is gone while its link is still open to the measurement
        assert submitted[0].exists() and not measure._slot.acquire(blocking=False)
        future.cancel() if end == 'dropped' else future.set_exception(MemoryError())
    else:
        assert staged.exists() and added(before) == {('failed',): 1.0}
        assert bool(submitted) is (end == 'refused')
    assert not links.exists()
    assert measure._slot.acquire(blocking=False)
    measure._slot.release()  # a bounded semaphore raises if anything released it twice


def test_one_percent_of_uploads_and_stable_across_retries():
    keys = [f'content-{n}' for n in range(20000)]
    chosen = [key for key in keys if config.refused_speech_selected(key)]
    assert 140 < len(chosen) < 260 and chosen == [key for key in keys if config.refused_speech_selected(key)]


@pytest.mark.parametrize(
    'spans, holes',
    [
        ([], [(0, 10)]),
        ([(0, 10)], []),
        ([(-5, 4), (3, 6)], [(6, 10)]),
        ([(1.5, 9)], []),  # clock drift: holes under two seconds are not missing audio
        ([(12, 20)], [(0, 10)]),
    ],
)
def test_uncovered(spans, holes):
    assert measure.uncovered(0, 10, spans) == holes


def test_plan_classes(monkeypatch):
    now = datetime.now(timezone.utc).timestamp()
    record = dict(plan='basic', trial_end=None)
    promo = {}

    class Users:
        get_user_subscription = staticmethod(lambda uid, read_only: measure_subscription(record))
        get_user_subscription_promo = staticmethod(lambda uid: promo or None)
        normalize_subscription_promo = staticmethod(lambda value: value)

    def measure_subscription(fields):
        from models.users import Subscription

        return Subscription(**fields)

    monkeypatch.setattr(measure, 'users_db', Users)
    assert measure._plan_class(UID, now) == 'free'
    record['plan'] = 'unlimited'
    assert measure._plan_class(UID, now) == 'paid'
    record['trial_end'] = int(now) + 60
    assert measure._plan_class(UID, now) == 'trial_promo'
    record.update(plan='basic', trial_end=None)
    promo['expires_at'] = int(now) + 60
    assert measure._plan_class(UID, now) == 'trial_promo'

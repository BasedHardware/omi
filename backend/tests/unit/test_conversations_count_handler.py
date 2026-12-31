"""The count route shares successful reads only within one user and filter set."""

import os
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Barrier, Event
from unittest.mock import Mock

import pytest
from cachetools import TTLCache
from fastapi import HTTPException

os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")

from google.cloud.firestore_v1.types import Document, Write

from database import _client
from database.batch_privacy_write_fence import augment_commit
from database.home_feed_writer import CONTROL
from routers import conversations as route


@pytest.fixture
def control(monkeypatch):
    client = Mock()
    monkeypatch.setattr(_client, 'get_firestore_client', lambda: client)
    doc = client.collection('users').document('one').collection('episode_links').document(CONTROL)
    doc.get.return_value.to_dict.return_value = {'generation': 'initial'}
    doc.get.return_value.update_time = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return doc


@pytest.fixture
def read(monkeypatch, control):
    monkeypatch.delenv('CONVERSATION_COUNT_COALESCE_ENABLED', raising=False)
    monkeypatch.setattr(route, '_count_cache', TTLCache(route._count_cache.maxsize, route._count_cache.ttl))
    scan = Mock(return_value=0)
    monkeypatch.setattr(route.conversations_db, 'get_conversations_count', scan)
    return scan


def count(**overrides):
    params = dict(
        uid='one',
        statuses='processing,completed',
        sources=None,
        include_discarded=False,
        start_date=None,
        end_date=None,
        folder_id=None,
        starred=None,
    )
    return route.get_conversations_count(**{**params, **overrides})


@pytest.mark.parametrize('fail', [False, True])
def test_twelve_overlapping_requests_share_one_scan_and_release_waiters(monkeypatch, read, fail):
    # Hold the reader until all eleven followers are waiting on its result.
    joined = Barrier(12, timeout=5)

    class Flight(Future):
        def result(self):
            joined.wait()
            return super().result(timeout=5)

    def scan(*args, **kwargs):
        joined.wait()
        if fail:
            raise HTTPException(503, 'Filtered conversation count exceeds scan budget')
        return 42

    monkeypatch.setattr(route, 'Future', Flight)
    read.side_effect = scan
    with ThreadPoolExecutor(max_workers=12) as pool:
        requests = [
            pool.submit(count, statuses=' completed, processing ' if i % 2 else 'processing,completed')
            for i in range(12)
        ]
        for request in requests:
            if fail:
                with pytest.raises(HTTPException) as error:
                    request.result(timeout=6)
                assert error.value.status_code == 503
            else:
                assert request.result(timeout=6) == {'count': 42}
    assert read.call_count == 1
    assert not route._count_inflight
    read.side_effect = None
    assert count() == {'count': 0 if fail else 42}
    assert read.call_count == (2 if fail else 1)


def test_zero_expires_after_thirty_seconds_even_on_hits(monkeypatch, read):
    now = 100
    monkeypatch.setattr(route, '_count_cache', TTLCache(1024, route._count_cache.ttl, timer=lambda: now))
    read.side_effect = [0, 2]
    assert count() == {'count': 0}
    now += 29
    assert count() == {'count': 0}
    now += 1
    assert count() == {'count': 2}
    assert read.call_count == 2


def test_filters_and_users_partition_results_and_preserve_source_echo(read):
    stamp = datetime(2026, 9, 1, tzinfo=timezone.utc)
    variants = [
        {},
        dict(uid='two'),
        dict(include_discarded=True),
        dict(statuses='completed'),
        dict(start_date=stamp),
        dict(end_date=stamp),
        dict(folder_id='folder'),
        dict(starred=False),
        dict(sources='omi'),
        dict(statuses=None),
        dict(statuses='in_progress'),
        dict(statuses='in_progress,in_progress'),
        dict(statuses=None, sources='omi,friend'),
    ]
    read.side_effect = range(len(variants))
    for i, query in enumerate(variants):
        assert count(**query)['count'] == i
    assert count(statuses=None, sources='friend, omi') == {'count': len(variants) - 1, 'sources': ['friend', 'omi']}
    assert read.call_count == len(variants)


def test_off_bypasses_warm_cache_and_inflight(monkeypatch, read):
    read.side_effect = [1, 2, 3]
    assert count() == {'count': 1}
    monkeypatch.setenv('CONVERSATION_COUNT_COALESCE_ENABLED', 'off')
    assert count() == {'count': 2}
    assert count() == {'count': 3}
    assert read.call_count == 3


@pytest.mark.parametrize('deletion', ['hard', 'tombstone'])
def test_delete_changes_warm_counts_on_both_instances(monkeypatch, read, control, deletion):
    caches = [TTLCache(1024, 30), TTLCache(1024, 30)]
    rows = ['a', 'b']
    read.side_effect = lambda *args, **kwargs: len(rows)

    def check_both():
        for cache in caches:
            monkeypatch.setattr(route, '_count_cache', cache)
            assert count()['count'] == len(rows)
            assert count()['count'] == len(rows)

    check_both()
    owner = 'projects/demo/databases/(default)/documents/users/one'
    write = (
        Write(delete=f'{owner}/conversations/a')
        if deletion == 'hard'
        else Write(update=Document(name=f'{owner}/deleted_conversations/a'))
    )
    commit, _ = augment_commit({'writes': [write]})
    (token,) = (w.update for w in commit.writes if w.update.name == f'{owner}/episode_links/{CONTROL}')
    rows.remove('a')
    control.get.return_value.to_dict.return_value = {'generation': token.fields['generation'].string_value}
    check_both()
    assert read.call_count == 4


def test_commit_replay_with_the_same_token_does_not_revive_an_earlier_count(read, control):
    read.side_effect = [2, 1, 0]
    assert count() == {'count': 2}
    control.get.return_value.update_time = datetime(2026, 1, 2, tzinfo=timezone.utc)
    assert count() == {'count': 1}
    control.get.return_value.update_time = None
    assert count() == {'count': 0}


def test_delete_while_previous_count_is_running(read, control):
    started, release = Event(), Event()

    def slow():
        started.set()
        assert release.wait(timeout=5)
        return 2

    read.side_effect = lambda *args, **kwargs: slow() if not started.is_set() else 1
    with ThreadPoolExecutor(max_workers=1) as pool:
        old = pool.submit(count)
        try:
            assert started.wait(timeout=5)
            control.get.return_value.to_dict.return_value = {'generation': 'after'}
            assert count() == {'count': 1}
        finally:
            release.set()
        assert old.result(timeout=5) == {'count': 2}
    assert count() == {'count': 1}
    assert read.call_count == 2


@pytest.mark.parametrize('state', [None, {}, {'generation': ''}, {'generation': 123}, TimeoutError()])
def test_unavailable_generation_forces_fresh_reads(monkeypatch, read, control, state):
    fallback = Mock()
    monkeypatch.setattr(route, 'record_fallback', fallback)
    read.side_effect = [2, 1, 0]
    assert count() == {'count': 2}
    if isinstance(state, Exception):
        control.get.side_effect = state
    else:
        control.get.return_value.to_dict.return_value = state
    assert count() == {'count': 1}
    assert count() == {'count': 0}
    assert fallback.call_count == (2 if isinstance(state, Exception) else 0)

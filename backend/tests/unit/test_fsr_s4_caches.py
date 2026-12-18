"""Serving-path read counts and cache correctness; Redis Lua runs in fakeredis."""

import asyncio
import copy
import json
import time
from unittest.mock import AsyncMock, Mock
from datetime import datetime, timezone
from contextvars import Context
from types import SimpleNamespace

import fakeredis
import pytest
from prometheus_client import REGISTRY
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from google.cloud.firestore_v1.transforms import Increment

from database import _client, account_deletion_marker as deletion, monthly_usage_observation
from database import desktop_update_policy, firestore_snapshot_query, serving_query_reads, user_usage, users
from models.users import PlanType, Subscription
from services.monthly_usage_shadow import install_month_shadow
from routers import users as router, payment, desktop_prompts, updates
from utils.other import endpoints as auth
from database import fsr_read_cache as cache
from utils import subscription
from tests.unit.fixtures.shadow_usage_firestore import Transaction

# The cache sends scripts by SHA; doubles that intercept a script map the SHA back to its source.
_SCRIPT_BY_SHA = {sha: script for script, sha in cache._SHAS.items()}


class Snapshot:
    def __init__(self, path, data):
        self.id = path.split('/')[-1]
        self.exists = data is not None
        self.read_time = datetime(2026, 11, 24, tzinfo=timezone.utc)
        self.data = copy.deepcopy(data)

    def to_dict(self):
        return copy.deepcopy(self.data)


class Store:
    project = 'test-project'
    _database = '(default)'

    def __init__(self):
        self.docs = {'users/u': {'subscription': {'plan': 'basic', 'status': 'active'}, 'byok': {}}}
        self.reads = []
        self.writes = []

    def collection(self, name):
        return Ref(self, name)

    def transaction(self):
        return Transaction()

    def batch(self):
        class Batch:
            def __init__(self):
                self.pending = []

            def set(self, ref, data, merge=False):
                self.pending.append((ref, data, merge))

            def commit(self):
                for ref, data, merge in self.pending:
                    ref.set(data, merge=merge)

        return Batch()


class Ref:
    def __init__(self, store, path, filters=(), count=None):
        self.store, self.path, self.filters, self.count = store, path, filters, count

    @property
    def id(self):
        return self.path.split('/')[-1]

    def document(self, name):
        return Ref(self.store, self.path + '/' + name)

    def collection(self, name):
        return Ref(self.store, self.path + '/' + name)

    def get(self, fields=None, transaction=None):
        if transaction is not None and transaction.pending:
            raise RuntimeError('Firestore transactions must read before writing')
        self.store.reads.append(self.path)
        data = self.store.docs.get(self.path)
        if fields is not None and data is not None:
            data = {key: value for key, value in data.items() if key in fields}
        return Snapshot(self.path, data)

    def where(self, *args, filter=None):
        condition = (filter.field_path, filter.op_string, filter.value) if filter else args
        return Ref(self.store, self.path, (*self.filters, condition), self.count)

    def limit(self, count):
        return Ref(self.store, self.path, self.filters, count)

    def stream(self):
        rows = []
        for path, data in sorted(self.store.docs.items()):
            if path.rsplit('/', 1)[0] != self.path:
                continue
            if not all(
                data.get(field) == value if op == '==' else data.get(field) >= value
                for field, op, value in self.filters
            ):
                continue
            rows.append((path, data))
        for path, data in rows[: self.count]:
            self.store.reads.append(path)
            yield Snapshot(path, data)

    def set(self, data, merge=False):
        target = self.store.docs.setdefault(self.path, {}) if merge else {}

        def apply(dest, source):
            for key, value in source.items():
                if isinstance(value, Increment):
                    dest[key] = dest.get(key, 0) + value._value
                elif isinstance(value, dict):
                    apply(dest.setdefault(key, {}), value)
                else:
                    dest[key] = copy.deepcopy(value)

        apply(target, data)
        self.store.docs[self.path] = target
        self.store.writes.append(self.path)

    def update(self, data):
        self.set(data, merge=True)


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(monthly_usage_observation, '_observer', None)
    install_month_shadow()
    monkeypatch.setenv('OMI_USAGE_MONTH_TOTAL_SHADOW_RATE', '0')
    monkeypatch.setenv('FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED', 'false')
    store = Store()
    redis = fakeredis.FakeRedis()
    monkeypatch.setattr(cache, '_redis', lambda: redis)
    monkeypatch.setattr(users, 'db', store)
    monkeypatch.setattr(users, 'get_data_plane_firestore_client', lambda: store)
    monkeypatch.setattr(_client, 'get_data_plane_firestore_client', lambda: store)
    monkeypatch.setattr(user_usage, 'db', store)
    monkeypatch.setattr(user_usage, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(user_usage, 'resolve_usage_plan_id', lambda *args, **kwargs: 'basic')
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{}')
    cache._configs.clear()
    return store, redis


def enable(monkeypatch, *names):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', json.dumps(dict.fromkeys(names, 100)))


@pytest.mark.parametrize('enabled,expected', [(False, 6), (True, 1)])
def test_deletion_negative_cache_read_count(env, monkeypatch, enabled, expected):
    from database import privacy_check_metrics as metrics

    calls = metrics.CALLS.labels('deletion_marker', 'live')._value.get()
    decisions = metrics.CHECKS.labels('deletion_marker', 'live', 'allow', 'unattributed')._value.get()
    reads = metrics.READS.labels('deletion_marker', 'live', 'miss', 'unattributed')._value.get()
    if enabled:
        enable(monkeypatch, 'deletion_marker_cache')
    for _ in range(6):
        assert deletion.get_user_deletion_wipe_status('u') is None
    assert len(env[0].reads) == expected
    assert metrics.CALLS.labels('deletion_marker', 'live')._value.get() == calls + 6
    assert metrics.CHECKS.labels('deletion_marker', 'live', 'allow', 'unattributed')._value.get() == decisions + 6
    assert metrics.READS.labels('deletion_marker', 'live', 'miss', 'unattributed')._value.get() == reads + expected


def test_deletion_next_request_fenced_after_real_intent_writer(env, monkeypatch):
    # This read-counter fixture fakes the intent transaction and exercises
    # cache invalidation. Atomic routing is covered with the real emulator.
    monkeypatch.setenv('BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED', 'false')
    enable(monkeypatch, 'deletion_marker_cache')
    assert deletion.get_user_deletion_wipe_status('u') is None

    def commit(transaction, ref, job_id):
        ref.set({'wipe_status': 'pending', 'wipe_job_id': job_id}, merge=True)
        # The warm absent entry cannot be used even before writer completion.
        assert deletion.get_user_deletion_wipe_status('u') == 'pending'
        return {'wipe_job_id': job_id, 'dispatch_claimed': True}

    monkeypatch.setattr(users, '_mark_user_deletion_wipe_intent_txn', commit)
    users.mark_user_deletion_wipe_intent('u')
    assert deletion.get_user_deletion_wipe_status('u') == 'pending'
    assert deletion.get_user_deletion_wipe_status('u') == 'pending'  # Positive state stays durable.
    users.cancel_user_deletion_wipe('u')
    assert deletion.get_user_deletion_wipe_status('u') == 'cancelled'


@pytest.mark.asyncio
async def test_deletion_request_dedupe_counts_every_decision_but_only_issued_reads(env, monkeypatch):
    from database import privacy_check_metrics as metrics

    enable(monkeypatch, 'request_read_dedupe')
    calls = metrics.CALLS.labels('deletion_marker', 'live')._value.get()
    decisions = metrics.CHECKS.labels('deletion_marker', 'live', 'allow', 'unattributed')._value.get()
    scope = cache.request_read_scope()
    await anext(scope)
    try:
        for _ in range(6):
            assert deletion.get_user_deletion_wipe_status('u') is None
    finally:
        await scope.aclose()
    assert len(env[0].reads) == 6  # Deletion marker is not memoized in request scope (Issue #24647)
    assert metrics.CALLS.labels('deletion_marker', 'live')._value.get() == calls + 6
    assert metrics.CHECKS.labels('deletion_marker', 'live', 'allow', 'unattributed')._value.get() == decisions + 6


def test_lever_off_writer_still_fences_enabled_readers(env, monkeypatch):
    # Mixed rollout: an enabled revision warms the cache, then an old/off-cohort revision writes.
    enable(monkeypatch, 'deletion_marker_cache', 'subscription_cache')
    assert deletion.get_user_deletion_wipe_status('u') is None
    assert users.get_user_valid_subscription('u').plan == PlanType.basic

    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{}')
    monkeypatch.setattr(
        users,
        '_mark_user_deletion_wipe_intent_txn',
        lambda transaction, ref, job_id: ref.set({'wipe_status': 'pending', 'wipe_job_id': job_id}, merge=True)
        or {'wipe_job_id': job_id, 'dispatch_claimed': True},
    )
    users.mark_user_deletion_wipe_intent('u')
    users.update_user_subscription(
        'u', {'plan': 'operator', 'status': 'active', 'current_period_end': int(time.time()) + 3600}
    )

    enable(monkeypatch, 'deletion_marker_cache', 'subscription_cache')
    assert deletion.get_user_deletion_wipe_status('u') == 'pending'
    assert users.get_user_valid_subscription('u').plan == PlanType.operator


@pytest.mark.parametrize('enabled,expected', [(False, 4), (True, 1)])
def test_subscription_read_count_and_deep_copies(env, monkeypatch, enabled, expected):
    if enabled:
        enable(monkeypatch, 'subscription_cache')
    first = users.get_user_subscription('u')
    first.limits.transcription_seconds = 987654
    first.plan = PlanType.operator
    for _ in range(3):
        result = users.get_user_valid_subscription('u')
        assert result.plan == PlanType.basic
        assert result.limits.transcription_seconds != 987654
    assert len(env[0].reads) == expected


def test_subscription_webhook_write_visible_immediately(env, monkeypatch):
    enable(monkeypatch, 'subscription_cache')
    assert users.get_user_valid_subscription('u').plan == PlanType.basic
    # This is the shared writer called by every Stripe webhook update/grant.
    users.update_user_subscription(
        'u', {'plan': 'operator', 'status': 'active', 'current_period_end': int(time.time()) + 3600}
    )
    assert users.get_user_valid_subscription('u').plan == PlanType.operator


def test_byok_cache_invalidated_by_real_deactivation_writer(env, monkeypatch):
    enable(monkeypatch, 'subscription_cache')
    env[0].docs['users/u']['byok'] = {'active': True, 'last_seen_at': datetime.now(timezone.utc)}
    assert users.is_byok_active('u')
    assert users.is_byok_active('u')
    assert len(env[0].reads) == 1
    users.clear_byok_active('u')
    assert not users.is_byok_active('u')
    assert len(env[0].reads) == 2


@pytest.mark.parametrize('enabled,expected', [(False, 10), (True, 2)])
def test_usage_month_counts_and_writer_never_undercounts(env, monkeypatch, enabled, expected):
    store, _ = env
    date = datetime(2026, 10, 16, tzinfo=timezone.utc)
    for hour in range(2):
        store.docs[f'users/u/hourly_usage/2026-10-16-{hour:02}'] = {
            'id': f'2026-10-16-{hour:02}',
            'year': 2026,
            'month': 10,
            'transcription_seconds': 10,
        }
    if enabled:
        enable(monkeypatch, 'usage_month_cache')
    for _ in range(5):
        assert user_usage.get_monthly_usage_stats_since('u', date, date)['transcription_seconds'] == 20
    assert len(store.reads) == expected
    user_usage.update_hourly_usage('u', date, {'transcription_seconds': 100})
    assert user_usage.get_monthly_usage_stats_since('u', date, date)['transcription_seconds'] == 120


@pytest.mark.parametrize('since', [False, True])
def test_hourly_backed_cache_hit_without_projection_snapshot_is_skipped(env, monkeypatch, since):
    from utils import executors, read_cache_shadow as shadow

    enable(monkeypatch, 'usage_month_cache')
    monkeypatch.setenv('OMI_USAGE_MONTH_TOTAL_SHADOW_RATE', '1')
    submit, metric = Mock(), Mock()
    monkeypatch.setattr(shadow, 'MONTH_SHADOW', metric)
    monkeypatch.setattr(executors, 'submit_with_context', submit)
    date = datetime(2026, 10, 16, tzinfo=timezone.utc)
    read = user_usage.get_monthly_usage_stats_since if since else user_usage.get_monthly_usage_stats
    args = ('u', date, date) if since else ('u', date)
    expected = read(*args)
    metric.labels.assert_not_called()
    assert read(*args) == expected
    submit.assert_not_called()
    assert metric.labels.call_args.kwargs['path'] == 'cache_hit'
    assert metric.labels.call_args.kwargs['outcome'] == 'skipped'


def test_broken_hit_observer_does_not_fetch_or_change_response(env, monkeypatch):
    enable(monkeypatch, 'usage_month_cache')
    fetch = Mock(return_value={'total': 10})
    observer = Mock(side_effect=RuntimeError('observer broken'))
    assert cache.cached_read('usage_month_cache', 'u', 'v', fetch, on_hit=observer) == {'total': 10}
    assert cache.cached_read('usage_month_cache', 'u', 'v', fetch, on_hit=observer) == {'total': 10}
    fetch.assert_called_once()
    observer.assert_called_once_with({'total': 10})


@pytest.mark.parametrize('start_day,expected', [(None, 17), (16, 16)])
def test_fresh_usage_aggregates_hourly_totals_with_rpc_bound(env, monkeypatch, start_day, expected):
    from database import firestore_document_probe as probe
    from database.firestore_read_origin import current_read_origin

    store, _ = env
    for day in (1, 16):
        key = f'2026-10-{day:02}-00'
        store.docs[f'users/u/hourly_usage/{key}'] = {
            'id': key,
            'year': 2026,
            'month': 10,
            'transcription_seconds': day,
        }
    options_seen = []
    recorded = Mock()
    monkeypatch.setattr(user_usage, 'record_firestore_read', recorded)
    caller_counter = probe.FIRESTORE_BILLED_READS_BY_CALLER.labels(
        collection='users/hourly_usage',
        kind='query',
        caller='database.user_usage:read_hourly_usage_for_shadow',
        engine='other',
        population='other',
    )
    origin_counter = probe.FIRESTORE_BILLED_READS_BY_ORIGIN.labels(
        collection='users/hourly_usage', kind='query', origin='job:usage_month_total_shadow'
    )
    before_caller, before_origin = caller_counter._value.get(), origin_counter._value.get()
    stream = Ref.stream

    def bounded_stream(query, read_time, *, timeout, caller):
        assert query.count == 745
        assert current_read_origin() == 'job:usage_month_total_shadow'
        options_seen.append((read_time, timeout))
        return probe.observe_query_stream(query, stream(query), caller=caller)

    monkeypatch.setattr(
        Ref, '_parent', property(lambda self: SimpleNamespace(_path=tuple(self.path.split('/')))), raising=False
    )
    date = datetime(2026, 10, 16, tzinfo=timezone.utc)
    start = date.replace(day=start_day) if start_day else None
    assert (
        user_usage.read_hourly_usage_for_shadow('u', date, start, 5, read_time=date, stream_snapshot=bounded_stream)[
            'transcription_seconds'
        ]
        == expected
    )
    assert options_seen == [(date, 5)]
    recorded.assert_called_once_with(
        user_usage.FirestoreReadFamily.LISTEN_MONTHLY_USAGE,
        user_usage.FirestoreReadMode.BOUNDED,
        2 if start_day is None else 1,
    )
    count = 2 if start_day is None else 1
    assert caller_counter._value.get() == before_caller + count
    assert origin_counter._value.get() == before_origin + count
    assert not store.writes


@pytest.mark.parametrize('since', [False, True])
def test_real_projection_cache_compares_hourly_float_sums_as_match(env, monkeypatch, since):
    from utils import executors, read_cache_shadow as shadow

    store, _ = env
    enable(monkeypatch, 'usage_month_cache', 'usage_month_total')
    monkeypatch.setenv('FSR_USAGE_MONTH_TOTAL_EPOCH', 'v1')
    monkeypatch.setenv('OMI_USAGE_MONTH_TOTAL_SHADOW_RATE', '1')
    values = [0.1, 0.2, 0.3]
    total = sum(reversed(values))
    assert total != sum(values)
    projection = dict.fromkeys(user_usage.monthly_usage_totals.FIELDS, 3)
    projection.update(transcription_seconds=total, speech_seconds=total)
    store.docs['users/u/monthly_usage_totals/2026-10'] = {
        'ready': True,
        'schema_version': 1,
        'epoch': 'v1',
        'totals': projection,
        'days': {'16': projection},
    }
    for hour, value in enumerate(values):
        key = f'2026-10-16-{hour:02d}'
        store.docs[f'users/u/hourly_usage/{key}'] = {
            'id': key,
            'year': 2026,
            'month': 10,
            **dict.fromkeys(shadow.USAGE_FIELDS, 1),
            'transcription_seconds': value,
            'speech_seconds': value,
        }
    stream = Mock(side_effect=lambda query, read_time, **options: query.stream())
    monkeypatch.setattr(firestore_snapshot_query, 'stream_at_read_time', stream)
    install_month_shadow()
    pending, metric = [], Mock()
    monkeypatch.setattr(executors, 'submit_with_context', lambda pool, fn: pending.append(fn))
    monkeypatch.setattr(shadow, 'MONTH_SHADOW', metric)
    date = datetime(2026, 10, 16, tzinfo=timezone.utc)
    read = user_usage.get_monthly_usage_stats_since if since else user_usage.get_monthly_usage_stats
    args = ('u', date, date) if since else ('u', date)
    first = read(*args)
    assert first == projection
    first['transcription_seconds'] = 500  # Callers cannot mutate either sampled value.
    assert read(*args) == projection
    stream.assert_not_called()
    assert len(pending) == 2
    for compare in pending:
        compare()
    assert [(c.kwargs['path'], c.kwargs['outcome']) for c in metric.labels.call_args_list] == [
        ('total_uncached', 'match'),
        ('cache_hit', 'match'),
    ]
    for call in stream.call_args_list:
        query, read_time = call.args
        assert read_time == datetime(2026, 11, 24, tzinfo=timezone.utc)
        assert ('id', '>=', '2026-10-16-00') in query.filters if since else len(query.filters) == 2
        assert call.kwargs['timeout'] == 5.0
    assert not store.writes


@pytest.mark.parametrize('documents', [744, 745, 746])
def test_usage_document_limit_is_bounded_and_skips_incomplete_comparison(env, monkeypatch, documents):
    from utils import executors, read_cache_shadow as shadow

    store, _ = env
    for number in range(documents):
        store.docs[f'users/u/hourly_usage/{number:04d}'] = {'year': 2026, 'month': 10}
    monkeypatch.setattr(firestore_snapshot_query, 'stream_at_read_time', lambda query, *a, **kw: query.stream())
    install_month_shadow()
    monkeypatch.setenv('OMI_USAGE_MONTH_TOTAL_SHADOW_RATE', '1')
    pending, metric = [], Mock()
    monkeypatch.setattr(executors, 'submit_with_context', lambda pool, fn: pending.append(fn))
    monkeypatch.setattr(shadow, 'MONTH_SHADOW', metric)
    date = datetime(2026, 10, 16, tzinfo=timezone.utc)
    monthly_usage_observation.observe_monthly_usage(
        'total_uncached', 'u', date, None, dict.fromkeys(shadow.USAGE_FIELDS, 0), store, date, 'v1'
    )
    pending.pop()()
    assert len(store.reads) == min(documents, 745)
    assert metric.labels.call_args.kwargs['outcome'] == ('skipped' if documents >= 745 else 'match')


def test_usage_month_and_launch_boundary_separate(env, monkeypatch):
    enable(monkeypatch, 'usage_month_cache')
    store, _ = env
    for month in (9, 10):
        for day in (1, 16):
            key = f'2026-{month:02}-{day:02}-00'
            store.docs[f'users/u/hourly_usage/{key}'] = {
                'id': key,
                'year': 2026,
                'month': month,
                'transcription_seconds': day,
            }
    date = datetime(2026, 10, 16, tzinfo=timezone.utc)
    start = date.replace(day=1)
    assert user_usage.get_monthly_usage_stats_since('u', date, start)['transcription_seconds'] == 17
    assert user_usage.get_monthly_usage_stats_since('u', date, date)['transcription_seconds'] == 16
    assert user_usage.get_monthly_usage_stats_since('u', date.replace(month=9), start)['transcription_seconds'] == 0


@pytest.mark.parametrize('family', ['subscription_cache', 'deletion_marker_cache', 'usage_month_cache'])
def test_redis_down_falls_back_to_firestore(env, monkeypatch, family):
    enable(monkeypatch, family)

    class Down:
        def eval(self, *args):
            raise ConnectionError('unavailable')

        evalsha = eval

    monkeypatch.setattr(cache, '_redis', Down)
    for _ in range(2):
        if family == 'subscription_cache':
            assert users.get_user_subscription('u').plan == PlanType.basic
        elif family == 'deletion_marker_cache':
            assert deletion.get_user_deletion_wipe_status('u') is None
        else:
            assert user_usage.get_monthly_usage_stats('u', datetime.now())['transcription_seconds'] == 0
    if family != 'usage_month_cache':
        assert len(env[0].reads) == 2
    # Durable writes also keep working during Redis failure.
    users.update_user_subscription('u', {'plan': 'basic', 'status': 'active'})
    assert env[0].writes == ['users/u']


def test_firestore_failure_is_not_retried_or_cached(env, monkeypatch):
    enable(monkeypatch, 'deletion_marker_cache')
    attempts = []

    def fail():
        attempts.append(1)
        raise RuntimeError('durable state unavailable')

    with cache.writing('deletion_marker_cache', 'u'):
        with pytest.raises(RuntimeError):
            cache.cached_read('deletion_marker_cache', 'u', 'test', fail)
    assert len(attempts) == 1


def test_inflight_old_read_cannot_repopulate_after_write(env, monkeypatch):
    enable(monkeypatch, 'subscription_cache')

    def fetch_before_write():
        users.update_user_subscription('u', {'plan': 'operator', 'status': 'active'})
        return {'plan': 'basic'}

    assert cache.cached_read('subscription_cache', 'u', 'race', fetch_before_write) == {'plan': 'basic'}
    assert cache.cached_read('subscription_cache', 'u', 'race', lambda: {'plan': 'operator'}) == {'plan': 'operator'}


def test_overlapping_writers_and_failed_end_keep_reads_durable(env, monkeypatch):
    enable(monkeypatch, 'subscription_cache')
    calls = []

    def fetch():
        calls.append(1)
        return len(calls)

    with cache.writing('subscription_cache', 'u'):
        with cache.writing('subscription_cache', 'u'):
            cache.cached_read('subscription_cache', 'u', 'race', fetch)
        cache.cached_read('subscription_cache', 'u', 'race', fetch)
    cache.cached_read('subscription_cache', 'u', 'race', fetch)
    assert len(calls) == 3
    assert cache.cached_read('subscription_cache', 'u', 'race', fetch) == 3


def test_fresh_purchase_bypasses_warm_subscription_and_byok(env, monkeypatch):
    enable(monkeypatch, 'subscription_cache')
    users.get_user_subscription('u')
    users.get_byok_state('u')
    env[0].docs['users/u']['subscription']['plan'] = 'operator'
    with cache.fresh_reads():
        assert users.get_user_subscription('u').plan == PlanType.operator
        users.get_byok_state('u')
    assert len(env[0].reads) == 4


@pytest.mark.parametrize('enabled,expected', [(False, 6), (True, 2)])
def test_request_memo_crosses_fastapi_threadpool_and_resets(env, monkeypatch, enabled, expected):
    if enabled:
        enable(monkeypatch, 'request_read_dedupe')
    app = FastAPI()

    def dependency():
        users.get_byok_state('u')
        return users.get_user_subscription('u')

    @app.get('/request', dependencies=[Depends(cache.request_read_scope)])
    def endpoint(_sub=Depends(dependency)):
        return {'plan': users.get_user_valid_subscription('u').plan}

    with TestClient(app) as client:
        assert client.get('/request').json() == {'plan': 'basic'}
        assert client.get('/request').json() == {'plan': 'basic'}
    assert len(env[0].reads) == expected


def test_request_dedupe_projects_stripe_renewal_state(env, monkeypatch):
    enable(monkeypatch, 'request_read_dedupe')
    subscription = env[0].docs['users/u']['subscription']
    subscription.update(
        {
            'plan': 'unlimited_v2',
            'status': 'active',
            'stripe_subscription_id': 'sub_test',
            'cancel_at_period_end': False,
        }
    )
    env[0].docs['users/u']['stripe_renewal_state'] = {
        'subscription_id': 'sub_test',
        'cancel_at_period_end': True,
        'revision': 'confirmed',
    }

    async def request():
        scope = cache.request_read_scope()
        await anext(scope)
        try:
            assert users.get_user_subscription('u').cancel_at_period_end is True
        finally:
            await scope.aclose()

    asyncio.run(request())
    assert len(env[0].reads) == 1


def test_request_dedupe_ignores_a_fence_left_on_a_terminal_row(env, monkeypatch):
    enable(monkeypatch, 'request_read_dedupe')
    subscription = env[0].docs['users/u']['subscription']
    subscription.update({'stripe_subscription_id': 'sub_test', 'cancel_at_period_end': False})
    env[0].docs['users/u']['stripe_renewal_state'] = {
        'subscription_id': 'sub_test',
        'cancel_at_period_end': True,
        'revision': 'stale',
    }

    async def request():
        scope = cache.request_read_scope()
        await anext(scope)
        try:
            # The default fixture is a Basic row; a leftover fence must not make it
            # look like a cancelled paid plan.
            assert users.get_user_subscription('u').cancel_at_period_end is False
        finally:
            await scope.aclose()

    asyncio.run(request())
    assert len(env[0].reads) == 1


def test_request_writer_invalidates_shared_snapshot_and_return_value(env, monkeypatch):
    enable(monkeypatch, 'request_read_dedupe')

    async def request():
        scope = cache.request_read_scope()
        await anext(scope)
        try:
            assert users.get_user_subscription('u').plan == PlanType.basic
            users.update_user_subscription('u', {'plan': 'operator', 'status': 'active'})
            assert users.get_user_subscription('u').plan == PlanType.operator
        finally:
            await scope.aclose()

    asyncio.run(request())
    assert len(env[0].reads) == 2


@pytest.mark.parametrize('enabled,expected', [(False, 12), (True, 3)])
def test_desktop_serving_config_read_counts_and_platform_isolation(env, monkeypatch, enabled, expected):
    if enabled:
        enable(monkeypatch, 'serving_config_cache')
    store, _ = env
    store.docs['desktop_prompts/a'] = {'active': True, 'question': 'A', 'type': 'banner'}
    store.docs['desktop_prompts/b'] = {'active': True, 'question': 'B', 'type': 'stars'}
    store.docs['desktop_update_policy/current'] = {
        'active': True,
        'maximum_build_number': 100,
        'severity': 'required',
        'platforms': ['macos'],
    }
    for _ in range(4):
        prompts = serving_query_reads.list_active_desktop_prompt_snapshots(firestore_client=store)
        assert len(prompts) == 2
        doc = prompts[0].to_dict()
        doc['question'] = 'mutated'
        policy = desktop_update_policy.get_desktop_update_policy(50, firestore_client=store)
        assert policy['active']
        policy['severity'] = 'none'
    assert len(store.reads) == expected
    assert not desktop_update_policy.get_desktop_update_policy(200, firestore_client=store)['active']
    assert not desktop_update_policy.get_desktop_update_policy(50, 'windows', firestore_client=store)['active']
    assert (
        serving_query_reads.list_active_desktop_prompt_snapshots(firestore_client=store)[0].to_dict()['question'] == 'A'
    )


def test_serving_config_expires_and_does_not_serve_stale_after_error(env, monkeypatch):
    enable(monkeypatch, 'serving_config_cache')
    clock = [0.0]
    monkeypatch.setattr(cache.time, 'monotonic', lambda: clock[0])
    assert cache.serving_config('expiry', lambda: 1) == 1
    clock[0] = 61

    def fail():
        raise RuntimeError('firestore unavailable')

    with pytest.raises(RuntimeError):
        cache.serving_config('expiry', fail)
    assert cache.serving_config('expiry', lambda: 2) == 2


@pytest.mark.parametrize(
    'route,enabled,expected',
    [
        ('trial', False, 2),
        ('trial', True, 1),
        # +1 per request (this case issues two) for the trial-eligibility read of
        # stripe_customer_id; it joins the entitlement projection when request_read_dedupe
        # is on, so the deduped budget below is unchanged.
        ('subscription', False, 14),
        ('subscription', True, 5),
    ],
)
def test_real_users_endpoints_read_count_with_auth(env, monkeypatch, route, enabled, expected):
    store, _ = env
    if enabled:
        enable(monkeypatch, 'request_read_dedupe', 'deletion_marker_cache', 'subscription_cache', 'usage_month_cache')
    monkeypatch.setenv('SUBSCRIPTION_LAUNCH_DATE', '2020-01-01')
    now = datetime.now(timezone.utc)
    for hour in range(2):
        key = f'{now.year}-{now.month:02}-01-{hour:02}'
        store.docs[f'users/u/hourly_usage/{key}'] = {
            'id': key,
            'year': now.year,
            'month': now.month,
            'transcription_seconds': 10,
        }
    monkeypatch.setattr(auth, 'verify_token', lambda token, **_: 'u')
    monkeypatch.setattr(auth, 'record_user_platform', lambda *args: None)
    monkeypatch.setattr(auth, 'record_client_device', lambda *args, **kwargs: None)
    monkeypatch.setattr(auth, 'validate_byok_request', lambda uid: None)
    monkeypatch.setattr(auth, '_recover_locked_content_if_request', lambda *args: None)
    monkeypatch.setattr(auth, '_enforce_cutover_http_if_request', lambda *args: None)
    monkeypatch.setattr(router, 'is_marketplace_reviewer', lambda uid: False)
    monkeypatch.setattr(router, 'reconcile_basic_plan_with_stripe', AsyncMock(return_value=None))
    monkeypatch.setattr(router, 'get_paid_plan_definitions', lambda: [])
    monkeypatch.setattr(router, 'should_hide_subscription_ui', lambda *args: False)
    monkeypatch.setattr(
        router,
        'get_phone_call_quota_snapshot',
        lambda uid: SimpleNamespace(to_client_dict=lambda: {'has_access': True, 'is_paid': False}),
    )
    monkeypatch.setattr(
        router,
        'get_chat_quota_snapshot',
        lambda *args, **kwargs: {
            'limit': 100,
            'used': 0,
            'allowed': True,
            'unit': 'questions',
            'reset_at': None,
        },
    )
    app = FastAPI()
    app.add_api_route('/v1/users/me/trial', router.get_user_trial_status)
    app.add_api_route('/v1/users/me/subscription', router.get_user_subscription_endpoint)
    with TestClient(app) as client:
        for _ in range(2):
            response = client.get(
                f'/v1/users/me/{route}', headers={'Authorization': 'Bearer token', 'X-App-Platform': 'ios'}
            )
            assert response.status_code == 200, response.text
    assert len(store.reads) == expected, store.reads

    if route == 'subscription' and enabled:
        # Simulate a completed payment whose begin AND end invalidations failed.
        assert users.get_user_subscription('u').plan == PlanType.basic  # warm Redis
        store.docs['users/u']['subscription'] = {
            'plan': 'operator',
            'status': 'active',
            'current_period_end': int(time.time()) + 3600,
        }
        # Cached generic reads remain Basic; the actual client unlock route must be fresh.
        assert users.get_user_subscription('u').plan == PlanType.basic
        with TestClient(app) as client:
            response = client.get('/v1/users/me/subscription', headers={'Authorization': 'Bearer token'})
        assert response.status_code == 200, response.text
        assert response.json()['subscription']['plan'] == 'unlimited'  # legacy client wire identity


def test_real_checkout_completion_invalidates_subscription(env, monkeypatch):
    enable(monkeypatch, 'subscription_cache')
    assert users.get_user_valid_subscription('u').plan == PlanType.basic
    updated = Subscription(plan=PlanType.operator, status='active', current_period_end=int(time.time()) + 3600)
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', lambda sub_id: SimpleNamespace(to_dict=lambda: {}))
    monkeypatch.setattr(payment, '_build_subscription_from_stripe_object', lambda value: updated)

    class Session(dict):
        id = 'checkout-session'

    assert payment._update_subscription_from_session('u', Session(subscription='sub_1'))
    assert users.get_user_valid_subscription('u').plan == PlanType.operator


def test_failed_writer_end_leaves_persistent_fence(env, monkeypatch):
    enable(monkeypatch, 'subscription_cache')
    real = env[1]

    class EndUnavailable:
        def eval(self, script, *args):
            if script == cache._END:
                raise ConnectionError('end unavailable')
            return real.eval(script, *args)

        def evalsha(self, sha, *args):
            return self.eval(_SCRIPT_BY_SHA[sha], *args)

        def time(self):
            return real.time()

    monkeypatch.setattr(cache, '_redis', EndUnavailable)
    users.get_user_subscription('u')
    users.update_user_subscription('u', {'plan': 'operator', 'status': 'active'})
    monkeypatch.setattr(cache, '_redis', lambda: real)
    assert users.get_user_subscription('u').plan == PlanType.operator
    assert users.get_user_subscription('u').plan == PlanType.operator
    assert len(env[0].reads) == 3


@pytest.mark.parametrize('dedupe', [False, True])
@pytest.mark.parametrize('grace,reason', [(False, 'plan_allowance_exhausted'), (True, 'admitted')])
async def test_default_monthly_credits_shadow_real_funding_without_an_extra_read(
    env, monkeypatch, dedupe, grace, reason
):
    store, _ = env
    monkeypatch.delenv('CLOUD_ADMISSION_GATE_ENABLED', raising=False)
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', 'serve')
    monkeypatch.delenv('SUBSCRIPTION_LAUNCH_DATE', raising=False)
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'false')
    if dedupe:
        enable(monkeypatch, 'request_read_dedupe')
    if grace:
        start = int(time.time()) - 1
        store.docs['users/u']['cloud_admission_grace'] = {
            'invoice_id': 'synthetic',
            'started_at': start,
            'expires_at': start + 172800,
            'consumed_at': None,
        }

    def count():
        return REGISTRY.get_sample_value('omi_cloud_admission_shadow_total', {'reason': reason}) or 0

    before = count()
    scope = cache.request_read_scope()
    await anext(scope)
    try:
        assert subscription.has_transcription_credits('u', source='omi')
    finally:
        await scope.aclose()
    assert count() == before + 1
    assert len(store.reads) == (1 if dedupe else 2)
    assert not store.writes


def test_default_shadow_never_guesses_basic_funding_or_rereads_injected_facts(env, monkeypatch):
    monkeypatch.delenv('CLOUD_ADMISSION_GATE_ENABLED', raising=False)
    record = Mock()
    monkeypatch.setattr(subscription, 'record_cloud_admission_shadow', record)
    answer = subscription.resolve_transcription_allowance(
        'u',
        subscription=subscription.get_default_basic_subscription(),
        byok_active=False,
        usage={'transcription_seconds': 5},
    )
    assert answer.managed and answer.remaining_seconds == 17995
    record.assert_called_once_with('unknown')
    assert not env[0].reads and not env[0].writes


def test_usage_allowance_exhausts_immediately_after_write(env, monkeypatch):
    enable(monkeypatch, 'usage_month_cache', 'subscription_cache')
    monkeypatch.setenv('SUBSCRIPTION_LAUNCH_DATE', '2020-01-01')
    monkeypatch.setattr(subscription, 'transcription_allowance_seconds', lambda plan: 100)
    assert subscription.resolve_transcription_allowance('u', byok_active=False).remaining_seconds == 100
    user_usage.update_hourly_usage('u', datetime.now(timezone.utc), {'transcription_seconds': 100})
    allowance = subscription.resolve_transcription_allowance('u', byok_active=False)
    assert allowance.remaining_seconds == 0
    assert not allowance.managed


@pytest.mark.parametrize('family', ['subscription_cache', 'deletion_marker_cache', 'usage_month_cache'])
def test_corrupt_cache_falls_back_to_current_firestore(env, monkeypatch, family):
    enable(monkeypatch, family)
    store, redis = env
    now = datetime.now(timezone.utc)
    if family == 'subscription_cache':
        read = lambda: users.get_user_subscription('u').plan
        corrupt = {'plan': 'not-a-plan'}
        expected = PlanType.basic
    elif family == 'deletion_marker_cache':
        read = lambda: deletion.get_user_deletion_wipe_status('u')
        # Found statuses are cacheable (SCA-3508 L2); a wrongly typed payload is not.
        corrupt = {'wipe_status': 'cancelled'}
        expected = None
    else:
        read = lambda: user_usage.get_monthly_usage_stats('u', now)['transcription_seconds']
        corrupt = {'transcription_seconds': 'not-a-number'}
        expected = 0
    assert read() == expected
    key = next(redis.scan_iter(match='*:data:*'))
    payload = json.loads(redis.get(key))
    payload['payload'] = corrupt
    redis.set(key, json.dumps(payload))
    assert read() == expected


@pytest.mark.parametrize('enabled,expected', [(False, 8), (True, 2)])
def test_desktop_prompts_endpoint_config_reads(env, monkeypatch, enabled, expected):
    store, _ = env
    if enabled:
        enable(monkeypatch, 'serving_config_cache')
    monkeypatch.setattr(serving_query_reads, 'get_firestore_client', lambda: store)
    store.docs['desktop_prompts/a'] = {'active': True, 'question': 'A', 'type': 'banner'}
    store.docs['desktop_prompts/b'] = {'active': True, 'question': 'B', 'type': 'stars'}
    for _ in range(4):
        response = desktop_prompts.get_desktop_prompts(uid='u')
        assert [prompt.id for prompt in response.prompts] == ['a', 'b']
    assert len(store.reads) == expected


@pytest.mark.parametrize('enabled,expected', [(False, 4), (True, 1)])
def test_desktop_update_policy_endpoint_config_reads(env, monkeypatch, enabled, expected):
    if enabled:
        enable(monkeypatch, 'serving_config_cache')
    store, _ = env
    monkeypatch.setattr(desktop_update_policy, 'get_firestore_client', lambda: store)
    store.docs['desktop_update_policy/current'] = {'active': True, 'maximum_build_number': 100, 'severity': 'required'}
    for _ in range(4):
        assert updates.get_desktop_update_policy_endpoint(platform='macos', current_build=50)['active']
    assert len(store.reads) == expected


def test_config_rollout_key_does_not_bucket_whole_revision_as_one_instance(monkeypatch):
    for name in ('HOSTNAME', 'K_REVISION', 'INSTANCE_ID', 'GAE_INSTANCE'):
        monkeypatch.delenv(name, raising=False)
    assert cache.serving_config_key() is None
    monkeypatch.setenv('K_REVISION', 'revision-a')
    assert cache.serving_config_key() is None
    monkeypatch.setenv('INSTANCE_ID', 'instance-a')
    assert cache.serving_config_key() == 'revision-a:instance-a'
    monkeypatch.setenv('HOSTNAME', 'pod-a')
    assert cache.serving_config_key() == 'pod-a'


@pytest.mark.parametrize(
    'family,env_name,maximum',
    [
        ('deletion_marker_cache', 'FSR_DELETION_NEGATIVE_TTL_SECONDS', 30),
        ('subscription_cache', 'FSR_SUBSCRIPTION_TTL_SECONDS', 60),
        ('usage_month_cache', 'FSR_USAGE_MONTH_TTL_SECONDS', 60),
    ],
)
@pytest.mark.parametrize('configured', [None, 'invalid', '0', '-50', '1', '999999'])
def test_cache_ttl_hard_bounds(env, monkeypatch, family, env_name, maximum, configured):
    enable(monkeypatch, family)
    monkeypatch.delenv(env_name, raising=False)
    if configured is not None:
        monkeypatch.setenv(env_name, configured)
    expected = 1 if configured in ('0', '-50', '1') else maximum
    assert cache.ttl(env_name, maximum) == expected
    assert cache._generation_ttl(family) == expected * 2
    assert cache.cached_read(family, 'u', 'cap', lambda: 123, seconds=999999) == 123
    remaining = env[1].pttl(cache._root(family, 'u') + ':data:cap')
    assert 0 < remaining <= expected * 1000


@pytest.mark.parametrize(
    'family,maximum',
    [
        ('deletion_marker_cache', 30),
        ('subscription_cache', 60),
        ('usage_month_cache', 60),
    ],
)
def test_both_invalidations_fail_staleness_expires_at_bound(env, monkeypatch, family, maximum):
    enable(monkeypatch, family)
    clock = [time.time()]
    monkeypatch.setattr(time, 'time', lambda: clock[0])
    real = env[1]
    durable = [0]

    def read():
        return cache.cached_read(family, 'u', 'outage', lambda: durable[0])

    assert read() == 0

    class InvalidationsUnavailable:
        def eval(self, script, *args):
            if script in (cache._BEGIN, cache._END):
                raise ConnectionError('invalidation unavailable')
            return real.eval(script, *args)

        def evalsha(self, sha, *args):
            return self.eval(_SCRIPT_BY_SHA[sha], *args)

        def time(self):
            return real.time()

    monkeypatch.setattr(cache, '_redis', InvalidationsUnavailable)
    with cache.writing(family, 'u'):
        durable[0] = 1
    assert read() == 0  # The protocol is best effort; the TTL is the safety boundary.
    clock[0] += maximum + 0.01
    assert read() == 1


@pytest.mark.parametrize(
    'family,maximum',
    [
        ('deletion_marker_cache', 30),
        ('subscription_cache', 60),
        ('usage_month_cache', 60),
    ],
)
def test_slow_read_does_not_extend_ttl_bound(env, monkeypatch, family, maximum):
    enable(monkeypatch, family)
    clock = [0.0]
    monkeypatch.setattr(cache.time, 'monotonic', lambda: clock[0])

    def slow():
        clock[0] += maximum + 1
        return 123

    assert cache.cached_read(family, 'u', 'slow', slow) == 123
    assert not env[1].exists(cache._root(family, 'u') + ':data:slow')


@pytest.mark.parametrize('subscription_cache', [False, True])
def test_fresh_entitlement_refresh_discards_auth_memo_but_dedupes(env, monkeypatch, subscription_cache):
    enable(monkeypatch, 'request_read_dedupe', *(['subscription_cache'] if subscription_cache else []))

    async def request():
        scope = cache.request_read_scope()
        await anext(scope)
        try:
            assert users.get_user_subscription('u').plan == PlanType.basic
            # A webhook runs in another request and cannot clear this auth memo.
            Context().run(users.update_user_subscription, 'u', {'plan': 'operator', 'status': 'active'})
            assert users.get_user_subscription('u').plan == PlanType.basic
            with cache.fresh_cache_reads('u', 'subscription_cache'):
                assert users.get_user_subscription('u').plan == PlanType.operator
                assert users.get_user_subscription('u').plan == PlanType.operator
        finally:
            await scope.aclose()

    asyncio.run(request())
    assert len(env[0].reads) == 2


@pytest.mark.parametrize('delay', [5, 31])
def test_delayed_publication_cannot_extend_deletion_bound(env, monkeypatch, delay):
    enable(monkeypatch, 'deletion_marker_cache')
    clock = [time.time()]
    monkeypatch.setattr(time, 'time', lambda: clock[0])
    real = env[1]

    class DelayedPublish:
        def eval(self, script, *args):
            if script == cache._PUBLISH:
                clock[0] += delay
            return real.eval(script, *args)

        def evalsha(self, sha, *args):
            return self.eval(_SCRIPT_BY_SHA[sha], *args)

        def time(self):
            return real.time()

    monkeypatch.setattr(cache, '_redis', DelayedPublish)
    assert deletion.get_user_deletion_wipe_status('u') is None
    key = cache._root('deletion_marker_cache', 'u') + ':data:absent:' + cache.plane_id(env[0])
    if delay > 30:
        assert not real.exists(key)
    else:
        assert 0 < real.pttl(key) <= (30 - delay) * 1000


def test_serving_config_ttl_is_capped(monkeypatch):
    from database import fsr_read_cache as s4_read_cache

    monkeypatch.setenv('FSR_SERVING_CONFIG_TTL_SECONDS', '999999')
    assert s4_read_cache.ttl('FSR_SERVING_CONFIG_TTL_SECONDS', 60) == 300


def test_request_read_scope_teardown_in_another_context():
    # Streaming responses finish yield dependencies in a different Context than the one that set the token.
    async def run():
        scope = cache.request_read_scope()
        await asyncio.create_task(scope.__anext__())
        holder = cache._request.get()
        with pytest.raises(StopAsyncIteration):
            await asyncio.create_task(scope.__anext__())
        return holder

    assert asyncio.run(run()) is None


def test_streaming_route_with_read_scope_returns_200(monkeypatch):
    from fastapi.responses import StreamingResponse

    app = FastAPI()

    @app.get('/stream')
    async def stream(_scope=Depends(cache.request_read_scope)):
        async def body():
            yield b'a'
            yield b'b'

        return StreamingResponse(body())

    with TestClient(app, raise_server_exceptions=True) as client:
        response = client.get('/stream')
    assert response.status_code == 200 and response.content == b'ab'


@pytest.mark.parametrize('switch,expected', [('true', 1), ('false', 6)])
def test_deletion_found_status_cache_follows_kill_switch(env, monkeypatch, switch, expected):
    # SCA-3508 L2: found statuses (allow and deny) share the absent entry's 30 s cap and writer fence.
    monkeypatch.setenv('DELETION_MARKER_FOUND_CACHE', switch)
    enable(monkeypatch, 'deletion_marker_cache')
    env[0].docs['account_deletions/u'] = {'wipe_status': 'pending'}
    for _ in range(6):
        assert deletion.get_user_deletion_wipe_status('u') == 'pending'
    assert env[0].reads.count('account_deletions/u') == expected


def test_deletion_found_status_cache_is_fenced_by_writer_and_bypassed_by_fresh(env, monkeypatch):
    monkeypatch.setenv('DELETION_MARKER_FOUND_CACHE', 'true')
    monkeypatch.setenv('BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED', 'false')
    enable(monkeypatch, 'deletion_marker_cache')
    env[0].docs['account_deletions/u'] = {'wipe_status': 'pending'}
    assert deletion.account_deletion_blocks_user_work('u') is True
    assert deletion.account_deletion_blocks_user_work('u') is True
    reads = env[0].reads.count('account_deletions/u')

    # A fresh read always goes to Firestore.
    assert deletion.account_deletion_blocks_user_work('u', fresh=True) is True
    assert env[0].reads.count('account_deletions/u') == reads + 1

    # A fenced marker writer (deny -> allow) is visible on the next read, not after the TTL.
    users.cancel_user_deletion_wipe('u')
    assert deletion.get_user_deletion_wipe_status('u') == 'cancelled'
    assert deletion.account_deletion_blocks_user_work('u') is False


def test_deletion_found_status_entry_respects_the_30s_cap(env, monkeypatch):
    monkeypatch.setenv('DELETION_MARKER_FOUND_CACHE', 'true')
    monkeypatch.setenv('FSR_DELETION_NEGATIVE_TTL_SECONDS', '999')
    enable(monkeypatch, 'deletion_marker_cache')
    env[0].docs['account_deletions/u'] = {'wipe_status': 'pending'}
    assert deletion.get_user_deletion_wipe_status('u') == 'pending'
    key = cache._root('deletion_marker_cache', 'u') + ':data:absent:' + cache.plane_id(env[0])
    assert 0 < env[1].pttl(key) <= 30_000


def _mark_pending_writer(monkeypatch):
    monkeypatch.setattr(
        users,
        '_mark_user_deletion_wipe_intent_txn',
        lambda transaction, ref, job_id: ref.set({'wipe_status': 'pending', 'wipe_job_id': job_id}, merge=True)
        or {'wipe_job_id': job_id, 'dispatch_claimed': True},
    )
    return lambda: users.mark_user_deletion_wipe_intent('u')


@pytest.mark.parametrize(
    'before,writer,after',
    [
        ('pending', 'cancel', 'cancelled'),  # deny -> allow
        ('cancelled', 'mark', 'pending'),  # allow -> deny
    ],
)
def test_deletion_found_status_stale_refill_racing_a_marker_write_is_fenced(env, monkeypatch, before, writer, after):
    # SCA-3508 L2 proof: a read that started before a fenced marker write cannot publish its
    # stale status after the write, for both allow and deny.
    monkeypatch.setenv('DELETION_MARKER_FOUND_CACHE', 'true')
    monkeypatch.setenv('BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED', 'false')
    enable(monkeypatch, 'deletion_marker_cache')
    env[0].docs['account_deletions/u'] = {'wipe_status': before}
    write = _mark_pending_writer(monkeypatch) if writer == 'mark' else (lambda: users.cancel_user_deletion_wipe('u'))
    real = deletion._s4_read_deletion_status
    raced = []

    def read_then_race(uid, *, firestore_client=None):
        status = real(uid, firestore_client=firestore_client)
        if not raced:
            raced.append(status)
            write()  # Commits after the durable read, before the cache publish.
        return status

    monkeypatch.setattr(deletion, '_s4_read_deletion_status', read_then_race)
    assert deletion.get_user_deletion_wipe_status('u') == before  # The in-flight read itself.
    assert raced == [before]
    assert env[0].docs['account_deletions/u']['wipe_status'] == after
    assert deletion.get_user_deletion_wipe_status('u') == after
    assert deletion.get_user_deletion_wipe_status('u') == after


@pytest.mark.parametrize('before,writer,after', [('pending', 'cancel', 'cancelled'), ('cancelled', 'mark', 'pending')])
def test_deletion_found_status_warm_entry_is_fenced_by_the_next_write(env, monkeypatch, before, writer, after):
    monkeypatch.setenv('DELETION_MARKER_FOUND_CACHE', 'true')
    monkeypatch.setenv('BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED', 'false')
    enable(monkeypatch, 'deletion_marker_cache')
    env[0].docs['account_deletions/u'] = {'wipe_status': before}
    assert deletion.get_user_deletion_wipe_status('u') == before
    assert deletion.get_user_deletion_wipe_status('u') == before  # Warm.
    (_mark_pending_writer(monkeypatch) if writer == 'mark' else (lambda: users.cancel_user_deletion_wipe('u')))()
    assert deletion.get_user_deletion_wipe_status('u') == after


def test_deletion_found_status_redis_error_reads_firestore(env, monkeypatch):
    monkeypatch.setenv('DELETION_MARKER_FOUND_CACHE', 'true')
    enable(monkeypatch, 'deletion_marker_cache')
    env[0].docs['account_deletions/u'] = {'wipe_status': 'pending'}

    class Down:
        def eval(self, *args):
            raise ConnectionError('unavailable')

        evalsha = eval

    monkeypatch.setattr(cache, '_redis', Down)
    for _ in range(3):
        assert deletion.get_user_deletion_wipe_status('u') == 'pending'
    assert env[0].reads.count('account_deletions/u') == 3

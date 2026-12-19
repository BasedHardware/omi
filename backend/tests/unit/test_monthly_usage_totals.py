"""Serving equivalence and read/write budgets; contention lives in emulator tests."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from database import monthly_usage_totals as totals, user_usage
from database.firestore_read_origin import current_read_origin
from tests.unit.fixtures.shadow_usage_firestore import Store
from models.users import PlanType, Subscription, SubscriptionStatus
from utils import subscription

NOW = datetime(2026, 10, 23, 15, tzinfo=timezone.utc)


def seeded_month():
    rows, days = {'users/u': {'synthetic': True}}, {}
    counts = dict.fromkeys(totals.FIELDS, 0)
    for hour in range(31 * 24):
        stamp = NOW.replace(day=1, hour=0) + timedelta(hours=hour)
        identity = stamp.strftime('%Y-%m-%d-%H')
        values = {key: hour + i for i, key in enumerate(totals.FIELDS)}
        rows[f'users/u/hourly_usage/{identity}'] = dict(id=identity, year=2026, month=10, **values)
        day = days.setdefault(f'{stamp.day:02d}', dict.fromkeys(totals.FIELDS, 0))
        for key in counts:
            counts[key] += values[key]
            day[key] += values[key]
    rows['users/u/monthly_usage_totals/2026-10'] = {
        'schema_version': 1,
        'epoch': 'v1',
        'ready': True,
        'totals': counts,
        'days': days,
    }
    return Store(rows)


@pytest.mark.parametrize(
    'start', [None, datetime(2026, 9, 30), datetime(2026, 10, 1), datetime(2026, 10, 23, 19, 30), datetime(2026, 11, 1)]
)
def test_one_read_replaces_month_scan_with_identical_result(monkeypatch, start):
    store = seeded_month()
    monkeypatch.setattr(user_usage, 'db', store)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{}')  # no Redis wrapper in either leg
    reader = user_usage.get_monthly_usage_stats if start is None else user_usage.get_monthly_usage_stats_since
    args = ('u', NOW) if start is None else ('u', NOW, start)
    legacy = reader(*args)
    legacy_reads = store.reads
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"usage_month_total":100}')
    store.reads = 0
    assert reader(*args) == legacy
    assert store.reads == 1
    if start is None or start.month == 9 or start.day == 1 and start.month == 10:
        assert legacy_reads == 744
    elif start.month == 10:
        assert legacy_reads == 9 * 24


def test_disabled_or_bad_epoch_never_reads_projection(monkeypatch):
    client = Mock()
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{}')
    assert totals.read_monthly_totals('u', NOW, firestore_client=client) is None
    client.collection.assert_not_called()
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"usage_month_total":100}')
    monkeypatch.setenv('FSR_USAGE_MONTH_TOTAL_EPOCH', '')
    assert totals.read_monthly_totals('u', NOW, firestore_client=client) is None
    client.collection.assert_not_called()


def test_hour_writer_adds_one_atomic_write_and_three_authority_reads(monkeypatch):
    store = seeded_month()
    monkeypatch.setattr(user_usage, 'resolve_usage_plan_id', lambda *a, **k: 'free')
    before = store.docs['users/u/monthly_usage_totals/2026-10']['totals'].copy()
    user_usage.update_hourly_usage(
        'u', NOW, {'transcription_seconds': 30, 'speech_seconds': 20}, firestore_client=store
    )
    assert store.reads == 3 and store.writes == 2
    row = store.docs['users/u/monthly_usage_totals/2026-10']
    assert row['totals']['transcription_seconds'] == before['transcription_seconds'] + 30
    assert row['totals']['speech_seconds'] == before['speech_seconds'] + 20
    assert row['ready'] is True
    # No plan/entitlement branching in the total: Free source accounting matches too.
    assert store.docs['users/u/hourly_usage/2026-10-23-15']['plan_usage']['free']['transcription_seconds'] == 30


def test_reader_origins_are_static_and_restore_callers_context(monkeypatch):
    store = seeded_month()
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"usage_month_total":100}')
    seen = []
    original = store.collection('users').document('u').__class__.get

    def capture(ref, *args, **kwargs):
        seen.append(current_read_origin())
        return original(ref, *args, **kwargs)

    monkeypatch.setattr(store.collection('users').document('u').__class__, 'get', capture)
    assert totals.read_monthly_totals('u', NOW, firestore_client=store)
    assert seen == ['job:usage_month_total_read']
    assert current_read_origin() == 'unset'


def test_unavailable_projection_uses_original_authoritative_query(monkeypatch):
    store = seeded_month()
    monkeypatch.setattr(user_usage, 'db', store)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"usage_month_total":100}')
    monkeypatch.setattr(totals, '_rebuild', Mock(side_effect=RuntimeError('offline')))
    store.docs['users/u/monthly_usage_totals/2026-10']['ready'] = False
    assert user_usage.get_monthly_usage_stats('u', NOW)['transcription_seconds'] == sum(range(744))
    assert store.reads == 745


def test_databases_cannot_share_totals(monkeypatch):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"usage_month_total":100}')
    first, second = seeded_month(), seeded_month()
    second.docs['users/u/monthly_usage_totals/2026-10']['totals']['speech_seconds'] = 123
    assert totals.read_monthly_totals('u', NOW, firestore_client=second)['speech_seconds'] == 123
    assert totals.read_monthly_totals('u', NOW, firestore_client=first)['speech_seconds'] != 123


@pytest.mark.parametrize('plan', [PlanType.basic, PlanType.plus])
@pytest.mark.parametrize('used', [9, 1_000_000])
def test_free_and_paid_allowance_remain_identical_through_real_resolver(monkeypatch, plan, used):
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    stats = {key: used if key == 'transcription_seconds' else 0 for key in totals.FIELDS}
    store = Store(
        {
            'users/u/hourly_usage/2026-10-23-15': dict(id='2026-10-23-15', year=2026, month=10, **stats),
            'users/u/monthly_usage_totals/2026-10': {
                'schema_version': 1,
                'epoch': 'v1',
                'ready': True,
                'totals': stats,
                'days': {'23': stats},
            },
        }
    )
    monkeypatch.setattr(user_usage, 'db', store)
    monkeypatch.setattr(subscription, 'datetime', Clock)
    monkeypatch.setenv('SUBSCRIPTION_LAUNCH_DATE', '2026-10-01')
    monkeypatch.setattr(subscription, 'is_marketplace_reviewer', lambda uid: False)
    monkeypatch.setattr(subscription.cloud_admission_grace, 'read_funding', lambda *a, **k: (None, None))
    monkeypatch.setattr(subscription.credits, 'read_credit', lambda *a, **k: None)
    member = Subscription(plan=plan, status=SubscriptionStatus.active)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{}')
    before = subscription.resolve_transcription_allowance('u', subscription=member, byok_active=False)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"usage_month_total":100}')
    after = subscription.resolve_transcription_allowance('u', subscription=member, byok_active=False)
    assert after.as_dict() == before.as_dict()
    assert after.reason in {'plan_within_allowance', 'plan_allowance_exhausted'}
    reads = store.reads
    probe = subscription.resolve_transcription_allowance(
        'u', subscription=member, byok_active=False, ready_usage_only=True
    )
    assert probe == after
    assert store.reads == reads + int(plan != PlanType.basic)


def test_intake_meter_miss_never_rebuilds_or_scans(monkeypatch):
    store = seeded_month()
    store.docs['users/u/monthly_usage_totals/2026-10']['ready'] = False
    monkeypatch.setattr(user_usage, 'db', store)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"usage_month_total":100}')
    rebuild = Mock(side_effect=AssertionError('non-spend probe cannot rebuild'))
    monkeypatch.setattr(totals, '_rebuild', rebuild)

    assert user_usage.get_ready_monthly_usage_stats_since('u', NOW, NOW.replace(day=1)) is None
    assert store.reads == 1 and store.writes == 0
    rebuild.assert_not_called()


@pytest.mark.parametrize('once', [False, True])
@pytest.mark.parametrize('authority', ['missing_root', 'pending', 'completed', 'destructive_gate'])
def test_record_usage_refusal_is_nonfatal_and_emits_bounded_counter(monkeypatch, caplog, once, authority):
    from database import legal_holds
    from utils import analytics
    from utils.metrics import OMI_FALLBACK_TOTAL

    store = Store({'users/u': {'synthetic': True}})
    if authority == 'missing_root':
        del store.docs['users/u']
    elif authority == 'destructive_gate':
        store.docs['legal_hold_deletion_gates/u'] = {
            'schema_version': legal_holds.LEGAL_HOLD_DELETION_GATE_SCHEMA_VERSION,
            'uid': 'u',
            'kind': 'explicit_memory_deletion',
            'token': 'test-gate',
            'state': 'running',
            'started_at': datetime.now(timezone.utc),
        }
    else:
        store.docs['account_deletions/u'] = {'wipe_status': authority}
    monkeypatch.setattr(user_usage, 'db', store)
    monkeypatch.setattr(user_usage, 'resolve_usage_plan_id', lambda *a, **k: 'free')
    reason = 'usage_root_missing' if authority == 'missing_root' else 'usage_fence_blocked'
    counter = OMI_FALLBACK_TOTAL.labels(
        component='usage_publication', from_mode='publish', to_mode='skip', reason=reason, outcome='degraded'
    )
    before_count, before_writes = counter._value.get(), store.writes
    before_docs = dict(store.docs)

    analytics.record_usage('u', speech_seconds=5, transcription_seconds=5, idempotency_key='capture' if once else None)

    assert store.writes == before_writes
    assert store.docs == before_docs  # no hourly/monthly doc or committed usage receipt
    assert counter._value.get() == before_count + 1
    event = next(
        record.getMessage() for record in caplog.records if 'component=usage_publication' in record.getMessage()
    )
    assert event == (
        'omi_fallback_event component=usage_publication from=publish to=skip ' f'reason={reason} outcome=degraded'
    )


@pytest.mark.parametrize('once', [False, True])
def test_record_usage_does_not_swallow_unrelated_write_errors(monkeypatch, once):
    from utils import analytics

    writer = 'update_hourly_usage_once' if once else 'update_hourly_usage'
    monkeypatch.setattr(user_usage, writer, Mock(side_effect=RuntimeError('synthetic write failure')))
    with pytest.raises(RuntimeError, match='synthetic write failure'):
        analytics.record_usage('u', speech_seconds=5, idempotency_key='capture' if once else None)


def test_ready_doc_under_another_epoch_is_a_missing_baseline_not_corruption(monkeypatch):
    """SCA-1750: a v1-ready doc read by a c2fs host must re-prove, not report unavailable."""
    doc = seeded_month().docs['users/u/monthly_usage_totals/2026-10']
    monkeypatch.setenv('FSR_USAGE_MONTH_TOTAL_EPOCH', 'v1')
    assert totals.verified_transcription_seconds(doc, NOW) == doc['totals']['transcription_seconds']
    monkeypatch.setenv('FSR_USAGE_MONTH_TOTAL_EPOCH', 'c2fs_20261026_r1')
    with pytest.raises(totals.UsageBaselineNotReady):
        totals.verified_transcription_seconds(doc, NOW)
    corrupt = {**doc, 'totals': {**doc['totals'], 'transcription_seconds': float('nan')}}
    with pytest.raises(ValueError) as raised:
        totals.verified_transcription_seconds(corrupt, NOW)
    assert not isinstance(raised.value, totals.UsageBaselineNotReady)
    monkeypatch.setenv('FSR_USAGE_MONTH_TOTAL_EPOCH', '')
    with pytest.raises(ValueError) as raised:
        totals.verified_transcription_seconds(doc, NOW)
    assert not isinstance(raised.value, totals.UsageBaselineNotReady)


def _funded_reader(monkeypatch, store):
    from database import funded_usage_session

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    monkeypatch.setattr(funded_usage_session, 'datetime', Clock)
    monkeypatch.setenv('FSR_USAGE_MONTH_TOTAL_EPOCH', 'qualified_test')
    store.docs['users/u/monthly_usage_totals/2026-10']['epoch'] = 'qualified_test'
    return funded_usage_session.LegacyUsageSession()


@pytest.mark.parametrize('launch', [NOW.replace(month=9), NOW.replace(day=17)])
def test_funded_one_read_after_opt_in_and_fresh_hourly_rollback(monkeypatch, launch):
    store = seeded_month()
    reader = _funded_reader(monkeypatch, store)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"usage_month_total":100}')
    hourly = reader.read('u', launch, firestore_client=store)
    assert store.reads == (744 if launch.month == 9 else 360)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"usage_month_total":100,"funded_usage_month_total":100}')
    store.reads = 0
    assert reader.read('u', launch, firestore_client=store) == hourly
    assert store.reads == 1
    # A closed-hour edit must be visible immediately when the reader is killed.
    store.docs['users/u/hourly_usage/2026-10-18-10']['speech_seconds'] += 41
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"funded_usage_month_total":100}')
    assert reader.read('u', launch, firestore_client=store)['speech_seconds'] == hourly['speech_seconds'] + 41
    assert store.writes == 0


@pytest.mark.parametrize('reason', ['absent', 'unready', 'epoch', 'negative', 'partial', 'inconsistent'])
def test_unverified_funded_month_never_seeds_or_authorizes_zero(monkeypatch, reason):
    store = seeded_month()
    reader = _funded_reader(monkeypatch, store)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"usage_month_total":100,"funded_usage_month_total":100}')
    path = 'users/u/monthly_usage_totals/2026-10'
    data = store.docs[path]
    if reason == 'absent':
        del store.docs[path]
    elif reason == 'unready':
        data['ready'] = False
    elif reason == 'epoch':
        data['epoch'] = 'stale'
    elif reason == 'negative':
        data['days']['02']['speech_seconds'] = -1
    elif reason == 'partial':
        del data['totals']['transcription_seconds']
    else:
        data['totals']['transcription_seconds'] += 50
    assert reader.read('u', NOW.replace(month=9), firestore_client=store)['transcription_seconds'] == sum(range(744))
    assert store.reads == 745 and store.writes == 0


@pytest.mark.parametrize('path', ['funded_cold', 'stats_since_fallback'])
@pytest.mark.parametrize('outcome', ['match', 'mismatch', 'skipped', 'error'])
def test_hourly_authority_shadows_at_candidate_snapshot(monkeypatch, path, outcome):
    from database import firestore_snapshot_query, monthly_usage_observation
    from services.monthly_usage_shadow import install_month_shadow
    from tests.unit.fixtures.shadow_usage_firestore import Doc
    from utils import executors, read_cache_shadow

    store = seeded_month()
    reader = _funded_reader(monkeypatch, store)
    monkeypatch.setattr(user_usage, 'db', store)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{}')
    monkeypatch.setenv('OMI_USAGE_MONTH_TOTAL_SHADOW_ENABLED', 'true')
    monkeypatch.setenv('OMI_USAGE_MONTH_TOTAL_SHADOW_RATE', '1')
    monkeypatch.setattr(monthly_usage_observation, '_observer', None)
    pending, metric = [], Mock()
    monkeypatch.setattr(executors, 'submit_with_context', lambda pool, fn: pending.append(fn))
    monkeypatch.setattr(read_cache_shadow, 'MONTH_SHADOW', metric)
    original = Doc.get

    def snapshot(ref, **kwargs):
        if outcome == 'error':
            raise RuntimeError('unavailable')
        doc = original(ref, **kwargs)
        doc.read_time = NOW
        return doc

    monkeypatch.setattr(Doc, 'get', snapshot)
    stream = Mock(side_effect=lambda query, at, **kw: query.stream())
    monkeypatch.setattr(firestore_snapshot_query, 'stream_at_read_time', stream)
    install_month_shadow()
    data = store.docs['users/u/monthly_usage_totals/2026-10']
    if outcome == 'mismatch':
        data['days']['23']['transcription_seconds'] += 10000
        data['totals']['transcription_seconds'] += 10000
    elif outcome == 'skipped':
        data['ready'] = False
    if path == 'funded_cold':
        result = reader.read('u', NOW, firestore_client=store)
    else:
        result = user_usage.get_monthly_usage_stats_since('u', NOW, NOW)
    assert result['transcription_seconds'] == sum(range(22 * 24, 744))
    assert store.reads == 216 and len(pending) == 1
    pending.pop()()
    assert metric.labels.call_args.kwargs['path'] == path
    assert metric.labels.call_args.kwargs['outcome'] == outcome
    if outcome in ('match', 'mismatch'):
        assert stream.call_args.args[1] == NOW
        assert store.reads == 216 * 2 + 1
    else:
        stream.assert_not_called()
    assert store.writes == 0

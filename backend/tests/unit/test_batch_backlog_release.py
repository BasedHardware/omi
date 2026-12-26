"""Synthetic transactional meter and small multi-owner simulator regression."""

from copy import deepcopy
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import Aborted, ServiceUnavailable

from testing.pipeline_sim.store import CustomerData, SimStore
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, MemoryTransaction
from utils.batch_pipeline import backlog_release as gate
from utils.batch_pipeline.merge import OrderedMerge
from utils.batch_pipeline.scheduler import owner_key

NOW = 1_000_000.0  # Capture 1000 is then older than the historical age.
METER = 'BATCH_PIPELINE_BACKLOG_RELEASE_METER_ENABLED'
RELEASE = 'BATCH_PIPELINE_PROVIDER_BACKLOG_RELEASE_ENABLED'
HELD_CLOCK = {'capture_time_trust': 'untrusted', 'fresh_capture': False}  # Releasable at any age.


@pytest.fixture(autouse=True)
def plan_client(monkeypatch):
    for name in (METER, RELEASE):
        monkeypatch.delenv(name, raising=False)
    gate.paid_owner.cache_clear()
    client = Mock()
    monkeypatch.setattr(gate, 'get_data_plane_firestore_client', lambda: client)
    read = client.collection.return_value.document.return_value.get
    read.return_value.to_dict.return_value = {'subscription': {'plan': 'plus', 'current_period_end': 4_000_000_000}}
    yield client
    gate.paid_owner.cache_clear()


def put(store, table, key, row):
    store.run(lambda tx: tx.put(table, key, row))


def ready(store, name, *, owner='synthetic', fresh=False, capture=1000):
    row = dict(
        segment_id=name,
        owner_id=owner,
        owner_key=owner_key(owner),
        capture_at=capture,
        duration_seconds=10,
        protocol_version=1,
        merge_pending=True,
        state='result_ready',
        ready_at=NOW,
        fresh_capture=fresh,
        stt_route={'stt_route': 'provider'},
        result={},
    )
    put(store, 'jobs', name, row)


def opened(store, now=NOW):
    row = dict(state='open', rate_per_hour=2, reach_seconds=0, window=int(now // 3600), tokens_used=0, updated_at=now)
    put(store, 'backlog_release', 'gate', row)


def merge(store, now=NOW, owner='synthetic', depth=0):
    return OrderedMerge(store, catch_up_depth=depth).commit_next(owner, now)


def tokens(store):
    return store.run(lambda tx: tx.get('backlog_release', 'gate')).get('tokens_used', 0)


def test_rate_fresh_is_free_and_rollover(monkeypatch):
    store = MemoryStore()
    for name in ('a', 'b', 'c'):
        ready(store, name)
    opened(store)
    for name in ('a', 'b'):
        assert merge(store)['segment_id'] == name
        assert store.rows['results', name]['backlog_release'] is True
    refused = Mock()
    monkeypatch.setattr(gate, 'REFUSED', refused)
    assert merge(store) is None and tokens(store) == 2
    refused.labels.assert_called_with('rate')
    ready(store, 'f', fresh=True, capture=NOW - 100)
    get = MemoryTransaction.get

    def no_gate(tx, table, key):
        assert table != 'backlog_release'
        return get(tx, table, key)

    with monkeypatch.context() as patch:
        patch.setattr(MemoryTransaction, 'get', no_gate)
        assert 'backlog_release' not in merge(store)
    assert tokens(store) == 2
    rollover = (int(NOW // 3600) + 1) * 3600.0
    row = store.rows['backlog_release', 'gate']
    put(store, 'backlog_release', 'gate', {**row, 'updated_at': rollover})
    assert merge(store, rollover)['segment_id'] == 'c' and tokens(store) == 1


@pytest.mark.parametrize(
    'fields,reason',
    [
        (None, 'missing'),
        ({'updated_at': NOW - 181}, 'stale'),
        ({'updated_at': NOW - 180}, 'stale'),
        ({'state': 'closed'}, 'closed'),
        ({'rate_per_hour': 0}, 'rate'),
        ({'reach_seconds': 100}, 'reach'),
        ({'rate_per_hour': '2'}, 'closed'),
        ({'rate_per_hour': True}, 'closed'),
        ({'tokens_used': -1}, 'closed'),
        ({'window': -1}, 'closed'),
        ({'reach_seconds': -1}, 'closed'),
        ({'state': 'OPEN'}, 'closed'),
        ({'updated_at': str(NOW)}, 'closed'),
        ({'updated_at': float('nan')}, 'closed'),
        ({'updated_at': -1.0, 'window': 0}, 'closed'),
        ({'note': 'unknown field'}, 'closed'),
    ],
)
def test_refusals_and_deploy_safety(fields, reason, monkeypatch):
    store = MemoryStore()
    ready(store, 'a')
    if fields is not None:
        opened(store)
        store.rows['backlog_release', 'gate'].update(fields)
    before = deepcopy(store.rows)
    refused = Mock()
    monkeypatch.setattr(gate, 'REFUSED', refused)
    assert merge(store) is None and store.rows == before
    refused.labels.assert_called_with(reason)
    assert not any(table == 'merge_holds' for table, _ in store.rows)


@pytest.mark.parametrize('missing', gate.FIELDS)
def test_incomplete_gate_cannot_reset_the_budget(missing, monkeypatch):
    store = MemoryStore()
    ready(store, 'a')
    opened(store)
    store.rows['backlog_release', 'gate']['tokens_used'] = 2  # The hour is spent.
    del store.rows['backlog_release', 'gate'][missing]
    before = deepcopy(store.rows)
    refused = Mock()
    monkeypatch.setattr(gate, 'REFUSED', refused)
    assert merge(store) is None and store.rows == before
    refused.labels.assert_called_with('closed')


def test_only_the_heartbeat_rolls_the_budget_hour(monkeypatch):
    """A committer whose clock crosses the hour early, or late, cannot reset the count."""
    store = MemoryStore()
    for name in ('a', 'b', 'c'):
        ready(store, name)
    opened(store)
    later = (int(NOW // 3600) + 1) * 3600.0
    row = store.rows['backlog_release', 'gate']
    put(store, 'backlog_release', 'gate', {**row, 'tokens_used': 2, 'updated_at': later - 1})
    refused = Mock()
    monkeypatch.setattr(gate, 'REFUSED', refused)
    assert merge(store, later - 1) is None and merge(store, later + 5) is None  # A fast clock opens nothing.
    refused.labels.assert_called_with('rate')
    rolled = {**store.rows['backlog_release', 'gate'], 'updated_at': later}
    put(store, 'backlog_release', 'gate', rolled)
    assert merge(store, later - 1) is None  # A clock behind the heartbeat is refused.
    refused.labels.assert_called_with('stale')
    assert merge(store, later)['segment_id'] == 'a' and merge(store, later + 5)['segment_id'] == 'b'
    assert store.rows['backlog_release', 'gate'] == {**rolled, 'window': int(later // 3600), 'tokens_used': 2}
    assert merge(store, later + 5) is None
    refused.labels.assert_called_with('rate')


def test_gate_age_is_judged_when_it_is_read_not_when_the_drain_began(monkeypatch):
    """A heartbeat 179 s old at drain start is stale once two seconds pass before the gate read, on every attempt."""
    store = MemoryStore()
    ready(store, 'a')
    opened(store, NOW - 179)
    ticks = iter([0.0] + [2.0] * 50)
    clock = Mock(monotonic=lambda: next(ticks), time=lambda: NOW)
    refused = Mock()
    monkeypatch.setattr(gate, 'REFUSED', refused)
    worker = OrderedMerge(store, catch_up_depth=0)
    with monkeypatch.context() as patch:
        patch.setattr('utils.batch_pipeline.merge.time', clock)
        assert worker.commit_next('synthetic', NOW) is None
    refused.labels.assert_called_with('stale')
    assert merge(store)['segment_id'] == 'a'  # With no delay the same gate is still young enough.


@pytest.mark.parametrize('reason', ['stale', 'reach'])
@pytest.mark.parametrize('retry', [False, True])
def test_gate_read_latency_counts_toward_expiry_on_every_attempt(reason, retry, monkeypatch):
    customer = CustomerData()
    customer.add_user('synthetic')
    store = SimStore(customer)
    ready(store, 'a', capture=NOW - 109)  # Capture ended 99 s ago.
    put(store, 'jobs', 'a', {**store.rows['jobs', 'a'], **HELD_CLOCK})
    opened(store, NOW - 179 if reason == 'stale' else NOW)
    if reason == 'reach':
        row = store.rows['backlog_release', 'gate']
        put(store, 'backlog_release', 'gate', {**row, 'reach_seconds': 100})
    before = deepcopy(store.rows)
    elapsed, reads = [0.0], []
    run = store.run
    refused = Mock()
    monkeypatch.setattr(gate, 'REFUSED', refused)

    def delayed_run(body):
        def attempt(tx):
            get = tx.get

            def delayed_get(table, key):
                row = get(table, key)
                if (table, key) == ('backlog_release', 'gate'):
                    reads.append(True)
                    elapsed[0] += 0 if retry and len(reads) == 1 else 5
                return row

            tx.get = delayed_get
            result = body(tx)
            if retry and len(reads) == 1:
                assert result is not None  # First attempt was eligible, but its writes must abort.
                raise Aborted('retry after an eligible gate read')
            return result

        try:
            return run(attempt)
        except Aborted:
            return run(attempt)

    clock = Mock(monotonic=lambda: elapsed[0], time=lambda: NOW)
    with monkeypatch.context() as patch:
        patch.setattr('utils.batch_pipeline.merge.time', clock)
        patch.setattr(store, 'run', delayed_run)
        assert merge(store) is None
    refused.labels.assert_called_with(reason)
    assert len(reads) == (2 if retry else 1)
    assert store.rows == before  # No token, heartbeat, result, job or owner mutation.
    ready(store, 'fresh', fresh=True, capture=NOW)
    monkeypatch.setattr(gate, 'read', Mock(side_effect=AssertionError('fresh must not touch gate')))
    assert merge(store)['segment_id'] == 'fresh'


def test_window_ahead_of_the_heartbeat_is_closed(monkeypatch):
    store = MemoryStore()
    ready(store, 'a')
    opened(store)
    store.rows['backlog_release', 'gate']['window'] += 1
    refused = Mock()
    monkeypatch.setattr(gate, 'REFUSED', refused)
    assert merge(store) is None
    refused.labels.assert_called_with('closed')


@pytest.mark.parametrize('reach', [0, 100])
@pytest.mark.parametrize('fields', [{'duration_seconds': None}, {'duration_seconds': -1}, {'duration_seconds': '10'}])
def test_job_without_valid_times_is_refused(fields, reach, monkeypatch):
    store = MemoryStore()
    ready(store, 'a')
    for name, value in fields.items():
        if value is None:
            del store.rows['jobs', 'a'][name]
        else:
            store.rows['jobs', 'a'][name] = value
    opened(store)
    store.rows['backlog_release', 'gate']['reach_seconds'] = reach
    before = deepcopy(store.rows)
    refused = Mock()
    monkeypatch.setattr(gate, 'REFUSED', refused)
    assert merge(store) is None and store.rows == before
    refused.labels.assert_called_with('job')


@pytest.mark.parametrize('reach', [0, 100])
@pytest.mark.parametrize('capture', [None, 'x', True, float('inf')])
def test_job_without_a_capture_time_gets_no_token(capture, reach):
    # The ordered queries cannot return a row with no capture time; the gate still refuses one.
    row = dict(state='open', rate_per_hour=2, reach_seconds=reach, window=0, tokens_used=0, updated_at=NOW)
    assert (
        gate.read(
            Mock(get=Mock(return_value=row)),
            {'owner_id': 'synthetic', 'capture_at': NOW - 20, 'duration_seconds': 10, **HELD_CLOCK},
            lambda: NOW,
            'test',
            store=MemoryStore(),
        )[1]
        is None
    )
    job = {'owner_id': 'synthetic', 'duration_seconds': 10, **HELD_CLOCK}
    if capture is not None:
        job['capture_at'] = capture
    assert gate.read(Mock(get=Mock(return_value=row)), job, lambda: NOW, 'test', store=MemoryStore()) == (None, 'job')


@pytest.mark.parametrize('release,expected', [('false', False), ('true', True), (None, True)])
def test_override_and_reach(release, expected, monkeypatch):
    store = MemoryStore()
    ready(store, 'a', capture=NOW - 109)  # Capture ended 99 s ago: inside the reach.
    store.rows['jobs', 'a'].update(HELD_CLOCK)
    opened(store)
    store.rows['backlog_release', 'gate']['reach_seconds'] = 100
    if release is not None:
        monkeypatch.setenv(RELEASE, release)
    assert bool(merge(store)) is expected


@pytest.mark.parametrize('ended_ago,reason', [(100, None), (100.5, 'reach')])
def test_reach_boundary_is_inclusive(ended_ago, reason):
    row = dict(state='open', rate_per_hour=2, reach_seconds=100, window=0, tokens_used=0, updated_at=NOW)
    job = {'owner_id': 'synthetic', 'capture_at': NOW - ended_ago - 10, 'duration_seconds': 10, **HELD_CLOCK}
    assert gate.read(Mock(get=Mock(return_value=row)), job, lambda: NOW, 'test', store=MemoryStore())[1] == reason


def test_uncommittable_fresh_waits_while_backlog_uses_tokens(monkeypatch):
    store = MemoryStore()
    for name in ('a', 'f0', 'f1'):
        ready(store, name, fresh=name != 'a', capture=1000 if name == 'a' else 90000)
    store.rows['jobs', 'f0']['state'] = 'leased'
    opened(store)
    ordered = OrderedMerge(store, catch_up_depth=0, head_wait_seconds=60)
    assert ordered.commit_next('synthetic', NOW)['segment_id'] == 'a' and tokens(store) == 1
    monkeypatch.setattr(gate, 'read', Mock(side_effect=AssertionError('fresh must not touch gate')))
    assert ordered.commit_next('synthetic', NOW + 60)['segment_id'] == 'f1'


def test_depth_still_holds_without_a_marker():
    store = MemoryStore()
    ready(store, 'a')
    ready(store, 'b')
    opened(store)
    assert merge(store, depth=1)
    assert merge(store, depth=1) is None and tokens(store) == 1
    assert not any(table == 'merge_holds' for table, _ in store.rows)


@pytest.mark.parametrize('error_type', [ServiceUnavailable, Aborted])
def test_read_error_fallback_and_fresh(error_type, monkeypatch, caplog):
    store = MemoryStore()
    ready(store, 'a')
    get = MemoryTransaction.get

    def fail(tx, table, key):
        if table == 'backlog_release':
            raise error_type('synthetic failure')
        return get(tx, table, key)

    monkeypatch.setattr(MemoryTransaction, 'get', fail)
    fallback = Mock()
    monkeypatch.setattr(gate, 'record_fallback', fallback)
    if error_type is Aborted:
        with pytest.raises(Aborted):
            merge(store)
        fallback.assert_not_called()
    else:
        assert merge(store) is None
        fallback.assert_called_once()
        assert (
            'outcome=backlog_gate_unavailable source=ordered_merge exception_type=ServiceUnavailable count=1'
            in caplog.text
        )
    ready(store, 'f', fresh=True)
    assert merge(store)['segment_id'] == 'f'


@pytest.mark.parametrize('retry', [False, True])
def test_atomic_abort_and_retry(retry, monkeypatch):
    customer = CustomerData()
    customer.add_user('synthetic')
    store = SimStore(customer)
    ready(store, 'a')
    opened(store)
    run, injected = store.run, []

    def wrapped(body):
        def abort_once(tx):
            result = body(tx)
            if result and not injected:
                injected.append(True)
                raise Aborted('after computing token and buffering writes')
            return result

        try:
            return run(abort_once)
        except Aborted:
            assert tokens(original) == 0
            if not retry:
                raise
            return run(abort_once)

    original = Mock(run=run)
    monkeypatch.setattr(store, 'run', wrapped)
    if retry:
        assert merge(store)['backlog_release'] is True and tokens(original) == 1
    else:
        with pytest.raises(Aborted):
            merge(store)
        assert tokens(original) == 0 and ('results', 'a') not in store.rows


@pytest.mark.parametrize('metered', [True, False])
def test_simulated_flood_preserves_fresh_priority_and_hourly_cap(metered, monkeypatch):
    monkeypatch.setenv(METER, str(metered).lower())
    monkeypatch.setenv(RELEASE, 'true')
    customer = CustomerData()
    owners = [f'synthetic-{i}' for i in range(6)]
    for owner in owners:
        customer.add_user(owner)
    store = SimStore(customer)
    for owner in owners:
        for n in range(8):
            ready(store, f'{owner}-old-{n}', owner=owner, capture=1000 + n)
    for hour in range(2):
        now = NOW + 3600 * hour
        opened(store, now)
        released = 0
        for turn in range(2):
            for owner in owners:
                fresh = f'{owner}-fresh-{hour}-{turn}'
                ready(store, fresh, owner=owner, fresh=True, capture=now)
                first = merge(store, now, owner, depth=1)
                if not metered and first['segment_id'] != fresh:
                    released += 1
                    first = merge(store, now, owner, depth=1)
                assert first['segment_id'] == fresh and 'backlog_release' not in first
                key = owner_key(owner)
                state = store.run(lambda tx: tx.get('owners', key))
                put(store, 'owners', key, {**state, 'projection_watermark': fresh})
                backlog = merge(store, now, owner, depth=1)
                released += bool(backlog)
                state = store.run(lambda tx: tx.get('owners', key))
                put(
                    store, 'owners', key, {**state, 'projection_watermark': backlog['segment_id'] if backlog else fresh}
                )
        assert released == (2 if metered else 24)
        assert tokens(store) == (2 if metered else 0)


def counted(store, rate, used=0):
    """Open the gate at ``rate`` with ``used`` tokens already counted on it by an older revision."""
    opened(store)
    store.rows['backlog_release', 'gate'].update(rate_per_hour=rate, tokens_used=used)
    return gate.Gate.parse(store.rows['backlog_release', 'gate'])


def take(store, index=0):
    def release(tx):
        current = gate.Gate.parse(tx.get('backlog_release', 'gate'))
        return gate.spend(tx, current, lambda _: index)

    return store.run(release)


@pytest.mark.parametrize('rate,used', [(2, 0), (967, 0), (967, 960), (967, 967), (5000, 4990)])
def test_exhaust_exact_remainder_with_old_debits(rate, used):
    store = MemoryStore()
    counted(store, rate, used)
    for _ in range(rate - used):
        assert take(store) is None
    assert take(store) == 'rate' and tokens(store) == rate


def test_independent_prepaid_releases_do_not_touch_gate():
    store = MemoryStore()
    counted(store, 5000)
    for index in (3, 11):
        assert take(store, index) is None
    assert tokens(store) == 2 * gate.BLOCK
    before = deepcopy(store.rows['backlog_release', 'gate'])
    for index in (3, 11):
        assert take(store, index) is None
        assert store.rows['backlog_release', f'prepaid-{index:02d}']['remaining'] == gate.BLOCK - 2
    assert store.rows['backlog_release', 'gate'] == before


def test_mixed_legacy_rollback_restart_and_last_slot():
    store = MemoryStore()
    counted(store, 5000, 5000 - gate.BLOCK - 1)
    assert take(store, 3) is None
    assert tokens(store) == 4999

    # The legacy transaction accepts the last slot and sees no further capacity.
    def legacy(tx):
        row = tx.get('backlog_release', 'gate')
        current = gate.Gate.parse(row)
        if current.used() >= current.rate_per_hour:
            return False
        tx.put('backlog_release', 'gate', {**row, 'window': current.hour(), 'tokens_used': current.used() + 1})
        return True

    assert store.run(legacy) and not store.run(legacy)
    restarted = MemoryStore()
    restarted.rows.update(deepcopy(store.rows))
    assert take(restarted, 4) == 'rate'
    for _ in range(gate.BLOCK - 1):
        assert take(restarted, 3) is None
    assert take(restarted, 3) == 'rate' and not restarted.run(legacy)
    assert tokens(restarted) == 5000


def test_credit_checks_live_gate_rate_and_heartbeat_hour():
    store = MemoryStore()
    counted(store, 5000, 4995)
    assert take(store) is None
    row = store.rows['backlog_release', 'gate']
    row['state'] = 'closed'
    assert take(store) == 'closed'
    row = store.rows['backlog_release', 'gate']
    row['state'] = 'open'
    row['rate_per_hour'] = 4999
    assert take(store) == 'closed'
    row = store.rows['backlog_release', 'gate']
    row['rate_per_hour'] = 5000
    row['updated_at'] = NOW + 3600
    assert take(store) is None
    assert tokens(store) == gate.BLOCK
    assert store.rows['backlog_release', 'prepaid-00']['remaining'] == gate.BLOCK - 1


@pytest.mark.parametrize(
    'row',
    [
        {},
        {'window': int(NOW // 3600), 'tokens_used': -1},
        {'window': int(NOW // 3600), 'tokens_used': '1'},
        {'window': int(NOW // 3600), 'tokens_used': True},
        {'window': int(NOW // 3600) + 1, 'tokens_used': 0},
        {'tokens_used': 0},
        {'window': 0, 'tokens_used': 0, 'note': 'unknown field'},
        {'window': int(NOW // 3600), 'rate': 5000, 'debited_through': 16, 'remaining': 15},
        {'window': int(NOW // 3600), 'rate': 5000, 'debited_through': 16, 'remaining': True},
        {'window': int(NOW // 3600), 'rate': 5000, 'debited_through': 16, 'remaining': 16},
    ],
)
def test_an_untrusted_count_is_closed_and_never_repaired(row):
    store = MemoryStore()
    ready(store, 'a')
    counted(store, 5000)
    put(store, 'backlog_release', 'prepaid-00', row)
    before = deepcopy(store.rows)
    assert take(store) == 'closed' and store.rows == before


def test_versioned_prepaid_block_preserves_policy_and_heartbeat(monkeypatch):
    from config.batch_pipeline_backlog_release import WriterConfig
    from database.batch_pipeline_store import FirestoreStore
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
    from utils.batch_pipeline.backlog_heartbeat import HeartbeatAuthority

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    store = FirestoreStore('batch_pipeline_dev', firestore_client=StrictFirestore())
    writer = HeartbeatAuthority(store, clock=lambda: NOW, config=lambda: WriterConfig(True, 'open', 5000, 0, 'all'))
    assert writer.tick()
    original = store.run(lambda tx: tx.get('backlog_release', 'gate'))
    assert take(store, 2) is None
    assert writer.tick()
    assert store.run(lambda tx: tx.get('backlog_release', 'gate')) == {**original, 'tokens_used': gate.BLOCK}
    assert take(store, 2) is None
    assert tokens(store) == gate.BLOCK
    assert store.run(lambda tx: tx.get('backlog_release', 'prepaid-02'))['remaining'] == gate.BLOCK - 2


def test_failed_refill_never_creates_credit_or_charges_gate(monkeypatch):
    customer = CustomerData()
    customer.add_user('synthetic')
    store = SimStore(customer)
    ready(store, 'a')
    opened(store)
    put(
        store,
        'backlog_release',
        'gate',
        {**store.run(lambda tx: tx.get('backlog_release', 'gate')), 'rate_per_hour': 5000},
    )
    run = store.run

    def abort(body):
        def fail_after_release(tx):
            result = body(tx)
            if result and isinstance(result, dict) and result.get('backlog_release'):
                raise Aborted('synthetic conflict at commit')
            return result

        return run(fail_after_release)

    with monkeypatch.context() as patch:
        patch.setattr(store, 'run', abort)
        with pytest.raises(Aborted):
            merge(store)
    assert tokens(store) == 0
    assert ('results', 'a') not in store.rows
    assert not any(('backlog_release', key) in store.rows for key in gate.TOKEN_KEYS)
    assert merge(store)['backlog_release'] is True and tokens(store) == gate.BLOCK


def test_credit_read_failure_does_not_debit_and_contention_propagates(monkeypatch):
    store = MemoryStore()
    counted(store, 5000)
    before = deepcopy(store.rows)
    fallback = Mock()
    monkeypatch.setattr(gate, 'record_fallback', fallback)
    monkeypatch.setattr(MemoryTransaction, 'get_existing', Mock(side_effect=ServiceUnavailable('synthetic')))
    assert take(store) == 'error' and store.rows == before
    fallback.assert_called_once()
    monkeypatch.setattr(MemoryTransaction, 'get_existing', Mock(side_effect=Aborted('synthetic')))
    with pytest.raises(Aborted):
        take(store)
    assert store.rows == before
    fallback.assert_called_once()


def test_fresh_gpu_pressure_pauses_even_prepaid_release_until_idle(monkeypatch):
    store = MemoryStore()
    opened(store)
    row = store.rows['backlog_release', 'gate']
    row['rate_per_hour'] = 25000
    ready(store, 'old')
    ready(store, 'later', capture=1100)
    assert merge(store)['segment_id'] == 'old'
    prepaid = deepcopy(store.rows)
    count = Mock(return_value=1)
    monkeypatch.setattr(store, 'ready_for_capacity', count)
    for _ in range(12):
        assert merge(store) is None
        assert store.rows == prepaid
    assert all(c.args[0] == 0 and c.kwargs == {'cap': 1} for c in count.call_args_list)
    assert count.call_count == 12
    count.side_effect = RuntimeError('unavailable')
    assert merge(store) is None and store.rows == prepaid
    count.side_effect = None
    count.return_value = 0
    assert merge(store)['segment_id'] == 'later'
    assert store.rows['results', 'later']['backlog_release']


def test_pause_rollback_still_requires_the_operator_gate(monkeypatch):
    store = MemoryStore()
    ready(store, 'old')
    monkeypatch.setenv('BATCH_PIPELINE_BACKLOG_RELEASE_PAUSE_ON_FRESH', 'false')
    count = Mock(return_value=1)
    monkeypatch.setattr(store, 'ready_for_capacity', count)
    assert merge(store) is None
    opened(store)
    assert merge(store)['segment_id'] == 'old' and tokens(store) == 1
    count.assert_not_called()


RECENT, OLD = NOW - 3600, 1100


@pytest.mark.parametrize(
    'fields,marked',
    [
        # Held by the closed gate: queued before the release.
        (dict(capture=OLD, trust='untrusted', enqueued=NOW - 10), True),
        (dict(capture=RECENT, trust='untrusted', enqueued=NOW - 10), True),
        (dict(capture=OLD, trust=None, enqueued=NOW - 10), True),
        # A fresh one with no trusted clock keeps its summary.
        (dict(capture=RECENT, trust='untrusted', enqueued=NOW - 10, fresh=True), False),
        # A late upload queued while the backlog drains is a new recording, unless the gate had to release it.
        (dict(capture=OLD, trust='untrusted', enqueued=NOW + 1), None),
    ],
)
@pytest.mark.parametrize('metered', [True, False])
def test_only_pieces_the_closed_gate_held_are_marked(fields, marked, metered):
    store = MemoryStore()
    ready(store, 'head')
    ready(store, 'behind', fresh=fields.get('fresh', False), capture=fields['capture'])
    job = {**store.rows['jobs', 'behind'], 'enqueued_at': fields['enqueued'], 'capture_time_trust': fields['trust']}
    put(store, 'jobs', 'behind', job if metered else {**job, 'stt_route': None})
    opened(store)
    committed = [merge(store)['segment_id'], merge(store, NOW + 2)['segment_id']]
    assert sorted(committed) == ['behind', 'head']  # A fresh piece may pass the held head.
    marked = metered if marked is None else marked
    assert store.rows['results', 'behind'].get('backlog_release', False) is marked
    assert store.rows['owners', owner_key('synthetic')]['backlog_release_started_at'] in (NOW, NOW + 2)


NOT_TRANSCRIPT_ONLY = [
    dict(capture=RECENT, trust=None),
    dict(capture=RECENT, trust=None, enqueued=NOW + 1),
    dict(capture=OLD, trust='untrusted', fresh=None),
]


def recent_piece(store, fields, **extra):
    ready(store, 'recent', fresh=fields.get('fresh', False), capture=fields['capture'])
    enqueued = fields.get('enqueued', NOW - 10)
    store.rows['jobs', 'recent'].update(enqueued_at=enqueued, capture_time_trust=fields['trust'], **extra)


@pytest.mark.parametrize('fields', NOT_TRANSCRIPT_ONLY)
def test_a_piece_that_would_get_a_summary_is_not_released(fields, monkeypatch):
    store = MemoryStore()
    recent_piece(store, fields)
    opened(store)
    refused = Mock()
    monkeypatch.setattr(gate, 'REFUSED', refused)
    before = deepcopy(store.rows)
    assert merge(store) is None and store.rows == before
    refused.labels.assert_called_with('recent')


@pytest.mark.parametrize('fields', NOT_TRANSCRIPT_ONLY)
def test_an_ordinary_piece_behind_a_released_head_keeps_its_summary(fields):
    store = MemoryStore()
    ready(store, 'head')
    recent_piece(store, fields, stt_route=None)
    opened(store)
    assert [merge(store)['segment_id'], merge(store, NOW + 2)['segment_id']] == ['head', 'recent']
    assert 'backlog_release' not in store.rows['results', 'recent']


@pytest.mark.parametrize('trust', [None, 'trusted', 'untrusted'])
@pytest.mark.parametrize('fresh', [None, False])
@pytest.mark.parametrize('age', [0, 3600, 72 * 3600 - 1, 72 * 3600, 72 * 3600 + 1, 30 * 86400])
@pytest.mark.parametrize('enqueued', [None, NOW - 10, NOW + 1])
def test_nothing_unmarked_commits_through_the_gate(trust, fresh, age, enqueued, monkeypatch):
    """The gate reads its clock after the commit's ``now``, so a piece can turn 72 h old between the two."""
    capture = 1_000_000.0 - age
    now = NOW + 0.0
    store = MemoryStore()
    ready(store, 'a', fresh=fresh, capture=capture)
    store.rows['jobs', 'a'].update(capture_time_trust=trust, enqueued_at=enqueued)
    if enqueued is None:
        del store.rows['jobs', 'a']['enqueued_at']
    opened(store)
    clock = iter(range(0, 10_000, 1))
    monkeypatch.setattr('utils.batch_pipeline.merge.time', Mock(monotonic=lambda: float(next(clock)), time=lambda: now))
    entry = merge(store, now)
    if entry is None:
        assert tokens(store) == 0 and ('results', 'a') not in store.rows
    else:
        assert entry['backlog_release'] is True and tokens(store) == 1


@pytest.mark.parametrize('fields', NOT_TRANSCRIPT_ONLY)
def test_a_refused_head_does_not_block_a_newer_upload(fields):
    store = MemoryStore()
    recent_piece(store, fields)
    opened(store)
    assert merge(store) is None
    ready(store, 'upload', fresh=True, capture=NOW - 60)
    assert merge(store)['segment_id'] == 'upload'
    assert merge(store) is None and store.rows['jobs', 'recent']['merge_pending'] and tokens(store) == 0


def test_a_recent_piece_is_released_without_a_summary_once_the_age_rule_covers_it():
    store = MemoryStore()
    recent_piece(store, dict(capture=RECENT, trust=None))
    later = RECENT + 72 * 3600 + 1
    opened(store, later)
    entry = merge(store, later)
    assert entry['segment_id'] == 'recent' and entry['backlog_release'] is True


@pytest.mark.parametrize('cause', ['outage', 'renewal'])
def test_outages_and_allowance_renewals_mark_nothing(cause):
    store = MemoryStore()
    ready(store, 'a')
    job = {**store.rows['jobs', 'a'], 'stt_route': None, 'enqueued_at': NOW - 10, 'capture_time_trust': 'untrusted'}
    put(store, 'jobs', 'a', job)
    if cause == 'renewal':  # Even for an owner whose release has started.
        put(store, 'jobs', 'a', {**job, 'idle_backlog': {'period': '2026-11'}})
        owner = {'backlog_release_started_at': NOW - 5}
        put(store, 'owners', owner_key('synthetic'), owner)
    assert 'backlog_release' not in merge(store)


@pytest.mark.parametrize(
    'subscription',
    [
        {'plan': 'basic'},
        {'plan': 'free'},
        {'plan': 'plus', 'status': 'trialing', 'current_period_end': 4_000_000_000},
        {'plan': 'plus', 'trial_end': 4_000_000_000, 'current_period_end': 4_000_000_000},
        {'plan': 'unknown', 'current_period_end': 4_000_000_000},
        {'plan': 'plus'},
        {'plan': 'plus', 'current_period_end': 1},
        None,
    ],
)
def test_only_a_paid_owner_releases(monkeypatch, plan_client, subscription):
    read = plan_client.collection.return_value.document.return_value.get
    if subscription is None:
        read.side_effect = ServiceUnavailable('synthetic')
    else:
        read.return_value.to_dict.return_value = {'subscription': subscription}
    store = MemoryStore()
    ready(store, 'a')
    opened(store)
    refused = Mock()
    monkeypatch.setattr(gate, 'REFUSED', refused)
    before = deepcopy(store.rows)
    assert merge(store) is None and merge(store) is None and store.rows == before
    refused.labels.assert_called_with('unpaid')
    plan_client.collection.assert_called_once_with('users')
    plan_client.collection.return_value.document.assert_called_once_with('synthetic')
    read.assert_called_once_with(field_paths=['subscription', 'subscription_promo'])  # Cached per owner.


@pytest.mark.parametrize('fresh_stamp', [False, None])
def test_legacy_release_holds_free_backlog_but_allows_fresh_upload(monkeypatch, plan_client, fresh_stamp):
    monkeypatch.setenv(METER, 'false')
    monkeypatch.setenv(RELEASE, 'true')
    read = plan_client.collection.return_value.document.return_value.get
    read.return_value.to_dict.return_value = {'subscription': {'plan': 'basic'}}
    store = MemoryStore()
    ready(store, 'old', fresh=fresh_stamp)
    before = deepcopy(store.rows)
    assert merge(store) is None and store.rows == before
    ready(store, 'fresh', fresh=True, capture=NOW)
    assert merge(store)['segment_id'] == 'fresh'
    assert store.rows['jobs', 'old'] == before['jobs', 'old']
    assert ('results', 'old') not in store.rows
    read.assert_called_once_with(field_paths=['subscription', 'subscription_promo'])


def test_exempt_owners_stay_held_without_a_read(monkeypatch, plan_client):
    monkeypatch.setenv('MARKETPLACE_APP_REVIEWERS', 'reviewer')
    assert not any(gate.paid_owner(uid) for uid in ('', 'reviewer', 'omi-release-probe'))
    plan_client.collection.assert_not_called()


def test_live_promotion_and_cancelled_paid_period_still_release(plan_client):
    snapshot = plan_client.collection.return_value.document.return_value.get.return_value
    snapshot.to_dict.return_value = {'subscription_promo': {'plan': 'plus', 'expires_at': 4_000_000_000}}
    assert gate.paid_owner('promotion')
    snapshot.to_dict.return_value = {
        'subscription': {'plan': 'plus', 'status': 'inactive', 'current_period_end': 4_000_000_000}
    }
    assert gate.paid_owner('cancelled')


def test_a_downgrade_mid_drain_holds_the_rest(plan_client):
    store = MemoryStore()
    ready(store, 'a')
    ready(store, 'b', capture=1100)
    opened(store)
    assert merge(store)['segment_id'] == 'a'
    snapshot = plan_client.collection.return_value.document.return_value.get.return_value
    snapshot.to_dict.return_value = {'subscription': {'plan': 'basic'}}
    gate.paid_owner.cache_clear()  # The TTL elapsed.
    assert merge(store) is None
    assert ('results', 'b') not in store.rows and store.rows['results', 'a']['backlog_release'] is True

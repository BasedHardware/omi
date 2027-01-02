"""Synthetic transactional meter and small multi-owner simulator regression."""

from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import Aborted, ServiceUnavailable

from testing.pipeline_sim.store import CustomerData, SimStore
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, MemoryTransaction
from utils.batch_pipeline import backlog_release as gate, backlog_release_checks as checks
from utils.batch_pipeline.merge import OrderedMerge, _backlog_held
from utils.batch_pipeline.scheduler import owner_key

NOW = 1_000_000.0  # Capture 1000 is then older than the historical age.
METER = 'BATCH_PIPELINE_BACKLOG_RELEASE_METER_ENABLED'
RELEASE = 'BATCH_PIPELINE_PROVIDER_BACKLOG_RELEASE_ENABLED'
LONG_AGO = NOW - 90 * 86400
REACH = 30 * 86400  # The shortest a gate document may carry.


class Facts:
    """An account and pieces with nothing against them. A test sets the one fact it is about."""

    def __init__(self, **facts):
        began = datetime.fromtimestamp(LONG_AGO, timezone.utc)
        self.account = {'created_at': began, 'first_pairing_seen_at': began}
        self.is_deleting = self.on_legal_hold = False
        self.refusals, self.rows, self.first, self.markers, self.cut = {}, [], [], [], {}
        self.__dict__.update(facts)

    def user(self, uid):
        return self.account

    def deleting(self, uid):
        return self.is_deleting

    def legal_hold(self, uid):
        return self.on_legal_hold

    def account_created(self, uid):
        raise AssertionError('the account row carries its creation time')

    def input_refusal(self, uri):
        return self.refusals.get(uri)

    def recordings(self, uid, start, end, limit):
        return self.rows[:limit]

    def first_recordings(self, uid, limit):
        return self.first[:limit]

    def deletions(self, uid, limit):
        return self.markers[:limit]

    def deleted_time(self, job):
        return self.cut.get(job['segment_id'])


@pytest.fixture(autouse=True)
def facts(monkeypatch):
    monkeypatch.setattr(checks, 'LiveFacts', Facts)
    monkeypatch.setattr(checks, 'DELETION_MARKERS_SINCE', 0.0)  # The test pieces are from 1970.
    monkeypatch.setattr(gate, 'HINT_SECONDS', 0)  # Each call reads the gate the test has just set.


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
        priority=1,
        merge_pending=True,
        state='result_ready',
        ready_at=NOW,
        fresh_capture=fresh,
        stt_route={'stt_route': 'provider'},
        result={},
        enqueued_at=LONG_AGO,
        audio_uri=f'gs://synthetic/owners/audio/{name}.enc#1',
        # One device each, so that two test pieces of the same minutes are not one recording twice.
        projection_binding={'client_device_id': name, 'private_cloud_sync_enabled': True},
    )
    put(store, 'jobs', name, row)
    exclude(store)


def opened(store, now=NOW, owners=('synthetic',)):
    row = dict(state='open', rate_per_hour=2, reach_seconds=0, window=int(now // 3600), tokens_used=0, updated_at=now)
    listed = dict(
        schema_version=gate.OPEN_VERSION, mode='allowlist_only', owner_keys=[owner_key(owner) for owner in owners]
    )
    put(store, 'backlog_release', 'gate', {**row, **listed})


def exclude(store, now=NOW, owners=(), pieces=()):
    row = dict(schema_version=1, owner_keys=list(owners), piece_keys=list(pieces), updated_at=now)
    put(store, 'backlog_release', checks.EXCLUSIONS, row)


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
        # An open gate in the shape of the closed one is an older heartbeat's: no committer here trusts it.
        ({'schema_version': gate.CLOSED_VERSION}, 'closed'),
    ],
)
def test_refusals_and_deploy_safety(fields, reason, monkeypatch):
    store = MemoryStore()
    ready(store, 'a', capture=NOW - REACH - 11)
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


@pytest.mark.parametrize('retry', [False, True])
def test_gate_read_latency_counts_toward_expiry_on_every_attempt(retry, monkeypatch):
    customer = CustomerData()
    customer.add_user('synthetic')
    store = SimStore(customer)
    ready(store, 'a')
    opened(store, NOW - 179)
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
    refused.labels.assert_called_with('stale')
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


LISTED = dict(
    state='open',
    rate_per_hour=2,
    window=0,
    tokens_used=0,
    updated_at=NOW,
    schema_version=gate.OPEN_VERSION,
    mode='allowlist_only',
    owner_keys=['a' * 64],
)


def test_all_mode_admits_an_unlisted_account_and_a_named_list_does_not():
    row = {**LISTED, 'reach_seconds': 0}
    unlisted = owner_key('synthetic')
    assert gate.Gate.parse(row).refusal(unlisted, NOW) == 'allowlist'
    assert gate.Gate.parse({**row, 'mode': 'all', 'owner_keys': []}).refusal(unlisted, NOW) is None


def test_meter_holds_only_nonfresh_provider_rows_even_with_legacy_release(monkeypatch):
    monkeypatch.setenv(RELEASE, 'true')
    job = {'owner_id': 'synthetic', 'stt_route': {'stt_route': 'provider'}}
    assert _backlog_held(job)
    assert _backlog_held({**job, 'fresh_capture': False})
    assert not _backlog_held({**job, 'fresh_capture': True})
    assert not _backlog_held({**job, 'stt_route': {'stt_route': 'gpu'}})

    monkeypatch.setenv(METER, 'false')
    assert not _backlog_held(job)


@pytest.mark.parametrize('release,expected', [('false', False), ('true', True), (None, True)])
def test_override_and_reach(release, expected, monkeypatch):
    store, now = MemoryStore(), 4 * NOW
    ready(store, 'a', capture=now - REACH - 9)  # Capture ended a second inside the reach.
    opened(store, now)
    exclude(store, now)
    store.rows['backlog_release', 'gate']['reach_seconds'] = REACH
    if release is not None:
        monkeypatch.setenv(RELEASE, release)
    assert bool(merge(store, now)) is expected


@pytest.mark.parametrize('ended_ago,beyond', [(REACH, False), (REACH + 0.5, True)])
def test_reach_boundary_is_inclusive(ended_ago, beyond):
    row = {**LISTED, 'reach_seconds': REACH}
    job = {'capture_at': NOW - ended_ago - 10, 'duration_seconds': 10}
    assert gate.Gate.parse(row).beyond_reach(job, NOW) is beyond
    assert gate.Gate.parse({**LISTED, 'reach_seconds': 0}).beyond_reach(job, NOW) is False  # Zero is no limit.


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
        opened(store, now, owners)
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
    writer = HeartbeatAuthority(store, clock=lambda: NOW, config=lambda: WriterConfig(True, 'open', 5000))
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


@pytest.mark.parametrize('age_gate', ['72', '0'])
def test_every_released_piece_is_marked(monkeypatch, age_gate):
    """The mark is what keeps a released piece from a summary, tasks and a push, so no age or setting drops it."""
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', age_gate)
    store = MemoryStore()
    ready(store, 'old')
    ready(store, 'recent', capture=NOW - 3600)
    opened(store)
    assert [merge(store)['backlog_release'] for _ in range(2)] == [True, True]


@pytest.mark.parametrize('fields', [{}, {'idle_backlog': {'period': '2026-11'}}])
def test_a_piece_the_gate_did_not_release_is_not_marked(fields):
    store = MemoryStore()
    ready(store, 'a')
    store.rows['jobs', 'a'].update(stt_route=None, capture_time_trust='untrusted', **fields)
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
    read.assert_called_once_with(
        field_paths=['subscription', 'subscription_promo'], timeout=2.0, retry=None
    )  # Cached per owner.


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
    read.assert_called_once_with(field_paths=['subscription', 'subscription_promo'], timeout=2.0, retry=None)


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


def test_a_version_without_the_checks_reads_an_open_gate_as_invalid():
    """The previous version's own rule, word for word: a rollback, or one old committer, releases nothing."""
    store = MemoryStore()
    opened(store)
    row = store.rows['backlog_release', 'gate']
    assert set(row) == set(gate.FIELDS + gate.POLICY_FIELDS)
    assert type(row['schema_version']) is int and row['schema_version'] != 2
    taken = gate.Gate.parse(row).debited(1)  # A refill keeps the shape.
    assert taken['schema_version'] == gate.OPEN_VERSION and taken['tokens_used'] == 1


def test_a_spent_hour_is_refused_before_any_check_is_read(monkeypatch):
    store = MemoryStore()
    ready(store, 'a')
    opened(store)
    store.rows['backlog_release', 'gate']['tokens_used'] = 2
    monkeypatch.setattr(gate, 'pick', Mock(side_effect=AssertionError('no check once the hour is spent')))
    refused = Mock()
    monkeypatch.setattr(gate, 'REFUSED', refused)
    assert merge(store) is None
    refused.labels.assert_called_once_with('rate')


def test_a_larger_rate_still_uses_what_was_paid_in_advance():
    store = MemoryStore()
    current = counted(store, 5000, 5000)
    assert current.refusal(owner_key('synthetic'), NOW) is None
    assert counted(store, 5000, 5001).refusal(owner_key('synthetic'), NOW) == 'rate'


class Hinted(MemoryStore):
    """Counts the read-only transactions."""

    namespace = 'hinted'

    def __init__(self):
        super().__init__()
        self.hints = 0

    def run_read_only(self, body, *, deadline=None):
        self.hints += 1
        return body(MemoryTransaction(deepcopy(self.rows)))


def test_one_shared_read_a_minute_answers_for_every_account_that_is_not_listed(monkeypatch):
    monkeypatch.setattr(gate, 'HINT_SECONDS', 60)
    monkeypatch.setattr(gate, '_hints', {})
    refused = Mock()
    monkeypatch.setattr(gate, 'REFUSED', refused)
    store = Hinted()
    ready(store, 'a')
    ready(store, 'b', owner='other')
    opened(store)
    live = Mock(side_effect=gate.read)
    monkeypatch.setattr(gate, 'read', live)
    assert [merge(store, owner='other') for _ in range(3)] == [None] * 3
    refused.labels.assert_called_with('allowlist')
    live.assert_not_called()
    assert merge(store)['segment_id'] == 'a' and live.call_count == 1 and store.hints == 1


@pytest.mark.parametrize(
    'fields,reason', [(None, 'missing'), ({'state': 'closed'}, 'closed'), ({'updated_at': NOW - 180}, 'stale')]
)
def test_the_shared_read_gives_the_reason_the_queue_alarm_watches(fields, reason):
    store = Hinted()
    if fields is not None:
        opened(store)
        store.rows['backlog_release', 'gate'].update(fields)
    assert gate.hint(store, owner_key('synthetic'), 'synthetic', NOW) == reason


def all_accounts(store):
    opened(store, owners=())
    store.rows['backlog_release', 'gate']['mode'] = 'all'


def test_all_mode_releases_an_unlisted_paid_account():
    store = Hinted()
    ready(store, 'a')
    all_accounts(store)
    assert merge(store)['segment_id'] == 'a' and store.rows['results', 'a']['backlog_release'] is True


@pytest.mark.parametrize('mode', ['all', 'allowlist_only'])
def test_an_unpaid_account_opens_no_release_transaction(monkeypatch, plan_client, mode):
    monkeypatch.setattr(gate, '_hints', {})
    snapshot = plan_client.collection.return_value.document.return_value.get.return_value
    snapshot.to_dict.return_value = {'subscription': {'plan': 'basic'}}
    store = Hinted()
    ready(store, 'a')
    all_accounts(store) if mode == 'all' else opened(store)
    live = Mock(side_effect=gate.read)
    monkeypatch.setattr(gate, 'read', live)
    assert merge(store) is None and gate.hint(store, owner_key('synthetic'), 'synthetic', NOW) == 'unpaid'
    live.assert_not_called()
    assert ('results', 'a') not in store.rows


class Unreadable(Hinted):
    """The gate cannot be read, and a transaction opened to release something would fail too."""

    namespace = 'unreadable'
    down = True

    def run_read_only(self, body, *, deadline=None):
        row = super().run_read_only(body, deadline=deadline)
        if self.down:
            raise ServiceUnavailable('synthetic')
        return row

    def run(self, body):
        if self.down and body.__name__ == 'commit_held':
            raise ServiceUnavailable('synthetic')
        return super().run(body)


def test_a_failed_shared_read_is_remembered_and_costs_nobody_a_transaction(monkeypatch):
    monkeypatch.setattr(gate, 'HINT_SECONDS', 60)
    store = Unreadable()
    ready(store, 'a')
    opened(store)
    assert [merge(store, owner=owner) for owner in ('synthetic', 'nobody', 'synthetic')] == [None] * 3
    assert store.hints == 1 and gate.hint(store, owner_key('synthetic'), 'synthetic', NOW) == 'error'
    store.down = False
    monkeypatch.setattr(gate, 'HINT_SECONDS', 0)  # The minute is over.
    assert merge(store)['segment_id'] == 'a'


def test_a_store_without_the_shared_read_leaves_the_decision_to_the_transaction():
    assert gate.hint(MemoryStore(), owner_key('synthetic'), 'synthetic', NOW) is None


@pytest.mark.parametrize('trust', [None, 'trusted', 'untrusted'])
@pytest.mark.parametrize('fresh', [None, False])
@pytest.mark.parametrize('age', [0, 3600, 72 * 3600 - 1, 72 * 3600, 72 * 3600 + 1, 30 * 86400])
def test_nothing_unmarked_commits_through_the_gate(trust, fresh, age):
    store = MemoryStore()
    ready(store, 'a', fresh=fresh, capture=NOW - age)
    store.rows['jobs', 'a'].update(capture_time_trust=trust, enqueued_at=NOW - age)
    opened(store)
    entry = merge(store)
    if entry is None:
        assert tokens(store) == 0 and ('results', 'a') not in store.rows
    else:
        assert entry['backlog_release'] is True and tokens(store) == 1


def test_a_refused_head_does_not_block_a_newer_upload():
    store = MemoryStore()
    ready(store, 'recent', capture=NOW - 3600)
    store.rows['jobs', 'recent']['enqueued_at'] = NOW - 10
    opened(store)
    assert merge(store) is None
    ready(store, 'upload', fresh=True, capture=NOW - 60)
    assert merge(store)['segment_id'] == 'upload'
    assert merge(store) is None and store.rows['jobs', 'recent']['merge_pending'] and tokens(store) == 0

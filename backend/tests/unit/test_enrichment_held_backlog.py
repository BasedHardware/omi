"""Experiment held_backlog_summaries: paid owners' held backlog conversations skip the 72 h age gate."""

import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from config.policy import ProjectionPolicy
from config.reliability_experiments import HELD_BACKLOG_SUMMARIES_FLAG_KEY
from database.batch_pipeline_projection import ProjectionStore
from tests.unit.test_batch_pipeline_projection import binding  # noqa: F401
from tests.unit.test_enrichment_age_gate_unpark import (  # noqa: F401
    CONVERSATION_PATH,
    KEY as UNPARK_KEY,
    NOW,
    ROW_PATH,
    UID,
    apply,
    no_writes,
    source,
)
from tests.unit.test_enrichment_route import rows, KEY  # noqa: F401
from tests.unit.test_sync_reprocess_coalesce import state  # noqa: F401
from utils.enrichment import age_gate, held_backlog, unpark

DAY = 24 * 3600


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', HELD_BACKLOG_SUMMARIES_FLAG_KEY)
    monkeypatch.setattr(held_backlog, 'paid', lambda uid, **_: True)
    monkeypatch.setattr(held_backlog, 'recording', lambda row, client: False)


@pytest.mark.parametrize(
    'entry,job,expected',
    [
        ({'late_capture': True, 'backlog_release': True}, {}, True),
        ({'late_capture': False, 'backlog_release': True}, {}, False),
        ({'late_capture': True, 'committed_at': 10 * DAY}, {'ready_at': 9 * DAY, 'fresh_capture': False}, True),
        ({'late_capture': True, 'committed_at': 10 * DAY}, {'ready_at': 9 * DAY}, True),
        ({'late_capture': True, 'committed_at': 10 * DAY}, {'ready_at': 9.5 * DAY, 'fresh_capture': False}, False),
        ({'late_capture': True, 'committed_at': 10 * DAY}, {'ready_at': 1 * DAY, 'fresh_capture': True}, False),
        ({'late_capture': True, 'committed_at': 10 * DAY}, {'fresh_capture': False}, False),
        ({'committed_at': 10 * DAY}, {'ready_at': 1 * DAY, 'fresh_capture': False}, False),
    ],
)
def test_held_is_a_gate_token_or_a_day_ready_behind_the_merge_head(entry, job, expected):
    assert held_backlog.held(entry, job) is expected


def test_only_created_conversations_are_marked_never_appends():
    assert held_backlog.created_by({'conversation_id': 'c', 'created': True}, 'c')
    assert not held_backlog.created_by({'conversation_id': 'c', 'created': False}, 'c')
    rollover = {
        'conversation_id': 'a',
        'created': False,
        'size_rollover_outputs': [
            {'conversation_id': 'a', 'created': False},
            {'conversation_id': 'b', 'created': True},
        ],
    }
    assert not held_backlog.created_by(rollover, 'a') and held_backlog.created_by(rollover, 'b')
    entry = {
        'projection_parts': {
            '0': {'conversation_id': 'x', 'created': True},
            '1': {'conversation_id': 'y', 'created': False},
            '2': rollover,
        }
    }
    assert held_backlog.created_outputs(entry) == ['x', 'b']
    assert held_backlog.created_outputs({'projection': {'conversation_id': 'z', 'created': True}}) == ['z']
    assert held_backlog.created_outputs({}) == []


def _old_marked(rows, now, **extra):
    row = rows[0][KEY]
    row.update(first_pending_at=now - 73 * 3600, **extra)
    return row


def test_marked_paid_row_is_not_parked_and_keeps_its_wake(rows, on, monkeypatch):  # noqa: F811
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '72')
    now = time.time()
    row = _old_marked(rows, now, **{held_backlog.FIELD: True})
    token = row['task_token']
    assert age_gate.park_if_expired(KEY, token, now=now) is False
    assert not age_gate.parked(rows[0][KEY]) and rows[0][KEY]['task_token'] == token


@pytest.mark.parametrize('case', ['unmarked', 'experiment_off', 'unpaid', 'v3_recording'])
def test_every_other_old_row_still_parks(rows, on, monkeypatch, case):  # noqa: F811
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '72')
    now = time.time()
    _old_marked(rows, now, **({} if case == 'unmarked' else {held_backlog.FIELD: True}))
    if case == 'experiment_off':
        monkeypatch.delenv('OMI_RELIABILITY_EXPERIMENTS')
    if case == 'unpaid':
        monkeypatch.setattr(held_backlog, 'paid', lambda uid, **_: False)
    if case == 'v3_recording':
        monkeypatch.setattr(held_backlog, 'recording', lambda row, client: True)
    assert age_gate.park_if_expired(KEY, rows[0][KEY]['task_token'], now=now)
    assert rows[0][KEY]['deferred_reason'] == age_gate.REASON


def test_created_time_branch_is_exempt_too(rows, on, monkeypatch):  # noqa: F811
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '72')
    now = time.time()
    rows[0][KEY].update(first_pending_at=now - 60, **{held_backlog.FIELD: True})
    monkeypatch.setattr(age_gate, 'conversation_created_at', lambda *_: now - 30 * DAY)
    assert age_gate.park_if_expired(KEY, rows[0][KEY]['task_token'], now=now) is False


def _subscription(plan, status='active', end=None):
    return SimpleNamespace(plan=plan, status=status, current_period_end=end)


@pytest.mark.parametrize(
    'subscription,expected',
    [
        (_subscription('unlimited_v2'), True),
        (_subscription('operator'), True),
        (_subscription('unlimited', 'inactive', NOW + 60), True),
        (_subscription('unlimited', 'inactive', NOW - 60), False),
        (_subscription('basic'), False),
        (None, False),
    ],
)
def test_paid_is_the_commercial_plan(monkeypatch, subscription, expected):
    monkeypatch.setattr(
        held_backlog.users_db, 'get_existing_user_subscription_and_fields_cached', lambda *a, **k: (subscription, {})
    )
    assert held_backlog.paid('u', now=NOW) is expected


def test_unreadable_plan_keeps_the_gate(monkeypatch):
    monkeypatch.setattr(
        held_backlog.users_db,
        'get_existing_user_subscription_and_fields_cached',
        Mock(side_effect=RuntimeError('synthetic')),
    )
    fallback = Mock()
    monkeypatch.setattr(held_backlog, 'record_fallback', fallback)
    assert held_backlog.paid('u', now=NOW) is False
    fallback.assert_called_once()


def _mark(binding, monkeypatch, *, entry, receipt):  # noqa: F811
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
    from utils.sync import reprocess

    client = StrictFirestore()
    store = ProjectionStore(Mock(client=client))
    session = Mock()
    session.job = {'priority': 0, 'ready_at': 1.0, 'fresh_capture': False}
    session.entry = entry
    session.receipt.return_value = receipt
    monkeypatch.setattr(store, 'session', lambda *a, **k: session)
    monkeypatch.setattr(store, 'run', lambda operation, **kwargs: operation(client.transaction()))
    monkeypatch.setattr(reprocess, 'owns_runtime', lambda: True)
    monkeypatch.setenv('SYNC_TASKS_QUEUE', '')
    store.mark_enrichment('segment', binding, 0, 'c', 'en', policy=ProjectionPolicy())
    return client.collection(reprocess.COLLECTION).document(reprocess.key(binding.owner_id, 'c')).get().to_dict()


RELEASED = {'late_capture': True, 'backlog_release': True}


@pytest.mark.parametrize('enabled', [False, True])
def test_projection_marks_only_a_created_held_conversation(binding, monkeypatch, enabled):  # noqa: F811
    if enabled:
        monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', HELD_BACKLOG_SUMMARIES_FLAG_KEY)
    created = {'state': 'persisted', 'conversation_id': 'c', 'created': True}
    row = _mark(binding, monkeypatch, entry=RELEASED, receipt=created)
    assert row.get(held_backlog.FIELD) is (True if enabled else None)


@pytest.mark.parametrize(
    'entry,receipt',
    [
        (RELEASED, {'state': 'persisted', 'conversation_id': 'c', 'created': False}),
        ({'late_capture': False}, {'state': 'persisted', 'conversation_id': 'c', 'created': True}),
    ],
)
def test_projection_never_marks_an_append_or_a_fresh_result(binding, monkeypatch, entry, receipt):  # noqa: F811
    monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', HELD_BACKLOG_SUMMARIES_FLAG_KEY)
    assert held_backlog.FIELD not in _mark(binding, monkeypatch, entry=entry, receipt=receipt)


@pytest.fixture
def held_source(source, on, monkeypatch):  # noqa: F811
    monkeypatch.setattr(unpark.held_backlog, 'paid', lambda uid, **_: True)
    source.rows[CONVERSATION_PATH]['created_at'] = NOW - 30 * DAY
    source.rows[ROW_PATH]['first_pending_at'] = NOW - 30 * DAY
    return source


def held_plan(client):
    return unpark.plan_unpark(client, [UNPARK_KEY], now=NOW, max_age_seconds=age_gate.max_age_seconds(), held=True)


def test_held_unpark_wakes_an_old_parked_row_with_the_marker(held_source):
    old = unpark.plan_unpark(held_source, [UNPARK_KEY], now=NOW, max_age_seconds=age_gate.max_age_seconds())
    assert unpark.summary(old)['dispositions'] == {'outside_age_window': 1}
    result = held_plan(held_source)
    report = unpark.summary(result)
    assert report['operation'] == unpark.HELD_OPERATION and report['dispositions'] == {'eligible': 1}
    assert result['plan_sha256'] != old['plan_sha256']
    assert no_writes(held_source)
    wake = Mock()
    assert apply(held_source, result, wake) == {'unparked': 1}
    persisted = held_source.rows[ROW_PATH]
    assert persisted[held_backlog.FIELD] is True and persisted['age_gate_parked'] is False
    assert persisted['first_pending_at'] == NOW - 30 * DAY
    assert wake.call_args.args[0] == persisted
    # The worker's gate sees the marker and keeps it: no re-park.
    assert age_gate.expiration_patch(persisted, held_source, now=NOW) is None


@pytest.mark.parametrize('case', ['experiment_off', 'unpaid', 'v3_recording'])
def test_held_unpark_refuses_rows_the_gate_would_park_again(held_source, monkeypatch, case):
    if case == 'experiment_off':
        monkeypatch.delenv('OMI_RELIABILITY_EXPERIMENTS')
    if case == 'unpaid':
        monkeypatch.setattr(unpark.held_backlog, 'paid', lambda uid, **_: False)
    if case == 'v3_recording':
        held_source.rows[CONVERSATION_PATH]['recording'] = True
    result = held_plan(held_source)
    assert unpark.summary(result)['dispositions'] == {case: 1}
    assert apply(held_source, result) == {case: 1}
    assert no_writes(held_source)


class _Snap:
    def __init__(self, path, data):
        self.id = path.split('/')[-1]
        self.reference = SimpleNamespace(path=path)
        self.exists = data is not None
        self._data = data

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _Query:
    def __init__(self, snaps):
        self.snaps, self.filters = snaps, []

    def where(self, *, filter):
        self.filters.append((filter.field_path, filter.op_string, filter.value))
        return self

    def order_by(self, *_a, **_k):
        return self

    def select(self, _fields):
        return self

    def limit(self, _n):
        return self

    def start_after(self, _cursor):
        return self

    def stream(self):
        return list(self.snaps)


def test_held_discovery_returns_created_held_conversations_only():
    from utils.enrichment import outbox

    results = [
        (
            'r1',
            {
                'owner_id': 'o',
                'segment_id': 's1',
                'late_capture': True,
                'backlog_release': True,
                'committed_at': 5.0,
                'projection': {'conversation_id': 'c1', 'created': True},
            },
        ),
        (
            'r2',
            {
                'owner_id': 'o',
                'segment_id': 's2',
                'late_capture': True,
                'committed_at': 10 * DAY,
                'projection': {'conversation_id': 'c2', 'created': True},
            },
        ),
        (
            'r3',
            {
                'owner_id': 'o',
                'segment_id': 's3',
                'late_capture': True,
                'committed_at': 10 * DAY,
                'projection': {'conversation_id': 'c3', 'created': True},
            },
        ),
        (
            'r4',
            {
                'owner_id': 'o',
                'segment_id': 's4',
                'late_capture': True,
                'backlog_release': True,
                'committed_at': 6.0,
                'projection': {'conversation_id': 'c1', 'created': False},
            },
        ),
        (
            'r5',
            {
                'owner_id': 'o',
                'segment_id': 's5',
                'late_capture': False,
                'backlog_release': True,
                'committed_at': 7.0,
                'projection': {'conversation_id': 'c5', 'created': True},
            },
        ),
    ]
    jobs = {'s2': {'ready_at': 1.0, 'fresh_capture': False}, 's3': {'ready_at': 10 * DAY - 60, 'fresh_capture': False}}
    query = _Query([_Snap(f'ns_results/{rid}', data) for rid, data in results])
    client = SimpleNamespace(
        collection=lambda name: query if name == 'ns_results' else SimpleNamespace(document=lambda sid: sid),
        get_all=lambda refs, field_paths: [_Snap(f'ns_jobs/{sid}', jobs.get(sid)) for sid in refs],
        document=lambda path: path,
    )
    ids, cursor = unpark.discover_held_backlog(client, namespace='ns', since=1.0, limit=8)
    assert ids == [outbox.key('o', 'c1'), outbox.key('o', 'c2')]
    assert cursor == {'committed_at': 7.0, 'path': 'ns_results/r5'}
    assert ('fresh_capture', '==', False) in query.filters and ('committed_at', '>=', 1.0) in query.filters
    with pytest.raises(ValueError):
        unpark.discover_held_backlog(client, namespace='ns', since=0, limit=8)

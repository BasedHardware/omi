"""Evidence from a background park, independent of backoff and retry clocks."""

from datetime import datetime, timedelta, timezone

import pytest

from database import conversations_v3 as store
from tests.unit.test_conversations_v3_head_set_aside import switched_on, timed, BUDGET  # noqa: F401
from tests.unit.test_conversations_v3_review import source
from tests.unit.test_conversations_v3_size_quarantine import C, LEASE, lease, owner  # noqa: F401
from utils.conversations.v3 import metrics, park_observation, service

NOW = datetime.now(timezone.utc)
SIZE = 'document_too_large'


@pytest.mark.parametrize('seconds,expected', [(7200, False), (7201, True), (604800, True), (604801, False)])
def test_finish_clock_alone(seconds, expected):
    row = source(finished_at=NOW - timedelta(seconds=seconds), v3_pending_since=NOW, _v3_revision=NOW)
    assert park_observation.recent_speech({'r': row}, NOW) is expected


@pytest.mark.parametrize(
    'patch',
    [
        {'status': 'in_progress'},
        {'finished_at': None},
        {'finished_at': NOW.replace(tzinfo=None)},
        {'deleted': True},
        {'discarded': True},
        {'v3_pending': False},
        {'claims': [{}]},
        {'deleted_spans': [{}]},
        {'transcript_segments': [{'text': ' ... '}]},
        {'_v3_unreadable': True},
        {'sync_merged_into': 'other'},
    ],
)
def test_no_witness(patch):
    row = source(**{'finished_at': NOW - timedelta(hours=3), **patch})
    assert park_observation.speech_finish({'r': row}, NOW) is None
    assert not park_observation.recent_speech({'r': row}, NOW)


def test_park_decision_follows_confirmed_background_update(lease, switched_on, monkeypatch):
    timed(lease, 'a')
    row = lease.rows[LEASE]
    assert store.record_blocked('u', 'token', SIZE)
    assert row['v3_park_rejected_kind'] == 'unknown' and row['v3_park_decision'] == 'no_attribution'
    assert store.record_blocked('u', 'token', BUDGET, head='a')
    assert row['v3_park_rejected_kind'] is None and row['v3_park_decision'] == 'immature'
    at = row['v3_park_decided_at']
    assert not store.record_blocked('u', 'stale', SIZE)
    assert store.record_blocked('u', 'token', SIZE, on_open=True)
    assert row['v3_park_decided_at'] == at and row['v3_park_decision'] == 'immature'
    monkeypatch.setenv('CONVERSATIONS_V3_LOCKED_CLOSURE_OWNERS', '*')
    assert store.record_blocked('u', 'token', BUDGET, head='a')
    assert row['v3_park_decision'] == 'locked_closure_exemption'


@pytest.mark.asyncio
@pytest.mark.parametrize('confirmed', [True, False])
async def test_count_once_even_for_several_witnesses(owner, monkeypatch, confirmed):
    owner.rows[LEASE]['v3_blocked_reason'] = None  # First pass loads the wider pending page.
    for rid in ('c', 'd'):
        start = NOW - timedelta(hours=3)
        owner.rows[C + rid] = source(
            rid, started_at=start, finished_at=start + timedelta(seconds=10), v3_pending_since=start
        )
    if not confirmed:
        monkeypatch.setattr(store, 'record_blocked', lambda *args, **kwargs: None)
    counter = metrics.RECENT_SPEECH_BLOCKED.labels(SIZE)
    before = counter._value.get()
    assert await service.reconcile('u') == 'blocked'
    assert counter._value.get() == before + int(confirmed)
    if confirmed:
        assert owner.rows[LEASE]['v3_park_rejected_kind'] == 'derived_card'


def test_kind_and_preinitialization():
    commit = ({'r': {}}, {'old': {'v3_derived': True}}, [{'id': 'new'}])
    for doc, expected in [('r', 'source'), ('new', 'derived_card'), ('old', 'derived_card'), (None, 'unknown')]:
        assert park_observation.rejected_kind(SIZE, commit, doc, None) == expected
    assert park_observation.rejected_kind(SIZE, commit, 'old', 'r') == 'indirect_dependency'
    assert park_observation.rejected_kind('request_too_large', None, None, None) == 'request_too_large'
    series = {
        sample.labels['reason'] for metric in metrics.RECENT_SPEECH_BLOCKED.collect() for sample in metric.samples
    }
    assert {
        reason for reason in service.BLOCKED if not reason.startswith(('backfill_', 'rederive_', 'remove_'))
    } <= series


@pytest.mark.asyncio
async def test_pending_speech_outside_the_loaded_page_is_not_counted(owner):
    owner.rows[C + 'c'] = source(
        'c', started_at=NOW - timedelta(hours=4), finished_at=NOW - timedelta(hours=3), v3_pending_since=NOW
    )
    counter = metrics.RECENT_SPEECH_BLOCKED.labels(SIZE)
    before = counter._value.get()
    assert await service.reconcile('u') == 'blocked'
    assert owner.passes == [(['a', 'b'], ['da'])]
    assert counter._value.get() == before


@pytest.mark.parametrize('verdict', ['overlap', 'unproven', 'alone'])
def test_mature_decisions(lease, switched_on, monkeypatch, verdict):
    timed(lease, 'a')
    row = lease.rows[LEASE]
    row[store.BLOCKED_HEAD_FIELD] = dict(id='a', reason=BUDGET, passes=5, since=NOW - timedelta(hours=2))
    monkeypatch.setattr(store, '_head_check', lambda *args, **kwargs: (verdict, None, ()))
    assert store.record_blocked('u', 'token', BUDGET, head='a')
    assert row['v3_park_decision'] == ('set_aside' if verdict == 'alone' else verdict)
    if verdict == 'alone':
        assert store.record_blocked('u', 'token', BUDGET, pulled=('a',))
        assert row['v3_park_decision'] == 'pulled_back'
        assert store.record_blocked('u', 'token', BUDGET, head='a')
        assert row['v3_park_decision'] == 'pulled_back'


@pytest.mark.parametrize('bounded', [True, False])
def test_named_quarantine_and_decision_counter(lease, monkeypatch, bounded):
    timed(lease, 'a')
    row = lease.rows[LEASE]
    assert store.record_blocked('u', 'token', SIZE, quarantine=('a',))
    if not bounded:
        monkeypatch.setenv('CONVERSATIONS_V3_BOUNDED_PENDING', 'off')
    counter = metrics.PARK_DECISIONS.labels('already_held', 'source')
    before = counter._value.get()
    assert store.record_blocked('u', 'token', SIZE, quarantine=('a',), rejected_kind='source')
    assert row['v3_park_decision'] == 'already_held'
    assert counter._value.get() == before + 1
    if not bounded:
        timed(lease, 'b', 1)
        assert store.record_blocked('u', 'token', SIZE, quarantine=('b',))
        assert row['v3_park_decision'] == 'filter_disabled'


@pytest.mark.asyncio
async def test_observation_failure_cannot_stop_a_park(owner, monkeypatch):
    def broken(*args):
        raise ValueError('unexpected shape')

    monkeypatch.setattr(park_observation, 'rejected_kind', broken)
    assert await service.reconcile('u') == 'blocked'
    assert owner.rows[LEASE]['v3_park_rejected_kind'] == 'unknown'


@pytest.mark.asyncio
@pytest.mark.parametrize('on_open,reason', [(True, SIZE), (False, 'account_deletion')])
async def test_open_and_account_deletion_never_count_speech(owner, monkeypatch, on_open, reason):
    def reject(*args, **kwargs):
        raise service.Conflict(reason)

    start = NOW - timedelta(hours=3)
    loaded = {'a': source('a', started_at=start, finished_at=start + timedelta(seconds=15))}
    monkeypatch.setattr(store, 'load', lambda *args, **kwargs: (loaded, {}, []))
    monkeypatch.setattr(service, '_commit', reject)
    monkeypatch.setattr(service, 'get_user_deletion_wipe_status', lambda *a, **kw: 'pending_deletion')
    counter = metrics.RECENT_SPEECH_BLOCKED.labels(reason)
    before = counter._value.get()
    assert await service.reconcile('u', on_open=on_open) == 'blocked'
    assert owner.rows[LEASE]['v3_blocked_count'] == 11
    assert counter._value.get() == before


@pytest.mark.parametrize(
    'park_seconds,speech_seconds,expected',
    [(7200, 10800, False), (7201, 0, True), (7201, -1, False), (7201, 604800, True), (7201, 604801, False)],
)
def test_owner_clock_boundaries(park_seconds, speech_seconds, expected):
    since = NOW - timedelta(seconds=park_seconds)
    finish = NOW - timedelta(seconds=speech_seconds)
    assert store._observe_backoff_owner({}, since, finish, NOW) is expected


@pytest.mark.asyncio
@pytest.mark.parametrize('fresh', [True, False])
async def test_owner_clock_is_independent_of_event_clock(lease, fresh):
    row = lease.rows[LEASE]
    row.update(v3_blocked_count=0 if fresh else 1, v3_blocked_since=NOW - timedelta(hours=3))
    recordings = {'r': source(finished_at=NOW - timedelta(hours=3 if fresh else 1))}
    owners = metrics.BACKOFF_OWNERS.labels(SIZE)
    events = metrics.RECENT_SPEECH_BLOCKED.labels(SIZE)
    before, old = owners._value.get(), events._value.get()
    await service._record_park(
        'u', 'token', service.Conflict(SIZE), SIZE, 1, None, recordings, on_open=False, derive=False
    )
    assert owners._value.get() == before + int(not fresh)
    assert events._value.get() == old + int(fresh)


def test_owner_sampling_is_fenced_and_shared_across_reasons(lease):
    row = lease.rows[LEASE]
    row.update(v3_blocked_count=2, v3_blocked_since=NOW - timedelta(hours=3))
    counter = metrics.BACKOFF_OWNERS.labels(SIZE)
    before = counter._value.get()
    assert not store.record_blocked('u', 'stale', SIZE, speech_finish=NOW)
    assert store.record_blocked('u', 'token', SIZE, on_open=True, speech_finish=NOW)
    assert 'v3_backoff_owner_observed_at' not in row
    assert store.record_blocked('u', 'token', SIZE, speech_finish=NOW)
    observed = row['v3_backoff_owner_observed_at']
    assert store.record_blocked('u', 'token', SIZE, speech_finish=NOW)
    assert store.record_blocked('u', 'token', BUDGET, speech_finish=NOW)
    assert row['v3_backoff_owner_observed_at'] == observed
    assert counter._value.get() == before + 1
    row['v3_backoff_owner_observed_at'] = NOW - timedelta(minutes=76)
    assert store.record_blocked('u', 'token', SIZE, speech_finish=NOW)
    assert counter._value.get() == before + 2

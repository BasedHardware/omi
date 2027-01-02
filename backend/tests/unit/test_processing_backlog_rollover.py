"""A paid owner's own tap continues across the month when recovery spends no finite allowance.

Unlimited plans: an earlier month's manual choice (including one parked by the October to
November rollover) rolls into the new month with a new token, period and cutoff. Plus keeps
the monthly tap. Nothing here creates a choice for an owner who never made one. Synthetic only.
"""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from database import processing_backlog as store
from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import funded_processing as funded, processing_backlog as backlog, processing_backlog_worker as worker

UID = 'synthetic-owner'
SUMMARY = ('users', UID, 'processing_backlog', 'current')
NOW = 1_793_500_000.0  # 2026-11-01T...Z, synthetic
UNLIMITED = {'unlimited': True, 'upgrade_releases': True}


def october(**changes):
    return {
        'state': 'processing',
        'period': '2026-10',
        'token': 'october',
        'lease': 'old-worker',
        'lease_until': 0,
        'cutoff': NOW - 86400 * 10,
        'remaining': None,
        'automatic': False,
        'reserved': {},
        'pending_upgrade': {},
        'scope_skipped': True,
        'cursor_audio': {'at': 5, 'id': 'older'},
        'cursor_text': None,
        **changes,
    }


@pytest.fixture
def summary(monkeypatch):
    monkeypatch.setattr(store.time, 'time', lambda: NOW)
    monkeypatch.setattr(store, '_request_memo', lambda: SimpleNamespace(forget_request_reads=lambda uid: None))

    def build(row):
        client = StrictFirestore({SUMMARY: row} if row is not None else {})
        monkeypatch.setattr(store, 'get_firestore_client', lambda: client)
        return client

    return build


def test_a_manual_october_choice_rolls_with_a_new_fence(summary):
    reserved = {'kind': 'audio', 'id': 'in-flight', 'units': 3, 'at': 9}
    client = summary(october(reserved=reserved))
    rolled = store.roll(UID, period='2026-11', cutoff=NOW, **UNLIMITED)
    row = client.rows[SUMMARY]
    assert rolled == row
    assert row['state'] == 'processing' and row['period'] == '2026-11' and row['rolled_from'] == '2026-10'
    assert row['token'] not in ('october', None) and row['cutoff'] == NOW and row['lease_until'] == 0
    assert row['cursor_audio'] is None and row['scope_skipped'] is False and row['remaining'] is None
    # The in-flight attempt keeps its identity; its source's claim and receipts keep the debit idempotent.
    assert row['reserved'] == reserved


@pytest.mark.parametrize(
    'row',
    [
        None,  # no choice: nothing is created
        {},
        october(state='waiting_choice'),
        october(period='2026-11'),
        october(period=None),
        october(lease_until=NOW + 60),  # a live worker still holds the old month
    ],
)
def test_only_an_unleased_earlier_manual_choice_rolls(summary, row):
    client = summary(deepcopy(row) if row is not None else None)
    before = deepcopy(client.rows)
    assert store.roll(UID, period='2026-11', cutoff=NOW, **UNLIMITED) is None
    assert client.rows == before


def test_an_upgrade_release_rolls_and_stays_throttled(summary):
    client = summary(october(automatic=True))
    rolled = store.roll(UID, period='2026-11', cutoff=NOW, **UNLIMITED)
    row = client.rows[SUMMARY]
    assert rolled == row and row['period'] == '2026-11' and row['rolled_from'] == '2026-10'
    assert row['automatic'] is True and row['cutoff'] == NOW and row['token'] != 'october'


@pytest.mark.parametrize(
    'row,unlimited,upgrade_releases',
    [
        (october(), False, True),  # a finite plan keeps the monthly tap
        (october(automatic=True), False, True),  # e.g. promoted from pending_upgrade after the caller's read
        (october(automatic=True), True, False),  # the off switch restores the tap-only rule
    ],
)
def test_the_transaction_rechecks_the_plan_before_rolling(summary, row, unlimited, upgrade_releases):
    client = summary(deepcopy(row))
    before = deepcopy(client.rows)
    assert store.roll(UID, period='2026-11', cutoff=NOW, unlimited=unlimited, upgrade_releases=upgrade_releases) is None
    assert client.rows == before


def test_a_trial_grant_still_rolls_on_a_finite_plan_and_a_tap_with_the_switch_off(summary):
    client = summary(october(automatic=True, trial_grant=True, remaining=3600.0))
    assert store.roll(UID, period='2026-11', cutoff=NOW, unlimited=False, upgrade_releases=False) is not None
    assert client.rows[SUMMARY]['remaining'] == 3600.0
    client = summary(october())
    assert store.roll(UID, period='2026-11', cutoff=NOW, unlimited=True, upgrade_releases=False) is not None


def test_the_old_months_worker_loses_its_fence_after_a_roll(summary):
    client = summary(october())
    store.roll(UID, period='2026-11', cutoff=NOW, **UNLIMITED)
    client.rows[SUMMARY].update(lease='old-worker', lease_until=NOW + 60)
    assert store.checkpoint(UID, 'october', 'old-worker', {'remaining': 0}) is False
    assert client.rows[SUMMARY]['remaining'] is None


@pytest.mark.parametrize(
    'remaining,row,rolls',
    [
        (None, october(), True),
        (100.0, october(), False),  # Plus: recovery spends its 25 h, so it keeps the monthly tap
        (0.0, october(), False),
        (None, october(automatic=True), True),  # an upgrade release on an unlimited plan spends no allowance
        (100.0, october(automatic=True), False),  # Plus keeps its monthly tap for an upgrade release too
        (None, october(state='waiting_choice'), False),
        (None, october(period='2026-11'), False),
    ],
)
def test_rolls_only_for_an_unlimited_owners_own_earlier_tap(monkeypatch, remaining, row, rolls):
    monkeypatch.setattr(funded, 'period_id', lambda: '2026-11')
    assert backlog.rolls(row, remaining) is rolls


@pytest.mark.parametrize('value', ['false', 'off', '0'])
def test_the_off_switch_keeps_an_upgrade_release_for_a_new_tap(monkeypatch, value):
    monkeypatch.setattr(funded, 'period_id', lambda: '2026-11')
    monkeypatch.setenv('BACKLOG_UPGRADE_RELEASE_ROLLS_ENABLED', value)
    assert backlog.rolls(october(automatic=True), None) is False
    assert backlog.rolls(october(), None) is True
    assert backlog.rolls(october(automatic=True, trial_grant=True), 100.0) is True


@pytest.mark.parametrize('automatic', [False, True])
@pytest.mark.parametrize('remaining,state', [(None, 'processing'), (100.0, 'waiting_choice')])
def test_snapshot_shows_a_rolling_choice_as_processing_and_plus_as_waiting(monkeypatch, remaining, state, automatic):
    monkeypatch.setattr(funded, 'enabled', lambda uid, lane=None: True)
    monkeypatch.setattr(funded, 'period_id', lambda: '2026-11')
    monkeypatch.setattr(funded, 'capacity', lambda allowance: (remaining, None if remaining is None else 1000.0))
    result = backlog.snapshot(
        UID,
        allowance=SimpleNamespace(managed=True),
        audio={'count': 4, 'seconds': 240},
        summary=october(automatic=automatic),
        paid=True,
    )
    assert result.state == state


@pytest.fixture
def visit(monkeypatch):
    """One worker visit in November over a parked October choice."""
    job = october()
    calls = []
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    monkeypatch.setattr(funded, 'period_id', lambda: '2026-11')
    monkeypatch.setattr(funded, 'allowance', lambda uid: SimpleNamespace(managed=True))
    monkeypatch.setattr(worker, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(worker.cap_hold, 'recovery_cooldown', lambda uid: True)
    monkeypatch.setattr(worker.store, 'read', lambda uid: deepcopy(job))

    def roll(uid, *, period, cutoff, unlimited, upgrade_releases):
        calls.append(('roll', period))
        assert unlimited and upgrade_releases
        job.update(period=period, token='november', cutoff=cutoff, rolled_from='2026-10')
        return deepcopy(job)

    def claim(uid, token, period):
        calls.append(('claim', token, period))
        return None  # stop after the fence is taken; the run itself is covered elsewhere

    monkeypatch.setattr(worker.store, 'roll', roll)
    monkeypatch.setattr(worker.store, 'claim', claim)

    async def immediate(pool, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(worker, 'run_blocking', immediate)
    return SimpleNamespace(job=job, calls=calls)


async def test_unlimited_october_choice_resumes_in_november_without_a_tap(visit, monkeypatch):
    monkeypatch.setattr(funded, 'capacity', lambda allowance: (None, None))
    await worker.run(UID)
    assert visit.calls == [('roll', '2026-11'), ('claim', 'november', '2026-11')]


@pytest.mark.parametrize('capacity', [(100.0, 1000.0), (0.0, 1000.0)])
async def test_plus_october_choice_stays_parked_for_a_new_tap(visit, monkeypatch, capacity):
    monkeypatch.setattr(funded, 'capacity', lambda allowance: capacity)
    monkeypatch.setattr(worker.store, 'roll', Mock(side_effect=AssertionError('rolled a finite plan')))
    assert await worker.run(UID) is None
    assert visit.calls == [] and visit.job['period'] == '2026-10'


async def test_an_unmanaged_or_unpaid_owner_never_rolls(visit, monkeypatch):
    monkeypatch.setattr(funded, 'capacity', lambda allowance: (None, None))
    monkeypatch.setattr(funded, 'allowance', lambda uid: SimpleNamespace(managed=False))
    assert await worker.run(UID) is None
    monkeypatch.setattr(funded, 'allowance', lambda uid: SimpleNamespace(managed=True))
    monkeypatch.setattr(funded, 'paid_owner', lambda uid: False)
    assert await worker.run(UID) is None
    assert visit.calls == []


async def test_a_rolled_choice_spends_under_the_new_months_consent(visit, monkeypatch):
    monkeypatch.setattr(funded, 'capacity', lambda allowance: (None, None))
    monkeypatch.setattr(worker.store, 'claim', lambda uid, token, period: 'lease')
    monkeypatch.setattr(worker.store, 'checkpoint', lambda *a: True)
    monkeypatch.setattr(worker.store, 'finish', lambda *a: False)
    monkeypatch.setattr(worker, '_selected', AsyncMock(return_value=True))
    hold = SimpleNamespace(id='held', to_dict=lambda: {'listed_at': 9, 'created_at': NOW - 3600, 'state': 'held'})
    monkeypatch.setattr(worker, '_page', lambda uid, kind, cursor: [('audio', hold)] if kind == 'audio' else [])
    monkeypatch.setattr(worker.cap_hold, 'remaining_seconds', lambda row: 60)
    grants = []

    async def process(uid, item):
        grants.append(funded._backlog_grant.get())
        return worker.AttemptOutcome.COMPLETE

    monkeypatch.setattr(worker, '_process', process)
    await worker.run(UID)
    # The new cutoff admits a hold queued after October's; consent is November's, not October's.
    assert grants == [(UID, '2026-11')]


async def test_an_unlimited_upgrade_release_resumes_in_november_still_throttled(visit, monkeypatch):
    visit.job.update(automatic=True)
    monkeypatch.setattr(funded, 'capacity', lambda allowance: (None, None))
    await worker.run(UID)
    assert visit.calls == [('roll', '2026-11'), ('claim', 'november', '2026-11')]
    assert visit.job['automatic'] is True


async def test_the_release_kill_switch_stops_an_upgrade_release_before_it_rolls(visit, monkeypatch):
    visit.job.update(automatic=True)
    monkeypatch.setenv('BACKLOG_RELEASE_ENABLED', 'false')
    monkeypatch.setattr(funded, 'capacity', lambda allowance: (None, None))
    monkeypatch.setattr(worker.store, 'roll', Mock(side_effect=AssertionError('rolled under the kill switch')))
    assert await worker.run(UID) is None
    assert visit.calls == [] and visit.job['period'] == '2026-10'


@pytest.mark.parametrize('trial_grant,source', [(False, 'conversion'), (True, 'trial')])
async def test_a_rolled_legacy_reservation_keeps_its_automatic_source(visit, monkeypatch, trial_grant, source):
    # Reserved before items carried a release source; resuming it must stay on the automatic path.
    visit.job.update(
        automatic=True, trial_grant=trial_grant, reserved={'kind': 'audio', 'id': 'held', 'units': 1, 'at': 9}
    )
    monkeypatch.setattr(funded, 'capacity', lambda allowance: (None, None))
    monkeypatch.setattr(worker.store, 'claim', lambda uid, token, period: 'lease')
    monkeypatch.setattr(worker.store, 'checkpoint', lambda *a: True)
    monkeypatch.setattr(worker.store, 'finish', lambda *a: False)
    monkeypatch.setattr(worker, '_selected', AsyncMock(return_value=True))
    monkeypatch.setattr(worker, '_page', lambda uid, kind, cursor: [])
    sources = []

    async def process(uid, item):
        sources.append(worker.backlog_release.source.get())
        return worker.AttemptOutcome.COMPLETE

    monkeypatch.setattr(worker, '_process', process)
    await worker.run(UID)
    assert sources == [source]


def test_a_roll_marks_the_month_it_carried_the_choice_into(summary):
    client = summary(october(automatic=True))
    store.roll(UID, period='2026-11', cutoff=NOW, **UNLIMITED)
    assert client.rows[SUMMARY]['rolled_into'] == '2026-11'


async def test_a_rolled_choice_stops_when_the_owner_moved_to_a_finite_plan(visit, monkeypatch):
    # Rolled into November on Unlimited, then downgraded to Plus: November consent was never given.
    visit.job.update(period='2026-11', token='november', cutoff=NOW, rolled_into='2026-11', automatic=True)
    monkeypatch.setattr(funded, 'capacity', lambda allowance: (100.0, 1000.0))
    monkeypatch.setattr(worker.store, 'claim', lambda uid, token, period: 'lease')
    monkeypatch.setattr(worker.store, 'checkpoint', lambda *a: True)
    finished = []
    monkeypatch.setattr(worker.store, 'finish', lambda *a: finished.append(a) or False)
    monkeypatch.setattr(worker, '_selected', AsyncMock(return_value=True))
    hold = SimpleNamespace(id='held', to_dict=lambda: {'listed_at': 9, 'created_at': NOW - 3600, 'state': 'held'})
    monkeypatch.setattr(worker, '_page', lambda uid, kind, cursor: [('audio', hold)] if kind == 'audio' else [])
    monkeypatch.setattr(worker.cap_hold, 'remaining_seconds', lambda row: 60)
    monkeypatch.setattr(worker.cap_hold_reservations, 'open_units', lambda *a, **kw: 0.0)
    processed = []

    async def process(uid, item):
        processed.append(item['id'])
        return worker.AttemptOutcome.COMPLETE

    monkeypatch.setattr(worker, '_process', process)
    await worker.run(UID)
    assert processed == [] and len(finished) == 1


def test_under_the_release_kill_switch_an_earlier_upgrade_release_offers_the_process_button(monkeypatch):
    monkeypatch.setenv('BACKLOG_RELEASE_ENABLED', 'false')
    monkeypatch.setattr(funded, 'enabled', lambda uid, lane=None: True)
    monkeypatch.setattr(funded, 'period_id', lambda: '2026-11')
    monkeypatch.setattr(funded, 'capacity', lambda allowance: (None, None))
    result = backlog.snapshot(
        UID,
        allowance=SimpleNamespace(managed=True),
        audio={'count': 4, 'seconds': 240},
        summary=october(automatic=True),
        paid=True,
    )
    assert result.state == 'waiting_choice'
    assert backlog.rolls(october(), None) is True  # a tap is not gated by the release kill switch


@pytest.mark.parametrize(
    'holds_in_scope',
    ['older_only', 'newer_excluded', 'all_excluded', 'carried_reservation', 'carried_excluded', 'mid_page_downgrade'],
)
async def test_a_rolled_choice_on_a_finite_plan_ends_even_after_a_scope_skip(summary, monkeypatch, holds_in_scope):
    # Real store: a newer out-of-scope hold sets scope_skipped before the older in-scope one stops the choice.
    # A carried reservation finishes once and nothing else spends; a downgrade after the pass began stops
    # at the next item.
    carried = {'kind': 'audio', 'id': 'carried', 'at': 30, 'units': 1.0, 'queued_at': NOW - 10}
    client = summary(
        october(
            period='2026-11',
            token='november',
            cutoff=NOW,
            rolled_into='2026-11',
            scope_skipped=False,
            reserved={
                'carried_reservation': carried,
                'carried_excluded': {**carried, 'id': 'excluded-carried'},
            }.get(holds_in_scope, {}),
        )
    )
    plan = {'remaining': None if holds_in_scope == 'mid_page_downgrade' else 100.0}
    monkeypatch.setattr(store, 'read', lambda uid: deepcopy(client.rows[SUMMARY]))
    monkeypatch.setattr(worker.time, 'time', lambda: NOW)
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    monkeypatch.setattr(funded, 'period_id', lambda: '2026-11')
    monkeypatch.setattr(funded, 'enabled', lambda uid, lane=None: True)
    monkeypatch.setattr(funded, 'paid_owner', lambda uid: True)
    monkeypatch.setattr(funded, 'allowance', lambda uid: SimpleNamespace(managed=True))
    monkeypatch.setattr(funded, 'capacity', lambda allowance: (plan['remaining'], 1000.0))  # Plus after the roll
    monkeypatch.setattr(worker, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(worker.cap_hold, 'recovery_cooldown', lambda uid: True)
    monkeypatch.setattr(worker.cap_hold, 'remaining_seconds', lambda row: 60)
    monkeypatch.setattr(worker.cap_hold_reservations, 'open_units', lambda *a, **kw: 0.0)

    async def immediate(pool, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(worker, 'run_blocking', immediate)

    def hold(name, listed_at):
        return SimpleNamespace(
            id=name, to_dict=lambda: {'listed_at': listed_at, 'created_at': NOW - 3600, 'state': 'held'}
        )

    holds = {
        'older_only': [('audio', hold('selected', 10))],
        'newer_excluded': [('audio', hold('excluded', 20)), ('audio', hold('selected', 10))],
        'all_excluded': [('audio', hold('excluded', 20)), ('audio', hold('excluded-2', 10))],
        'carried_reservation': [('audio', hold('selected', 10))],
        'carried_excluded': [('audio', hold('selected', 10))],
        'mid_page_downgrade': [('audio', hold('selected', 10))],
    }[holds_in_scope]

    def page(uid, kind, cursor):
        plan['remaining'] = 100.0  # the owner moves to Plus while this pass reads its page
        return holds if kind == 'audio' else []

    monkeypatch.setattr(worker, '_page', page)

    async def selected(uid, item):
        return not item['id'].startswith('excluded')

    monkeypatch.setattr(worker, '_selected', selected)

    async def release_excluded(uid, token, lease, period, item):
        updates = {'reserved': {}, 'scope_skipped': True}
        client.rows[SUMMARY].update(updates)  # the refund transaction's write
        return updates

    monkeypatch.setattr(worker, '_release_excluded', release_excluded)
    processed = []

    async def process(uid, item):
        processed.append(item['id'])
        return worker.AttemptOutcome.COMPLETE

    monkeypatch.setattr(worker, '_process', process)
    await worker.run(UID, max_items=10)
    expected = ['carried'] if holds_in_scope == 'carried_reservation' else []
    assert processed == expected and client.rows[SUMMARY]['state'] == 'waiting_choice'

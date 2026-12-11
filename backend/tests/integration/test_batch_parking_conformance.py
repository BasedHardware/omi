"""Prove batch parking and subsequent progress through each Job Store."""

from datetime import datetime, timezone

import pytest

from database.batch_pipeline_allowance_hold import OWNERS, STATE
from database.outbox import Claim
from testing.store_fixtures import store_backend  # noqa: F401
from tests.integration.test_batch_allowance_holds import get, hold
from tests.integration.test_store_conformance import admit_overflow_unit
from tests.integration.test_store_conformance import h, vendor_overflow  # noqa: F401
from utils.batch_pipeline import overflow_pump
from utils.batch_pipeline.allowance_hold import (
    GRANT_FIELD,
    SUPPORT_CREDIT_FIELD,
    AllowanceHolds,
    Entitlement,
    authority,
    generation,
    plain_free,
    prior_generations,
)
from utils.batch_pipeline.provider_stt_admission import PENDING
from utils.batch_pipeline.scheduler import owner_key

pytestmark = pytest.mark.integration


@pytest.mark.parametrize('allow_blocked_move', [True, False], ids=['move-refused', 'settle-refused'])
def test_pl1023_overflow_progress_after_a_fenced_prefix_exceeds_one_pass(
    h, vendor_overflow, monkeypatch, allow_blocked_move
):
    monkeypatch.setenv('RECORD_DRAIN_PRIVACY_DEFER_SECONDS', '900')
    monkeypatch.setattr(overflow_pump, 'AGED_READY_SCAN_LIMIT', 2)
    monkeypatch.setattr(overflow_pump, 'STUCK_SCAN_PAGES', 1)
    now, outbox, health, wakes = vendor_overflow
    blocked = [f'{index:064x}' for index in (1, 2, 3)]
    eligible = f'{4:064x}'

    for segment in blocked:
        admit_overflow_unit(h, segment, 'o', now - 1300, admission_lag=10)
    admit_overflow_unit(h, eligible, 'p', now - 1300, admission_lag=10)
    before = {segment: get(h, segment) for segment in blocked}
    h.customer.block_privacy(h.uid('o'))

    def run_pass(clock):
        return overflow_pump.run_pass(
            h.store,
            outbox,
            health,
            now=clock,
            vendors_for=lambda language: ('modulate',),
            in_cohort=lambda row: allow_blocked_move or row['owner_id'] == h.uid('p'),
        )

    first = run_pass(now)
    assert (first.scanned, first.deferred, first.settled, first.moved) == (2, 2, 0, 0)
    assert [row['segment_id'] for row in h.store.aged_ready(now, 2)] == [blocked[2], eligible]
    assert not wakes and health.free_slots('modulate') == 2

    second = run_pass(now + 1)
    assert (second.scanned, second.deferred, second.settled, second.moved) == (2, 1, 0, 1)
    assert get(h, eligible)['state'] == PENDING
    for segment, due in zip(blocked, (now + 900, now + 900, now + 901)):
        assert get(h, segment) == {**before[segment], 'overflow_due_at': due}

    assert run_pass(now + 899).scanned == 0
    recheck = run_pass(now + 900)
    assert (recheck.scanned, recheck.deferred, recheck.settled, recheck.moved) == (2, 2, 0, 0)
    assert health.free_slots('modulate') == 1
    [(row_id, token, _)] = wakes
    claim = outbox.claim_key(row_id, token, 60.0, now=now + 900)
    assert isinstance(claim, Claim)
    assert claim.owner_id == h.uid('p') and claim.payload == {'segment_id': eligible}


@pytest.mark.parametrize(
    'plan,extra,prior_match,released',
    [
        pytest.param('unlimited_v2', {}, True, False, id='matched-prior-month'),
        pytest.param('basic', {}, False, False, id='unmatched-plain-free'),
        pytest.param('unlimited_v2', {}, False, True, id='unmatched-paid'),
        pytest.param('basic', {GRANT_FIELD: {'status': 'disabled'}}, False, True, id='unmatched-grant-on-record'),
        pytest.param(
            'basic', {SUPPORT_CREDIT_FIELD: {'status': 'expired'}}, False, True, id='unmatched-credit-on-record'
        ),
    ],
)
def test_pl1046_legacy_allowance_rollover_preserves_held_audio_until_funded(
    store_backend, monkeypatch, plan, extra, prior_match, released
):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('BATCH_ALLOWANCE_PARK_ENABLED', 'true')
    monkeypatch.setenv('BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED', 'true')
    monkeypatch.setenv('BATCH_ALLOWANCE_IDLE_BACKLOG_ENABLED', 'off')
    h = store_backend
    uid = h.seed_user('owner')
    key = owner_key(uid)
    january = datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp()
    december = january - 3600
    snapshot = {'subscription': {'plan': plan, 'status': 'active'}, **extra}
    prior_snapshot = snapshot if prior_match else {'subscription': {'plan': 'pro', 'status': 'expired'}}
    previous_generation = generation(prior_snapshot, december)
    queue = hold(h, capture=december - 60, now=december)
    held_job = get(h)

    # Emulate the older resolver that acknowledged a generation before persisting authority.
    assert AllowanceHolds(h.store, lambda *_: (previous_generation, False)).tick(december) == 0
    previous = h.store.run(lambda tx: tx.get(OWNERS, key))
    assert previous['generation'] == previous_generation and 'authority' not in previous

    def resolve(owner, now, acknowledged):
        assert owner == uid
        return Entitlement(
            generation(snapshot, now),
            True,
            authority(snapshot, now),
            prior_generations(snapshot, now),
            plain_free(snapshot),
        )

    controller = AllowanceHolds(h.store, resolve)
    assert (previous_generation in prior_generations(snapshot, january)) is prior_match
    assert controller.tick(january) == int(released)
    current = h.store.run(lambda tx: tx.get(OWNERS, key))
    assert current['generation'] == generation(snapshot, january)
    assert current['authority'] == authority(snapshot, january)
    assert current['held_count'] == int(not released) and not current['draining']

    if not released:
        assert get(h) == held_job and held_job['state'] == STATE
        assert queue.pull(january) == []
        snapshot['subscription']['plan'] = 'pro'
        assert controller.tick(january + 3600) == 1
    assert controller.tick(january + 7200) == 0
    assert h.store.run(lambda tx: tx.get(OWNERS, key))['held_count'] == 0
    assert [lease.item.segment_id for lease in queue.pull(january + 7200)] == ['a']
    assert queue.pull(january + 7200) == []

"""Spend authorization is fenced, current, conservative and provider-independent."""

import asyncio
from copy import deepcopy
from dataclasses import replace
from io import BytesIO
import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401

from prometheus_client import CollectorRegistry
import pytest

from config.policy import resolve_batch_policy
from database import deleted_time
from database.batch_pipeline_intake import admit
from tests.unit.fixtures.deleted_time import before, nothing_can_be_listed, switch_on
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
from utils.batch_pipeline import admission
from utils.batch_pipeline.contracts import ProjectionBinding, WorkResult
from utils.batch_pipeline.compute_client import ComputeClient
from utils.batch_pipeline.metrics import QueueMetrics
from utils.batch_pipeline.scheduler import Scheduler


def _spend_policy(binding: ProjectionBinding):
    # Exercise spend authorization independently of the process-wide batch rollout.
    return resolve_batch_policy(
        binding.owner_id, flags={'BATCH_PIPELINE_ENABLED': 'true', 'BATCH_PIPELINE_PERCENT': '100'}
    )


def authorize(*args, **kwargs):
    return asyncio.run(admission.authorize(*args, **kwargs))


def setup(monkeypatch, *, fresh=False, priority=None, lane=None):
    store = MemoryStore()
    work = replace(
        item('segment', owner='synthetic-owner', priority=priority if priority is not None else 0 if fresh else 2),
        privacy_generation=0,
        requires_compute_admission=True,
    )
    binding = ProjectionBinding(work.owner_id, 'bp_job', 'content', ('segment',))
    admit(
        store,
        [work],
        binding,
        0,
        namespace='batch_pipeline_test_spend',
        policy=_spend_policy(binding),
        intake={
            'owner_id': work.owner_id,
            'total_audio_seconds': 3600,
            **({'lane': lane} if lane else {}),
        },
    )
    queue = Scheduler(store)
    lease = queue.pull(0)[0]
    monkeypatch.setattr(admission, 'get_hard_restriction_status', Mock(return_value=(False, None)))
    monkeypatch.setattr(admission, 'is_daily_audio_ceiling_exceeded', Mock(return_value=False))
    reserve = Mock(return_value=SimpleNamespace(allowed=True))
    monkeypatch.setattr(admission, 'reserve_backfill_speech', reserve)
    return store, queue, lease, reserve


def tokens(lease):
    return [{'segment_id': lease.item.segment_id, 'token': lease.token}]


@pytest.mark.asyncio
async def test_deadline_preserves_partial_receipt_and_current_client_contract(monkeypatch):
    store, queue, lease, reserve = setup(monkeypatch)
    leases = tokens(lease)
    for segment in ('second', 'unreached'):
        store.rows['jobs', segment] = deepcopy(store.rows['jobs', 'segment'])
        leases.append({'segment_id': segment, 'token': lease.token})
    original_run = store.run
    release, finished = threading.Event(), threading.Event()
    calls = []

    def slow_second_read(fn):
        calls.append(fn.__name__)
        if len(calls) == 3:
            try:
                release.wait(5)
                return original_run(fn)
            finally:
                finished.set()
        return original_run(fn)

    monkeypatch.setattr(store, 'run', slow_second_read)
    # Allow the first decision's executor stages to start on a shared host.
    # The second read still blocks longer than the entire admission deadline.
    monkeypatch.setattr(admission, 'AUTHORIZE_SECONDS', 1)
    start = time.monotonic()
    try:
        receipt = await admission.authorize(store, leases, now=1)
        assert time.monotonic() - start < 2
        assert receipt == {
            'allowed': ['segment'],
            'retry_after': {'second': 30, 'unreached': 30},
            'held_reason': {},
        }
        # Feed the actual server response through the unchanged worker decoder.
        client = ComputeClient(
            'https://synthetic.invalid',
            'synthetic',
            'dev',
            token=lambda: 'synthetic',
            send=lambda *a, **k: BytesIO(json.dumps(receipt).encode()),
        )
        client_leases = [replace(lease, item=replace(lease.item, segment_id=row['segment_id'])) for row in leases]
        assert client(client_leases) == receipt
    finally:
        release.set()
        assert await admission.run_blocking(admission.db_executor, finished.wait, 5)
    assert calls == ['read', 'seal', 'read']
    assert reserve.call_count == 1
    assert 'compute_admission_token' not in store.rows['jobs', 'second']
    assert 'compute_admission_token' not in store.rows['jobs', 'unreached']
    assert queue.defer('second', lease.token, 2, 30, admission_refused=True)
    assert store.rows['jobs', 'second']['attempt'] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize('slow_stage', ['funding', 'restriction', 'backfill_reservation', 'seal'])
async def test_dependency_returning_after_deadline_cannot_grant(monkeypatch, slow_stage):
    store, _, lease, _ = setup(monkeypatch, fresh=slow_stage == 'restriction')
    clock = SimpleNamespace(value=0.0)
    crossed = []
    monkeypatch.setattr(admission, 'AUTHORIZE_SECONDS', 0.05)
    monkeypatch.setattr(admission, 'time', SimpleNamespace(monotonic=lambda: clock.value, time=time.time))
    monkeypatch.setattr(admission, 'cap_dispatch_enabled', lambda *a: slow_stage == 'funding')

    async def run_inline(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    # Exercise each late-return boundary without requiring several executor
    # stages to start inside 50 ms on a shared host. The preceding test retains
    # the real executor timeout and partial-receipt coverage.
    monkeypatch.setattr(admission, 'run_blocking', run_inline)

    def after_deadline(result):
        crossed.append(slow_stage)
        clock.value = 1.0
        return result()

    if slow_stage == 'funding':
        monkeypatch.setattr(admission, 'batch_admission', lambda *a, **k: after_deadline(lambda: (True, 'entitled')))
    elif slow_stage == 'restriction':
        monkeypatch.setattr(admission, 'get_hard_restriction_status', lambda *a: after_deadline(lambda: (False, None)))
    elif slow_stage == 'backfill_reservation':
        monkeypatch.setattr(
            admission, 'reserve_backfill_speech', lambda *a: after_deadline(lambda: SimpleNamespace(allowed=True))
        )
    else:
        original_run = store.run
        monkeypatch.setattr(
            store,
            'run',
            lambda fn: after_deadline(lambda: original_run(fn)) if fn.__name__ == 'seal' else original_run(fn),
        )
    receipt = await admission.authorize(store, tokens(lease), now=1)
    assert crossed == [slow_stage]
    assert receipt == {'allowed': [], 'retry_after': {'segment': 30}, 'held_reason': {}}
    assert receipt['allowed'] == []
    assert 'compute_admission_token' not in store.rows['jobs', 'segment']


def test_same_owner_funding_checks_stay_serial(monkeypatch):
    store, _, lease, reserve = setup(monkeypatch)
    store.rows['jobs', 'second'] = deepcopy(store.rows['jobs', 'segment'])
    monkeypatch.setattr(admission, 'cap_dispatch_enabled', lambda *a: True)
    active, remaining, observed = 0, 1, []

    def funded(*args, **kwargs):
        nonlocal active, remaining
        active += 1
        time.sleep(0.01)
        observed.append(active)
        permitted = remaining > 0
        remaining -= int(permitted)
        active -= 1
        return permitted, 'entitled' if permitted else 'allowance_exhausted'

    monkeypatch.setattr(admission, 'batch_admission', funded)
    receipt = authorize(store, tokens(lease) + [{'segment_id': 'second', 'token': lease.token}], now=1)
    assert observed == [1, 1]
    assert receipt['allowed'] == ['segment']
    assert receipt['held_reason'] == {'second': 'allowance_exhausted'}
    assert reserve.call_count == 1


@pytest.mark.parametrize(
    'reason,expected_retry',
    [('allowance_exhausted', 1800), ('budget_exhausted', 1800), ('allowance_unavailable', 60)],
)
def test_exhausted_funding_parks_for_the_hold_window(monkeypatch, reason, expected_retry):
    store, _, lease, _ = setup(monkeypatch)
    monkeypatch.setattr(admission, 'cap_dispatch_enabled', lambda *a: True)
    monkeypatch.setattr(admission, 'batch_admission', Mock(return_value=(False, reason)))
    receipt = authorize(store, tokens(lease), now=1)
    assert receipt == {
        'allowed': [],
        'retry_after': {'segment': expected_retry},
        'held_reason': {'segment': reason},
    }


def test_hold_window_knob_is_bounded_and_60_restores_the_short_cycle(monkeypatch):
    from config.batch_pipeline import ALLOWANCE_HOLD_RETRY_DEFAULT_SECONDS

    store, _, lease, _ = setup(monkeypatch)
    monkeypatch.setattr(admission, 'cap_dispatch_enabled', lambda *a: True)
    monkeypatch.setattr(admission, 'batch_admission', Mock(return_value=(False, 'allowance_exhausted')))
    assert authorize(store, tokens(lease), now=1)['retry_after']['segment'] == ALLOWANCE_HOLD_RETRY_DEFAULT_SECONDS
    for garbage in ('60x', 'not-a-number', 'nan', 'inf', '0', '-5', '999999'):
        monkeypatch.setenv('BATCH_ALLOWANCE_HOLD_RETRY_SECONDS', garbage)
        assert authorize(store, tokens(lease), now=1)['retry_after']['segment'] == 1800
    monkeypatch.setenv('BATCH_ALLOWANCE_HOLD_RETRY_SECONDS', '60')
    assert authorize(store, tokens(lease), now=1)['retry_after']['segment'] == 60
    monkeypatch.setenv('BATCH_ALLOWANCE_HOLD_RETRY_SECONDS', '900')
    assert authorize(store, tokens(lease), now=1)['retry_after']['segment'] == 900


def test_gpu_hold_key_overrides_the_shared_hold_for_gpu_admission_only(monkeypatch):
    # SCA-5987 Track 1A: backend-integration serves GPU admission (2 h) beside its provider-STT lane (24 h).
    from config.batch_pipeline import allowance_hold_retry_seconds

    store, _, lease, _ = setup(monkeypatch)
    monkeypatch.setattr(admission, 'cap_dispatch_enabled', lambda *a: True)
    monkeypatch.setattr(admission, 'batch_admission', Mock(return_value=(False, 'allowance_exhausted')))
    monkeypatch.setenv('BATCH_ALLOWANCE_HOLD_RETRY_SECONDS', '86400')
    monkeypatch.setenv('BATCH_ALLOWANCE_GPU_HOLD_RETRY_SECONDS', '7200')
    assert authorize(store, tokens(lease), now=1)['retry_after']['segment'] == 7200
    assert allowance_hold_retry_seconds() == 86400
    monkeypatch.setenv('BATCH_ALLOWANCE_GPU_HOLD_RETRY_SECONDS', '')
    assert authorize(store, tokens(lease), now=1)['retry_after']['segment'] == 86400


HOLD_CYCLE_HORIZON_SECONDS = 7200.0


def _release_cycles_while_held(monkeypatch, *, horizon=HOLD_CYCLE_HORIZON_SECONDS):
    """Drive the real lease -> authorize -> defer -> recover loop for one held unit."""
    from tests.unit.test_batch_pipeline_scheduler import MemoryTransaction

    store, queue, lease, _ = setup(monkeypatch)
    monkeypatch.setattr(admission, 'cap_dispatch_enabled', lambda *a: True)
    monkeypatch.setattr(admission, 'batch_admission', Mock(return_value=(False, 'allowance_exhausted')))
    privacy_checks = []
    checked = MemoryTransaction.check_privacy

    def counting(tx, uid, *args, **kwargs):
        privacy_checks.append(uid)
        return checked(tx, uid, *args, **kwargs)

    monkeypatch.setattr(MemoryTransaction, 'check_privacy', counting)
    releases, now = 0, 0.0
    while True:
        receipt = authorize(store, tokens(lease), now=now)
        assert receipt['held_reason'] == {'segment': 'allowance_exhausted'}
        assert queue.defer(
            'segment',
            lease.token,
            now,
            receipt['retry_after']['segment'],
            held_reason='allowance_exhausted',
            admission_refused=True,
        )
        due_at = store.rows['jobs', 'segment']['available_at']
        if due_at > horizon:
            break
        now = due_at
        queue.recover(now)
        lease = queue.pull(now)[0]
        releases += 1
    return releases, len(privacy_checks)


def test_two_hour_hold_park_releases_four_times_not_twenty_four(monkeypatch):
    monkeypatch.setenv("BATCH_ALLOWANCE_PARK_ENABLED", "off")
    releases, privacy_checks = _release_cycles_while_held(monkeypatch)
    # Hold window 1800 s: re-leases at 1800, 3600, 5400, 7200.
    assert releases == 4
    # The long hold parks the release cycle, never the privacy fence: every
    # re-lease and every admission read re-check privacy (>= 2 per release).
    assert privacy_checks >= 2 * releases


def test_hold_knob_at_sixty_restores_the_former_release_cycle(monkeypatch):
    monkeypatch.setenv("BATCH_ALLOWANCE_PARK_ENABLED", "off")
    monkeypatch.setenv('BATCH_ALLOWANCE_HOLD_RETRY_SECONDS', '60')
    releases, _ = _release_cycles_while_held(monkeypatch)
    # The 60 s request escalates 60, 60, 120, 240, then caps at 300: 26
    # re-leases in the first 2 h (24 is the steady-state rate at 300 s).
    assert releases == 26


def test_exception_diagnostics_are_bounded_and_identifier_free(monkeypatch, caplog):
    store, _, lease, reserve = setup(monkeypatch)
    untrusted = 'sensitive-synthetic-value'
    exception_type = type(untrusted, (Exception,), {})
    reserve.side_effect = exception_type(untrusted)
    assert authorize(store, tokens(lease), now=1)['allowed'] == []
    assert 'event=batch_compute_admission_unevaluated exception_class=OtherException' in caplog.text
    assert untrusted not in caplog.text


def test_backfill_reserves_content_upper_bound_and_seals_matching_lease(monkeypatch):
    store, queue, lease, reserve = setup(monkeypatch)
    assert not queue.complete(WorkResult('segment', 'gs://synthetic/result'), lease.token, 1)
    receipt = authorize(store, tokens(lease), now=1)
    assert receipt['allowed'] == ['segment']
    reserve.assert_called_once_with('synthetic-owner', 'content', 3_600_000)
    assert queue.complete(WorkResult('segment', 'gs://synthetic/result'), lease.token, 2)


def test_fresh_lane_catch_up_at_recent_priority_keeps_fresh_fair_use_checks(monkeypatch):
    store, queue, lease, reserve = setup(monkeypatch, priority=1, lane='fresh')
    admission.get_hard_restriction_status.return_value = (True, 900)
    assert authorize(store, tokens(lease), now=1) == {
        'allowed': [],
        'retry_after': {'segment': 900},
        'held_reason': {'segment': 'fair_use_restricted'},
    }
    reserve.assert_not_called()
    admission.get_hard_restriction_status.return_value = (False, None)
    admission.is_daily_audio_ceiling_exceeded.return_value = True
    daily = authorize(store, tokens(lease), now=1)
    assert daily['allowed'] == [] and 1 <= daily['retry_after']['segment'] <= 86400
    assert daily['held_reason'] == {'segment': 'daily_audio_ceiling'}
    reserve.assert_not_called()


def test_backfill_lane_reserves_whatever_the_priority(monkeypatch):
    store, queue, lease, reserve = setup(monkeypatch, priority=1, lane='backfill')
    assert authorize(store, tokens(lease), now=1)['allowed'] == ['segment']
    reserve.assert_called_once_with('synthetic-owner', 'content', 3_600_000)
    admission.get_hard_restriction_status.assert_not_called()


def test_refusal_defers_without_spending_provider_failure_budget(monkeypatch):
    store, queue, lease, reserve = setup(monkeypatch)
    reserve.return_value = SimpleNamespace(allowed=False, retry_after=600)
    receipt = authorize(store, tokens(lease), now=1)
    assert receipt == {
        'allowed': [],
        'retry_after': {'segment': 600},
        'held_reason': {'segment': 'backfill_reservation'},
    }
    assert queue.defer('segment', lease.token, 2, receipt['retry_after']['segment'], held_reason='backfill_reservation')
    assert store.rows['jobs', 'segment']['attempt'] == 0
    assert store.rows['jobs', 'segment']['available_at'] == 602
    assert store.rows['jobs', 'segment']['compute_decision'] == {
        'reason': 'backfill_reservation',
        'outcome': 'held',
        'at': 2,
    }
    assert not queue.complete(WorkResult('segment', 'gs://synthetic/result'), lease.token, 3)


def test_stale_or_replaced_lease_cannot_charge_or_seal(monkeypatch):
    store, queue, lease, reserve = setup(monkeypatch)
    authorize(store, [{'segment_id': 'segment', 'token': 'stale'}], now=1)
    reserve.assert_not_called()

    def replace_owner(*args):
        store.rows['jobs', 'segment']['token'] = 'replacement'
        return SimpleNamespace(allowed=True)

    reserve.side_effect = replace_owner
    assert authorize(store, tokens(lease), now=1)['allowed'] == []
    assert 'compute_admission_token' not in store.rows['jobs', 'segment']


def test_fresh_rechecks_restrictions_without_backfill_reservation(monkeypatch):
    store, _, lease, reserve = setup(monkeypatch, fresh=True)
    admission.get_hard_restriction_status.return_value = (True, 120)
    assert authorize(store, tokens(lease), now=1)['retry_after'] == {'segment': 120}
    reserve.assert_not_called()


def test_policy_backend_failure_and_missing_duration_fail_closed(monkeypatch):
    store, _, lease, reserve = setup(monkeypatch)
    reserve.side_effect = TimeoutError('synthetic Redis unavailable')
    assert authorize(store, tokens(lease), now=1)['allowed'] == []
    store.rows['intakes', 'bp_job']['total_audio_seconds'] = float('nan')
    reserve.reset_mock()
    assert authorize(store, tokens(lease), now=1)['allowed'] == []
    reserve.assert_not_called()


@pytest.mark.parametrize('enforce', [False, True])
def test_cap_rechecked_after_queueing_before_gpu_authorization(monkeypatch, enforce):
    from utils import stt_cap_dispatch as cap

    store, queue, lease, reserve = setup(monkeypatch, fresh=True)
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', str(enforce))
    monkeypatch.setattr(
        cap, 'funded_allowance', Mock(return_value=SimpleNamespace(managed=False, reason='plan_allowance_exhausted'))
    )
    receipt = authorize(store, tokens(lease), now=1)
    if enforce:
        assert receipt == {
            'allowed': [],
            'retry_after': {'segment': 1800},
            'held_reason': {'segment': 'allowance_exhausted'},
        }
        assert queue.defer('segment', lease.token, 1, 1800, held_reason='allowance_exhausted')
        assert store.rows['jobs', 'segment']['attempt'] == 0
        assert 'compute_admission_token' not in store.rows['jobs', 'segment']
        reserve.assert_not_called()
    else:
        assert receipt['allowed'] == ['segment']
        cap.funded_allowance.assert_not_called()


@pytest.mark.parametrize('enforce', [False, True])
@pytest.mark.parametrize('duration', [None, 'invalid'])
def test_flag_off_never_parses_new_dispatch_duration(monkeypatch, enforce, duration):
    store, _, lease, _ = setup(monkeypatch, fresh=True)
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', str(enforce))
    store.rows['jobs', 'segment']['duration_seconds'] = duration
    gate = Mock(side_effect=AssertionError('unparseable duration must not reach dispatch policy'))
    monkeypatch.setattr(admission, 'sync_admission', gate)
    receipt = authorize(store, tokens(lease), now=1)
    assert receipt == (
        {'allowed': [], 'retry_after': {'segment': 30}, 'held_reason': {}}
        if enforce
        else {'allowed': ['segment'], 'retry_after': {}, 'held_reason': {}}
    )
    gate.assert_not_called()


@pytest.mark.parametrize(
    'policy, held',
    [(None, True), ({}, True), ({'provider_reason': 'none'}, True), ({'provider_reason': 'byok'}, False)],
)
def test_byok_admission_is_not_re_held_at_dispatch(monkeypatch, policy, held):
    store, _, lease, _ = setup(monkeypatch, fresh=True)
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    if policy is not None:
        store.rows['jobs', 'segment']['policy'] = policy
    gate = Mock(return_value=(False, 'allowance_exhausted'))  # no funded consent or allowance for this owner
    monkeypatch.setattr(admission, 'sync_admission', gate)
    receipt = authorize(store, tokens(lease), now=1)
    if held:
        assert receipt == {
            'allowed': [],
            'retry_after': {'segment': 1800},
            'held_reason': {'segment': 'allowance_exhausted'},
        }
    else:
        assert receipt['allowed'] == ['segment']
        gate.assert_not_called()


@pytest.mark.parametrize('ladder', [False])
@pytest.mark.parametrize(
    'cohort,lanes,held',
    [
        ('uid:synthetic-owner', 'batch', True),
        ('uid:synthetic-owner', 'live', False),
        ('uid:other', 'batch', False),
        ('', 'batch', False),
    ],
)
def test_queued_authorization_uses_owner_and_batch_scope(monkeypatch, ladder, cohort, lanes, held):
    from utils import stt_cap_dispatch as cap

    store, _, lease, _ = setup(monkeypatch, fresh=True)
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', str(not ladder).lower())
    monkeypatch.setenv('LADDER_V1_BUDGET_ENFORCEMENT_ENABLED', str(ladder).lower())
    monkeypatch.setenv('STT_CAP_DISPATCH_COHORT', cohort)
    monkeypatch.setenv('STT_CAP_DISPATCH_LANES', lanes)
    allowance = Mock(return_value=SimpleNamespace(managed=False, reason='plan_allowance_exhausted'))
    monkeypatch.setattr(cap, 'funded_allowance', allowance)
    result = authorize(store, tokens(lease), now=1)
    assert result['allowed'] == ([] if held else ['segment'])
    assert allowance.call_count == int(held)
    if held:
        allowance.assert_called_once_with('synthetic-owner', lane='batch', backfill=False)


@pytest.mark.parametrize('access', ['capped', 'byok', 'reviewer', 'paid', 'kill_off'])
def test_default_on_gpu_allowance_is_independent_of_batch_readiness(monkeypatch, access):
    from config import stt_cap_dispatch as policy
    from utils import stt_cap_dispatch as cap

    store, queue, lease, reserve = setup(monkeypatch, fresh=True)
    monkeypatch.setenv('STT_CAP_OFFLINE_ENFORCEMENT', 'false' if access == 'kill_off' else 'true')
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'false')
    monkeypatch.setenv('STT_CAP_DISPATCH_LANES', 'live')
    monkeypatch.setattr(policy, '_BATCH_LANE_READY', False)
    if access == 'byok':
        store.rows['jobs', 'segment']['policy'] = {'provider_reason': 'byok'}
    resolver = Mock(
        return_value=SimpleNamespace(managed=access in {'reviewer', 'paid'}, reason='plan_allowance_exhausted')
    )
    monkeypatch.setattr(cap, 'funded_allowance', resolver)
    receipt = authorize(store, tokens(lease), now=1)
    assert receipt['allowed'] == ([] if access == 'capped' else ['segment'])
    if access == 'capped':
        assert 'compute_admission_token' not in store.rows['jobs', 'segment']
        assert queue.defer('segment', lease.token, 1, 60)
        assert store.rows['jobs', 'segment']['attempt'] == 0
    if access in {'byok', 'kill_off'}:
        resolver.assert_not_called()
    reserve.assert_not_called()


def test_allow_seals_latest_decision_with_the_lease_transition(monkeypatch):
    from utils import stt_cap_dispatch as cap

    store, _, lease, _ = setup(monkeypatch, fresh=True)
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    monkeypatch.setattr(
        cap, 'funded_allowance', Mock(return_value=SimpleNamespace(managed=True, reason='plan_allowance_available'))
    )
    receipt = authorize(store, tokens(lease), now=5)
    assert receipt == {'allowed': ['segment'], 'retry_after': {}, 'held_reason': {}}
    job = store.rows['jobs', 'segment']
    assert job['compute_admission_token'] == lease.token
    assert job['compute_decision'] == {'reason': 'entitled', 'outcome': 'allowed', 'at': 5}


def test_latest_decision_overwrites_a_prior_hold(monkeypatch):
    monkeypatch.setenv("BATCH_ALLOWANCE_PARK_ENABLED", "off")
    """The durable field is the latest decision, never a sticky last denial."""
    from utils import stt_cap_dispatch as cap

    store, queue, lease, _ = setup(monkeypatch)
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    allowance = Mock(return_value=SimpleNamespace(managed=False, reason='plan_allowance_exhausted'))
    monkeypatch.setattr(cap, 'funded_allowance', allowance)
    held = authorize(store, tokens(lease), now=1)
    assert held['held_reason'] == {'segment': 'allowance_exhausted'}
    assert queue.defer('segment', lease.token, 2, held['retry_after']['segment'], held_reason='allowance_exhausted')
    assert store.rows['jobs', 'segment']['compute_decision'] == {
        'reason': 'allowance_exhausted',
        'outcome': 'held',
        'at': 2,
    }
    # The owner's allowance recovers: the next lease is sealed allowed and the
    # recorded decision follows, so a later reader cannot mistake the unit for
    # a still-held one.
    store.rows['jobs', 'segment']['available_at'] = 0
    queue.recover(3)
    lease = queue.pull(3)[0]
    allowance.return_value = SimpleNamespace(managed=True, reason='plan_allowance_available')
    assert authorize(store, tokens(lease), now=4)['allowed'] == ['segment']
    assert store.rows['jobs', 'segment']['compute_decision'] == {'reason': 'entitled', 'outcome': 'allowed', 'at': 4}


def test_policy_backend_failure_leaves_the_prior_decision_untouched(monkeypatch):
    store, queue, lease, reserve = setup(monkeypatch)
    assert authorize(store, tokens(lease), now=1)['allowed'] == ['segment']
    sealed = dict(store.rows['jobs', 'segment']['compute_decision'])
    # A later lease whose policy backend fails must not invent a decision.
    store.rows['jobs', 'segment'].update(state='retry', token='', available_at=0)
    queue.recover(2)
    lease = queue.pull(2)[0]
    reserve.side_effect = TimeoutError('synthetic Redis unavailable')
    failed = authorize(store, tokens(lease), now=3)
    assert failed['allowed'] == [] and failed['held_reason'] == {}
    assert queue.defer('segment', lease.token, 4, failed['retry_after']['segment'])
    assert store.rows['jobs', 'segment']['compute_decision'] == sealed


def test_privacy_fence_hold_records_its_reason(monkeypatch):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from tests.unit.test_batch_pipeline_scheduler import MemoryTransaction

    store, queue, lease, _ = setup(monkeypatch)
    check = MemoryTransaction.check_privacy

    def fenced(tx, uid, conversation_ids=(), expected_generation=None):
        raise BatchPrivacyBlocked('synthetic deletion')

    monkeypatch.setattr(MemoryTransaction, 'check_privacy', fenced)
    receipt = authorize(store, tokens(lease), now=1)
    assert receipt['held_reason'] == {'segment': 'privacy_blocked'}
    assert queue.defer('segment', lease.token, 2, 30, held_reason='privacy_blocked')
    assert store.rows['jobs', 'segment']['compute_decision'] == {
        'reason': 'privacy_blocked',
        'outcome': 'held',
        'at': 2,
    }
    monkeypatch.setattr(MemoryTransaction, 'check_privacy', check)


def test_allowed_decision_ends_the_parked_hold_for_the_age_proxy(monkeypatch):
    monkeypatch.setenv("BATCH_ALLOWANCE_PARK_ENABLED", "off")
    store, queue, lease, _ = setup(monkeypatch)
    assert queue.defer('segment', lease.token, 1, 60, held_reason='allowance_exhausted', admission_refused=True)
    assert store.rows['jobs', 'segment']['last_policy_hold'] == {'reason': 'allowance_exhausted', 'at': 1}
    queue.recover(61)
    lease = queue.pull(61)[0]
    assert authorize(store, tokens(lease), now=61)['allowed'] == ['segment']
    job = store.rows['jobs', 'segment']
    assert job['compute_decision']['outcome'] == 'allowed' and 'last_policy_hold' not in job
    # A later unevaluated dispatch recheck pops the allow (BLIND); with the
    # hold ended the admitted job is a real commitment the proxy must measure.
    assert queue.defer('segment', lease.token, 62, admission_refused=True)
    registry = CollectorRegistry()
    QueueMetrics(registry).refresh(store, 1860)
    assert (
        registry.get_sample_value(
            'omi_batch_pipeline_oldest_age_seconds',
            {'priority': 'deep', 'worker_release': 'unscoped', 'namespace': 'unscoped'},
        )
        == 1860
    )


@pytest.mark.parametrize('fresh', [True, False])
@pytest.mark.parametrize('intake_missing', [False, True])
def test_idle_marker_allows_after_lease_check_without_spend(monkeypatch, fresh, intake_missing):
    store, _, lease, reserve = setup(monkeypatch, fresh=fresh)
    if intake_missing:
        _drop_intake(store)
        store.rows['jobs', 'segment']['duration_seconds'] = 0
    funding = Mock(side_effect=AssertionError('idle work cannot reserve funding'))
    monkeypatch.setattr(admission, 'batch_admission', funding)
    store.rows['jobs', 'segment']['idle_backlog'] = {'period': '2026-10', 'releases': 1}
    assert authorize(store, tokens(lease), now=1)['allowed'] == ['segment']
    assert store.rows['jobs', 'segment']['compute_decision']['reason'] == 'idle_backlog'
    funding.assert_not_called()
    reserve.assert_not_called()
    assert not authorize(store, [dict(segment_id='segment', token='stale')], now=1)['allowed']


# --- A unit whose shared capture_span intake is gone (SCA: admission ValueError loop) ---


def _drop_intake(store):
    del store.rows['intakes', 'bp_job']


def test_missing_intake_prices_backfill_from_the_unit_duration(monkeypatch, caplog):
    store, queue, lease, reserve = setup(monkeypatch)
    _drop_intake(store)
    duration = store.rows['jobs', 'segment']['duration_seconds']
    assert duration > 0
    receipt = authorize(store, tokens(lease), now=1)
    assert receipt == {'allowed': ['segment'], 'retry_after': {}, 'held_reason': {}}
    # The non-fresh lane by the same priority fallback, reserving the unit's own length.
    # Its own key: the shared content key may cover only a sibling's length.
    reserve.assert_called_once_with('synthetic-owner', 'content:unit:segment', duration * 1000)
    # The lane is unknown without the intake, so the fresh fair-use checks run too.
    admission.get_hard_restriction_status.assert_called_once()
    assert store.rows['jobs', 'segment']['compute_decision']['outcome'] == 'allowed'
    assert 'batch_compute_admission_unevaluated' not in caplog.text
    assert queue.complete(WorkResult('segment', 'gs://synthetic/result'), lease.token, 2)


def test_missing_intake_at_recent_priority_keeps_fresh_fair_use_checks(monkeypatch):
    # A fresh-lane catch-up unit leases at RECENT; without its intake the lane cannot be proven,
    # so a fresh restriction or daily ceiling must still hold it before any backfill reservation.
    store, _, lease, reserve = setup(monkeypatch, priority=1, lane='fresh')
    _drop_intake(store)
    admission.get_hard_restriction_status.return_value = (True, 900)
    assert authorize(store, tokens(lease), now=1) == {
        'allowed': [],
        'retry_after': {'segment': 900},
        'held_reason': {'segment': 'fair_use_restricted'},
    }
    admission.get_hard_restriction_status.return_value = (False, None)
    admission.is_daily_audio_ceiling_exceeded.return_value = True
    daily = authorize(store, tokens(lease), now=1)
    assert daily['allowed'] == [] and daily['held_reason'] == {'segment': 'daily_audio_ceiling'}
    reserve.assert_not_called()


def test_missing_intake_at_fresh_priority_keeps_the_fresh_checks(monkeypatch):
    store, _, lease, reserve = setup(monkeypatch, fresh=True)
    _drop_intake(store)
    assert authorize(store, tokens(lease), now=1)['allowed'] == ['segment']
    reserve.assert_not_called()
    admission.get_hard_restriction_status.assert_called_once()


@pytest.mark.parametrize('funding', [False, True])
@pytest.mark.parametrize('duration', [0, -5, float('nan'), float('inf'), None, 'thirty', True, 'absent'])
def test_missing_intake_without_a_unit_duration_records_a_durable_hold(monkeypatch, caplog, duration, funding):
    store, queue, lease, reserve = setup(monkeypatch)
    # The funding gate parses duration_seconds too; the hold must come first.
    monkeypatch.setattr(admission, 'cap_dispatch_enabled', lambda *a: funding)
    monkeypatch.setattr(admission, 'batch_admission', Mock(return_value=(True, 'entitled')))
    _drop_intake(store)
    if duration == 'absent':
        del store.rows['jobs', 'segment']['duration_seconds']
    else:
        store.rows['jobs', 'segment']['duration_seconds'] = duration
    receipt = authorize(store, tokens(lease), now=1)
    assert receipt == {
        'allowed': [],
        'retry_after': {'segment': admission.INTAKE_MISSING_HOLD_SECONDS},
        'held_reason': {'segment': 'intake_missing'},
    }
    assert admission.INTAKE_MISSING_HOLD_SECONDS == 86400
    reserve.assert_not_called()
    assert 'batch_compute_admission_unevaluated' not in caplog.text
    assert 'compute_admission_token' not in store.rows['jobs', 'segment']
    # The worker's defer turns the receipt into a durable decision with the long retry.
    assert queue.defer(
        'segment',
        lease.token,
        2,
        receipt['retry_after']['segment'],
        held_reason='intake_missing',
        admission_refused=True,
    )
    job = store.rows['jobs', 'segment']
    assert job['compute_decision'] == {'reason': 'intake_missing', 'outcome': 'held', 'at': 2}
    assert job['last_policy_hold'] == {'reason': 'intake_missing', 'at': 2}
    assert job['available_at'] == 2 + 86400 and job['attempt'] == 0


def test_missing_intake_fresh_unit_without_a_duration_is_held_too(monkeypatch):
    store, _, lease, reserve = setup(monkeypatch, fresh=True)
    _drop_intake(store)
    store.rows['jobs', 'segment']['duration_seconds'] = 0
    assert authorize(store, tokens(lease), now=1) == {
        'allowed': [],
        'retry_after': {'segment': admission.INTAKE_MISSING_HOLD_SECONDS},
        'held_reason': {'segment': 'intake_missing'},
    }
    reserve.assert_not_called()


def test_missing_intake_siblings_each_reserve_their_own_audio(monkeypatch):
    # The Redis guard charges a key once; two siblings under the shared content key would be
    # admitted while only the first one's length was reserved.
    store = MemoryStore()
    units = [
        replace(
            item(segment, owner='synthetic-owner', duration=duration, priority=2, unit_kind='capture_span'),
            privacy_generation=0,
            requires_compute_admission=True,
        )
        for segment, duration in (('first', 40), ('second', 25))
    ]
    binding = ProjectionBinding('synthetic-owner', 'bp_job', 'content', ('first', 'second'))
    admit(
        store,
        units,
        binding,
        0,
        namespace='batch_pipeline_test_spend',
        policy=_spend_policy(binding),
        intake={'owner_id': 'synthetic-owner', 'segment_ids': ['first', 'second'], 'total_audio_seconds': 65},
    )
    _drop_intake(store)
    for segment in ('first', 'second'):
        store.rows['jobs', segment].update(state='leased', token=f'{segment}-token', lease_until=1000.0, attempt=1)
    monkeypatch.setattr(admission, 'get_hard_restriction_status', Mock(return_value=(False, None)))
    monkeypatch.setattr(admission, 'is_daily_audio_ceiling_exceeded', Mock(return_value=False))
    reserve = Mock(return_value=SimpleNamespace(allowed=True))
    monkeypatch.setattr(admission, 'reserve_backfill_speech', reserve)
    leases = [{'segment_id': s, 'token': f'{s}-token'} for s in ('first', 'second')]
    assert sorted(authorize(store, leases, now=1)['allowed']) == ['first', 'second']
    assert sorted(c.args for c in reserve.call_args_list) == [
        ('synthetic-owner', 'content:unit:first', 40_000),
        ('synthetic-owner', 'content:unit:second', 25_000),
    ]


def test_receipt_with_the_intake_missing_hold_passes_the_worker_decoder(monkeypatch):
    store, _, lease, _ = setup(monkeypatch)
    _drop_intake(store)
    store.rows['jobs', 'segment']['duration_seconds'] = 0
    receipt = authorize(store, tokens(lease), now=1)
    client = ComputeClient(
        'https://synthetic.invalid',
        'synthetic',
        'dev',
        token=lambda: 'synthetic',
        send=lambda *a, **k: BytesIO(json.dumps(receipt).encode()),
    )
    assert client([lease]) == receipt


def test_intake_missing_hold_reason_is_a_bounded_metric_label():
    registry = CollectorRegistry()
    QueueMetrics(registry).record('admission_policy_deferred', reason='intake_missing')
    assert (
        registry.get_sample_value('omi_batch_pipeline_admission_hold_reasons_total', {'reason': 'intake_missing'}) == 1
    )


def test_privacy_fence_runs_before_the_missing_intake_fallback(monkeypatch):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from tests.unit.test_batch_pipeline_scheduler import MemoryTransaction

    store, _, lease, reserve = setup(monkeypatch)
    _drop_intake(store)
    store.rows['jobs', 'segment']['duration_seconds'] = 0

    def fenced(tx, uid, conversation_ids=(), expected_generation=None):
        raise BatchPrivacyBlocked('synthetic deletion')

    monkeypatch.setattr(MemoryTransaction, 'check_privacy', fenced)
    receipt = authorize(store, tokens(lease), now=1)
    assert receipt['held_reason'] == {'segment': 'privacy_blocked'}
    assert receipt['retry_after'] == {'segment': 30}
    reserve.assert_not_called()


@pytest.mark.parametrize(
    'case, reason',
    [
        ('no_content_id', 'no_content_id'),
        ('zero_duration', 'zero_duration'),
        ('dependency', 'other'),
        ('dependency_without_intake', 'intake_missing'),
    ],
)
def test_unevaluated_warning_carries_a_bounded_reason(monkeypatch, caplog, case, reason):
    store, _, lease, reserve = setup(monkeypatch)
    if case == 'no_content_id':
        store.rows['jobs', 'segment']['projection_binding']['content_id'] = ''
    elif case == 'zero_duration':
        store.rows['intakes', 'bp_job']['total_audio_seconds'] = 0
    else:
        reserve.side_effect = TimeoutError('synthetic Redis unavailable')
        if case == 'dependency_without_intake':
            _drop_intake(store)
    receipt = authorize(store, tokens(lease), now=1)
    assert receipt['allowed'] == [] and receipt['held_reason'] == {}
    assert receipt['retry_after'] == {'segment': 30}
    lines = [r.getMessage() for r in caplog.records if 'batch_compute_admission_unevaluated' in r.getMessage()]
    assert len(lines) == 1
    assert lines[0].endswith(f' reason={reason}')
    assert 'synthetic-owner' not in lines[0] and 'bp_job' not in lines[0] and 'segment' not in lines[0]


def test_surviving_unit_of_a_partially_purged_intake_passes_admission(monkeypatch):
    """(c) After a conversation purge trims a shared intake, its other conversation's unit is admitted."""
    from database.batch_pipeline_purge import trimmed_intake

    store = MemoryStore()
    units = [
        replace(
            item(segment, owner='synthetic-owner', duration=duration, priority=2, unit_kind='capture_span'),
            privacy_generation=0,
            requires_compute_admission=True,
        )
        for segment, duration in (('purged', 40), ('survivor', 25))
    ]
    binding = ProjectionBinding('synthetic-owner', 'bp_job', 'content', ('purged', 'survivor'))
    admit(
        store,
        units,
        binding,
        0,
        namespace='batch_pipeline_test_spend',
        policy=_spend_policy(binding),
        intake={
            'owner_id': 'synthetic-owner',
            'segment_ids': ['purged', 'survivor'],
            'total_audio_seconds': 65,
            'repair_languages': {'purged': {'stt_language': 'en'}, 'survivor': {'stt_language': 'en'}},
        },
    )
    # The partial purge's single write: the purged unit and all of its intake data go, the total is recomputed.
    intake = store.rows['intakes', 'bp_job']
    store.rows['intakes', 'bp_job'] = trimmed_intake(intake, {'purged'}, {'survivor': 25.0})
    assert store.rows['intakes', 'bp_job']['segment_ids'] == ['survivor']
    assert store.rows['intakes', 'bp_job']['total_audio_seconds'] == 25.0
    assert store.rows['intakes', 'bp_job']['repair_languages'] == {'survivor': {'stt_language': 'en'}}
    # The survivor holds a lease (as after the scheduler's ready -> leased transition).
    store.rows['jobs', 'survivor'].update(state='leased', token='survivor-token', lease_until=1000.0, attempt=1)
    monkeypatch.setattr(admission, 'get_hard_restriction_status', Mock(return_value=(False, None)))
    monkeypatch.setattr(admission, 'is_daily_audio_ceiling_exceeded', Mock(return_value=False))
    reserve = Mock(return_value=SimpleNamespace(allowed=True))
    monkeypatch.setattr(admission, 'reserve_backfill_speech', reserve)
    receipt = authorize(store, [{'segment_id': 'survivor', 'token': 'survivor-token'}], now=1)
    assert receipt == {'allowed': ['survivor'], 'retry_after': {}, 'held_reason': {}}
    reserve.assert_called_once_with('synthetic-owner', 'content', 25_000)
    assert store.rows['jobs', 'survivor']['compute_admission_token'] == 'survivor-token'


@pytest.mark.parametrize('outcome', ['allow', 'restricted', 'ceiling_error', 'revoked'])
def test_fresh_policy_reads_overlap_but_both_precede_lease_seal(monkeypatch, outcome):
    store, _, lease, reserve = setup(monkeypatch, fresh=True)
    monkeypatch.setattr(admission, 'cap_dispatch_enabled', lambda *args: False)
    reads = threading.Barrier(2)
    finished = []

    def restriction(uid):
        reads.wait(timeout=3)
        finished.append('restriction')
        return outcome == 'restricted', 123

    def ceiling(uid):
        reads.wait(timeout=3)
        assert 'compute_admission_token' not in store.rows['jobs', 'segment']
        finished.append('ceiling')
        if outcome == 'revoked':
            store.rows['jobs', 'segment']['token'] = 'replacement'
        if outcome in {'restricted', 'ceiling_error'}:
            raise RuntimeError('meter unavailable')
        return False

    monkeypatch.setattr(admission, 'get_hard_restriction_status', restriction)
    monkeypatch.setattr(admission, 'is_daily_audio_ceiling_exceeded', ceiling)
    receipt = authorize(store, tokens(lease), now=1)
    assert sorted(finished) == ['ceiling', 'restriction']
    assert receipt['allowed'] == (['segment'] if outcome == 'allow' else [])
    assert receipt['held_reason'] == ({'segment': 'fair_use_restricted'} if outcome == 'restricted' else {})
    assert receipt['retry_after'] == ({} if outcome == 'allow' else {'segment': 123 if outcome == 'restricted' else 30})
    assert ('compute_admission_token' in store.rows['jobs', 'segment']) == (outcome == 'allow')
    reserve.assert_not_called()


def test_retained_native_tag_after_policy_prevents_first_grant(monkeypatch):
    store, _, lease, _ = setup(monkeypatch, fresh=True)
    job = store.rows['jobs', 'segment']
    job['projection_binding'].update(native_record=True, target_conversation_id='record')
    monkeypatch.setattr(admission, 'cap_dispatch_enabled', lambda *_: True)

    def tag(*args, **kwargs):
        store.rows['conversations', 'synthetic-owner/record'] = {'retained_without_transcription_at': None}
        return True, 'entitled'

    monkeypatch.setattr(admission, 'batch_admission', tag)
    receipt = authorize(store, tokens(lease), now=1)
    assert receipt['allowed'] == []
    assert receipt['held_reason'] == {'segment': 'retained_without_transcription'}
    assert 'compute_admission_token' not in store.rows['jobs', 'segment']


@pytest.mark.parametrize('case', ['deleted', 'elsewhere', 'nobody', 'unread', 'shadow'])
def test_a_result_that_comes_back_after_its_time_was_deleted_is_not_taken(monkeypatch, case):
    """Reviewer's case. The sound waits with its attempts, and no job names the text: the cleanup of results takes it."""
    accounts = {}
    held = switch_on(monkeypatch, accounts)
    store, queue, lease, _ = setup(monkeypatch)
    assert authorize(store, tokens(lease), now=1)['allowed'] == ['segment']
    job = store.rows['jobs', 'segment']
    if case == 'shadow':
        job['shadow'] = True
    attempts = job['attempt']
    accounts['somebody' if case == 'nobody' else 'synthetic-owner'] = before(50_000.0)
    if case == 'elsewhere':
        job['capture_at'], job['projection_binding']['native_record'] = 9_000_000.0, True
    deleted_time.borders.refresh()
    if case == 'unread':
        nothing_can_be_listed(monkeypatch)
    result = WorkResult('segment', 'shadow:segment' if case == 'shadow' else 'gs://synthetic/result')
    taken = case != 'deleted'
    assert queue.complete(result, lease.token, 2) is taken
    job = store.rows['jobs', 'segment']
    assert job['state'] == ('result_ready' if taken else 'retry')
    assert len(held.of('synthetic-owner')) == (not taken)
    if not taken:
        assert not job.get('result') and job['attempt'] == attempts - 1
        assert job['available_at'] >= 2 + admission.HOLD_SECONDS
        assert job['compute_decision']['reason'] == 'privacy_blocked'
        assert not queue.complete(result, lease.token, 3)  # the same answer sent twice

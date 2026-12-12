"""The generation changes only with plan authority or the usage period."""

from datetime import datetime, timezone
from copy import deepcopy
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from utils.batch_pipeline.allowance_hold import generation
from database.batch_pipeline_allowance_hold import IntakeRefusal, enabled
from utils.batch_pipeline import allowance_hold
from utils import backfill_hours_cap, stt_cap_dispatch

# entitlement() imports utils.subscription lazily. Load it at collection so the
# first test that reaches entitlement() is not charged the one-time import.
from utils import subscription as _subscription  # noqa: F401
from utils.batch_pipeline.scheduler import Scheduler
from utils.referral_campaign import CAMPAIGN_ID, GRANT_FIELD, effective_subscription_payload
from config.support_credit import FIELD as SUPPORT_CREDIT_FIELD
from utils.transcription_allowance import TranscriptionAllowance
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item


def stamp(value):
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc).timestamp()


def test_intake_refusal_cannot_cross_a_period_or_an_owner_release_claim():
    now = stamp('2026-11-30T23:59:58')
    owner = {'generation': 'november', 'cutoff': now - 300}
    refusal = IntakeRefusal(now, ('november', now - 300))
    assert refusal.current(owner, now + 1)
    assert not refusal.current(owner, now + 2)
    assert not refusal.current({**owner, 'token': 'claim'}, now + 1)
    assert not refusal.current({**owner, 'cutoff': now}, now + 1)
    assert not refusal.current({**owner, 'draining': True}, now + 1)


def test_usage_counter_changes_do_not_reoffer_a_generation_but_plan_and_month_do():
    start = stamp('2026-11-14')
    user = {'subscription': {'plan': 'basic', 'status': 'active'}}
    first = generation(user, start)
    assert generation({**user, 'usage': 0, 'display_name': 'unrelated'}, start + 3600) == first
    assert generation({'subscription': {'plan': 'unlimited', 'status': 'active'}}, start) != first
    assert generation(user, stamp('2026-12-01')) != first


def test_subscription_expiry_changes_generation_without_a_writer():
    now = stamp('2026-11-14')
    user = {'subscription': {'plan': 'plus', 'current_period_end': now + 60}}
    assert generation(user, now) != generation(user, now + 61)


def test_enabled_backfill_daily_cap_keeps_a_monthly_generation(monkeypatch):
    # The day cap is enforced at sync upload and never parks a batch unit.
    monkeypatch.setattr(backfill_hours_cap, 'cap_enabled', lambda: True)
    user = {'subscription': {'plan': 'unlimited_v2', 'status': 'active'}}
    start = stamp('2026-11-14')
    assert generation(user, start) == generation(user, start + 86400)
    assert generation(user, start) != generation(user, stamp('2026-12-01'))


@pytest.fixture
def discovery(monkeypatch):
    monkeypatch.setenv('OMI_REFERRAL_CAMPAIGN_ENABLED', 'true')
    now = stamp('2026-11-14')
    user = {'subscription': {'plan': 'basic', 'status': 'active'}}
    clock = [now]
    document = Mock()

    def projected_read(*, field_paths):
        projected = {key: deepcopy(user[key]) for key in field_paths if key in user}
        return SimpleNamespace(exists=True, to_dict=lambda: projected)

    document.get.side_effect = projected_read
    client = Mock()
    client.collection.return_value.document.return_value = document
    monkeypatch.setattr(allowance_hold, 'get_data_plane_firestore_client', lambda: client)

    def funding(uid, *, lane, support_credit=None):
        assert lane == 'batch'
        # The controller passes the credit it read with the generation, never a second read.
        assert support_credit == user.get(SUPPORT_CREDIT_FIELD)
        effective = effective_subscription_payload(
            user['subscription'], user.get(GRANT_FIELD), now=datetime.fromtimestamp(clock[0], timezone.utc)
        )
        managed = effective['plan'] == 'unlimited_v2' or bool(support_credit)
        return TranscriptionAllowance('managed' if managed else 'on_device', None if managed else 0, 'resolved')

    funded = Mock(side_effect=funding)
    monkeypatch.setattr(stt_cap_dispatch, 'funded_allowance', funded)
    return SimpleNamespace(user=user, now=now, clock=clock, document=document, funded=funded)


def discover(fixture, at, previous=None):
    fixture.clock[0] = at
    return allowance_hold.entitlement('synthetic-owner', at, previous)


def test_tick_checks_a_full_due_owner_batch_with_bounded_concurrency(monkeypatch):
    monkeypatch.setattr(allowance_hold, 'enabled', lambda: True)

    class Store:
        def allowance_owners(self, now, limit):
            assert limit == allowance_hold.OWNER_BATCH_SIZE
            return [f'owner-{index}' for index in range(limit)]

    lock = threading.Lock()
    active = peak = 0
    checked = []

    def check_owner(key, now, page_size):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.01)
        with lock:
            active -= 1
            checked.append(key)
        return 1

    controller = allowance_hold.AllowanceHolds(Store(), Mock())
    controller._owner = check_owner

    assert controller.tick(1000) == allowance_hold.OWNER_BATCH_SIZE
    assert len(checked) == allowance_hold.OWNER_BATCH_SIZE
    assert 1 < peak <= allowance_hold.OWNER_CHECK_CONCURRENCY


@pytest.mark.parametrize('reason', ['usage_invalid', 'allowance_unavailable'])
def test_untrusted_usage_does_not_acknowledge_generation(discovery, reason):
    discovery.funded.side_effect = [
        TranscriptionAllowance('on_device', 0, reason),
        TranscriptionAllowance('managed', None, 'resolved'),
    ]
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('held', owner='synthetic-owner'), 0)
    lease = queue.pull(1)[0]
    assert queue.defer('held', lease.token, 2, held_reason='allowance_exhausted')
    controller = allowance_hold.AllowanceHolds(store, allowance_hold.entitlement)
    assert controller.tick(discovery.now) == 0
    mark = store.rows['allowance_holds', store.rows['jobs', 'held']['owner_key']]
    assert 'generation' not in mark
    assert controller.tick(discovery.now + 121) == 1
    assert store.rows['jobs', 'held']['state'] == 'ready'


def grant(start, end, **fields):
    return {'campaign_id': CAMPAIGN_ID, 'status': 'active', 'starts_at': int(start), 'ends_at': int(end), **fields}


def test_actual_discovery_resolver_releases_acknowledged_owner_after_referral_claim(discovery):
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('held', owner='synthetic-owner'), 0)
    lease = queue.pull(1)[0]
    assert queue.defer('held', lease.token, 2, held_reason='allowance_exhausted')
    controller = allowance_hold.AllowanceHolds(store, allowance_hold.entitlement)
    assert controller.tick(discovery.now) == 0
    discovery.user[GRANT_FIELD] = grant(discovery.now, discovery.now + 86400)
    discovery.clock[0] = discovery.now + 301
    assert controller.tick(discovery.clock[0]) == 1
    assert store.rows['jobs', 'held']['state'] == 'ready'
    assert discovery.funded.call_count == 2
    assert discovery.document.get.call_args.kwargs['field_paths'] == ['subscription', GRANT_FIELD, SUPPORT_CREDIT_FIELD]


def support_grant(now, seconds=108_000):
    return {
        'synthetic-action': {
            'seconds': seconds,
            'granted_at': int(now),
            'expires_at': int(now) + 30 * 86400,
            'baseline_seconds': 18_000,
            'allowance_seconds': 18_000,
        }
    }


def test_support_credit_grant_changes_generation_and_releases_held_work(discovery):
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('held', owner='synthetic-owner'), 0)
    lease = queue.pull(1)[0]
    assert queue.defer('held', lease.token, 2, held_reason='allowance_exhausted')
    controller = allowance_hold.AllowanceHolds(store, allowance_hold.entitlement)
    assert controller.tick(discovery.now) == 0
    discovery.user[SUPPORT_CREDIT_FIELD] = support_grant(discovery.now)
    discovery.clock[0] = discovery.now + 301
    assert controller.tick(discovery.clock[0]) == 1
    assert store.rows['jobs', 'held']['state'] == 'ready'


def test_support_credit_is_part_of_the_generation_but_its_absence_changes_nothing():
    now = stamp('2026-11-28')
    user = {'subscription': {'plan': 'basic', 'status': 'active'}}
    base = generation(user, now)
    assert generation({**user, SUPPORT_CREDIT_FIELD: {}}, now) == base
    assert generation({**user, SUPPORT_CREDIT_FIELD: None}, now) == base
    credited = generation({**user, SUPPORT_CREDIT_FIELD: support_grant(now)}, now)
    assert credited != base
    assert generation({**user, SUPPORT_CREDIT_FIELD: support_grant(now, seconds=1)}, now) != credited


def test_referral_extension_is_acknowledged_once_without_commercial_or_usage_changes(discovery):
    discovery.user[GRANT_FIELD] = grant(discovery.now - 1, discovery.now + 86400)
    first, allowed = discover(discovery, discovery.now)
    assert allowed
    assert discover(discovery, discovery.now + 1, first) == (first, False)
    discovery.user['usage'] = 0  # Usage counter changes must not cause another funded evaluation.
    assert discover(discovery, discovery.now + 2, first) == (first, False)
    discovery.user[GRANT_FIELD]['ends_at'] += 86400
    extended, allowed = discover(discovery, discovery.now + 3, first)
    assert extended != first and allowed
    assert discover(discovery, discovery.now + 4, extended) == (extended, False)
    assert discovery.funded.call_count == 2


def test_scheduled_referral_activation_and_expiry_change_discovery_without_writes(discovery):
    discovery.user[GRANT_FIELD] = grant(discovery.now + 100, discovery.now + 200)
    pending, allowed = discover(discovery, discovery.now)
    assert not allowed
    active, allowed = discover(discovery, discovery.now + 100, pending)
    assert active != pending and allowed
    expired, allowed = discover(discovery, discovery.now + 200, active)
    assert expired != active and not allowed
    assert discover(discovery, discovery.now + 201, expired) == (expired, False)
    assert discovery.funded.call_count == 3


def test_paid_coverage_boundaries_recheck_effective_grant_without_writes(discovery):
    discovery.user[GRANT_FIELD] = grant(
        discovery.now - 1,
        discovery.now + 86400,
        paid_coverage=[{'start': int(discovery.now + 100), 'end': int(discovery.now + 200)}],
    )
    active, allowed = discover(discovery, discovery.now)
    assert allowed
    covered, allowed = discover(discovery, discovery.now + 100, active)
    assert covered != active and not allowed
    resumed, allowed = discover(discovery, discovery.now + 200, covered)
    assert resumed != covered and allowed
    assert discovery.funded.call_count == 3


@pytest.mark.parametrize(
    'value,expected', [(None, True), ('on', True), ('OFF', False), (' off ', False), ('false', True)]
)
def test_switch_is_on_unless_explicitly_off(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv('BATCH_ALLOWANCE_PARK_ENABLED', raising=False)
    else:
        monkeypatch.setenv('BATCH_ALLOWANCE_PARK_ENABLED', value)
    assert enabled() is expected


def test_turning_the_credit_switch_back_on_changes_the_generation(monkeypatch):
    now = stamp('2026-11-28')
    user = {'subscription': {'plan': 'basic', 'status': 'active'}, SUPPORT_CREDIT_FIELD: support_grant(now)}
    on = generation(user, now)
    monkeypatch.setenv('SUPPORT_TRANSCRIPTION_CREDIT_ENABLED', 'false')
    off = generation(user, now)
    assert off == generation({'subscription': user['subscription']}, now)
    monkeypatch.delenv('SUPPORT_TRANSCRIPTION_CREDIT_ENABLED')
    # Off -> on re-offers parked work credited while the switch was off.
    assert generation(user, now) == on != off


def test_an_owner_without_credit_keeps_the_generation_it_had_before_the_credit_existed(monkeypatch):
    # The pre-credit formula, byte for byte: a deploy must not re-offer every parked owner.
    # Promotions off and the credit switch on, pinned so the expected list never depends on the env.
    monkeypatch.delenv('OMI_REFERRAL_CAMPAIGN_ENABLED', raising=False)
    monkeypatch.delenv('SUPPORT_TRANSCRIPTION_CREDIT_ENABLED', raising=False)
    import hashlib
    import json

    from utils.referral_campaign import effective_subscription_payload

    now = stamp('2026-11-28')
    subscription = {'plan': 'basic', 'status': 'active'}
    clock = datetime.fromtimestamp(now, timezone.utc)
    legacy = [
        subscription,
        False,
        False,
        None,
        effective_subscription_payload(subscription, None, now=clock),
        clock.strftime('%Y-%m'),
    ]
    expected = hashlib.sha256(json.dumps(legacy, sort_keys=True, default=str).encode()).hexdigest()
    assert generation({'subscription': subscription}, now) == expected
    assert generation({'subscription': subscription, SUPPORT_CREDIT_FIELD: {}}, now) == expected


# SCA-6157: a usage-month rollover alone no longer re-offers held audio.


def _parked_owner(discovery, monkeypatch, *, managed_from):
    def funding(uid, *, lane, support_credit=None):
        if discovery.clock[0] >= managed_from or discovery.user['subscription']['plan'] == 'unlimited_v2':
            return TranscriptionAllowance('managed', 3600, 'resolved')
        return TranscriptionAllowance('on_device', 0, 'resolved')

    discovery.funded.side_effect = funding
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('held', owner='synthetic-owner'), 0)
    lease = queue.pull(1)[0]
    assert queue.defer('held', lease.token, 2, held_reason='allowance_exhausted')
    controller = allowance_hold.AllowanceHolds(store, allowance_hold.entitlement)
    assert controller.tick(discovery.now) == 0  # Exhausted in November: acknowledged, held.
    key = store.rows['jobs', 'held']['owner_key']
    assert store.rows['allowance_holds', key]['authority']
    return store, controller, key


def test_month_rollover_alone_keeps_held_audio_parked(discovery, monkeypatch):
    monkeypatch.delenv('BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED', raising=False)
    december = stamp('2026-12-01T00:00:30')
    store, controller, key = _parked_owner(discovery, monkeypatch, managed_from=december)
    november = store.rows['allowance_holds', key]['generation']
    discovery.clock[0] = december
    assert controller.tick(december) == 0
    owner = store.rows['allowance_holds', key]
    assert owner['generation'] != november and not owner['draining']
    assert store.rows['jobs', 'held']['state'] == 'allowance_held'
    # Still acknowledged: later checks in the month neither release nor re-evaluate.
    discovery.clock[0] = december + 3600
    assert controller.tick(december + 3600) == 0
    assert store.rows['jobs', 'held']['state'] == 'allowance_held'


def test_rollover_switch_off_restores_the_monthly_release(discovery, monkeypatch):
    monkeypatch.setenv('BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED', 'off')
    december = stamp('2026-12-01T00:00:30')
    store, controller, _ = _parked_owner(discovery, monkeypatch, managed_from=december)
    discovery.clock[0] = december
    assert controller.tick(december) == 1
    assert store.rows['jobs', 'held']['state'] == 'ready'


def test_plan_change_at_the_rollover_still_releases(discovery, monkeypatch):
    monkeypatch.delenv('BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED', raising=False)
    december = stamp('2026-12-01T00:00:30')
    store, controller, _ = _parked_owner(discovery, monkeypatch, managed_from=december)
    discovery.user['subscription'] = {'plan': 'unlimited_v2', 'status': 'active'}
    discovery.clock[0] = december
    assert controller.tick(december) == 1
    assert store.rows['jobs', 'held']['state'] == 'ready'


def _changes(outcome):
    return allowance_hold.GENERATION_CHANGES.labels(outcome=outcome)._value.get()


def test_owner_without_recorded_authority_is_matched_by_its_prior_generation(discovery, monkeypatch):
    # Rows acknowledged before the authority was stored: the stored November
    # generation is today's authority at an earlier month, so it is a rollover.
    monkeypatch.delenv('BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED', raising=False)
    december = stamp('2026-12-01T00:00:30')
    store, controller, key = _parked_owner(discovery, monkeypatch, managed_from=december)
    del store.rows['allowance_holds', key]['authority']
    held = _changes('rollover_held')
    discovery.clock[0] = december
    assert controller.tick(december) == 0
    assert store.rows['jobs', 'held']['state'] == 'allowance_held'
    assert store.rows['allowance_holds', key]['authority']  # Stored on this visit.
    assert _changes('rollover_held') == held + 1


def test_owner_without_recorded_authority_still_releases_on_a_plan_change(discovery, monkeypatch):
    monkeypatch.delenv('BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED', raising=False)
    december = stamp('2026-12-01T00:00:30')
    store, controller, key = _parked_owner(discovery, monkeypatch, managed_from=december)
    del store.rows['allowance_holds', key]['authority']
    unmatched = _changes('legacy_generation_unmatched')
    discovery.user['subscription'] = {'plan': 'unlimited_v2', 'status': 'active'}
    discovery.clock[0] = december
    assert controller.tick(december) == 1
    assert store.rows['jobs', 'held']['state'] == 'ready'
    # Unverified without a stored authority: counted apart from authority_changed.
    assert _changes('legacy_generation_unmatched') == unmatched + 1


def test_plain_free_owner_outside_the_lookback_stays_held(discovery, monkeypatch):
    monkeypatch.delenv('BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED', raising=False)
    later = stamp('2027-03-01T00:00:30')  # November is four months back.
    store, controller, key = _parked_owner(discovery, monkeypatch, managed_from=later)
    del store.rows['allowance_holds', key]['authority']
    held = _changes('legacy_free_held')
    discovery.clock[0] = later
    assert controller.tick(later) == 0
    assert store.rows['jobs', 'held']['state'] == 'allowance_held'
    assert _changes('legacy_free_held') == held + 1


@pytest.mark.parametrize(
    'field, value',
    [
        (GRANT_FIELD, {'campaign_id': CAMPAIGN_ID, 'status': 'expired', 'starts_at': 0, 'ends_at': 1}),
        (SUPPORT_CREDIT_FIELD, {'seconds': 3600}),
    ],
)
def test_unmatched_owner_with_a_grant_or_credit_keeps_the_legacy_release(discovery, monkeypatch, field, value):
    monkeypatch.delenv('BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED', raising=False)
    later = stamp('2027-03-01T00:00:30')
    store, controller, key = _parked_owner(discovery, monkeypatch, managed_from=later)
    del store.rows['allowance_holds', key]['authority']
    discovery.user[field] = value
    unmatched = _changes('legacy_generation_unmatched')
    discovery.clock[0] = later
    assert controller.tick(later) == 1
    assert _changes('legacy_generation_unmatched') == unmatched + 1


def test_unmatched_plain_free_owner_reoffers_with_the_switch_off(discovery, monkeypatch):
    monkeypatch.setenv('BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED', 'off')
    later = stamp('2027-03-01T00:00:30')
    store, controller, key = _parked_owner(discovery, monkeypatch, managed_from=later)
    del store.rows['allowance_holds', key]['authority']
    unmatched = _changes('legacy_generation_unmatched')
    discovery.clock[0] = later
    assert controller.tick(later) == 1
    assert _changes('legacy_generation_unmatched') == unmatched + 1


def test_plain_free_needs_a_free_plan_and_no_grant_or_credit():
    assert allowance_hold.plain_free({'subscription': {'plan': 'basic'}})
    assert allowance_hold.plain_free({})
    assert not allowance_hold.plain_free({'subscription': {'plan': 'unlimited_v2', 'current_period_end': 1}})
    assert not allowance_hold.plain_free({'subscription': {'plan': 'basic'}, GRANT_FIELD: {'status': 'ended'}})
    assert not allowance_hold.plain_free({'subscription': {'plan': 'basic'}, SUPPORT_CREDIT_FIELD: {'seconds': 1}})


def test_reactivated_legacy_row_with_an_old_generation_holds_a_plain_free_owner(discovery, monkeypatch):
    # An owner row last acknowledged in August, before authority was stored,
    # reactivated by a unit parked in December: the stored generation is older
    # than the lookback, so the change is ambiguous; a plain free owner holds.
    monkeypatch.delenv('BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED', raising=False)
    january = stamp('2027-01-01T00:00:30')
    store, controller, key = _parked_owner(discovery, monkeypatch, managed_from=january)
    row = store.rows['allowance_holds', key]
    del row['authority']
    row['generation'] = generation(discovery.user, stamp('2026-08-15'))
    store.rows['jobs', 'held']['allowance_held_at'] = stamp('2026-12-31T23:58:00')
    row['cutoff'] = 0
    held, changed = _changes('legacy_free_held'), _changes('authority_changed')
    discovery.clock[0] = january
    assert controller.tick(january) == 0
    assert store.rows['jobs', 'held']['state'] == 'allowance_held'
    assert _changes('legacy_free_held') == held + 1
    assert _changes('authority_changed') == changed
    assert store.rows['allowance_holds', key]['authority']  # The next rollover is matched by authority.


def test_stored_authority_change_is_counted_as_authority_changed(discovery, monkeypatch):
    monkeypatch.delenv('BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED', raising=False)
    december = stamp('2026-12-01T00:00:30')
    store, controller, _ = _parked_owner(discovery, monkeypatch, managed_from=december)
    changed, held = _changes('authority_changed'), _changes('rollover_held')
    discovery.user['subscription'] = {'plan': 'unlimited_v2', 'status': 'active'}
    discovery.clock[0] = december
    assert controller.tick(december) == 1
    assert _changes('authority_changed') == changed + 1
    assert _changes('rollover_held') == held


def test_first_check_of_a_new_owner_is_counted(discovery, monkeypatch):
    monkeypatch.delenv('BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED', raising=False)
    first = _changes('first_check')
    _parked_owner(discovery, monkeypatch, managed_from=stamp('2026-12-01'))
    assert _changes('first_check') == first + 1


def test_literal_off_with_stored_authority_reoffers_and_counts(discovery, monkeypatch):
    monkeypatch.setenv('BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED', 'off')
    december = stamp('2026-12-01T00:00:30')
    store, controller, key = _parked_owner(discovery, monkeypatch, managed_from=december)
    assert store.rows['allowance_holds', key]['authority']
    reoffered = _changes('rollover_reoffered')
    discovery.clock[0] = december
    assert controller.tick(december) == 1
    assert _changes('rollover_reoffered') == reoffered + 1


def test_retried_acknowledge_counts_only_the_committed_attempt(discovery, monkeypatch):
    monkeypatch.delenv('BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED', raising=False)
    december = stamp('2026-12-01T00:00:30')
    store, controller, key = _parked_owner(discovery, monkeypatch, managed_from=december)
    commit = store.run

    def retry_once(body):
        if getattr(body, '__name__', '') == 'acknowledge' and not retried:
            retried.append(True)
            # A first attempt that read a different authority, then aborted.
            stale = MemoryStore()
            stale.rows = deepcopy(store.rows)
            stale.rows['allowance_holds', key]['authority'] = 'superseded'
            stale.run(body)
        return commit(body)

    retried = []
    store.run = retry_once
    changed, held = _changes('authority_changed'), _changes('rollover_held')
    discovery.clock[0] = december
    assert controller.tick(december) == 0
    assert retried
    assert _changes('rollover_held') == held + 1
    assert _changes('authority_changed') == changed


def test_rollover_switch_off_counts_the_reoffer(discovery, monkeypatch):
    monkeypatch.setenv('BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED', 'off')
    december = stamp('2026-12-01T00:00:30')
    store, controller, key = _parked_owner(discovery, monkeypatch, managed_from=december)
    del store.rows['allowance_holds', key]['authority']
    reoffered = _changes('rollover_reoffered')
    discovery.clock[0] = december
    assert controller.tick(december) == 1
    assert _changes('rollover_reoffered') == reoffered + 1


def test_prior_generations_match_the_legacy_digest_across_the_year_boundary():
    import hashlib
    import json

    user = {'subscription': {'plan': 'basic', 'status': 'active'}}
    december = stamp('2026-12-15')
    effective = effective_subscription_payload(
        user['subscription'], None, now=datetime.fromtimestamp(december, timezone.utc)
    )
    legacy = [user['subscription'], False, allowance_hold.campaign_enabled(), None, effective, '2026-12']
    stored = hashlib.sha256(json.dumps(legacy, sort_keys=True, default=str).encode()).hexdigest()
    assert stored in allowance_hold.prior_generations(user, stamp('2027-01-01T00:00:30'))


def test_prior_generations_cross_the_year_boundary():
    user = {'subscription': {'plan': 'basic', 'status': 'active'}}
    january = stamp('2027-01-01T00:00:30')
    prior = allowance_hold.prior_generations(user, january)
    assert generation(user, stamp('2026-12-31T23:59:00')) in prior
    assert generation(user, stamp('2026-10-15')) in prior
    assert generation(user, stamp('2026-09-15')) not in prior
    assert generation(user, january) not in prior


def test_generation_digest_is_unchanged_by_the_authority_split():
    import hashlib
    import json

    now = stamp('2026-11-14')
    user = {'subscription': {'plan': 'basic', 'status': 'active'}}
    effective = effective_subscription_payload(
        user['subscription'], None, now=datetime.fromtimestamp(now, timezone.utc)
    )
    legacy = [user['subscription'], False, allowance_hold.campaign_enabled(), None, effective, '2026-11']
    expected = hashlib.sha256(json.dumps(legacy, sort_keys=True, default=str).encode()).hexdigest()
    assert generation(user, now) == expected
    assert allowance_hold.authority(user, now) == allowance_hold.authority(user, stamp('2026-12-01'))
    assert allowance_hold.authority(user, now) != allowance_hold.authority(
        {'subscription': {'plan': 'unlimited_v2', 'status': 'active'}}, now
    )


def test_entitlement_still_compares_as_a_pair():
    result = allowance_hold.Entitlement('g', True, 'a')
    assert result == ('g', True) and result.authority == 'a'
    current, allowed = result
    assert (current, allowed) == ('g', True)

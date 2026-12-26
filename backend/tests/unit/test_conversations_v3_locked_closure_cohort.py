"""The locked-closure allowance can also be granted by the ``v3-locked-closure`` cohort, one owner at a time and without
a deploy. Everything the allowance does is tested in test_conversations_v3_derived_budget.py and does not change."""

import pytest

from config import rollout_cohorts as policy
from database import conversations_v3 as store, conversations_v3_leases as leases
from tests.unit.test_conversations_v3_claim_growth import UID, strict  # noqa: F401
from tests.unit.test_conversations_v3_derived_budget import plain_rows  # noqa: F401
from tests.unit.test_conversations_v3_derived_budget import R3, allowance, fragmented, heavy_commit, written
from tests.unit.test_conversations_v3_review import MemoryQuery
from utils import rollout_cohorts as runtime
from utils.conversations.v3 import Conflict

ENV = 'CONVERSATIONS_V3_LOCKED_CLOSURE_OWNERS'


@pytest.fixture
def members(monkeypatch):
    """The cohort as the loaders read it: the real resolver and cache over ``members[uid]`` (an error is an outage)."""
    rows = {}

    def read(uid):
        if isinstance(rows.get(uid), Exception):
            raise rows[uid]
        return {runtime.rollout_environment(): {name: True for name in rows.get(uid, ())}}

    monkeypatch.setattr(runtime, '_cache', runtime._TTLReads(read))
    monkeypatch.setattr(policy, '_membership_resolver', runtime._in_rollout_cohort)
    monkeypatch.delenv(ENV, raising=False)
    return rows


def load(uid='u', token=None):
    return store.load(uid, firestore_client=MemoryQuery(fragmented(30)), lease_token=token)


def test_the_cohort_is_empty_by_default_and_has_no_env_list(members):
    assert policy.COHORT_ENVS['v3-locked-closure']() == ''
    assert store.locked_closure_owner('u') is False


def test_a_member_loads_within_the_allowance_and_is_charged_for_it(members, monkeypatch):
    charged = allowance(monkeypatch, 20, owners='none')
    members['u'] = ['v3-locked-closure']
    _, existing, _ = load()
    assert len(existing) == 30 and charged == ['u']


@pytest.mark.parametrize('row', [(), ['v3-full-cards'], RuntimeError('outage')], ids=['nobody', 'other', 'unreadable'])
def test_anybody_else_keeps_the_origin_bound_and_is_not_charged(members, monkeypatch, row):
    charged = allowance(monkeypatch, 20, owners='none')
    members['u'] = row
    with pytest.raises(Conflict, match='v3_derived_budget'):
        load()
    assert charged == []


def test_the_secret_list_still_admits_its_owners_without_reading_the_cohort(members, monkeypatch):
    members['u'] = RuntimeError('must not be read')
    monkeypatch.setenv(ENV, '*')
    assert store.locked_closure_owner('u') is True
    assert not runtime._cache.entries


def test_taking_an_owner_off_restores_the_origin_bound_once_the_minute_is_over(members, monkeypatch):
    allowance(monkeypatch, 20, owners='none')
    members['u'] = ['v3-locked-closure']
    load()
    members['u'] = []
    runtime._cache.entries.clear()  # what the sixty-second lease does
    with pytest.raises(Conflict, match='v3_derived_budget'):
        load()


@pytest.mark.parametrize(
    'switch', ['LOCKED_DERIVED_ALLOWANCE', 'LOCKED_DERIVED_BYTES', 'LOCKED_MAX_BATCHES', 'LOCKED_DAILY_PASSES']
)
def test_the_kill_switches_stop_members_too(members, monkeypatch, switch):
    allowance(monkeypatch, 20, owners='none')
    members['u'] = ['v3-locked-closure']
    monkeypatch.setattr(store, switch, 0)
    with pytest.raises(Conflict, match='v3_derived_budget'):
        load()


def test_only_a_builder_pass_of_a_member_uses_the_allowance(members, monkeypatch):
    allowance(monkeypatch, 20, owners='none')
    members['u'] = ['v3-locked-closure']
    assert store._locked_allowance('u') != (0, 0)
    assert store._locked_allowance('u', key=store.BACKFILL_LEASE) == (0, 0)


# ---- the owner leaves the cohort, or it cannot be read, between the load and the save of one pass --------------


@pytest.fixture
def passes(monkeypatch):
    fresh = store.deque(maxlen=store._allowed_passes.maxlen)
    monkeypatch.setattr(store, '_allowed_passes', fresh)
    return fresh


def test_a_pass_that_loads_with_the_allowance_is_remembered_and_no_other_is(members, passes, monkeypatch):
    allowance(monkeypatch, 20, owners='none')
    with pytest.raises(Conflict):
        load(token='stranger')
    members['u'] = ['v3-locked-closure']
    runtime._cache.entries.clear()
    load(token='member')
    allowance(monkeypatch, 20, owners='none', counted=False)  # the day is spent: today's bound
    with pytest.raises(Conflict):
        load(token='spent')
    assert list(passes) == ['member']


@pytest.fixture
def left_after_load(members, passes, monkeypatch):
    """The pass loaded with the allowance; by its save the membership is ``members[UID]``."""
    acquire = leases.acquire
    monkeypatch.setattr(leases, 'acquire', lambda *a, **kw: passes.append(acquire(*a, **kw)) or passes[-1])
    return members


@pytest.mark.parametrize('row', [(), RuntimeError('outage')], ids=['removed', 'unreadable'])
@pytest.mark.parametrize('past_bound', ['rows', 'bytes'])
def test_its_save_still_stops_at_the_batch_cap_and_writes_nothing(
    strict, left_after_load, monkeypatch, row, past_bound  # noqa: F811
):
    left_after_load[UID] = row
    with pytest.raises(store.LockedBatchCap, match='v3_derived_budget'):
        heavy_commit(strict, monkeypatch, listed=False, past_bound=past_bound, cap=2)
    assert written(strict) == []


@pytest.mark.parametrize('row', [(), RuntimeError('outage')], ids=['removed', 'unreadable'])
def test_its_save_within_the_cap_is_written_whole(strict, left_after_load, monkeypatch, row):  # noqa: F811
    left_after_load[UID] = row
    preloaded = []
    monkeypatch.setattr(store, '_preload_batch_pointers', lambda uid, batch: preloaded.append(len(batch)))
    assert heavy_commit(strict, monkeypatch, listed=False, past_bound='rows', cap=3) == R3
    assert len(written(strict)) == 8 and preloaded == [3, 3, 2]


def test_a_save_of_a_pass_without_the_allowance_is_not_capped(strict, members, passes, monkeypatch):  # noqa: F811
    assert heavy_commit(strict, monkeypatch, listed=False, past_bound='rows', cap=1) == R3
    assert len(written(strict)) == 8

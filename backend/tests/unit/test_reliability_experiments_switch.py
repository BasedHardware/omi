"""The reliability experiments switch: per account from the Omi flag store, or a local override list.

``config.reliability_experiments.enabled(name, uid)`` is what every experiment call site asks.
``utils.reliability_flags`` is the store read bound behind it: direct on a thread, and from what was
last learned on an event loop, which never reads the store inline.
"""

import asyncio
import re
import threading
from pathlib import Path

import pytest

from config import reliability_experiments as experiments
from utils import executors, omi_flags, reliability_flags, rollout_cohorts

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv(experiments.ENV, raising=False)
    monkeypatch.setattr(experiments, '_resolver', None)
    monkeypatch.setattr(experiments, '_warmer', None)
    monkeypatch.setattr(experiments, '_rule_warmer', None)
    monkeypatch.setattr(experiments, '_everyone', None)
    monkeypatch.setattr(experiments, '_everyone_payload', None)
    monkeypatch.setattr(experiments, '_admitted_rules', None)
    monkeypatch.setattr(experiments, '_everyone_warmer', None)
    reliability_flags.reset()
    yield
    reliability_flags.reset()


def rules(monkeypatch, admitted):
    """A flag store whose rule ``key`` admits the uids in ``admitted[key]``; counts its reads."""
    reads = []

    def resolve(key, uid):
        reads.append((key, uid, threading.current_thread().name))
        if key not in admitted:
            return None
        return omi_flags.Resolved(uid in admitted[key])

    monkeypatch.setattr(omi_flags, 'resolve', resolve)
    monkeypatch.setattr(omi_flags, 'resolve_all', lambda keys, uid: {key: resolve(key, uid) for key in keys})
    monkeypatch.setattr(omi_flags, 'confirmed_seconds_ago', lambda: 0.0)
    return reads


def test_every_name_is_its_own_flag_key_and_is_registered_as_a_rollout():
    keys = {value for name, value in vars(experiments).items() if name.endswith('_FLAG_KEY')}
    assert keys == set(experiments.EXPERIMENTS)
    registry = (ROOT / 'config/feature-flags.yaml').read_text()
    for key in keys:
        row = next((line for line in registry.splitlines() if re.search(rf'"key":\s*"{key}"', line)), None)
        assert row is not None, key
        assert '"kind":"posthog"' in row.replace(' ', '') and '"lifecycle":"rollout"' in row.replace(' ', ''), key
        assert '"backend"' in row, key


def test_off_without_a_resolver_an_account_or_a_rule(monkeypatch):
    assert experiments.enabled('commit_wake', 'u') is False
    experiments.configure_resolver(lambda name, uid: True)
    assert experiments.enabled('commit_wake', None) is False
    assert experiments.enabled('commit_wake', '') is False
    assert experiments.enabled('commit_wake', 'u') is True
    with pytest.raises(KeyError):
        experiments.enabled('no_such_experiment', 'u')


def test_a_rule_admits_its_accounts_only(monkeypatch):
    experiments.configure_resolver(lambda name, uid: name == 'fast_end_feedback' and uid == 'in')
    assert experiments.enabled('fast_end_feedback', 'in') is True
    assert experiments.enabled('fast_end_feedback', 'out') is False
    assert experiments.enabled('end_open_conversation', 'in') is False
    assert experiments.any_enabled('in', 'end_open_conversation', 'fast_end_feedback') is True
    assert experiments.any_enabled('out', 'end_open_conversation', 'fast_end_feedback') is False


def test_a_failing_or_odd_resolver_reads_as_off():
    experiments.configure_resolver(lambda name, uid: 1 / 0)
    assert experiments.enabled('commit_wake', 'u') is False
    experiments.configure_resolver(lambda name, uid: 'yes')
    assert experiments.enabled('commit_wake', 'u') is False


def test_the_local_override_turns_a_name_on_for_every_account(monkeypatch):
    experiments.configure_resolver(lambda name, uid: pytest.fail('the override answers first'))
    monkeypatch.setenv(experiments.ENV, 'commit_wake, receipt_long_poll')
    assert experiments.enabled('commit_wake') is True
    assert experiments.enabled('receipt_long_poll', 'anyone') is True
    monkeypatch.setenv(experiments.ENV, 'all')
    assert all(experiments.enabled(name) for name in experiments.EXPERIMENTS)
    monkeypatch.setenv(experiments.ENV, 'comit_wake')
    assert experiments.unknown() == {'comit_wake'}


def test_no_deployed_environment_sets_the_local_override():
    for path in (ROOT / 'backend/deploy').rglob('*.yaml'):
        assert experiments.ENV not in path.read_text(), path
    for path in (ROOT / 'backend/charts').rglob('*.yaml'):
        assert experiments.ENV not in path.read_text(), path


def test_the_rollout_runtime_binds_the_flag_store_read(monkeypatch):
    rollout_cohorts.configure_rollout_runtime()
    assert experiments._resolver is reliability_flags.admits
    assert experiments._warmer is reliability_flags.warm
    assert experiments._everyone is reliability_flags.everyone
    assert experiments._everyone_payload is reliability_flags.everyone_payload
    # No store configured in a test process: every rule reads as absent, so everything is off.
    assert experiments.enabled('commit_wake', 'u') is False


def test_a_thread_reads_the_store_directly(monkeypatch):
    reads = rules(monkeypatch, {'commit_wake': {'in'}})
    assert reliability_flags.admits('commit_wake', 'in') is True
    assert reliability_flags.admits('commit_wake', 'out') is False
    assert reliability_flags.admits('fast_end_feedback', 'in') is False  # no rule
    assert [(key, uid) for key, uid, _ in reads] == [
        ('commit_wake', 'in'),
        ('commit_wake', 'out'),
        ('fast_end_feedback', 'in'),
    ]


def test_a_store_fault_reads_as_off(monkeypatch):
    monkeypatch.setattr(omi_flags, 'resolve', lambda key, uid: 1 / 0)
    assert reliability_flags.admits('commit_wake', 'in') is False


@pytest.mark.asyncio
async def test_an_event_loop_never_reads_the_store_inline(monkeypatch):
    reads = rules(monkeypatch, {'commit_wake': {'in'}})
    loop_thread = threading.current_thread().name
    # First check for the account in this process: off, and a worker thread goes to learn it.
    assert reliability_flags.admits('commit_wake', 'in') is False
    for _ in range(200):
        if reliability_flags.admits('commit_wake', 'in'):
            break
        await asyncio.sleep(0.01)
    assert reliability_flags.admits('commit_wake', 'in') is True
    assert reads and all(thread != loop_thread for _, _, thread in reads)
    # One task learned every rule of the account, whichever key was asked for.
    assert {key for key, uid, _ in reads if uid == 'in'} == set(experiments.EXPERIMENTS)


@pytest.mark.asyncio
async def test_warm_learns_the_account_before_the_first_check(monkeypatch):
    reads = rules(monkeypatch, {'fast_end_feedback': {'in'}})
    loop_thread = threading.current_thread().name
    await reliability_flags.warm('in')
    assert reliability_flags.admits('fast_end_feedback', 'in') is True
    assert all(thread != loop_thread for _, _, thread in reads)
    count = len(reads)
    await reliability_flags.warm('in')  # Learned a moment ago: no second read.
    assert len(reads) == count


@pytest.mark.asyncio
async def test_warm_waits_for_the_lookup_a_check_already_sent(monkeypatch):
    reads = rules(monkeypatch, {'fast_end_feedback': {'in'}})
    release = threading.Event()
    pool = executors.get_rollout_executor()
    for _ in range(pool._max_workers):
        pool.submit(release.wait, 5)  # The lookup stays queued, where a cancel would still take it back.
    assert reliability_flags.admits('fast_end_feedback', 'in') is False  # Sends the lookup.
    leaver, waiter = (asyncio.create_task(reliability_flags.warm('in')) for _ in range(2))
    await asyncio.sleep(0.01)
    leaver.cancel()
    await asyncio.gather(leaver, return_exceptions=True)
    release.set()
    await asyncio.wait_for(waiter, 5)
    assert reliability_flags.admits('fast_end_feedback', 'in') is True
    assert len(reads) == len(experiments.EXPERIMENTS)  # One lookup, not one per waiter.
    assert not reliability_flags._refreshing


@pytest.mark.asyncio
async def test_warming_a_single_rule_reuses_only_its_fresh_answer(monkeypatch):
    key = experiments.COMMIT_WAKE_FLAG_KEY
    admitted = {key: {'in'}}
    reads = rules(monkeypatch, admitted)
    clock = [1000.0]
    monkeypatch.setattr(reliability_flags, '_now', lambda: clock[0])
    reliability_flags.configure()
    await experiments.warm('in', key)
    assert experiments.enabled(key, 'in')
    await experiments.warm('in', key)
    assert [name for name, _, _ in reads] == [key]
    admitted[key].clear()
    clock[0] += reliability_flags.REFRESH_SECONDS
    await experiments.warm('in', key)
    assert not experiments.enabled(key, 'in')
    assert [name for name, _, _ in reads] == [key, key]
    assert all(thread != threading.current_thread().name for _, _, thread in reads)


@pytest.mark.asyncio
async def test_a_stale_answer_is_served_while_it_is_learned_again(monkeypatch):
    admitted = {'commit_wake': {'in'}}
    rules(monkeypatch, admitted)
    clock = [1000.0]
    monkeypatch.setattr(reliability_flags, '_now', lambda: clock[0])
    await reliability_flags.warm('in')
    assert reliability_flags.admits('commit_wake', 'in') is True
    admitted['commit_wake'] = set()  # The rule changes.
    clock[0] += reliability_flags.REFRESH_SECONDS + 1
    assert reliability_flags.admits('commit_wake', 'in') is True  # Served as held, refreshed behind.
    for _ in range(200):
        if not reliability_flags.admits('commit_wake', 'in'):
            break
        await asyncio.sleep(0.01)
    assert reliability_flags.admits('commit_wake', 'in') is False


@pytest.mark.asyncio
async def test_the_switch_warm_is_a_no_op_without_a_warmer_or_an_account():
    await experiments.warm('u')
    await experiments.warm(None)
    seen = []

    async def warmer(uid):
        seen.append(uid)
        raise RuntimeError('pool closed')

    experiments.configure_resolver(lambda name, uid: False, warmer)
    await experiments.warm('u')  # A failed warm never fails the caller.
    assert seen == ['u']


def test_held_answers_are_bounded(monkeypatch):
    rules(monkeypatch, {})
    monkeypatch.setattr(reliability_flags, 'MAX_ANSWERS', 4)
    for index in range(10):
        reliability_flags.admits('commit_wake', f'u{index}')
    assert len(reliability_flags._answers) == 4


# --- two rules that decide one thing together ------------------------------------------------------

PAIR = ('instant_live_text', 'vendor_recognizer_on_opened_app')


@pytest.mark.asyncio
async def test_a_pair_is_unknown_until_one_read_has_answered_both(monkeypatch):
    admitted = {PAIR[0]: {'in'}, PAIR[1]: {'in'}}
    rules(monkeypatch, admitted)
    reliability_flags.configure()
    await reliability_flags.warm('in', PAIR[0])  # A single answer, as a worker thread elsewhere learns it.
    assert experiments.enabled(PAIR[0], 'in') is True
    assert experiments.enabled_together(PAIR, 'in') is None
    await reliability_flags.warm('in')
    assert experiments.enabled_together(PAIR, 'in') == (True, True)
    admitted[PAIR[0]].clear()  # One of the two is learned again on its own: the pair stays the one that was read.
    await asyncio.to_thread(reliability_flags.admits, PAIR[0], 'in')
    assert experiments.enabled(PAIR[0], 'in') is False
    assert experiments.enabled_together(PAIR, 'in') == (True, True)


@pytest.mark.asyncio
async def test_a_stale_pair_is_served_while_it_is_learned_again(monkeypatch):
    admitted = {PAIR[0]: {'in'}}
    rules(monkeypatch, admitted)
    clock = [1000.0]
    monkeypatch.setattr(reliability_flags, '_now', lambda: clock[0])
    reliability_flags.configure()
    await reliability_flags.warm('in')
    admitted[PAIR[0]].clear()
    clock[0] += reliability_flags.REFRESH_SECONDS
    assert experiments.enabled_together(PAIR, 'in') == (True, False)
    await reliability_flags.warm('in')
    assert experiments.enabled_together(PAIR, 'in') == (False, False)


def test_a_thread_reads_a_pair_directly_and_a_fault_reads_as_unknown(monkeypatch):
    rules(monkeypatch, {PAIR[1]: {'in'}})
    reliability_flags.configure()
    assert experiments.enabled_together(PAIR, 'in') == (False, True)
    assert experiments.enabled_together(PAIR, None) == (False, False)
    monkeypatch.setattr(omi_flags, 'resolve_all', lambda keys, uid: 1 / 0)
    assert experiments.enabled_together(PAIR, 'in') is None
    monkeypatch.setenv(experiments.ENV, PAIR[0])
    assert experiments.enabled_together(PAIR, 'in') == (True, False)
    monkeypatch.setattr(experiments, '_admitted_rules', lambda uid, keys: 1 / 0)
    assert experiments.enabled_together(PAIR, 'in') == (True, False)


def test_held_passes_are_bounded(monkeypatch):
    rules(monkeypatch, {})
    monkeypatch.setattr(reliability_flags, 'MAX_ANSWERS', 4)
    for index in range(10):
        reliability_flags.admitted_rules(f'u{index}', PAIR)
    assert len(reliability_flags._passes) == 4


# --- a rule read once for every account (a choice a process cannot make per account) ---------------


def store_rules(monkeypatch, **docs):
    """A flag store snapshot holding these rule documents; counts the threads that read it."""
    readers = []
    held = omi_flags.Snapshot(1, {key: omi_flags.FlagRule.from_doc(key, doc) for key, doc in docs.items()})

    def snapshot():
        readers.append(threading.current_thread().name)
        return held

    monkeypatch.setattr(omi_flags, 'snapshot', snapshot)
    return readers


@pytest.mark.parametrize(
    'doc, everyone',
    [
        ({'active': True, 'rollout_percentage': 100}, True),
        ({'active': True, 'rollout_percentage': 100, 'allow_uids': ['a']}, True),
        ({'active': True, 'rollout_percentage': 99.9}, False),
        ({'active': True, 'rollout_percentage': 0, 'allow_uids': ['a', 'b']}, False),  # an allow list alone
        ({'active': False, 'rollout_percentage': 100}, False),
        ({'active': True, 'rollout_percentage': 100, 'deny_uids': ['x']}, False),
        ({'active': True, 'rollout_percentage': 100, 'platforms': ['ios']}, False),
        ({}, False),
    ],
)
def test_a_rule_admits_everyone_only_when_no_account_could_read_it_as_off(doc, everyone):
    rule = omi_flags.FlagRule.from_doc('batch_scan_pace', doc)
    assert omi_flags.admits_everyone(rule) is everyone
    if everyone:
        # Then no account reads it as off, whoever asks.
        assert all(omi_flags.evaluate(rule, f'stranger-{n}').enabled for n in range(200))


def test_for_everyone_is_off_without_a_resolver_a_rule_or_on_a_fault(monkeypatch):
    assert experiments.enabled_for_everyone('batch_scan_pace') is False
    experiments.configure_resolver(None, everyone=lambda name: 1 / 0)
    assert experiments.enabled_for_everyone('batch_scan_pace') is False
    experiments.configure_resolver(None, everyone=lambda name: 'yes')
    assert experiments.enabled_for_everyone('batch_scan_pace') is False
    experiments.configure_resolver(None, everyone=lambda name: name == 'batch_scan_pace')
    assert experiments.enabled_for_everyone('batch_scan_pace') is True
    assert experiments.enabled_for_everyone('commit_wake') is False
    with pytest.raises(KeyError):
        experiments.enabled_for_everyone('no_such_rule')


def test_the_local_override_reads_as_everyone(monkeypatch):
    monkeypatch.setenv(experiments.ENV, 'batch_scan_pace')
    assert experiments.enabled_for_everyone('batch_scan_pace') is True
    assert experiments.enabled_for_everyone('commit_wake') is False
    monkeypatch.setenv(experiments.ENV, 'all')
    assert experiments.enabled_for_everyone('commit_wake') is True


def test_a_thread_reads_the_rule_for_everyone_directly(monkeypatch):
    store_rules(
        monkeypatch,
        batch_scan_pace={'active': True, 'rollout_percentage': 100},
        commit_wake={'active': True, 'rollout_percentage': 25, 'allow_uids': ['in']},
    )
    assert reliability_flags.everyone('batch_scan_pace') is True
    assert reliability_flags.everyone('commit_wake') is False
    assert reliability_flags.everyone('fast_end_feedback') is False  # no rule
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: 1 / 0)
    assert reliability_flags.everyone('batch_scan_pace') is False  # a store fault reads as off


@pytest.mark.asyncio
async def test_an_event_loop_never_reads_the_rule_for_everyone_inline(monkeypatch):
    readers = store_rules(monkeypatch, batch_scan_pace={'active': True, 'rollout_percentage': 100})
    loop_thread = threading.current_thread().name
    # First check in this process: off, and a worker thread goes to learn it.
    assert reliability_flags.everyone('batch_scan_pace') is False
    for _ in range(200):
        if reliability_flags.everyone('batch_scan_pace'):
            break
        await asyncio.sleep(0.01)
    assert reliability_flags.everyone('batch_scan_pace') is True
    assert readers and loop_thread not in readers


@pytest.mark.asyncio
async def test_warming_the_rule_for_everyone_answers_the_first_check(monkeypatch):
    readers = store_rules(monkeypatch, batch_scan_pace={'active': True, 'rollout_percentage': 100})
    reliability_flags.configure()
    await experiments.warm_everyone('batch_scan_pace')
    assert experiments.enabled_for_everyone('batch_scan_pace') is True
    await experiments.warm_everyone('batch_scan_pace')  # Fresh: no second read.
    assert len(readers) == 1 and readers[0] != threading.current_thread().name
    monkeypatch.setattr(experiments, '_everyone_warmer', lambda name: 1 / 0)
    await experiments.warm_everyone('batch_scan_pace')  # A failed warm never fails the caller.


@pytest.mark.asyncio
async def test_a_stale_answer_for_everyone_is_served_while_it_is_learned_again(monkeypatch):
    store_rules(monkeypatch, batch_scan_pace={'active': True, 'rollout_percentage': 100})
    clock = [1000.0]
    monkeypatch.setattr(reliability_flags, '_now', lambda: clock[0])
    await asyncio.to_thread(reliability_flags.everyone, 'batch_scan_pace')
    store_rules(monkeypatch, batch_scan_pace={'active': True, 'rollout_percentage': 50})
    clock[0] += reliability_flags.REFRESH_SECONDS + 1
    assert reliability_flags.everyone('batch_scan_pace') is True  # what was last learned
    for _ in range(200):
        if not reliability_flags.everyone('batch_scan_pace'):
            break
        await asyncio.sleep(0.01)
    assert reliability_flags.everyone('batch_scan_pace') is False  # lowered below 100 %: off within a refresh


# --- a rule's payload, for a value every account shares ------------------------------------------

PAYLOAD = '{"interval_seconds": 120}'


def test_a_thread_reads_the_payload_only_of_a_rule_that_admits_everyone(monkeypatch):
    store_rules(
        monkeypatch,
        batch_scan_pace={'active': True, 'rollout_percentage': 100, 'payload': PAYLOAD},
        commit_wake={'active': True, 'rollout_percentage': 25, 'allow_uids': ['in'], 'payload': '{"x": 1}'},
        fresh_class_for_new_audio={'active': True, 'rollout_percentage': 100},
    )
    assert reliability_flags.everyone_payload('batch_scan_pace') == PAYLOAD
    assert reliability_flags.everyone_payload('commit_wake') is None  # admits some accounts, not everyone
    assert reliability_flags.everyone_payload('fresh_class_for_new_audio') is None  # on, and carries none
    assert reliability_flags.everyone_payload('fast_end_feedback') is None  # no rule
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: 1 / 0)
    assert reliability_flags.everyone_payload('batch_scan_pace') is None  # a store fault carries nothing
    assert reliability_flags.everyone('batch_scan_pace') is False


@pytest.mark.parametrize(
    'doc',
    [
        {'active': False, 'rollout_percentage': 100, 'payload': PAYLOAD},
        {'active': True, 'rollout_percentage': 99, 'payload': PAYLOAD},
        {'active': True, 'rollout_percentage': 100, 'deny_uids': ['x'], 'payload': PAYLOAD},
        {'active': True, 'rollout_percentage': 0, 'allow_uids': ['a'], 'payload': PAYLOAD},
    ],
)
def test_a_rule_that_is_not_on_for_everyone_carries_no_payload(monkeypatch, doc):
    store_rules(monkeypatch, batch_scan_pace=doc)
    assert reliability_flags.everyone_payload('batch_scan_pace') is None


@pytest.mark.asyncio
async def test_an_event_loop_never_reads_the_payload_inline(monkeypatch):
    readers = store_rules(monkeypatch, batch_scan_pace={'active': True, 'rollout_percentage': 100, 'payload': PAYLOAD})
    loop_thread = threading.current_thread().name
    # First check in this process: nothing known, and a worker thread goes to learn it.
    assert reliability_flags.everyone_payload('batch_scan_pace') is None
    for _ in range(200):
        if reliability_flags.everyone_payload('batch_scan_pace'):
            break
        await asyncio.sleep(0.01)
    assert reliability_flags.everyone_payload('batch_scan_pace') == PAYLOAD
    assert reliability_flags.everyone('batch_scan_pace') is True  # one read learned both
    assert readers and loop_thread not in readers


@pytest.mark.asyncio
async def test_an_edited_payload_is_served_stale_while_it_is_learned_again(monkeypatch):
    store_rules(monkeypatch, batch_scan_pace={'active': True, 'rollout_percentage': 100, 'payload': PAYLOAD})
    clock = [1000.0]
    monkeypatch.setattr(reliability_flags, '_now', lambda: clock[0])
    await asyncio.to_thread(reliability_flags.everyone_payload, 'batch_scan_pace')
    edited = '{"interval_seconds": 300}'
    store_rules(monkeypatch, batch_scan_pace={'active': True, 'rollout_percentage': 100, 'payload': edited})
    clock[0] += reliability_flags.REFRESH_SECONDS + 1
    assert reliability_flags.everyone_payload('batch_scan_pace') == PAYLOAD  # what was last learned
    for _ in range(200):
        if reliability_flags.everyone_payload('batch_scan_pace') == edited:
            break
        await asyncio.sleep(0.01)
    assert reliability_flags.everyone_payload('batch_scan_pace') == edited


def test_payload_for_everyone_is_none_without_a_resolver_a_payload_or_on_a_fault(monkeypatch):
    assert experiments.payload_for_everyone('batch_scan_pace') is None
    for answer in (lambda name: 1 / 0, lambda name: 120, lambda name: '', lambda name: None):
        experiments.configure_resolver(None, everyone_payload=answer)
        assert experiments.payload_for_everyone('batch_scan_pace') is None
    experiments.configure_resolver(None, everyone_payload=lambda name: PAYLOAD if name == 'batch_scan_pace' else None)
    assert experiments.payload_for_everyone('batch_scan_pace') == PAYLOAD
    assert experiments.payload_for_everyone('commit_wake') is None
    with pytest.raises(KeyError):
        experiments.payload_for_everyone('no_such_rule')


def test_the_local_override_switches_a_name_on_but_carries_no_payload(monkeypatch):
    monkeypatch.setenv(experiments.ENV, 'batch_scan_pace')
    assert experiments.enabled_for_everyone('batch_scan_pace') is True
    assert experiments.payload_for_everyone('batch_scan_pace') is None
    # Not even a payload a reachable flag store holds for that rule: the override's value is the default.
    experiments.configure_resolver(None, everyone_payload=lambda name: PAYLOAD)
    assert experiments.payload_for_everyone('batch_scan_pace') is None
    monkeypatch.setenv(experiments.ENV, 'all')
    assert experiments.payload_for_everyone('batch_scan_pace') is None
    monkeypatch.setenv(experiments.ENV, 'commit_wake')
    assert experiments.payload_for_everyone('batch_scan_pace') == PAYLOAD

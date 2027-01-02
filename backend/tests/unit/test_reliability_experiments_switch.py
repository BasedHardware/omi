"""The reliability experiments switch: per account from the Omi flag store, or a local override list.

``config.reliability_experiments.enabled(name, uid)`` is what every experiment call site asks.
``utils.reliability_flags`` is the store read bound behind it: direct on a thread, and from what was
last learned on an event loop, which never reads the store inline.
"""

import asyncio
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

import pytest

from config import reliability_experiments as experiments
from utils import omi_flags, reliability_flags, rollout_cohorts

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv(experiments.ENV, raising=False)
    monkeypatch.setattr(experiments, '_resolver', None)
    monkeypatch.setattr(experiments, '_warmer', None)
    monkeypatch.setattr(experiments, '_rule_warmer', None)
    monkeypatch.setattr(experiments, '_everyone', None)
    monkeypatch.setattr(experiments, '_everyone_payload', None)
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
    return reads


def test_every_name_is_its_own_flag_key_and_is_registered_with_a_live_lifecycle():
    keys = {value for name, value in vars(experiments).items() if name.endswith('_FLAG_KEY')}
    assert keys == set(experiments.EXPERIMENTS)
    registry = (ROOT / 'config/feature-flags.yaml').read_text()
    for key in keys:
        row = next((line for line in registry.splitlines() if re.search(rf'"key":\s*"{key}"', line)), None)
        assert row is not None, key
        assert '"kind":"posthog"' in row.replace(' ', ''), key
        assert re.search(r'"lifecycle":"(rollout|experiment|ops_kill)"', row.replace(' ', '')), key
        assert '"backend"' in row, key


def test_off_without_a_resolver_an_account_or_a_rule(monkeypatch):
    assert experiments.enabled('end_open_conversation', 'u') is False
    experiments.configure_resolver(lambda name, uid: True)
    assert experiments.enabled('end_open_conversation', None) is False
    assert experiments.enabled('end_open_conversation', '') is False
    assert experiments.enabled('end_open_conversation', 'u') is True
    with pytest.raises(KeyError):
        experiments.enabled('no_such_experiment', 'u')


def test_an_expired_experiment_reads_off_though_its_rule_is_still_on(monkeypatch):
    class Clock(datetime):
        at = datetime(2027, 1, 12, 23, 59, 59, tzinfo=timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls.at

    monkeypatch.setattr(experiments, 'datetime', Clock)
    monkeypatch.setattr(experiments, 'EXPERIMENT_EXPIRES', {'end_open_conversation': '2027-01-13'})
    experiments.configure_resolver(
        lambda name, uid: True,
        everyone=lambda name: True,
        rule_active=lambda name: True,
        everyone_payload=lambda name: '{}',
    )

    def reads(name):
        return (
            experiments.enabled(name, 'u'),
            experiments.enabled_for_everyone(name),
            experiments.running(name),
            experiments.payload_for_everyone(name),
        )

    assert reads('end_open_conversation') == (True, True, True, '{}')
    Clock.at = datetime(2027, 1, 13, tzinfo=timezone.utc)
    assert reads('end_open_conversation') == (False, False, False, None)
    assert reads('fast_end_feedback') == (True, True, True, '{}')


def test_every_end_date_belongs_to_a_name_this_module_reads():
    assert set(experiments.EXPERIMENT_EXPIRES) <= set(experiments.EXPERIMENTS)


def test_a_rule_admits_its_accounts_only(monkeypatch):
    experiments.configure_resolver(lambda name, uid: name == 'fast_end_feedback' and uid == 'in')
    assert experiments.enabled('fast_end_feedback', 'in') is True
    assert experiments.enabled('fast_end_feedback', 'out') is False
    assert experiments.enabled('end_open_conversation', 'in') is False
    assert experiments.any_enabled('in', 'end_open_conversation', 'fast_end_feedback') is True
    assert experiments.any_enabled('out', 'end_open_conversation', 'fast_end_feedback') is False


def test_a_failing_or_odd_resolver_reads_as_off():
    experiments.configure_resolver(lambda name, uid: 1 / 0)
    assert experiments.enabled('end_open_conversation', 'u') is False
    experiments.configure_resolver(lambda name, uid: 'yes')
    assert experiments.enabled('end_open_conversation', 'u') is False


def test_default_on_names_are_on_without_a_rule_and_off_only_by_an_explicit_false(monkeypatch):
    default_on = sorted(experiments.DEFAULT_ON)
    assert default_on == ['end_button_by_device', 'end_open_conversation', 'instant_live_text']
    reliability_flags.configure()

    async def on_loop_before_any_read():
        monkeypatch.setattr(reliability_flags, '_submit', lambda uid: None)
        return [experiments.enabled(name, 'u') for name in [*default_on, 'fast_end_feedback']]

    assert asyncio.run(on_loop_before_any_read()) == [True, True, True, False]

    rules(monkeypatch, {})
    assert [experiments.enabled(name, 'u') for name in [*default_on, 'fast_end_feedback']] == [True, True, True, False]

    def unreadable(key, uid):
        raise RuntimeError('store down')

    fallbacks = []
    monkeypatch.setattr(reliability_flags, 'record_fallback', lambda **fields: fallbacks.append(fields['to_mode']))
    monkeypatch.setattr(omi_flags, 'resolve', unreadable)
    assert [experiments.enabled(name, 'u') for name in [*default_on, 'fast_end_feedback']] == [True, True, True, False]
    assert fallbacks == ['default_on'] * 3

    for rule in (omi_flags.FlagRule(key='x', active=False), omi_flags.FlagRule(key='x', active=True)):
        monkeypatch.setattr(omi_flags, 'resolve', lambda key, uid, rule=rule: omi_flags.evaluate(rule, uid))
        assert not any(experiments.enabled(name, 'u') for name in default_on), rule


def test_a_default_on_name_follows_the_rule_in_memory_on_an_accounts_first_check(monkeypatch):
    key = experiments.END_OPEN_CONVERSATION_FLAG_KEY
    reliability_flags.configure()
    monkeypatch.setattr(reliability_flags, '_submit', lambda uid: None)
    monkeypatch.setattr(omi_flags, 'resolve', lambda *a: pytest.fail('an event loop never reads the store'))

    async def first_check():
        return experiments.enabled(key, 'u')

    for rule, want in (
        (omi_flags.FlagRule(key=key, active=True, rollout_percentage=100), True),
        (omi_flags.FlagRule(key=key, active=True, rollout_percentage=0), False),
        (omi_flags.FlagRule(key=key, active=False, rollout_percentage=100), False),
        (omi_flags.FlagRule(key=key, active=True, rollout_percentage=100, deny_uids=frozenset({'u'})), False),
    ):
        reliability_flags.reset()
        monkeypatch.setattr(omi_flags, 'held_snapshot', lambda rule=rule: omi_flags.Snapshot(1, {key: rule}))
        assert asyncio.run(first_check()) is want, rule


def test_the_local_override_turns_a_name_on_for_every_account(monkeypatch):
    experiments.configure_resolver(lambda name, uid: pytest.fail('the override answers first'))
    monkeypatch.setenv(experiments.ENV, 'end_open_conversation, receipt_long_poll')
    assert experiments.enabled('end_open_conversation') is True
    assert experiments.enabled('receipt_long_poll', 'anyone') is True
    monkeypatch.setenv(experiments.ENV, 'all')
    assert all(experiments.enabled(name) for name in experiments.EXPERIMENTS)
    monkeypatch.setenv(experiments.ENV, 'end_open_conversaton')
    assert experiments.unknown() == {'end_open_conversaton'}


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
    assert experiments.enabled('end_open_conversation', 'u') is False


def test_a_thread_reads_the_store_directly(monkeypatch):
    reads = rules(monkeypatch, {'end_open_conversation': {'in'}})
    assert reliability_flags.admits('end_open_conversation', 'in') is True
    assert reliability_flags.admits('end_open_conversation', 'out') is False
    assert reliability_flags.admits('fast_end_feedback', 'in') is False  # no rule
    assert [(key, uid) for key, uid, _ in reads] == [
        ('end_open_conversation', 'in'),
        ('end_open_conversation', 'out'),
        ('fast_end_feedback', 'in'),
    ]


def test_a_store_fault_reads_as_off(monkeypatch):
    monkeypatch.setattr(omi_flags, 'resolve', lambda key, uid: 1 / 0)
    assert reliability_flags.admits('end_open_conversation', 'in') is False


@pytest.mark.asyncio
async def test_an_event_loop_never_reads_the_store_inline(monkeypatch):
    reads = rules(monkeypatch, {'end_open_conversation': {'in'}})
    loop_thread = threading.current_thread().name
    # First check for the account in this process: off, and a worker thread goes to learn it.
    assert reliability_flags.admits('end_open_conversation', 'in') is False
    for _ in range(200):
        if reliability_flags.admits('end_open_conversation', 'in'):
            break
        await asyncio.sleep(0.01)
    assert reliability_flags.admits('end_open_conversation', 'in') is True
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
async def test_warming_a_single_rule_reuses_only_its_fresh_answer(monkeypatch):
    key = experiments.END_OPEN_CONVERSATION_FLAG_KEY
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
    admitted = {'end_open_conversation': {'in'}}
    rules(monkeypatch, admitted)
    clock = [1000.0]
    monkeypatch.setattr(reliability_flags, '_now', lambda: clock[0])
    await reliability_flags.warm('in')
    assert reliability_flags.admits('end_open_conversation', 'in') is True
    admitted['end_open_conversation'] = set()  # The rule changes.
    clock[0] += reliability_flags.REFRESH_SECONDS + 1
    assert reliability_flags.admits('end_open_conversation', 'in') is True  # Served as held, refreshed behind.
    for _ in range(200):
        if not reliability_flags.admits('end_open_conversation', 'in'):
            break
        await asyncio.sleep(0.01)
    assert reliability_flags.admits('end_open_conversation', 'in') is False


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
        reliability_flags.admits('end_open_conversation', f'u{index}')
    assert len(reliability_flags._answers) == 4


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
    rule = omi_flags.FlagRule.from_doc('batch_cleanup_pace', doc)
    assert omi_flags.admits_everyone(rule) is everyone
    if everyone:
        # Then no account reads it as off, whoever asks.
        assert all(omi_flags.evaluate(rule, f'stranger-{n}').enabled for n in range(200))


def test_for_everyone_is_off_without_a_resolver_a_rule_or_on_a_fault(monkeypatch):
    assert experiments.enabled_for_everyone('batch_cleanup_pace') is False
    experiments.configure_resolver(None, everyone=lambda name: 1 / 0)
    assert experiments.enabled_for_everyone('batch_cleanup_pace') is False
    experiments.configure_resolver(None, everyone=lambda name: 'yes')
    assert experiments.enabled_for_everyone('batch_cleanup_pace') is False
    experiments.configure_resolver(None, everyone=lambda name: name == 'batch_cleanup_pace')
    assert experiments.enabled_for_everyone('batch_cleanup_pace') is True
    assert experiments.enabled_for_everyone('end_open_conversation') is False
    with pytest.raises(KeyError):
        experiments.enabled_for_everyone('no_such_rule')


def test_the_local_override_reads_as_everyone(monkeypatch):
    monkeypatch.setenv(experiments.ENV, 'batch_cleanup_pace')
    assert experiments.enabled_for_everyone('batch_cleanup_pace') is True
    assert experiments.enabled_for_everyone('end_open_conversation') is False
    monkeypatch.setenv(experiments.ENV, 'all')
    assert experiments.enabled_for_everyone('end_open_conversation') is True


def test_a_thread_reads_the_rule_for_everyone_directly(monkeypatch):
    store_rules(
        monkeypatch,
        batch_cleanup_pace={'active': True, 'rollout_percentage': 100},
        end_open_conversation={'active': True, 'rollout_percentage': 25, 'allow_uids': ['in']},
    )
    assert reliability_flags.everyone('batch_cleanup_pace') is True
    assert reliability_flags.everyone('end_open_conversation') is False
    assert reliability_flags.everyone('fast_end_feedback') is False  # no rule
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: 1 / 0)
    assert reliability_flags.everyone('batch_cleanup_pace') is False  # a store fault reads as off


@pytest.mark.asyncio
async def test_an_event_loop_never_reads_the_rule_for_everyone_inline(monkeypatch):
    readers = store_rules(monkeypatch, batch_cleanup_pace={'active': True, 'rollout_percentage': 100})
    loop_thread = threading.current_thread().name
    # First check in this process: off, and a worker thread goes to learn it.
    assert reliability_flags.everyone('batch_cleanup_pace') is False
    for _ in range(200):
        if reliability_flags.everyone('batch_cleanup_pace'):
            break
        await asyncio.sleep(0.01)
    assert reliability_flags.everyone('batch_cleanup_pace') is True
    assert readers and loop_thread not in readers


@pytest.mark.asyncio
async def test_a_stale_answer_for_everyone_is_served_while_it_is_learned_again(monkeypatch):
    store_rules(monkeypatch, batch_cleanup_pace={'active': True, 'rollout_percentage': 100})
    clock = [1000.0]
    monkeypatch.setattr(reliability_flags, '_now', lambda: clock[0])
    await asyncio.to_thread(reliability_flags.everyone, 'batch_cleanup_pace')
    store_rules(monkeypatch, batch_cleanup_pace={'active': True, 'rollout_percentage': 50})
    clock[0] += reliability_flags.REFRESH_SECONDS + 1
    assert reliability_flags.everyone('batch_cleanup_pace') is True  # what was last learned
    for _ in range(200):
        if not reliability_flags.everyone('batch_cleanup_pace'):
            break
        await asyncio.sleep(0.01)
    assert reliability_flags.everyone('batch_cleanup_pace') is False  # lowered below 100 %: off within a refresh


# --- a rule's payload, for a value every account shares ------------------------------------------

PAYLOAD = '{"rows_per_second": 120}'


def test_a_thread_reads_the_payload_only_of_a_rule_that_admits_everyone(monkeypatch):
    store_rules(
        monkeypatch,
        batch_cleanup_pace={'active': True, 'rollout_percentage': 100, 'payload': PAYLOAD},
        end_open_conversation={'active': True, 'rollout_percentage': 25, 'allow_uids': ['in'], 'payload': '{"x": 1}'},
        fresh_class_for_new_audio={'active': True, 'rollout_percentage': 100},
    )
    assert reliability_flags.everyone_payload('batch_cleanup_pace') == PAYLOAD
    assert reliability_flags.everyone_payload('end_open_conversation') is None  # admits some accounts, not everyone
    assert reliability_flags.everyone_payload('fresh_class_for_new_audio') is None  # on, and carries none
    assert reliability_flags.everyone_payload('fast_end_feedback') is None  # no rule
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: 1 / 0)
    assert reliability_flags.everyone_payload('batch_cleanup_pace') is None  # a store fault carries nothing
    assert reliability_flags.everyone('batch_cleanup_pace') is False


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
    store_rules(monkeypatch, batch_cleanup_pace=doc)
    assert reliability_flags.everyone_payload('batch_cleanup_pace') is None


@pytest.mark.asyncio
async def test_an_event_loop_never_reads_the_payload_inline(monkeypatch):
    readers = store_rules(
        monkeypatch, batch_cleanup_pace={'active': True, 'rollout_percentage': 100, 'payload': PAYLOAD}
    )
    loop_thread = threading.current_thread().name
    # First check in this process: nothing known, and a worker thread goes to learn it.
    assert reliability_flags.everyone_payload('batch_cleanup_pace') is None
    for _ in range(200):
        if reliability_flags.everyone_payload('batch_cleanup_pace'):
            break
        await asyncio.sleep(0.01)
    assert reliability_flags.everyone_payload('batch_cleanup_pace') == PAYLOAD
    assert reliability_flags.everyone('batch_cleanup_pace') is True  # one read learned both
    assert readers and loop_thread not in readers


@pytest.mark.asyncio
async def test_an_edited_payload_is_served_stale_while_it_is_learned_again(monkeypatch):
    store_rules(monkeypatch, batch_cleanup_pace={'active': True, 'rollout_percentage': 100, 'payload': PAYLOAD})
    clock = [1000.0]
    monkeypatch.setattr(reliability_flags, '_now', lambda: clock[0])
    await asyncio.to_thread(reliability_flags.everyone_payload, 'batch_cleanup_pace')
    edited = '{"rows_per_second": 300}'
    store_rules(monkeypatch, batch_cleanup_pace={'active': True, 'rollout_percentage': 100, 'payload': edited})
    clock[0] += reliability_flags.REFRESH_SECONDS + 1
    assert reliability_flags.everyone_payload('batch_cleanup_pace') == PAYLOAD  # what was last learned
    for _ in range(200):
        if reliability_flags.everyone_payload('batch_cleanup_pace') == edited:
            break
        await asyncio.sleep(0.01)
    assert reliability_flags.everyone_payload('batch_cleanup_pace') == edited


def test_payload_for_everyone_is_none_without_a_resolver_a_payload_or_on_a_fault(monkeypatch):
    assert experiments.payload_for_everyone('batch_cleanup_pace') is None
    for answer in (lambda name: 1 / 0, lambda name: 120, lambda name: '', lambda name: None):
        experiments.configure_resolver(None, everyone_payload=answer)
        assert experiments.payload_for_everyone('batch_cleanup_pace') is None
    experiments.configure_resolver(
        None, everyone_payload=lambda name: PAYLOAD if name == 'batch_cleanup_pace' else None
    )
    assert experiments.payload_for_everyone('batch_cleanup_pace') == PAYLOAD
    assert experiments.payload_for_everyone('end_open_conversation') is None
    with pytest.raises(KeyError):
        experiments.payload_for_everyone('no_such_rule')


def test_the_local_override_switches_a_name_on_but_carries_no_payload(monkeypatch):
    monkeypatch.setenv(experiments.ENV, 'batch_cleanup_pace')
    assert experiments.enabled_for_everyone('batch_cleanup_pace') is True
    assert experiments.payload_for_everyone('batch_cleanup_pace') is None
    # Not even a payload a reachable flag store holds for that rule: the override's value is the default.
    experiments.configure_resolver(None, everyone_payload=lambda name: PAYLOAD)
    assert experiments.payload_for_everyone('batch_cleanup_pace') is None
    monkeypatch.setenv(experiments.ENV, 'all')
    assert experiments.payload_for_everyone('batch_cleanup_pace') is None
    monkeypatch.setenv(experiments.ENV, 'end_open_conversation')
    assert experiments.payload_for_everyone('batch_cleanup_pace') == PAYLOAD

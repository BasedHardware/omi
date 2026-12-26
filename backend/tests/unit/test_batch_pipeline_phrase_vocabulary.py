"""SCA-9157 PR 2: phrase vocabularies ride /authorize-compute to the worker's boost; no GPU, Redis or Firestore."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
import re
import threading
import time
from types import SimpleNamespace


import pytest

from config import reliability_experiments
from config.batch_pipeline_providers import provider_config
from utils.observability.firestore_request_reads import trace_request_reads
from diarizer import batch_pipeline_phrase_boost as pb
from diarizer.batch_pipeline_models import ParakeetWords
from tests.unit.test_batch_admission_stage_metric_is_scraped import (
    _keep_regexes,  # pyright: ignore[reportPrivateUsage]
)
from tests.unit.test_batch_pipeline_admission import setup, tokens
from tests.unit.test_batch_pipeline_phrase_boost import FakeBiasingASR, armed
from tests.unit.test_batch_pipeline_worker import item, setup_worker
from utils.batch_pipeline import admission, admission_vocabulary as av, compute_client
from utils.batch_pipeline.contracts import LeasedWork
from utils import omi_flags, reliability_flags
from utils.llm import known_spellings as ks
from utils.llm.known_spellings import UserVocabulary

from scripts.attach_cloud_run_gmp_sidecar import load_cloud_run_gmp

COHORT = reliability_experiments.PARAKEET_PHRASE_BOOST_FLAG_KEY


@pytest.fixture(autouse=True)
def _no_sink():  # pyright: ignore[reportUnusedFunction]
    compute_client.set_vocabulary_sink(None)
    yield
    compute_client.set_vocabulary_sink(None)


@pytest.fixture(autouse=True)
def rules(monkeypatch):
    """The flag store rule over an in-memory snapshot; it admits everyone unless a test changes it."""
    rules = {COHORT: omi_flags.FlagRule(COHORT, active=True, rollout_percentage=100)}
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(1, rules))
    monkeypatch.setattr(
        reliability_experiments, '_resolver', lambda key, uid: getattr(omi_flags.resolve(key, uid), 'enabled', False)
    )
    yield rules


def no_reads(uid):
    raise AssertionError('an owner outside the cohort must cost no read')


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def cache(loader, clock=None, **kwargs):
    return av.VocabularyCache(
        loader, executor=ThreadPoolExecutor(max_workers=av.MAX_INFLIGHT), clock=clock or Clock(), **kwargs
    )


# Server: bounded, cached and fail-open.


def test_entry_is_bounded_hashed_and_stable():
    first = av.entry(['Vesper Line', 'Multica', 7, ''])
    assert first['phrases'] == ['Vesper Line', 'Multica'] and len(first['hash']) == 16
    assert av.entry(['Vesper Line', 'Multica'])['hash'] == first['hash']
    assert av.entry(['Multica', 'Vesper Line'])['hash'] != first['hash']
    assert len(av.entry([f't{n}' for n in range(150)])['phrases']) == av.MAX_PHRASES
    assert av.entry([]) == {'hash': '', 'phrases': []}


def test_load_prefers_the_shared_entry_and_reads_firestore_without_memories(monkeypatch):
    stored, reads = {}, []
    monkeypatch.setattr(av.redis_db, 'get_generic_cache', lambda path: stored.get(path))
    monkeypatch.setattr(av.redis_db, 'set_generic_cache', lambda path, value, ttl: stored.__setitem__(path, value))

    def user_vocabulary(uid, preferences, **kwargs):
        trace_request_reads(9)
        reads.append((uid, preferences, kwargs))
        return UserVocabulary(explicit=[{'spelling': 'Vesper Line'}], people=[{'name': 'Nik'}])

    monkeypatch.setattr(av, 'user_vocabulary', user_vocabulary)
    before = av.VOCABULARY_READS.collect()[0].samples[0].value
    first = av.load('owner-a')
    assert first['phrases'] == ['Vesper Line', 'Nik']
    assert av.load('owner-a') == first  # Every other pod reuses the shared entry.
    assert av.VOCABULARY_READS.collect()[0].samples[0].value == before + 9
    assert len(reads) == 1
    assert reads[0][2]['include_memory'] is False and reads[0][2]['shared_seed'] is True
    assert reads[0][2]['strict'] is True


def test_a_degraded_source_read_is_never_cached_as_an_empty_vocabulary(monkeypatch):
    stored = {}
    monkeypatch.setattr(av.redis_db, 'get_generic_cache', lambda path: None)
    monkeypatch.setattr(av.redis_db, 'set_generic_cache', lambda path, value, ttl: stored.__setitem__(path, value))
    monkeypatch.setattr(ks, '_preference_terms', lambda uid, preferences: [])
    monkeypatch.setattr(ks.dream_store, 'vocabulary', lambda uid: [])

    def people_down(uid):
        raise RuntimeError('firestore unavailable')

    monkeypatch.setattr(ks, '_shared_people_spellings', people_down)
    with pytest.raises(RuntimeError):
        av.load('owner-a')
    assert stored == {}
    # Through the cache: the owner is omitted (the worker keeps its last vocabulary), never sent empty.
    assert asyncio.run(cache(av.load).lookup(['owner-a'], budget=1.0)) == {}


# Server: the owner cohort (rule batch_parakeet_phrase_boost) decides who gets phrases.

EMPTY = {'hash': '', 'phrases': []}


@pytest.mark.parametrize(
    'rule',
    [
        None,  # No rule.
        omi_flags.FlagRule(COHORT, active=False, rollout_percentage=100, allow_uids=frozenset({'owner-a'})),
        omi_flags.FlagRule(COHORT, active=True, rollout_percentage=0),
        omi_flags.FlagRule(COHORT, active=True, rollout_percentage=100, deny_uids=frozenset({'owner-a'})),
    ],
)
def test_owner_outside_the_cohort_gets_the_empty_entry_and_costs_no_read(rules, rule):
    rules.pop(COHORT)
    if rule is not None:
        rules[COHORT] = rule
    before = av.VOCABULARY.labels('outside_cohort')._value.get()  # pyright: ignore[reportPrivateUsage]
    assert asyncio.run(cache(no_reads).lookup(['owner-a'], budget=1.0)) == {'owner-a': EMPTY}
    assert av.VOCABULARY.labels('outside_cohort')._value.get() == before + 1  # pyright: ignore[reportPrivateUsage]


def test_outside_owners_get_the_empty_entry_even_past_the_deadline():
    c = cache(no_reads, admits=lambda uid: uid == 'inside')
    c.prefetch(['outside'])  # Admission's early prefetch starts no read either.
    assert asyncio.run(c.lookup(['outside', 'inside'], budget=-1.0)) == {'outside': EMPTY}


def test_an_unreadable_flag_store_reads_as_outside_the_cohort(monkeypatch):
    def down():
        raise RuntimeError('flag store unavailable')

    monkeypatch.setattr(omi_flags, 'snapshot', down)
    assert asyncio.run(cache(no_reads).lookup(['owner-a'], budget=1.0)) == {'owner-a': EMPTY}


def test_a_cold_owner_on_the_event_loop_reads_as_outside_until_learned(monkeypatch):
    monkeypatch.setattr(reliability_experiments, '_resolver', reliability_flags.admits)
    monkeypatch.setattr(reliability_flags, '_submit', lambda uid: None)  # The background learn lands later.
    reliability_flags.reset()
    try:
        c = cache(lambda uid: av.entry(['Vesper Line']))
        assert asyncio.run(c.lookup(['owner-a'], budget=1.0)) == {'owner-a': EMPTY}  # Never inline, never boosted.
        asyncio.run(reliability_flags.warm('owner-a', COHORT))
        assert asyncio.run(c.lookup(['owner-a'], budget=1.0))['owner-a']['phrases'] == ['Vesper Line']
    finally:
        reliability_flags.reset()


def test_allow_list_loads_only_the_named_owner(rules):
    rules[COHORT] = omi_flags.FlagRule(COHORT, active=True, allow_uids=frozenset({'david'}))
    loads = []

    def loader(uid):
        loads.append(uid)
        return av.entry(['Vesper Line'])

    got = asyncio.run(cache(loader).lookup(['david', 'someone-else'], budget=1.0))
    assert got == {'david': av.entry(['Vesper Line']), 'someone-else': EMPTY}
    assert loads == ['david']


def test_percentage_cohort_is_the_stable_owner_bucket(rules):
    rules[COHORT] = omi_flags.FlagRule(COHORT, active=True, rollout_percentage=10)
    owners = [f'owner-{n}' for n in range(400)]
    inside = {uid for uid in owners if omi_flags.rollout_hash(COHORT, uid) < 0.10}
    assert 20 < len(inside) < 60  # About 10 %.
    assert {uid for uid in owners if av.admitted(uid)} == inside


def test_turning_the_cohort_off_clears_the_workers_phrases_while_another_owner_stays_boosted(rules):
    rules[COHORT] = omi_flags.FlagRule(COHORT, active=True, allow_uids=frozenset({'o1', 'o2'}))
    owners = pb.OwnerVocabularies(lambda vocabulary: None)
    server = cache(lambda uid: av.entry([f'{uid} term']))  # Warm: the 60 s local cache still holds both.
    compute_client.set_vocabulary_sink(owners.offer)

    def call():
        reply = {
            'allowed': ['u1', 'u2'],
            'retry_after': {},
            'held_reason': {},
            'vocabularies': asyncio.run(server.lookup(['o1', 'o2'], budget=1.0)),
        }
        client(reply)([lease('u1', 'o1'), lease('u2', 'o2')])

    call()
    assert owners.of('o1') is not None and owners.of('o2') is not None
    rules[COHORT] = omi_flags.FlagRule(COHORT, active=True, allow_uids=frozenset({'o2'}))  # o1 leaves the cohort.
    call()
    assert owners.of('o1') is None  # The empty entry, not an omission: o1 decodes unboosted (bias id -1).
    assert owners.of('o2') == pb.Vocabulary('o2', av.entry(['o2 term'])['hash'], ('o2 term',))


def test_lookup_serves_cached_entries_until_the_ttl_then_reloads():
    calls, clock = [], Clock()

    def loader(uid):
        calls.append(uid)
        return av.entry([f'{uid}-{len(calls)}'])

    c = cache(loader, clock)
    first = asyncio.run(c.lookup(['a', 'a'], budget=1.0))
    assert first['a']['phrases'] == ['a-1'] and calls == ['a']
    assert asyncio.run(c.lookup(['a'], budget=1.0)) == first
    clock.now += av.LOCAL_TTL_SECONDS + 1
    assert asyncio.run(c.lookup(['a'], budget=1.0))['a']['phrases'] == ['a-2']


def test_failed_load_omits_the_owner_and_is_not_retried_every_call():
    calls, clock = [], Clock()

    def loader(uid):
        calls.append(uid)
        raise RuntimeError('firestore down')

    c = cache(loader, clock)
    assert asyncio.run(c.lookup(['a'], budget=1.0)) == {}
    assert asyncio.run(c.lookup(['a'], budget=1.0)) == {}
    assert calls == ['a']
    clock.now += av.FAILURE_TTL_SECONDS + 1
    asyncio.run(c.lookup(['a'], budget=1.0))
    assert calls == ['a', 'a']


def test_slow_load_never_holds_the_response_past_its_wait():
    release = threading.Event()

    def loader(uid):
        release.wait(5)
        return av.entry(['late'])

    c = cache(loader)

    async def run():
        started = time.monotonic()
        # The budget exceeds WAIT_SECONDS, so the response waits only WAIT_SECONDS.
        first = await c.lookup(['a'], budget=1.0)
        elapsed = time.monotonic() - started
        release.set()
        await asyncio.sleep(0.05)
        return first, elapsed, await c.lookup(['a'], budget=0.0)

    first, elapsed, later = asyncio.run(run())
    assert first == {} and av.WAIT_SECONDS <= elapsed < 4  # Never the loader's 5 s.
    assert later['a']['phrases'] == ['late']  # The load finished in the background for the next call.


def test_expired_deadline_serves_only_cached_entries():
    c = cache(lambda uid: av.entry(['x']))
    assert asyncio.run(c.lookup(['a'], budget=-1.0)) == {}


def test_inflight_loads_are_bounded():
    release = threading.Event()
    started = []

    def loader(uid):
        started.append(uid)
        release.wait(5)
        return av.entry(['x'])

    c = cache(loader)

    async def run():
        c.prefetch([f'o{n}' for n in range(av.MAX_INFLIGHT + 3)])
        inflight = len(c._inflight)  # pyright: ignore[reportPrivateUsage]
        release.set()
        await asyncio.sleep(0.05)
        return inflight

    assert asyncio.run(run()) == av.MAX_INFLIGHT


def test_header_opt_in_is_exact():
    assert av.requested({av.HEADER: '1'})
    assert not av.requested({})
    assert not av.requested({av.HEADER: 'true'})


# Server: admission decisions never depend on vocabularies.


class FakeVocabularies:
    def __init__(self, fail=False):
        self.prefetched, self.looked_up, self.fail = [], [], fail

    def prefetch(self, owners):
        self.prefetched.append(sorted(owners))

    async def lookup(self, owners, *, budget):
        self.looked_up.append(list(owners))
        if self.fail:
            raise AssertionError('lookup must not be reached by a decision')
        return {owner: av.entry(['Vesper Line']) for owner in owners}


def test_authorize_attaches_vocabularies_for_allowed_owners_only(monkeypatch):
    store, _, lease, _ = setup(monkeypatch)
    vocabularies = FakeVocabularies()
    result = asyncio.run(admission.authorize(store, tokens(lease), now=1, vocabularies=vocabularies))
    assert result['allowed'] == [lease.item.segment_id]
    assert vocabularies.prefetched == [[lease.item.owner_id]]
    assert result['vocabularies'] == {lease.item.owner_id: av.entry(['Vesper Line'])}


def test_opted_in_receipt_always_carries_the_field(monkeypatch):
    store, _, lease, _ = setup(monkeypatch)

    class Empty(FakeVocabularies):
        async def lookup(self, owners, *, budget):
            return {}

    result = asyncio.run(admission.authorize(store, tokens(lease), now=1, vocabularies=Empty()))
    assert result['allowed'] == [lease.item.segment_id] and result['vocabularies'] == {}


def test_authorize_without_the_opt_in_is_todays_receipt(monkeypatch):
    store, _, lease, _ = setup(monkeypatch)
    result = asyncio.run(admission.authorize(store, tokens(lease), now=1))
    assert result['allowed'] == [lease.item.segment_id]
    assert set(result) == {'allowed', 'retry_after', 'held_reason'}


def test_held_owner_gets_no_vocabulary(monkeypatch):
    store, _, lease, reserve = setup(monkeypatch)
    reserve.return_value = SimpleNamespace(allowed=False, retry_after=60)
    vocabularies = FakeVocabularies(fail=True)
    result = asyncio.run(admission.authorize(store, tokens(lease), now=1, vocabularies=vocabularies))
    assert result['allowed'] == [] and 'vocabularies' not in result
    assert vocabularies.looked_up == []


# Worker client: opt-in, lenient, backward compatible both ways.


def lease(segment, owner):
    work = SimpleNamespace(segment_id=segment, owner_id=owner)
    return LeasedWork(work, 'token', 0, 0.0)  # pyright: ignore[reportArgumentType]


def client(reply, seen=None):
    def send(request, timeout):
        if seen is not None:
            seen['header'] = request.get_header(compute_client.VOCABULARY_HEADER.capitalize())
        return BytesIO(json.dumps(reply).encode())

    return compute_client.ComputeClient('https://synthetic.invalid', 'synthetic', 'dev', token=lambda: 't', send=send)


RECEIPT = {'allowed': ['u1'], 'retry_after': {}, 'held_reason': {}}


def test_without_a_sink_no_header_is_sent_and_stray_vocabularies_are_dropped():
    seen = {}
    result = client({**RECEIPT, 'vocabularies': {'o1': {'hash': 'h', 'phrases': ['x']}}}, seen)([lease('u1', 'o1')])
    assert seen['header'] is None
    assert result == RECEIPT


def test_sink_receives_leased_owners_only_and_the_receipt_is_unchanged():
    got, seen = [], {}
    compute_client.set_vocabulary_sink(got.append)
    reply = {
        **RECEIPT,
        'vocabularies': {
            'o1': {'hash': 'h1', 'phrases': ['Vesper Line']},
            'foreign': {'hash': 'h2', 'phrases': ['x']},
            'bad': 'nope',
        },
    }
    result = client(reply, seen)([lease('u1', 'o1'), lease('u2', 'bad')])
    assert seen['header'] == '1'
    assert result == RECEIPT
    assert got == [{'o1': ('h1', ('Vesper Line',))}]


@pytest.mark.parametrize(
    'vocabularies',
    [
        'not a map',
        {'o1': {'hash': 7, 'phrases': ['x']}},
        {'o1': {'hash': 'h' * 65, 'phrases': ['x']}},
        {'o1': {'hash': 'h', 'phrases': ['x'] * 101}},
        {'o1': {'hash': 'h', 'phrases': ['x', 3]}},
    ],
)
def test_malformed_vocabularies_never_fail_the_receipt(vocabularies):
    got = []
    compute_client.set_vocabulary_sink(got.append)
    assert client({**RECEIPT, 'vocabularies': vocabularies})([lease('u1', 'o1')]) == RECEIPT
    assert got == []


def test_failing_sink_never_fails_the_receipt():
    def sink(_):
        raise RuntimeError('prepare queue broken')

    compute_client.set_vocabulary_sink(sink)
    reply = {**RECEIPT, 'vocabularies': {'o1': {'hash': 'h', 'phrases': ['x']}}}
    assert client(reply)([lease('u1', 'o1')]) == RECEIPT


def test_older_server_without_vocabularies_still_authorizes_and_forgets_allowed_owners():
    got = []
    compute_client.set_vocabulary_sink(got.append)
    assert client(RECEIPT)([lease('u1', 'o1'), lease('u2', 'held')]) == RECEIPT
    assert got == [{'o1': ('', ())}]  # Only allowed owners; a held one keeps its entry.


def test_server_rollback_never_leaves_stale_phrases_on_the_worker():
    owners = pb.OwnerVocabularies(lambda vocabulary: None)
    compute_client.set_vocabulary_sink(owners.offer)
    client({**RECEIPT, 'vocabularies': {'o1': {'hash': 'h1', 'phrases': ['Vesper Line']}}})([lease('u1', 'o1')])
    assert owners.of('o1') is not None
    client({**RECEIPT, 'vocabularies': {}})([lease('u1', 'o1')])
    assert owners.of('o1') is not None  # Present but empty: the load is pending, keep the last one.
    client(RECEIPT)([lease('u1', 'o1')])
    assert owners.of('o1') is None  # No field at all: the server cannot send vocabularies.


def test_receipt_cap_grows_only_for_a_worker_that_asked():
    big = {**RECEIPT, 'vocabularies': {'o1': {'hash': 'h', 'phrases': ['p' * 60] * 100}}, 'pad': 'x' * 70000}
    with pytest.raises(compute_client.InvalidReceipt, match='oversized'):
        client(big)([lease('u1', 'o1')])
    compute_client.set_vocabulary_sink(lambda _: None)
    assert client(big)([lease('u1', 'o1')])['allowed'] == ['u1']


# Worker: owner registry, off-GPU prepare and row alignment.


def test_owner_vocabularies_prepare_off_the_caller_thread_and_forget_empty_ones():
    threads, done = [], threading.Event()

    def prepare(vocabulary):
        threads.append(threading.current_thread().name)
        done.set()

    owners = pb.OwnerVocabularies(prepare)
    owners.offer({'o1': ('h1', ('Vesper  Line', 'Vesper Line', 3))})  # pyright: ignore[reportArgumentType]
    assert owners.of('o1') == pb.Vocabulary('o1', 'h1', ('Vesper Line',))
    assert done.wait(2) and threads == ['phrase-boost-prepare']
    owners.offer({'o1': ('', ())})
    assert owners.of('o1') is None


def test_owner_vocabularies_are_bounded():
    owners = pb.OwnerVocabularies(lambda v: None, max_owners=2)
    for n in range(3):
        owners.offer({f'o{n}': ('h', ('x',))})
    assert owners.of('o0') is None and owners.of('o2') is not None


def test_unarmed_words_resolve_no_vocabulary():
    words = ParakeetWords(FakeBiasingASR(), cuda_graphs=True, boost=None)
    assert words.vocabularies is None and words.vocabulary_of('o1') is None


def test_offered_vocabulary_is_prepared_then_boosts_only_its_owners_row(monkeypatch):
    model = FakeBiasingASR()
    words = armed(model, monkeypatch)
    assert words.vocabularies is not None and words.boost is not None
    phrase_boost = words.boost[0]
    words.vocabularies.offer({'alice': ('alice-v1', ('Vesper Line',))})
    deadline = time.monotonic() + 2
    while ('alice', 'alice-v1') not in phrase_boost.prepared_keys and time.monotonic() < deadline:
        time.sleep(0.01)
    assert ('alice', 'alice-v1') in phrase_boost.prepared_keys  # Built before ASR, off the GPU thread.
    words.transcribe_batch([[0.0], [0.0]], biasing=[words.vocabulary_of('bob'), words.vocabulary_of('alice')])
    (ids,) = model.seen_ids
    assert ids[0] == pb.UNBOOSTED and ids[1] != pb.UNBOOSTED


class BoostedWords:
    def __init__(self):
        self.vocabularies = pb.OwnerVocabularies(lambda vocabulary: None)
        self.biasing = []

    def transcribe_batch(self, samples, biasing=None):
        self.biasing.append(biasing)
        return [[{'word': 'hello', 'timestamp': [0.1, 0.2]}] for _ in samples]


def test_asr_call_site_passes_one_vocabulary_per_row_for_mixed_owners():
    words = BoostedWords()
    words.vocabularies.offer({'owner-long': ('h-long', ('Vesper Line',))})
    alice = words.vocabularies.of('owner-long')
    assert alice is not None
    worker, *_ = setup_worker(words_providers={'parakeet': words})
    worker.process_batch([item('long', 4), item('short', 2)])
    # Rows are length-sorted: short (unboosted) first, then long.
    assert words.biasing == [[None, alice]]


def test_asr_call_site_is_unchanged_without_an_armed_boost():
    worker, words, *_ = setup_worker()
    worker.process_batch([item('a', 2)])
    assert words.calls == [[2]]  # The plain provider is called exactly as before, with no biasing argument.


def test_vocabulary_counter_survives_the_backend_integration_keep_rule():
    profile = Path(__file__).resolve().parents[2] / 'deploy/cloud_run_gmp_backend_integration.yaml'
    regexes = list(_keep_regexes(load_cloud_run_gmp(profile)))
    name = av.VOCABULARY._name + '_total'  # pyright: ignore[reportPrivateUsage]
    assert name == 'omi_batch_pipeline_admission_vocabulary_total'
    assert any(re.fullmatch(regex, name) for regex in regexes)


def test_biasing_for_requires_a_real_owner_registry():
    assert pb.biasing_for(SimpleNamespace(vocabularies=object())) is None
    assert pb.biasing_for(SimpleNamespace()) is None


def test_canary_deadline_blocks_header_cached_bias_and_rearm(monkeypatch):
    from_time = int(time.time()) - 14400
    monkeypatch.setenv('BATCH_PIPELINE_PHRASE_CANARY_STARTED_AT', str(from_time))
    monkeypatch.setenv('BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED', 'true')
    assert not provider_config().parakeet_phrase_boosting
    model = FakeBiasingASR()
    words = armed(model, monkeypatch)
    assert words.vocabularies is not None
    compute_client.set_vocabulary_sink(words.vocabularies.offer)
    words.vocabularies.offer({'one': ('hash', ('Synthetic',))})
    seen = {}
    client(RECEIPT, seen)([lease('u1', 'one')])
    assert seen['header'] is None
    vocabulary = words.vocabulary_of('one')
    assert vocabulary is not None
    words.transcribe_batch([[0.0]], biasing=[vocabulary])
    assert model.seen_ids == [[pb.UNBOOSTED]]


def test_owner_cache_mismatch_refuses_bias(monkeypatch):
    owners = pb.OwnerVocabularies(lambda vocabulary: None)
    owners.offer({'one': ('version', ('Synthetic',))})
    stored = owners.of('one')
    assert stored is not None
    monkeypatch.setitem(owners._latest, 'two', stored)  # pyright: ignore[reportPrivateUsage]
    assert owners.of('two') is None

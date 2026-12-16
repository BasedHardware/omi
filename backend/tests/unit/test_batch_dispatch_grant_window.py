"""SCA-5987 PR C: the lease-grant validity window for the GPU submit recheck, shipped off.

At 0 (the production value until David records a window) every submit rechecks exactly as
before; only the grant-age histogram is new. At 15 or 60 a submit skips the synchronous
recheck only for a unit whose lease-time admission, measured from before its request was
sent, is at most that old and whose lease is not known lost. The persist fence is unchanged,
so an erase inside the window still yields no committed output.
"""

from dataclasses import replace
import time

import pytest
from prometheus_client import REGISTRY

from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
from config.batch_pipeline import dispatch_grant_max_age_seconds
from utils.batch_pipeline import pump as module
from utils.batch_pipeline.contracts import HeldWork, LeasedWork, PoolCapacity, WorkResult
from utils.batch_pipeline.dispatch_receipts import GrantReceipts
from utils.batch_pipeline.pump import Pump
from utils.batch_pipeline.scheduler import Scheduler

ENV = 'BATCH_PIPELINE_DISPATCH_GRANT_MAX_AGE_SECONDS'
AGE = 'omi_batch_pipeline_dispatch_grant_age_seconds'
WINDOW = 'omi_batch_pipeline_dispatch_grant_window_total'


def ages_observed():
    return REGISTRY.get_sample_value(f'{AGE}_count') or 0.0


def window(outcome):
    return REGISTRY.get_sample_value(WINDOW, {'outcome': outcome}) or 0.0


def lease(segment, owner='owner0', token='token'):
    return LeasedWork(item(segment, owner=owner), token, 0, time.time() + 60)


@pytest.mark.parametrize(
    'raw,expected',
    [('', 0), ('0', 0), ('15', 15), ('60', 60), ('30', 0), ('120', 0), (' 15', 0), ('15 ', 0), ('true', 0), ('-1', 0)],
)
def test_only_the_exact_strings_15_and_60_open_the_window(monkeypatch, raw, expected):
    monkeypatch.setenv(ENV, raw)
    assert dispatch_grant_max_age_seconds() == expected


def test_unset_means_zero(monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    assert dispatch_grant_max_age_seconds() == 0


class Submitting:
    """A worker that submits each microbatch through the pump's authorize_dispatch."""

    def __init__(self, batches=None):
        self.batches = batches
        self.answers = []

    def process_batch(self, items, *, authorize_dispatch=None):
        batches = self.batches or [[v.segment_id for v in items]]
        for batch in batches:
            self.answers.append(authorize_dispatch(set(batch)))
        return [WorkResult(v.segment_id, f'gs://synthetic/{v.segment_id}') for v in items]


class GrantAware(Submitting):
    """A worker that can enforce grants at its model handoff: it accepts dispatch_receipts."""

    def __init__(self):
        super().__init__()
        self.receipts = []

    def process_batch_deferred(self, items, *, authorize_dispatch=None, prepared=None, dispatch_receipts=None):
        self.receipts.append(dispatch_receipts)
        if dispatch_receipts is None:
            return self.process_batch(items, authorize_dispatch=authorize_dispatch)
        return [WorkResult(v.segment_id, f'gs://synthetic/{v.segment_id}') for v in items]


class Counting:
    """authorize-compute double: the first call per flight is the lease-time admission."""

    def __init__(self):
        self.calls = []

    def __call__(self, leases):
        segments = [v.item.segment_id for v in leases]
        self.calls.append(segments)
        return {'allowed': segments}


def flight(worker, client, units=3, pump_class=Pump):
    queue = Scheduler(MemoryStore())
    for n in range(units):
        queue.enqueue(item(f'unit{n}', owner=f'owner{n}'), time.time())
    return pump_class(queue, worker, capacity=lambda: PoolCapacity(time.time(), units), authorize_compute=client)


@pytest.mark.asyncio
@pytest.mark.parametrize('worker_class', [Submitting, GrantAware])
async def test_window_off_rechecks_every_submit_and_records_grant_ages(monkeypatch, worker_class):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    monkeypatch.setenv(ENV, '0')
    client, worker = Counting(), worker_class()
    before_ages, before_skipped = ages_observed(), window('skipped')
    assert await flight(worker, client).run_once() == 3
    # Today's calls exactly: lease-time admission, then one synchronous recheck carrying every unit.
    assert len(client.calls) == 2 and sorted(client.calls[1]) == ['unit0', 'unit1', 'unit2']
    assert worker.answers == [{f'unit{n}': None for n in range(3)}]
    assert getattr(worker, 'receipts', [None]) == [None]
    assert ages_observed() - before_ages == 3
    assert window('skipped') == before_skipped


@pytest.mark.asyncio
@pytest.mark.parametrize('value', ['15', '60'])
async def test_window_on_hands_this_flights_grants_to_the_worker(monkeypatch, value):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    monkeypatch.setenv(ENV, value)
    client, worker = Counting(), GrantAware()
    started = time.monotonic()
    assert await flight(worker, client).run_once() == 3
    [grants] = worker.receipts
    assert isinstance(grants, GrantReceipts) and grants.max_age == int(value)
    assert grants.closed
    for n in range(3):
        outcome, sent = grants.answer(f'unit{n}')
        assert outcome == 'allowed' and started <= sent <= time.monotonic()
    # The pump itself skips nothing: the worker decides at its model handoff.
    assert len(client.calls) == 1


@pytest.mark.asyncio
async def test_window_on_without_a_handoff_aware_worker_rechecks_every_submit(monkeypatch):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    monkeypatch.setenv(ENV, '60')
    client, worker = Counting(), Submitting()
    assert await flight(worker, client).run_once() == 3
    assert len(client.calls) == 2


@pytest.mark.asyncio
async def test_go_flights_never_take_grants(monkeypatch):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    monkeypatch.setenv(ENV, '60')

    class GoFlight(Pump):
        def _receipts_ineligible(self, leases):
            return 'go_flight'

    client, worker = Counting(), GrantAware()
    assert await flight(worker, client, pump_class=GoFlight).run_once() == 3
    assert worker.receipts == [None] and len(client.calls) == 2


def test_window_off_coverage_counts_unknown_and_lost_and_never_fails(monkeypatch):
    now = time.monotonic()
    leases = [lease('known'), lease('unknown'), lease('lost')]
    before = {o: window(o) for o in ('unknown', 'lost')}
    ages = ages_observed()
    Pump._observe_grants(leases, {'known': now, 'lost': now}, {'lost'})
    assert ages_observed() - ages == 1
    assert {o: window(o) - before[o] for o in before} == {'unknown': 1, 'lost': 1}
    Pump._observe_grants(leases, None, set())  # broken input: observation never raises


@pytest.mark.asyncio
async def test_grant_age_is_measured_from_before_the_request_was_sent():
    entered = {}

    def slow(leases):
        entered['at'] = time.monotonic()
        time.sleep(0.2)  # the server decides some time after the request left
        return {'allowed': [v.item.segment_id for v in leases]}

    pump = Pump(Scheduler(MemoryStore()), object(), authorize_compute=slow)
    sent = {}
    leases = [lease('unit0'), lease('unit1', owner='owner1')]
    await pump._authorize_flight_timed(leases, sent=sent)
    assert set(sent) == {'unit0', 'unit1'}
    # Recorded before the call, never at the answer: age can only over-count.
    assert all(at <= entered['at'] for at in sent.values())
    assert time.monotonic() - max(sent.values()) >= 0.2


@pytest.mark.asyncio
async def test_a_refused_or_failed_lease_time_call_records_no_grant():
    def refuse(leases):
        return {'allowed': [], 'held_reason': {v.item.segment_id: 'allowance_exhausted' for v in leases}}

    def fail(leases):
        raise OSError('compute HTTP 503')

    for client in (refuse, fail):
        sent = {}
        await Pump(Scheduler(MemoryStore()), object(), authorize_compute=client)._authorize_flight_timed(
            [lease('unit0')], sent=sent
        )
        assert sent == {}


# ---- the worker enforces the window at the model handoff and downstream ----


@pytest.fixture
def grant_counts(monkeypatch):
    from utils.batch_pipeline import worker_metrics

    monkeypatch.setenv('STT_CAP_OFFLINE_ENFORCEMENT', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_EMPTY_ASR_SAFETY_NET_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_DIARIZE_SPEECH_ONLY_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_SHORT_SPEECH_SINGLE_ENABLED', 'false')
    seen = {'window': [], 'ages': []}
    monkeypatch.setattr(
        worker_metrics, 'dispatch_grant_window', lambda outcome, amount=1: seen['window'].extend([outcome] * amount)
    )
    monkeypatch.setattr(worker_metrics, 'dispatch_grant_age', lambda seconds: seen['ages'].append(seconds))
    return seen


def grant_flow(granted, *, window=15, start=0.0, lost=None):
    from tests.unit.fixtures.grant_flow import Flow

    flow = Flow()
    flow.clock.now = start
    lost = set() if lost is None else lost
    grants = GrantReceipts(granted, window, lost=lambda s: s in lost, clock=flow.clock)
    return flow, grants


def work_items(*keys):
    from tests.unit.fixtures.grant_flow import unit

    return [unit(key, 2.0 + n) for n, key in enumerate(keys)]


def test_fresh_grants_launch_and_diarize_with_no_synchronous_call(grant_counts):
    flow, grants = grant_flow({'a': 0.0, 'b': 0.0}, start=5.0)
    results = flow.worker().process_batch(
        work_items('a', 'b'), authorize_dispatch=flow.authorize, dispatch_receipts=grants
    )
    assert {r.outcome for r in results} == {'success'}
    assert [event[0] for event in flow.log] == ['asr', 'diarize', 'diarize']
    # Skips count once each, at the accepted handoff; ages are read at assembly.
    assert grant_counts['window'] == ['skipped', 'skipped'] and grant_counts['ages'] == [5.0, 5.0]


def test_a_grant_that_crosses_the_window_waiting_for_a_siblings_call_is_converted_before_launch(grant_counts):
    """Margin r2 1: a is 14 s old at assembly, b's synchronous call takes 2 s, so a would launch at
    16 s. The handoff refuses, both rows take one synchronous call, and the model launches once."""
    flow, grants = grant_flow({'a': 0.0}, start=14.0)
    flow.sync_delay = 2.0
    flow.holds['a'] = 'allowance_exhausted'  # the server's answer when asked again
    results = flow.worker().process_batch(
        work_items('a', 'b'), authorize_dispatch=flow.authorize, dispatch_receipts=grants
    )
    by_id = {r.segment_id: r for r in results}
    assert by_id['a'] == HeldWork('a', reason='allowance_exhausted')
    assert by_id['b'].outcome == 'success'
    assert [event[1] for event in flow.events('sync')] == [('b',), ('a', 'b')]
    asr = flow.events('asr')
    assert len(asr) == 1 and asr[0][1] == (3.0,)  # only b reaches the model
    assert sorted(grant_counts['window']) == ['too_old', 'unknown']
    assert 'skipped' not in grant_counts['window']


def test_a_lease_lost_while_waiting_for_a_siblings_call_never_launches(grant_counts):
    """Margin r2 1: a is fresh at assembly and loses its lease during b's call: held, never launched."""
    lost = set()
    flow, grants = grant_flow({'a': 0.0}, start=1.0, lost=lost)

    def authorize(segments):
        lost.add('a')
        return flow.authorize(segments)

    results = flow.worker().process_batch(work_items('a', 'b'), authorize_dispatch=authorize, dispatch_receipts=grants)
    by_id = {r.segment_id: r for r in results}
    assert isinstance(by_id['a'], HeldWork) and by_id['b'].outcome == 'success'
    assert all(event[1] == (3.0,) for event in flow.events('asr'))
    assert 'launch_lost' in grant_counts['window'] and 'skipped' not in grant_counts['window']


@pytest.mark.parametrize('when', ['post_asr', 'before_diarize'])
def test_a_grant_that_expires_after_asr_is_rechecked_and_denied_before_diarization(grant_counts, when):
    """Margin r2 2: ASR launches inside the window; the grant expires before diarization, the
    synchronous check there denies, and nothing is diarized or persisted for that unit."""
    from tests.unit.fixtures.grant_flow import RATE, ProviderConfig

    flow, grants = grant_flow({'a': 0.0}, start=10.0)
    flow.holds['a'] = 'privacy_blocked'
    packed_calls = []

    def single_speaker(item, samples, words):
        if when == 'before_diarize':
            flow.clock.now += 6.0  # assembly outlasts the window
        return None

    class Packed:
        def segment(self, samples_list):
            return [('features', len(s)) for s in samples_list]

        def vad_spans(self, samples, features):
            return [(0, len(samples) / RATE)]

        def diarize_many(self, entries):
            packed_calls.append(len(entries))
            flow.clock.now += 6.0  # the packed pass outlasts the window, then falls back
            return [None for _ in entries]

    if when == 'post_asr':
        flow.stall_inside_model = 6.0
    saved = {}
    worker = flow.worker(
        saved=saved,
        single_speaker=single_speaker,
        flight_models=Packed(),
        config=ProviderConfig(),
    )
    results = worker.process_batch(work_items('a'), authorize_dispatch=flow.authorize, dispatch_receipts=grants)
    assert results == [HeldWork('a', reason='privacy_blocked')]
    assert not flow.events('diarize') and 'a' not in saved
    assert [event[1] for event in flow.events('sync')] == [('a',)]
    assert grant_counts['window'] == ['skipped']
    assert packed_calls == []  # a carried unit never enters the unfenced packed pass


def test_the_full_audio_retry_after_a_compacted_pass_is_fenced(grant_counts, monkeypatch):
    """Margin r2-ack 1: the compacted pass starts at 14 s (N=15) and returns empty at 16 s; the
    full-audio retry is fenced, denied, and nothing is persisted. One model call only."""
    from tests.unit.fixtures.grant_flow import unit

    monkeypatch.setenv('BATCH_PIPELINE_DIARIZE_SPEECH_ONLY_ENABLED', 'true')
    flow, grants = grant_flow({'a': 0.0}, start=14.0)
    flow.holds['a'] = 'privacy_blocked'
    calls = []

    def diarize(samples):
        calls.append(len(samples))
        flow.clock.now += 2.0
        return {'turns': []}  # empty with words: the worker retries on full audio

    saved = {}
    worker = flow.worker(saved=saved, vad=lambda samples: [(0.0, 0.5)], diarizers={'pyannote': diarize})
    results = worker.process_batch([unit('a', 10.0)], authorize_dispatch=flow.authorize, dispatch_receipts=grants)
    assert results == [HeldWork('a', reason='privacy_blocked')]
    assert len(calls) == 1 and calls[0] < 10 * 16000  # the compacted pass only
    assert [event[1] for event in flow.events('sync')] == [('a',)] and 'a' not in saved


class Packed:
    def __init__(self, calls):
        self.calls = calls

    def segment(self, samples_list):
        return [('features', len(s)) for s in samples_list]

    def vad_spans(self, samples, features):
        return [(0, len(samples) / 16000)]

    def diarize_many(self, entries):
        self.calls.append([len(samples) / 16000 for samples, _ in entries])
        return [{'turns': []} for _ in entries]


@pytest.mark.parametrize('race', ['expires', 'loses_lease'])
def test_carried_rows_are_resampled_after_a_siblings_blocking_recheck(grant_counts, race):
    """Margin r2-ack 2: after ASR, b is late and takes a 2 s call; a (14.5 s) crosses 15 s or
    loses its lease meanwhile, is resampled, and is never diarized."""
    lost = set()
    flow, grants = grant_flow({'a': 0.0, 'b': -1.0}, start=14.0, lost=lost)
    flow.holds['a'] = 'allowance_exhausted'
    flow.sync_delay = 2.0
    flow.stall_inside_model = 0.5  # after ASR: a is 14.5 s old, b 15.5 s

    def authorize(segments):
        if race == 'loses_lease':
            lost.add('a')
        return flow.authorize(segments)

    calls = []
    worker = flow.worker(flight_models=Packed(calls))
    results = worker.process_batch(work_items('a', 'b'), authorize_dispatch=authorize, dispatch_receipts=grants)
    by_id = {r.segment_id: r for r in results}
    assert isinstance(by_id['a'], HeldWork) and by_id['b'].outcome == 'success'
    assert calls == [[3.0]] and not flow.events('diarize')  # b, synchronously admitted, packs
    syncs = [event[1] for event in flow.events('sync')]
    assert syncs == ([('b',), ('a',)] if race == 'expires' else [('b',)])


def test_carried_units_skip_the_unfenced_packed_pass_and_each_serial_call_is_fenced(grant_counts):
    """Panel F2: diarize_many makes one model call per unit with no fence between them, so carried
    units take the serial path; the synchronously admitted unit still packs."""
    flow, grants = grant_flow({'a': 0.0}, start=1.0)
    calls = []
    worker = flow.worker(flight_models=Packed(calls))
    results = worker.process_batch(work_items('a', 'b'), authorize_dispatch=flow.authorize, dispatch_receipts=grants)
    assert {r.outcome for r in results} == {'success'}
    assert calls == [[3.0]]  # b (no grant: synchronously admitted) packs; a goes serial
    assert [event[1] for event in flow.events('diarize')] == [2.0]


def test_a_lease_lost_after_asr_is_held_before_diarization_without_a_call(grant_counts):
    lost = set()
    flow, grants = grant_flow({'a': 0.0}, start=1.0, lost=lost)

    def transcribe_batch(samples, before_launch=None):
        words = flow.transcribe_batch(samples, before_launch)
        lost.add('a')  # cancelled right after its launch
        return words

    from types import SimpleNamespace

    worker = flow.worker(words_providers={'parakeet': SimpleNamespace(transcribe_batch=transcribe_batch)})
    results = worker.process_batch(work_items('a'), authorize_dispatch=flow.authorize, dispatch_receipts=grants)
    assert results == [HeldWork('a', reason='')]
    assert not flow.events('diarize') and not flow.events('sync')


# ---- the persist fence is unchanged inside the window ----------------------


@pytest.mark.parametrize('moment', ['during_upload', 'after_registration'])
def test_erase_inside_the_window_persists_nothing(moment):
    """A submit that skipped its recheck (allow without a call) and whose owner erased after the
    lease-time grant: the real ArtifactStore fence refuses, so there is no object and no WorkResult."""
    from diarizer.batch_pipeline import PipelineWorker
    from tests.unit.fixtures.grant_flow import Flow
    from tests.unit.test_batch_pipeline_artifacts import ProtectionContext, setup as artifact_setup
    from utils.batch_pipeline.contracts import Priority, WorkItem

    store, client, state = artifact_setup()
    flow = Flow()
    work = [
        WorkItem('synthetic-segment', 'synthetic-owner', 100.0, 'pending', 2.0, Priority.FRESH, privacy_generation=0)
    ]

    def erase(*args, **kwargs):
        state.context = ProtectionContext('enhanced', 1)

    if moment == 'during_upload':
        client.after_upload = erase
    else:
        store.register_artifact = lambda *args, **kwargs: erase()
    worker = flow.worker(persist=store.persist_result)
    assert isinstance(worker, PipelineWorker)

    def never(segments):
        raise AssertionError('a grant inside its window takes no synchronous call')

    grants = GrantReceipts({'synthetic-segment': 0.0}, 60, clock=flow.clock)
    results = worker.process_batch(work, authorize_dispatch=never, dispatch_receipts=grants)
    assert not [r for r in results if getattr(r, 'result_uri', None)]
    assert client.objects == {}
    if moment == 'after_registration':
        assert client.uploads == 0


@pytest.mark.parametrize('revocation', ['erase', 'cancel', 'account'])
def test_revocation_after_a_skipped_recheck_never_completes(monkeypatch, revocation):
    """The real FirestoreStore completion fence refuses result_ready whatever admission answered."""
    from database.batch_pipeline_privacy import PRIVACY_COLLECTION, BatchPrivacyBlocked, privacy_owner_key
    from database.batch_pipeline_store import FirestoreStore
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
    from tests.unit.test_batch_pipeline_scheduler import item as queued

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    owner = 'synthetic-owner'
    memory = MemoryStore()
    seed = Scheduler(memory)
    seed.enqueue(replace(queued('unit', owner=owner), privacy_generation=0, conversation_id='conv'), 0)
    leased = seed.pull(0)[0]
    rows = {(f'batch_pipeline_dev_{table}', key): value for (table, key), value in memory.rows.items()}
    rows[('users', owner)] = {'data_protection_level': 'standard'}
    client = StrictFirestore(rows)
    queue = Scheduler(FirestoreStore('batch_pipeline_dev', firestore_client=client))
    if revocation == 'erase':
        client.rows[(PRIVACY_COLLECTION, privacy_owner_key(owner))] = {'generation': 1}
    elif revocation == 'account':
        client.rows[('account_deletions', owner)] = {'status': 'pending'}
    else:
        client.collection('users').document(owner).collection('deleted_conversations').document('conv').create(
            {'deleted': True}
        )
    try:
        completed = queue.complete(WorkResult('unit', 'encrypted-result://unit'), leased.token, 1)
    except BatchPrivacyBlocked:
        completed = False
    assert not completed
    job = client.rows[('batch_pipeline_dev_jobs', 'unit')]
    assert job['state'] != 'result_ready' and 'result' not in job
    assert not [key for key in client.rows if key[0] == 'batch_pipeline_dev_results']


# ---- handoff, conversion and downstream cases carried over from PR B's receipt tests ----
# (SCA-5987 PR E deleted the speculative receipt source; these exercise the same worker
# machinery through GrantReceipts, at a 2.0 s window so the original clock arithmetic holds.)


def test_the_handoff_bound_is_inclusive(grant_counts):
    from tests.unit.fixtures.grant_flow import Flow, unit

    flow = Flow()
    flow.sync_delay = 2.0  # b's synchronous call ages a's grant to exactly the window
    work = [unit('a'), unit('b')]
    results = flow.worker().process_batch(
        work, authorize_dispatch=flow.authorize, dispatch_receipts=flow.grants({'a': 0.0})
    )
    assert {r.outcome for r in results} == {'success'}
    assert len(flow.events('asr')) == 1
    assert 'too_old' not in grant_counts['window'] and grant_counts['window'].count('skipped') == 1


def test_staggered_expiry_converts_the_fresh_row_too(grant_counts):
    from tests.unit.fixtures.grant_flow import Flow, unit

    flow = Flow()
    flow.clock.now = 0.9
    flow.sync_delay = 1.2  # b's call: at the gate a is 2.1 s old, c 1.2 s
    work = [unit('a'), unit('b'), unit('c')]
    results = flow.worker().process_batch(
        work, authorize_dispatch=flow.authorize, dispatch_receipts=flow.grants({'a': 0.0, 'c': 0.9})
    )
    assert {r.outcome for r in results} == {'success'}
    assert [event[1] for event in flow.events('sync')] == [('b',), ('a', 'b', 'c')]
    assert sorted(grant_counts['window']) == ['converted', 'too_old', 'unknown']


def test_refusal_rechecks_the_synchronous_rows_that_retry_too(grant_counts):
    # PR B panel F3: b was admitted synchronously before the refused gate; the conversion call
    # ages that admission, so b is rechecked with a before the retry launches.
    from tests.unit.fixtures.grant_flow import Flow, unit

    flow = Flow()
    flow.sync_delay = 2.5
    work = [unit('a'), unit('b')]

    def authorize(segments):
        decisions = flow.authorize(segments)
        if len(flow.events('sync')) == 2:
            decisions['b'] = 'privacy_blocked'  # erased during the conversion call
        return decisions

    results = flow.worker().process_batch(work, authorize_dispatch=authorize, dispatch_receipts=flow.grants({'a': 0.0}))
    by_id = {r.segment_id: r for r in results}
    assert by_id['b'] == HeldWork('b', reason='privacy_blocked')
    assert [event[1] for event in flow.events('sync')] == [('b',), ('a', 'b')]
    assert [event[1] for event in flow.events('asr')] == [(2.0,)]


def test_a_lease_lost_during_the_conversion_call_never_reaches_the_retry(grant_counts):
    from tests.unit.fixtures.grant_flow import Flow, unit

    flow = Flow()
    flow.sync_delay = 2.1
    lost = set()
    work = [unit('a', 2.0), unit('b', 3.0), unit('c', 4.0)]

    def authorize(segments):
        decisions = flow.authorize(segments)
        if len(segments) > 1:
            lost.add('b')  # the conversion call still answers allow
        return decisions

    results = flow.worker().process_batch(
        work, authorize_dispatch=authorize, dispatch_receipts=flow.grants({'a': 0.0, 'b': 0.0}, lost=lost)
    )
    by_id = {r.segment_id: r for r in results}
    assert by_id['b'] == HeldWork('b', reason='')
    assert by_id['a'].outcome == by_id['c'].outcome == 'success'
    assert [event[1] for event in flow.events('sync')] == [('c',), ('a', 'b', 'c')]
    assert [sorted(event[1]) for event in flow.events('asr')] == [[2.0, 4.0]]


def test_skips_are_counted_after_the_model_call_from_the_accepted_sample(grant_counts, monkeypatch):
    # Nothing runs between the gate's sample and the model call: the count waits.
    from tests.unit.fixtures.grant_flow import Flow, unit
    from utils.batch_pipeline import worker_metrics

    flow = Flow()
    flow.sync_delay = 1.9

    def slow(outcome, amount=1):
        flow.log.append(('telemetry', outcome, flow.clock.now))
        if outcome == 'skipped':
            flow.clock.now += 0.5

    monkeypatch.setattr(worker_metrics, 'dispatch_grant_window', slow)
    work = [unit('a'), unit('b')]
    flow.worker().process_batch(work, authorize_dispatch=flow.authorize, dispatch_receipts=flow.grants({'a': 0.0}))
    launch = flow.log.index(flow.events('asr')[0])
    assert flow.events('asr')[0][2] == 1.9  # launched at the accepted sample
    assert 'skipped' in [event[1] for event in flow.log[launch:] if event[0] == 'telemetry']
    assert 'skipped' not in [event[1] for event in flow.log[:launch] if event[0] == 'telemetry']


def test_a_skip_is_counted_even_when_the_model_then_raises(grant_counts):
    from types import SimpleNamespace

    from tests.unit.fixtures.grant_flow import Flow, unit

    flow = Flow()

    def transcribe_batch(samples, before_launch=None):
        if before_launch is not None:
            before_launch()
        raise RuntimeError('model failure after the handoff')

    worker = flow.worker(words_providers={'parakeet': SimpleNamespace(transcribe_batch=transcribe_batch)})
    worker.process_batch([unit('a')], authorize_dispatch=flow.authorize, dispatch_receipts=flow.grants({'a': 0.0}))
    assert grant_counts['window'] == ['skipped']
    assert not flow.events('sync')  # the failed unit takes no downstream check and never publishes


def test_a_refused_gate_leaves_no_spend_record():
    # Kept per Margin (PR E DESIGN: OK): a refusal before the model call records no spend.
    from types import SimpleNamespace

    from diarizer import asr_spend
    from utils.batch_pipeline.dispatch_receipts import ReceiptRefused

    pending = []
    token = asr_spend._current.set(pending)
    try:
        torch = SimpleNamespace(
            cuda=SimpleNamespace(
                current_stream=lambda device: 'stream',
                Event=lambda enable_timing: SimpleNamespace(record=lambda stream: None),
            )
        )
        with pytest.raises(ReceiptRefused):
            with asr_spend.measure(torch, SimpleNamespace(device='cuda'), 1):
                raise ReceiptRefused(['a'])
        assert pending == []
        with pytest.raises(ValueError):
            with asr_spend.measure(torch, SimpleNamespace(device='cuda'), 1):
                raise ValueError('model failure keeps its spend record')
        assert len(pending) == 1
    finally:
        asr_spend._current.reset(token)


@pytest.mark.parametrize('packed', [False, True])
@pytest.mark.parametrize('revocation', ['cancel', 'erase'])
def test_unit_revoked_after_its_grant_backed_launch_is_held_before_downstream_work_even_after_a_refusal(
    grant_counts, packed, revocation
):
    """a launches on its grant, b's later gate refuses (disabling grants), the flight stalls past
    a's window, and a must still be stopped before any downstream GPU work."""
    from types import SimpleNamespace

    from tests.unit.fixtures.grant_flow import RATE, Flow, ProviderConfig, unit

    flow = Flow()
    work = [unit('a', 2.0), unit('b', 3.0)]
    revoked = {'cancel': 'lease_lost', 'erase': 'privacy_blocked'}[revocation]
    calls = []
    attempts = []

    class PackedModels:
        def segment(self, samples_list):
            return [('features', len(s)) for s in samples_list]

        def vad_spans(self, samples, features):
            return [(0, len(samples) / RATE)]

        def diarize_many(self, entries):
            calls.append(len(entries))
            return [{'turns': []} for _ in entries]

    def transcribe_batch(samples, before_launch=None):
        attempts.append(len(samples))
        if len(attempts) == 2:
            flow.clock.now += 3.0  # b's handoff stalls past its grant: the gate refuses
        if before_launch is not None:
            before_launch()
        flow.log.append(('asr', tuple(len(s) / RATE for s in samples), flow.clock.now))
        if len(attempts) == 1:
            flow.holds['a'] = revoked  # a is cancelled or erased right after its launch
        return [[{'word': 'hello', 'timestamp': [0.1, 0.2]}] for _ in samples]

    saved = {}
    worker = flow.worker(
        config=ProviderConfig(batch_size=1),
        saved=saved,
        words_providers={'parakeet': SimpleNamespace(transcribe_batch=transcribe_batch)},
        flight_models=PackedModels() if packed else None,
    )
    results = worker.process_batch(
        work, authorize_dispatch=flow.authorize, dispatch_receipts=flow.grants({'a': 0.0, 'b': 0.0})
    )
    by_id = {r.segment_id: r for r in results}
    assert by_id['a'] == HeldWork('a', reason=revoked)
    assert by_id['b'].outcome == 'success'
    assert 'a' not in saved
    diarized = [event[1] for event in flow.events('diarize')]
    if packed:
        assert calls == [1] and not diarized  # only b, synchronously admitted, enters the packed pass
    else:
        assert diarized == [3.0]
    assert [event[1] for event in flow.events('sync')] == [('b',), ('a',)]  # b's conversion, a's fence
    assert sorted(grant_counts['window']) == ['skipped', 'too_old']


def test_left_context_from_another_custody_identity_is_never_grant_covered(grant_counts):
    from tests.unit.fixtures.grant_flow import Flow, ProviderConfig, unit
    from diarizer.batch_pipeline_context import custody_identity

    flow = Flow()
    first = replace(unit('a', 2.0, conversation_id='one'), owner_id='owner')
    second = replace(unit('b', 2.0, conversation_id='two'), owner_id='owner', capture_at=102.0)
    worker = flow.worker(
        config=ProviderConfig(asr_left_context_seconds=1.0), stream_of=lambda work_item: 'capture:shared'
    )
    assert custody_identity(first) != custody_identity(second)
    worker.process_batch(
        [first, second], authorize_dispatch=flow.authorize, dispatch_receipts=flow.grants({'a': 0.0, 'b': 0.0})
    )
    # a launches on its grant; b's prefix is a's audio from another conversation.
    assert [event[1] for event in flow.events('sync')] == [('b',)]
    assert sorted(grant_counts['window']) == ['left_context_sync', 'skipped']
    assert worker.counts['left_context'] == 1


def test_left_context_from_the_same_custody_identity_keeps_its_grant(grant_counts):
    from tests.unit.fixtures.grant_flow import Flow, ProviderConfig, unit

    flow = Flow()
    first = replace(unit('a', 2.0, conversation_id='one'), owner_id='owner')
    second = replace(unit('b', 2.0, conversation_id='one'), owner_id='owner', capture_at=102.0)
    worker = flow.worker(
        config=ProviderConfig(asr_left_context_seconds=1.0), stream_of=lambda work_item: 'conversation:one'
    )
    worker.process_batch(
        [first, second], authorize_dispatch=flow.authorize, dispatch_receipts=flow.grants({'a': 0.0, 'b': 0.0})
    )
    assert worker.counts['left_context'] == 1
    assert not flow.events('sync')
    assert grant_counts['window'] == ['skipped', 'skipped']


def test_the_production_wrapper_receives_and_forwards_grants(monkeypatch):
    # PR B panel F2: production wraps PipelineWorker in SynchronizedWorker.
    from diarizer.batch_pipeline_runtime import SynchronizedWorker

    monkeypatch.setenv(ENV, '60')
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    seen = []

    class Inner(GrantAware):
        def process_batch_deferred(self, items, *, authorize_dispatch=None, prepared=None, dispatch_receipts=None):
            seen.append(dispatch_receipts)
            return []

    wrapper = SynchronizedWorker(Inner(), synchronize=lambda: None)
    pump = Pump(Scheduler(MemoryStore()), wrapper, authorize_compute=Counting())
    grants = pump._grant_receipts([lease('a')], {'a': time.monotonic()}, set(), eligible=True)
    assert isinstance(grants, GrantReceipts)
    wrapper.process_batch_deferred([], dispatch_receipts=grants)
    wrapper.process_batch_deferred([])
    assert seen == [grants, None]

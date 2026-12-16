"""SCA-5987 PR B: speculative dispatch receipts at the ASR handoff (worker side).

Clocked with a fake monotonic clock and a synchronous submit, so every age is exact.
"""

from concurrent.futures import Future
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401
from config.batch_pipeline_providers import ProviderConfig
from diarizer import asr_spend
from diarizer.batch_pipeline import PipelineWorker
from diarizer.batch_pipeline_context import custody_identity
from utils.batch_pipeline import worker_metrics
from utils.batch_pipeline.contracts import HeldWork, Priority, WorkItem
from utils.batch_pipeline.dispatch_receipts import DispatchReceipts, ReceiptRefused

RATE = 16000


@pytest.fixture(autouse=True)
def _full_gpu_stages(monkeypatch):
    monkeypatch.setenv('STT_CAP_OFFLINE_ENFORCEMENT', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_EMPTY_ASR_SAFETY_NET_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_DIARIZE_SPEECH_ONLY_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_SHORT_SPEECH_SINGLE_ENABLED', 'false')


@pytest.fixture
def outcomes(monkeypatch):
    seen = {'receipts': [], 'ages': []}
    monkeypatch.setattr(
        worker_metrics, 'dispatch_receipt', lambda outcome, amount=1: seen['receipts'].extend([outcome] * amount)
    )
    monkeypatch.setattr(worker_metrics, 'dispatch_receipt_age', lambda seconds: seen['ages'].append(seconds))
    return seen


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def immediate(fn):
    future = Future()
    try:
        future.set_result(fn())
    except BaseException as error:  # pragma: no cover - surfaced by the test
        future.set_exception(error)
    return future


def item(key, seconds=2.0, **fields):
    return WorkItem(key, 'owner-' + key, 100, 'encrypted://' + key, seconds, Priority.FRESH, **fields)


class Flow:
    """Shared event log, clock and model doubles for one flight."""

    def __init__(self, *, allowed=None, stall_inside_model=0.0):
        self.clock = Clock()
        self.log = []
        self.allowed = allowed  # None: every speculative lease allowed
        self.holds = {}  # synchronous decisions: segment -> hold reason
        self.sync_delay = 0.0
        self.stall_inside_model = stall_inside_model
        self.speculative_calls = []
        self.gate_ages = []

    def send(self, leases):
        segments = [lease.item.segment_id for lease in leases]
        self.speculative_calls.append(segments)
        self.log.append(('speculative', tuple(segments), self.clock.now))
        allowed = [s for s in segments if self.allowed is None or s in self.allowed]
        return {'allowed': allowed, 'sync_required': [s for s in segments if s not in allowed]}

    def authorize(self, segments):
        self.log.append(('sync', tuple(sorted(segments)), self.clock.now))
        self.clock.now += self.sync_delay
        return {segment: self.holds.get(segment) for segment in segments}

    def transcribe_batch(self, samples, before_launch=None):
        if before_launch is not None:
            before_launch()
        self.log.append(('asr', tuple(len(s) / RATE for s in samples), self.clock.now))
        self.clock.now += self.stall_inside_model
        return [[{'word': 'hello', 'timestamp': [0.1, 0.2]}] for _ in samples]

    def diarize(self, samples):
        self.log.append(('diarize', len(samples) / RATE, self.clock.now))
        return {'turns': []}

    def receipts(self, items, send=None, lost=None):
        leases = {work.segment_id: SimpleNamespace(item=work, token='lease') for work in items}
        lost = set() if lost is None else lost
        return DispatchReceipts(leases, send or self.send, immediate, lost=lambda s: s in lost, clock=self.clock)

    def worker(self, *, config=None, saved=None, **kwargs):
        saved = {} if saved is None else saved

        def persist(work, payload):
            saved[work.segment_id] = payload
            return 'encrypted-result://' + work.segment_id

        settings = dict(
            language_of=lambda work: 'en',
            decode=lambda work: np.zeros(int(work.duration_seconds * RATE), dtype=np.float32),
            vad=lambda samples: [(0, len(samples) / RATE)],
            words_providers={'parakeet': self},
            diarizers={'pyannote': self.diarize},
            persist=persist,
            config=config or ProviderConfig(),
        )
        settings.update(kwargs)
        return PipelineWorker(**settings)

    def events(self, kind):
        return [event for event in self.log if event[0] == kind]


def test_receipt_replaces_the_pre_asr_recheck_and_one_post_asr_check_precedes_diarization(outcomes):
    flow = Flow()
    work = [item('a'), item('b', 3.0)]
    receipts = flow.receipts(work)
    results = flow.worker().process_batch(work, authorize_dispatch=flow.authorize, dispatch_receipts=receipts)
    assert {r.segment_id: r.outcome for r in results} == {'a': 'success', 'b': 'success'}
    kinds = [event[0] for event in flow.log]
    # Prefetched after VAD, launched on receipts with no synchronous call before ASR,
    # then one synchronous pass for both receipt-backed units before diarization.
    assert kinds == ['speculative', 'asr', 'sync', 'diarize', 'diarize']
    assert flow.events('sync') == [('sync', ('a', 'b'), 0.0)]
    assert outcomes['receipts'] == ['used', 'used'] and outcomes['ages'] == [0.0, 0.0]
    assert not receipts.used  # consumed by the post-ASR pass


def test_handoff_bound_is_inclusive_at_two_seconds(outcomes):
    flow = Flow(allowed={'a'})
    flow.sync_delay = 2.0  # 'b' needs a synchronous call that ages a's receipt
    work = [item('a'), item('b')]
    results = flow.worker().process_batch(
        work, authorize_dispatch=flow.authorize, dispatch_receipts=flow.receipts(work)
    )
    assert {r.outcome for r in results} == {'success'}
    assert len(flow.events('asr')) == 1
    assert outcomes['ages'] == [2.0]
    assert 'expired' not in outcomes['receipts']


def test_past_the_bound_refuses_launch_converts_every_receipt_row_and_launches_once(outcomes):
    flow = Flow(allowed={'a', 'c'})
    flow.sync_delay = 2.0 + 1e-6
    work = [item('a'), item('b'), item('c')]
    receipts = flow.receipts(work)
    results = flow.worker().process_batch(work, authorize_dispatch=flow.authorize, dispatch_receipts=receipts)
    assert {r.outcome for r in results} == {'success'}
    syncs = [event[1] for event in flow.events('sync')]
    # b synchronously, then one call covering every row that retries, then no post-ASR pass.
    assert syncs == [('b',), ('a', 'b', 'c')]
    assert len(flow.events('asr')) == 1
    assert sorted(outcomes['receipts']) == ['expired', 'expired', 'sync_required']
    assert not receipts.enabled and not outcomes['ages']


def test_staggered_expiry_converts_the_fresh_row_too(outcomes):
    flow = Flow(allowed={'a', 'c'})
    work = [item('a'), item('b'), item('c')]
    receipts = flow.receipts(work)
    receipts.request(['a'])  # sent at 0.0
    flow.clock.now = 0.9
    receipts.request(['c'])  # sent at 0.9
    receipts.request = lambda segments: None
    flow.sync_delay = 1.2  # b's synchronous call: at the gate a is 2.1 s old, c 1.2 s
    results = flow.worker().process_batch(work, authorize_dispatch=flow.authorize, dispatch_receipts=receipts)
    assert {r.outcome for r in results} == {'success'}
    assert [event[1] for event in flow.events('sync')] == [('b',), ('a', 'b', 'c')]
    assert sorted(outcomes['receipts']) == ['converted', 'expired', 'missing']


def test_refusal_rechecks_the_synchronous_rows_that_retry_too(outcomes):
    # Panel F3: b was admitted synchronously before the refused gate; the conversion call
    # ages that admission, so b is rechecked with a before the retry launches.
    flow = Flow(allowed={'a'})
    flow.sync_delay = 2.5
    work = [item('a'), item('b')]

    def authorize(segments):
        decisions = flow.authorize(segments)
        if len(flow.events('sync')) == 2:
            decisions['b'] = 'privacy_blocked'  # erased during the conversion call
        return decisions

    results = flow.worker().process_batch(work, authorize_dispatch=authorize, dispatch_receipts=flow.receipts(work))
    by_id = {r.segment_id: r for r in results}
    assert by_id['b'] == HeldWork('b', reason='privacy_blocked')
    assert [event[1] for event in flow.events('sync')] == [('b',), ('a', 'b')]
    assert [event[1] for event in flow.events('asr')] == [(2.0,)]


def test_lease_lost_during_a_mixed_fallback_never_reaches_the_model(outcomes):
    # Margin r4 B 1: b's synchronous check blocks; a's heartbeat reports loss meanwhile while a's
    # receipt is still under 2 s. The gate reads live loss and a never launches.
    flow = Flow(allowed={'a'})
    lost = set()
    work = [item('a'), item('b')]

    def authorize(segments):
        decisions = flow.authorize(segments)
        if segments == {'b'}:
            lost.add('a')
            flow.clock.now += 0.5
        return decisions

    results = flow.worker().process_batch(
        work, authorize_dispatch=authorize, dispatch_receipts=flow.receipts(work, lost=lost)
    )
    by_id = {r.segment_id: r for r in results}
    assert by_id['a'] == HeldWork('a', reason='')
    assert by_id['b'].outcome == 'success'
    assert [event[1] for event in flow.events('asr')] == [(2.0,)]  # only b
    assert [event[1] for event in flow.events('sync')] == [('b',), ('b',)]
    assert sorted(outcomes['receipts']) == ['lost', 'sync_required']
    assert not outcomes['ages']


def test_lease_lost_during_the_conversion_call_never_reaches_the_retry(outcomes):
    # Margin r4-ack 1: a and b expire at the gate; while the conversion call is in flight
    # b loses its lease and the call still answers allow. Only a and c launch.
    flow = Flow(allowed={'a', 'b'})
    flow.sync_delay = 2.1
    lost = set()
    work = [item('a', 2.0), item('b', 3.0), item('c', 4.0)]

    def authorize(segments):
        decisions = flow.authorize(segments)
        if len(segments) > 1:
            lost.add('b')
        return decisions

    results = flow.worker().process_batch(
        work, authorize_dispatch=authorize, dispatch_receipts=flow.receipts(work, lost=lost)
    )
    by_id = {r.segment_id: r for r in results}
    assert by_id['b'] == HeldWork('b', reason='')
    assert by_id['a'].outcome == by_id['c'].outcome == 'success'
    assert [event[1] for event in flow.events('sync')] == [('c',), ('a', 'b', 'c')]
    assert [sorted(event[1]) for event in flow.events('asr')] == [[2.0, 4.0]]


def test_handoff_telemetry_runs_after_the_model_call(monkeypatch):
    # Margin r4-ack 2: nothing runs between the gate's sample and the model call.
    flow = Flow(allowed={'a'})
    flow.sync_delay = 1.9
    seen = []

    def slow(kind):
        def record(*args):
            seen.append((kind, args))
            flow.log.append(('telemetry', (kind,) + args, flow.clock.now))
            if kind == 'age' or args[:1] == ('used',):
                flow.clock.now += 0.5  # handoff telemetry is slow

        return record

    monkeypatch.setattr(worker_metrics, 'dispatch_receipt', slow('outcome'))
    monkeypatch.setattr(worker_metrics, 'dispatch_receipt_age', slow('age'))
    work = [item('a'), item('b')]
    flow.worker().process_batch(work, authorize_dispatch=flow.authorize, dispatch_receipts=flow.receipts(work))
    assert flow.events('asr')[0][2] == 1.9  # launched at the accepted sample
    handoff = [event[1][:2] for event in flow.log[flow.log.index(flow.events('asr')[0]) :] if event[0] == 'telemetry']
    assert ('outcome', 'used') in handoff and ('age', 1.9) in handoff
    assert ('outcome', 'used') not in [event[1][:2] for event in flow.log[: flow.log.index(flow.events('asr')[0])]]


@pytest.mark.parametrize('age,outcome', [(1.5, 'stale'), (2.1, 'expired')])
def test_an_answer_past_the_bound_at_assembly_counts_as_expired(outcomes, age, outcome):
    # Margin r4 B 2: the 1% expiry gate stays measurable when receipts arrive late.
    flow = Flow()
    work = [item('a')]
    receipts = flow.receipts(work)
    receipts.request(['a'])
    flow.clock.now = age
    receipts.request = lambda segments: None
    flow.worker().process_batch(work, authorize_dispatch=flow.authorize, dispatch_receipts=receipts)
    assert outcomes['receipts'] == [outcome] and receipts.enabled
    assert [event[1] for event in flow.events('sync')] == [('a',)]


def test_a_handoff_is_counted_even_when_the_model_then_raises(outcomes):
    flow = Flow()
    work = [item('a')]

    def transcribe_batch(samples, before_launch=None):
        if before_launch is not None:
            before_launch()
        raise RuntimeError('model failure after the handoff')

    worker = flow.worker(words_providers={'parakeet': SimpleNamespace(transcribe_batch=transcribe_batch)})
    worker.process_batch(work, authorize_dispatch=flow.authorize, dispatch_receipts=flow.receipts(work))
    assert outcomes['receipts'] == ['used'] and outcomes['ages'] == [0.0]
    assert not flow.events('sync')  # the failed unit takes no post-ASR pass and never publishes


def test_handoff_age_is_measured_at_the_call_not_after_a_stall_inside_the_model(outcomes):
    flow = Flow(allowed={'a'}, stall_inside_model=0.4)
    flow.sync_delay = 1.9
    work = [item('a'), item('b')]
    results = flow.worker().process_batch(
        work, authorize_dispatch=flow.authorize, dispatch_receipts=flow.receipts(work)
    )
    assert {r.outcome for r in results} == {'success'}
    assert outcomes['ages'] == [1.9]  # not 2.3: the stall is after the handoff


def test_a_refused_gate_leaves_no_spend_record():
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


def test_stale_receipt_at_assembly_takes_the_synchronous_path_without_disabling(outcomes):
    flow = Flow()
    work = [item('a')]
    receipts = flow.receipts(work)
    receipts.request(['a'])
    flow.clock.now = 1.5  # older than RECEIPT_USE_SECONDS when the microbatch is assembled
    receipts.request = lambda segments: None  # no fresher prefetch
    flow.worker().process_batch(work, authorize_dispatch=flow.authorize, dispatch_receipts=receipts)
    assert [event[1] for event in flow.events('sync')] == [('a',)]
    assert outcomes['receipts'] == ['stale'] and receipts.enabled


@pytest.mark.parametrize('packed', [False, True])
@pytest.mark.parametrize('revocation', ['cancel', 'erase'])
def test_unit_revoked_after_its_receipt_is_held_before_downstream_work_even_after_a_refusal(
    outcomes, packed, revocation
):
    """Margin r3 2: A launches on a receipt, B's later gate refuses (disabling receipts),
    the flight stalls, and A must still be stopped before any downstream GPU work."""
    flow = Flow()
    work = [item('a', 2.0), item('b', 3.0)]
    receipts = flow.receipts(work)
    revoked = {'cancel': 'lease_lost', 'erase': 'privacy_blocked'}[revocation]
    calls = []

    class Packed:
        def segment(self, samples_list):
            return [('features', len(s)) for s in samples_list]

        def vad_spans(self, samples, features):
            return [(0, len(samples) / RATE)]

        def diarize_many(self, entries):
            calls.append(len(entries))
            return [{'turns': []} for _ in entries]

    attempts = []

    def transcribe_batch(samples, before_launch=None):
        attempts.append(len(samples))
        if len(attempts) == 2:
            # B's handoff stalls inside spend setup, past its receipt: the gate refuses.
            flow.clock.now += 3.0
        if before_launch is not None:
            before_launch()
        flow.log.append(('asr', tuple(len(s) / RATE for s in samples), flow.clock.now))
        if len(attempts) == 1:
            # A is cancelled or erased right after its receipt-backed launch.
            flow.holds['a'] = revoked
        return [[{'word': 'hello', 'timestamp': [0.1, 0.2]}] for _ in samples]

    saved = {}
    worker = flow.worker(
        config=ProviderConfig(batch_size=1),
        saved=saved,
        words_providers={'parakeet': SimpleNamespace(transcribe_batch=transcribe_batch)},
        flight_models=Packed() if packed else None,
    )
    results = worker.process_batch(work, authorize_dispatch=flow.authorize, dispatch_receipts=receipts)
    by_id = {r.segment_id: r for r in results}
    assert by_id['a'] == HeldWork('a', reason=revoked)
    assert by_id['b'].outcome == 'success'
    assert 'a' not in saved
    diarized = [event[1] for event in flow.events('diarize')]
    if packed:
        assert calls == [1] and not diarized  # only b enters the packed pass
    else:
        assert diarized == [3.0]
    syncs = [event[1] for event in flow.events('sync')]
    assert syncs == [('b',), ('a',)]  # b's conversion, then a's post-ASR pass
    assert sorted(outcomes['receipts']) == ['expired', 'used']


def test_left_context_from_another_custody_identity_is_never_receipt_covered(outcomes):
    flow = Flow()
    stream = 'capture:shared'
    first = replace(item('a', 2.0, conversation_id='one'), owner_id='owner')
    second = replace(item('b', 2.0, conversation_id='two'), owner_id='owner', capture_at=102.0)
    work = [first, second]
    worker = flow.worker(
        config=ProviderConfig(asr_left_context_seconds=1.0),
        stream_of=lambda work_item: stream,
    )
    assert custody_identity(first) != custody_identity(second)
    worker.process_batch(work, authorize_dispatch=flow.authorize, dispatch_receipts=flow.receipts(work))
    # a launches on its receipt; b's prefix is a's audio from another conversation.
    assert [event[1] for event in flow.events('sync')] == [('b',), ('a',)]
    assert sorted(outcomes['receipts']) == ['left_context_sync', 'used']
    assert worker.counts['left_context'] == 1


def test_left_context_from_the_same_custody_identity_keeps_its_receipt(outcomes):
    flow = Flow()
    first = replace(item('a', 2.0, conversation_id='one'), owner_id='owner')
    second = replace(item('b', 2.0, conversation_id='one'), owner_id='owner', capture_at=102.0)
    worker = flow.worker(
        config=ProviderConfig(asr_left_context_seconds=1.0), stream_of=lambda work_item: 'conversation:one'
    )
    worker.process_batch(
        [first, second], authorize_dispatch=flow.authorize, dispatch_receipts=flow.receipts([first, second])
    )
    assert worker.counts['left_context'] == 1
    assert [event[1] for event in flow.events('sync')] == [('a', 'b')]  # post-ASR only
    assert outcomes['receipts'] == ['used', 'used']


def test_unacknowledged_route_stops_speculation_and_falls_back(outcomes):
    flow = Flow()
    work = [item('a'), item('b')]
    receipts = flow.receipts(work, send=lambda leases: None)
    results = flow.worker().process_batch(work, authorize_dispatch=flow.authorize, dispatch_receipts=receipts)
    assert {r.outcome for r in results} == {'success'}
    assert not receipts.enabled
    assert [event[1] for event in flow.events('sync')] == [('a', 'b')]
    assert sorted(outcomes['receipts']) == ['unacknowledged', 'unacknowledged']
    assert len(receipts_calls(receipts)) == 1


def receipts_calls(receipts):
    return list(receipts._futures)


def test_late_answer_after_close_never_repopulates_the_flight():
    flow = Flow()
    work = [item('a')]
    pending = []
    receipts = DispatchReceipts(
        {'a': SimpleNamespace(item=work[0], token='lease')},
        flow.send,
        lambda fn: pending.append(fn) or Future(),
        clock=flow.clock,
    )
    receipts.request(['a'])
    receipts.close()
    pending[0]()
    assert receipts.answer('a') == ('missing', None)


def test_round_trip_is_observed_on_completion_even_after_close(monkeypatch):
    # SCA-5987 PR C: the coverage curve needs every round trip, including answers nobody waited for.
    seen = []
    monkeypatch.setattr(worker_metrics, 'dispatch_receipt_rtt', seen.append)
    flow = Flow()
    work = [item('a')]
    pending = []

    def slow(leases):
        flow.clock.now += 7.5  # the server answers long after the flight stopped waiting
        return flow.send(leases)

    receipts = DispatchReceipts(
        {'a': SimpleNamespace(item=work[0], token='lease')},
        slow,
        lambda fn: pending.append(fn) or Future(),
        clock=flow.clock,
    )
    receipts.request(['a'])
    receipts.close()
    pending[0]()
    assert seen == [7.5]


@pytest.mark.parametrize('age,outcome', [(0.4, 'used'), (1.5, 'stale'), (2.1, 'expired')])
def test_receipt_age_at_assembly_is_observed_for_every_answered_outcome(monkeypatch, outcomes, age, outcome):
    seen = []
    monkeypatch.setattr(
        worker_metrics, 'dispatch_receipt_assembly_age', lambda label, seconds: seen.append((label, seconds))
    )
    flow = Flow()
    work = [item('a')]
    receipts = flow.receipts(work)
    receipts.request(['a'])
    flow.clock.now = age
    receipts.request = lambda segments: None
    flow.worker().process_batch(work, authorize_dispatch=flow.authorize, dispatch_receipts=receipts)
    assert seen == [(outcome, age)]


def test_superseded_and_lost_answers_are_dropped():
    flow = Flow()
    work = [item('a')]
    lost = set()
    queued = []
    receipts = DispatchReceipts(
        {'a': SimpleNamespace(item=work[0], token='lease')},
        flow.send,
        lambda fn: queued.append(fn) or Future(),
        lost=lambda segment: segment in lost,
        clock=flow.clock,
    )
    receipts.request(['a'])
    receipts._futures[1].set_result(None)  # first request settles, permitting a new one
    receipts.request(['a'])
    flow.clock.now = 1.0
    queued[1]()  # the newer request answers first
    queued[0]()  # the older answer arrives late and must not supersede it
    assert receipts.answer('a') == ('allowed', 1.0)
    lost.add('a')
    assert receipts.answer('a') == ('missing', None)


# ---- pump eligibility -------------------------------------------------------


class ReceiptWorker:
    def process_batch(self, items, *, authorize_dispatch=None):
        return []

    def process_batch_deferred(self, items, *, authorize_dispatch=None, prepared=None, dispatch_receipts=None):
        return []


class LegacyWorker:
    def process_batch(self, items, *, authorize_dispatch=None):
        return []


class Client:
    def __call__(self, leases):
        return {'allowed': []}

    def speculative(self, leases):
        return {'allowed': [], 'sync_required': []}


def leases_for(*keys):
    from utils.batch_pipeline.contracts import LeasedWork

    return [LeasedWork(item(key), 'lease', 1, 100) for key in keys]


@pytest.fixture
def pump_factory():
    from utils.batch_pipeline.pump import Pump
    from utils.batch_pipeline.scheduler import Scheduler
    from tests.unit.test_batch_pipeline_scheduler import MemoryStore

    return lambda worker, client: Pump(Scheduler(MemoryStore()), worker, authorize_compute=client)


@pytest.mark.parametrize('enabled', ['', 'false', 'TRUE ', 'true'])
def test_receipts_are_default_off_and_only_the_literal_true_enables_them(monkeypatch, outcomes, pump_factory, enabled):
    monkeypatch.setenv('BATCH_PIPELINE_DISPATCH_RECEIPTS_ENABLED', enabled)
    receipts = pump_factory(ReceiptWorker(), Client())._dispatch_receipts(leases_for('a'), set())
    assert (receipts is not None) == (enabled.strip().lower() == 'true')
    if receipts is not None:
        receipts.close()


@pytest.mark.parametrize('worker,client', [(LegacyWorker(), Client()), (ReceiptWorker(), lambda leases: {})])
def test_no_receipts_without_a_speculative_client_or_a_receipt_aware_worker(
    monkeypatch, outcomes, pump_factory, worker, client
):
    monkeypatch.setenv('BATCH_PIPELINE_DISPATCH_RECEIPTS_ENABLED', 'true')
    assert pump_factory(worker, client)._dispatch_receipts(leases_for('a', 'b'), set()) is None
    assert outcomes['receipts'] == ['fallback', 'fallback']


def test_production_wrapper_receives_and_forwards_receipts(monkeypatch, outcomes, pump_factory):
    # Panel F2: production wraps PipelineWorker in SynchronizedWorker.
    from diarizer.batch_pipeline_runtime import SynchronizedWorker

    monkeypatch.setenv('BATCH_PIPELINE_DISPATCH_RECEIPTS_ENABLED', 'true')
    seen = []

    class Inner(ReceiptWorker):
        def process_batch_deferred(self, items, *, authorize_dispatch=None, prepared=None, dispatch_receipts=None):
            seen.append(dispatch_receipts)
            return []

    wrapper = SynchronizedWorker(Inner(), synchronize=lambda: None)
    receipts = pump_factory(wrapper, Client())._dispatch_receipts(leases_for('a'), set())
    assert receipts is not None
    wrapper.process_batch_deferred([], dispatch_receipts=receipts)
    wrapper.process_batch_deferred([])
    assert seen == [receipts, None]
    receipts.close()


def test_go_flights_never_take_receipts(monkeypatch, outcomes):
    from utils.batch_pipeline.remote_scheduler import MixedSchedulerPump
    from utils.batch_pipeline.scheduler import Scheduler
    from tests.unit.test_batch_pipeline_scheduler import MemoryStore

    monkeypatch.setenv('BATCH_PIPELINE_DISPATCH_RECEIPTS_ENABLED', 'true')
    remote = SimpleNamespace(authorize=Client(), recheck=Client())
    pump = MixedSchedulerPump(Scheduler(MemoryStore()), ReceiptWorker(), remote=remote, authorize_compute=Client())
    marker = pump._in_go_flight.set(True)
    try:
        assert pump._dispatch_receipts(leases_for('a'), set()) is None
    finally:
        pump._in_go_flight.reset(marker)
    assert outcomes['receipts'] == ['go_flight']
    receipts = pump._dispatch_receipts(leases_for('a'), set())
    assert receipts is not None
    receipts.close()


async def test_flight_hands_receipts_to_the_worker_and_closes_them(monkeypatch, outcomes):
    import time as clock

    from utils.batch_pipeline.contracts import PoolCapacity, WorkResult
    from utils.batch_pipeline.pump import Pump
    from utils.batch_pipeline.scheduler import Scheduler
    from tests.unit.test_batch_pipeline_scheduler import MemoryStore

    monkeypatch.setenv('BATCH_PIPELINE_DISPATCH_RECEIPTS_ENABLED', 'true')
    seen = []

    class Allowing(Client):
        def __call__(self, leases):
            return {'allowed': [lease.item.segment_id for lease in leases]}

    class Capturing(ReceiptWorker):
        def process_batch_deferred(self, items, *, authorize_dispatch=None, prepared=None, dispatch_receipts=None):
            seen.append(dispatch_receipts)
            assert dispatch_receipts is not None and not dispatch_receipts.closed
            return [WorkResult(work.segment_id, 'encrypted-result://' + work.segment_id, 'success') for work in items]

    queue = Scheduler(MemoryStore())
    queue.enqueue(item('a'), clock.time())
    pump = Pump(queue, Capturing(), capacity=lambda: PoolCapacity(clock.time(), 1), authorize_compute=Allowing())
    await pump.run_once()
    assert len(seen) == 1 and seen[0].closed


# ---- the unchanged output fence, behind a receipt-backed launch ----------------


@pytest.mark.parametrize('moment', ['during_upload', 'after_registration'])
def test_erase_after_a_receipt_backed_launch_publishes_nothing(outcomes, moment):
    """The real ArtifactStore fence still refuses a result whose owner erased after the
    post-ASR check: no object, no reference, and the unit does not complete."""
    from tests.unit.test_batch_pipeline_artifacts import ProtectionContext, setup as artifact_setup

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
    results = worker.process_batch(work, authorize_dispatch=flow.authorize, dispatch_receipts=flow.receipts(work))
    assert outcomes['receipts'] == ['used']
    # The persist failure is the fence refusing: no WorkResult (so no complete) for the unit.
    assert not [r for r in results if getattr(r, 'result_uri', None)]
    assert client.objects == {}
    if moment == 'after_registration':
        assert client.uploads == 0


@pytest.mark.parametrize('revocation', ['none', 'erase', 'cancel', 'account'])
def test_revocation_after_persist_never_completes_commits_or_projects(monkeypatch, revocation):
    """Margin r4 3: a receipt-backed unit persisted its result, then its owner erased (privacy
    generation) or its conversation was deleted before the real scheduler completion. The real
    FirestoreStore transaction fence refuses complete; nothing becomes result_ready, commits or projects."""
    from database.batch_pipeline_privacy import PRIVACY_COLLECTION, BatchPrivacyBlocked, privacy_owner_key
    from database.batch_pipeline_store import FirestoreStore
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
    from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item as queued
    from utils.batch_pipeline.contracts import WorkResult
    from utils.batch_pipeline.scheduler import Scheduler

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    owner = 'synthetic-owner'
    memory = MemoryStore()
    seed = Scheduler(memory)
    seed.enqueue(replace(queued('unit', owner=owner), privacy_generation=0, conversation_id='conv'), 0)
    lease = seed.pull(0)[0]
    rows = {(f'batch_pipeline_dev_{table}', key): value for (table, key), value in memory.rows.items()}
    rows[('users', owner)] = {'data_protection_level': 'standard'}
    client = StrictFirestore(rows)
    store = FirestoreStore('batch_pipeline_dev', firestore_client=client)
    queue = Scheduler(store)
    if revocation == 'erase':
        client.rows[(PRIVACY_COLLECTION, privacy_owner_key(owner))] = {'generation': 1}
    elif revocation == 'none':
        pass  # control: the same completion succeeds without a revocation
    elif revocation == 'account':
        client.rows[('account_deletions', owner)] = {'status': 'pending'}
    else:
        client.collection('users').document(owner).collection('deleted_conversations').document('conv').create(
            {'deleted': True}
        )
    try:
        completed = queue.complete(WorkResult('unit', 'encrypted-result://unit'), lease.token, 1)
    except BatchPrivacyBlocked:
        completed = False
    if revocation == 'none':
        assert completed and client.rows[('batch_pipeline_dev_jobs', 'unit')]['state'] == 'result_ready'
        return
    assert not completed
    job = client.rows[('batch_pipeline_dev_jobs', 'unit')]
    assert job['state'] != 'result_ready' and 'result' not in job
    assert not [key for key in client.rows if key[0] == 'batch_pipeline_dev_results']
    # Projection reads only committed result-log rows: none exists for the unit, and the job never
    # became result_ready, so the ordered merge has nothing to commit (its own fence on a blocked
    # transition is pinned by test_batch_pipeline_publication.py::test_privacy_fence_on_one_transition_*).
    assert job['state'] == 'leased' and job['token'] == lease.token

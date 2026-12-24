from types import SimpleNamespace

import pytest

from database.firestore_document_probe import _ObservedSync
from utils.observability import home_reads


def test_measures_first_response_and_in_flight_time_without_charging_consumer(monkeypatch):
    tick = 0
    monkeypatch.setattr(home_reads, 'perf_counter_ns', lambda: tick * 1_000_000)
    budget = SimpleNamespace(visibility_pending=False)
    trace = home_reads.HomeReads(budget)

    def rows():
        nonlocal tick
        tick += 3
        yield 'private'
        tick += 7
        assert 'query:10:3:1' in trace.fields()

    def read():
        nonlocal tick
        it = _ObservedSync(rows(), lambda _: None, lambda: None)
        assert next(it) == 'private'
        tick += 12000
        budget.visibility_pending = True
        assert list(home_reads.timed_batch([])) == []
        budget.visibility_pending = False
        assert list(it) == []

    worker = trace.worker(read, 'read')
    tick = 250
    assert 'read_queue_ms=250' in trace.fields()
    worker()
    tick += 500
    assert 'read_queue_ms=250 finish_queue_ms=0 read_count=2 longest_ms=10' in trace.fields()
    assert 'reads=query:10:3:0,marker_batch:0:0:0' in trace.fields()
    assert home_reads.observe('get') is None


def test_failed_worker_resets_context_and_bounds_log(monkeypatch):
    tick = 0
    monkeypatch.setattr(home_reads, 'perf_counter_ns', lambda: tick * 1_000_000)
    trace = home_reads.HomeReads(SimpleNamespace(visibility_pending=False))

    def fail():
        nonlocal tick
        tick += 100
        raise RuntimeError('private detail')

    def finish():
        for _ in range(129):
            list(home_reads.timed_batch([]))
        home_reads.observe('get').call(fail)

    with pytest.raises(RuntimeError):
        trace.worker(finish, 'finish')()
    assert 'read_count=130 longest_ms=100 marker_retries=0 omitted=2 reads=finish_batch' in trace.fields()
    assert 'private' not in trace.fields()
    assert home_reads.observe('get') is None


def test_cancelled_read_does_not_count_finish_time(monkeypatch):
    tick = 0
    monkeypatch.setattr(home_reads, 'perf_counter_ns', lambda: tick * 1_000_000)
    trace = home_reads.HomeReads(SimpleNamespace(visibility_pending=False))
    trace.worker(lambda: None, 'read')
    tick = 24000
    trace.stop_waiting('read')
    finish = trace.worker(lambda: None, 'finish')
    tick += 500
    finish()
    tick += 250
    assert 'read_queue_ms=24000 finish_queue_ms=500' in trace.fields()


def test_denied_retry_is_not_reported_as_another_read():
    from database import conversation_markers
    from utils.other.list_budget import ListReadBudget

    calls = []

    def offline(*args, **kwargs):
        calls.append(1)
        raise OSError()

    client = SimpleNamespace(get_all=offline)
    client.collection = client.document = lambda _: client
    budget = ListReadBudget(deadline_monotonic=24, clock=lambda: 0, max_documents=1)
    trace = home_reads.HomeReads(budget)
    with pytest.raises(conversation_markers.ConversationMarkersUnavailable):
        trace.worker(lambda: conversation_markers.deleted_ids('owner', ['id'], client=client, budget=budget), 'read')()
    assert calls == [1]
    assert trace.retries == 0

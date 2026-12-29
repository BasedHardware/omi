"""Hosted search hydration, using synthetic snapshots and a deterministic clock."""

from functools import partial
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from redis.exceptions import TimeoutError as RedisTimeoutError

from database.transcript_pointer import MultipartPointerReadExpired

from utils.mcp_server import search_timing, tool_metrics
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import conversations
from utils.other.list_budget import ListReadBudgetExhausted

db = conversations.conversations_db


@pytest.fixture
def search(monkeypatch):
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(search_timing, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    steps, calls = MagicMock(), MagicMock()
    monkeypatch.setattr(tool_metrics, 'MCP_HYDRATE_STEP_SECONDS', steps)
    monkeypatch.setattr(tool_metrics, 'MCP_HYDRATE_CALLS', calls)
    reads = []
    ids = ['inline', 'first', 'second']
    client = MagicMock()
    faults = {}
    monkeypatch.setattr(
        db, 'get_mcp_conversations_by_id', partial(db.get_mcp_conversations_by_id, firestore_client=client)
    )
    monkeypatch.setattr(conversations, 'pinecone_enabled', lambda: False)
    monkeypatch.setattr(conversations, 'keyword_search_conversation_ids', lambda *a, **kw: ids)
    monkeypatch.setattr(conversations.history_gate.HistoryGate, '_rule', lambda self: None)

    def snapshot(cid):
        data = {'transcript_segments': []}
        if cid != 'inline':
            data.update(
                transcript_segments={
                    'format': db.transcript_multipart.FORMAT,
                    'conversation_id': cid,
                    'parts': ['a' * 64],
                    'tail': b'[]',
                },
                has_transcript_corrections=True,
            )
        return SimpleNamespace(exists=True, id=cid, to_dict=lambda: data)

    def parents(refs, **kwargs):
        if 'parent_batch_get' in faults:
            raise faults['parent_batch_get']
        reads.append(('parents', len(refs)))
        clock.now += 0.5
        return [snapshot(cid) for cid in ids]

    client.get_all.side_effect = parents

    def markers(uid, keys, **kwargs):
        if 'marker_verify' in faults:
            raise faults['marker_verify']
        reads.append(('markers', len(keys)))
        clock.now += 0.25
        return set()

    def overlay(**kwargs):
        reads.append('overlay')
        clock.now += 0.125
        return SimpleNamespace(exists=True, to_dict=lambda: {})

    client.collection('users').document('owner').collection(
        'transcript_corrections'
    ).document().get.side_effect = overlay

    def decode(uid, raw, compressed):
        reads.append(('fetch', raw['conversation_id']))
        clock.now += 0.5
        return []

    def fence(uid, row, *args):
        if row['id'] == 'second' and 'multipart_fence' in faults:
            clock.now += 0.5
            raise faults['multipart_fence']
        reads.append(('fence', row['id']))
        clock.now += 0.25
        row.pop('_mcp_multipart_revision')
        return row

    def prepare(row, uid, **kwargs):
        clock.now += 0.125
        return row

    def disclose(uid, rows, **kwargs):
        if 'privacy_disclosure' in faults:
            raise faults['privacy_disclosure']
        reads.append(('disclose', len(rows)))
        clock.now += 0.5
        return rows

    monkeypatch.setattr(db.conversation_markers, 'deleted_ids', markers)
    monkeypatch.setattr(db, 'decode_transcript_segments_blob', decode)
    monkeypatch.setattr(db, '_fence_mcp_multipart_read', fence)
    monkeypatch.setattr(db, 'prepare_mcp_card_for_read', prepare)
    monkeypatch.setattr(conversations.media_disclosure, 'visible_cards', disclose)

    def run(*, mcp_search=False):
        return conversations.search_conversation_hits(
            'owner', 'query', limit=5, start_dt=None, end_dt=None, mcp_search=mcp_search
        ).conversations

    return SimpleNamespace(run=run, steps=steps, calls=calls, reads=reads, clock=clock, ids=ids, faults=faults)


def observations(metric):
    labels = [call.args for call in metric.labels.call_args_list]
    values = [call.args[0] for call in metric.labels.return_value.observe.call_args_list]
    assert len(labels) == len(set(labels)) == len(values)
    return dict(zip(labels, values))


def test_summed_steps_do_not_change_reads_or_results(search):
    expected = search.run()
    assert len(expected) == 3
    reads = search.reads.copy()
    search.reads.clear()
    search.steps.labels.assert_not_called()
    search.calls.labels.assert_not_called()
    with tool_metrics.search_execution('search_conversations', 0):
        assert search.run() == expected
    assert search.reads == reads
    assert observations(search.steps) == {
        ('parent_batch_get', 'ok'): 0.5,
        ('marker_verify', 'ok'): 0.25,
        ('corrections', 'ok'): 0.25,
        ('multipart_fetch', 'ok'): 1.0,
        ('multipart_fence', 'ok'): 0.5,
        ('local_prep', 'ok'): 0.375,
        ('privacy_disclosure', 'ok'): 0.5,
    }
    search.calls.labels.assert_called_once_with('1_5', '1_5', 'ok')
    search.calls.labels.return_value.inc.assert_called_once_with()


def test_only_hosted_search_reports_disclosure_budget(search, monkeypatch):
    observed = []
    monkeypatch.setattr(
        conversations.ListReadBudget, 'observe', lambda budget, outcome: observed.append((budget.route, outcome))
    )
    expected = search.run()
    assert observed == []
    assert search.run(mcp_search=True) == expected
    search.faults['privacy_disclosure'] = db.transcript_multipart.MultipartReadExpired()
    with pytest.raises(ToolExecutionError) as error:
        search.run(mcp_search=True)
    assert error.value.http_status == 503
    assert observed == [('mcp-conversation-search', 'complete'), ('mcp-conversation-search', 'error')]


def test_inline_only(search):
    search.ids[:] = ['inline']
    with tool_metrics.search_execution('search_conversations', 0):
        assert len(search.run()) == 1
    assert observations(search.steps) == {
        ('parent_batch_get', 'ok'): 0.5,
        ('marker_verify', 'ok'): 0.25,
        ('local_prep', 'ok'): 0.125,
        ('privacy_disclosure', 'ok'): 0.5,
    }
    search.calls.labels.assert_called_once_with('1_5', '0', 'ok')


@pytest.mark.parametrize('reason,outcome', [('deadline', 'timeout'), ('documents', 'unavailable')])
def test_failure_in_second_fence_preserves_first_duration(search, reason, outcome):
    search.faults['multipart_fence'] = ListReadBudgetExhausted(reason)
    with pytest.raises(ToolExecutionError), tool_metrics.search_execution('search_conversations', 0):
        search.run()
    observed = observations(search.steps)
    assert observed['multipart_fence', outcome] == 0.75
    assert ('multipart_fence', 'ok') not in observed
    assert observed['multipart_fetch', 'ok'] == 1.0
    search.calls.labels.assert_called_once_with('1_5', '1_5', outcome)
    search.calls.labels.return_value.inc.assert_called_once_with()
    search.faults.clear()
    search.run()
    search.calls.labels.assert_called_once()


@pytest.mark.parametrize('where', ['marker_verify', 'privacy_disclosure'])
def test_deadline_at_visibility_check(search, where):
    search.faults[where] = db.transcript_multipart.MultipartReadExpired()
    with pytest.raises(ToolExecutionError), tool_metrics.search_execution('search_conversations', 0):
        search.run()
    assert (where, 'timeout') in observations(search.steps)
    search.calls.labels.assert_called_once_with('1_5', '1_5', 'timeout')


@pytest.mark.parametrize(
    'count,group,parts',
    [
        (0, '0', '0'),
        (1, '1_5', '1_5'),
        (5, '1_5', '1_5'),
        (6, '6_10', '6_plus'),
        (10, '6_10', '6_plus'),
        (11, '11_30', '6_plus'),
        (30, '11_30', '6_plus'),
        (31, '31_plus', '6_plus'),
    ],
)
def test_size_groups_and_slow_boundary(search, count, group, parts):
    batch = search_timing.Hydration(count, count)
    for elapsed, outcome, expected in [(3.999, 'ok', 'ok'), (4, 'ok', 'slow_4s'), (5, 'timeout', 'timeout')]:
        tool_metrics.record_hydration(batch, outcome, elapsed)
        search.calls.labels.assert_called_with(group, parts, expected)


def test_nested_steps_and_separate_batches(search):
    with tool_metrics.search_execution('search_conversations', 0):

        @search_timing.timed_hydration
        def hydrate(ids):
            with search_timing.step('privacy_disclosure'):
                search.clock.now += 1
                with search_timing.step('parent_batch_get'):
                    search.clock.now += 3

        hydrate(['a'])
        assert observations(search.steps) == {('privacy_disclosure', 'ok'): 1, ('parent_batch_get', 'ok'): 3}
        search.steps.reset_mock()
        hydrate(['b'])
        assert observations(search.steps) == {('privacy_disclosure', 'ok'): 1, ('parent_batch_get', 'ok'): 3}
    assert search.calls.labels.call_count == 2
    search.calls.labels.assert_called_with('0', '0', 'slow_4s')


def test_closed_labels_and_buckets():
    assert tool_metrics.MCP_HYDRATE_STEP_SECONDS._labelnames == ('step', 'outcome')
    assert tool_metrics.MCP_HYDRATE_CALLS._labelnames == ('conversations', 'multipart', 'outcome')
    assert list(tool_metrics.MCP_HYDRATE_STEP_SECONDS._upper_bounds) == [
        0.05,
        0.1,
        0.25,
        0.5,
        1,
        2,
        4,
        8,
        16,
        30,
        float('inf'),
    ]


def test_parent_timeout_counts_only_snapshots_already_read(search):
    error = ListReadBudgetExhausted('deadline')
    error.partial_snapshots = [object()] * 6
    search.faults['parent_batch_get'] = error
    with pytest.raises(ToolExecutionError), tool_metrics.search_execution('search_conversations', 0):
        search.run()
    assert observations(search.steps) == {('parent_batch_get', 'timeout'): 0.0}
    search.calls.labels.assert_called_once_with('6_10', '0', 'timeout')


@pytest.mark.parametrize('error', [MultipartPointerReadExpired(), RedisTimeoutError()])
def test_dependency_timeout_without_wrapped_cause(search, error):
    with tool_metrics.search_execution('search_conversations', 0):

        @search_timing.timed_hydration
        def hydrate(ids):
            with search_timing.step('multipart_fetch'):
                raise error

        with pytest.raises(type(error)):
            hydrate(['first'])
    assert observations(search.steps) == {('multipart_fetch', 'timeout'): 0.0}
    search.calls.labels.assert_called_once_with('0', '0', 'timeout')


def test_metric_failure_cannot_change_results(search):
    expected = search.run()
    search.calls.labels.side_effect = RuntimeError('collector unavailable')
    with tool_metrics.search_execution('search_conversations', 0):
        assert search.run() == expected


def test_rejects_unknown_labels(search):
    batch = search_timing.Hydration(seconds={'unknown': 1, 'marker_verify': 1}, failures={'marker_verify': 'unknown'})
    tool_metrics.record_hydration(batch, 'unknown', 0)
    search.calls.labels.assert_not_called()
    tool_metrics.record_hydration(batch, 'ok', 0)
    search.steps.labels.assert_not_called()

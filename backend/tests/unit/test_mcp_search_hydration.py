"""Hosted search hydration, using synthetic snapshots and a deterministic clock."""

from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from utils.agent_capabilities import transcripts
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
    monkeypatch.setattr(db, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(db.transcript_multipart, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(conversations, 'pinecone_enabled', lambda: False)
    monkeypatch.setattr(conversations, 'keyword_search_conversation_ids', lambda *a, **kw: ids)
    monkeypatch.setattr(conversations.history_gate.HistoryGate, 'cutoff', lambda self: None)
    monkeypatch.setattr(conversations.history_gate, 'apply', lambda uid, cards: cards)
    monkeypatch.setattr(db, 'is_visible_conversation', lambda *a, **kw: True)

    def snapshot(cid):
        data = {'transcript_segments': []}
        if cid != 'inline':
            data.update(
                transcript_segments={'format': db.transcript_multipart.FORMAT, 'cid': cid},
                has_transcript_corrections=True,
            )
        return SimpleNamespace(exists=True, id=cid, to_dict=lambda: data)

    def parents(refs, **kwargs):
        reads.append(('parents', len(refs)))
        clock.now += 0.5
        return [snapshot(cid) for cid in ids]

    client.get_all.side_effect = parents

    def markers(uid, keys, **kwargs):
        reads.append(('markers', len(keys)))
        clock.now += 0.25
        return set()

    def overlay(reference, budget, **kwargs):
        reads.append('overlay')
        clock.now += 0.125
        return SimpleNamespace(to_dict=lambda: {})

    def decode(uid, raw, compressed):
        reads.append(('fetch', raw['cid']))
        clock.now += 0.5
        return []

    def fence(uid, row, *args):
        reads.append(('fence', row['id']))
        clock.now += 0.25
        row.pop('_mcp_multipart_revision')
        return row

    def prepare(row, uid, **kwargs):
        clock.now += 0.125
        return row

    def disclose(uid, rows, **kwargs):
        reads.append(('disclose', len(rows)))
        clock.now += 0.5
        return rows

    monkeypatch.setattr(db.conversation_markers, 'deleted_ids', markers)
    monkeypatch.setattr(
        db.transcript_multipart.Manifest,
        'parse',
        lambda raw: SimpleNamespace(conversation_id=raw['cid'], paging_revision=lambda **kw: 'revision'),
    )
    monkeypatch.setattr(transcripts, 'budgeted_document_get', overlay)
    monkeypatch.setattr(db, 'decode_transcript_segments_blob', decode)
    monkeypatch.setattr(db, '_fence_mcp_multipart_read', fence)
    monkeypatch.setattr(db, 'prepare_mcp_card_for_read', prepare)
    monkeypatch.setattr(conversations.media_disclosure, 'visible_cards', disclose)

    def run():
        return conversations.search_conversation_hits(
            'owner', 'query', limit=5, start_dt=None, end_dt=None
        ).conversations

    return SimpleNamespace(run=run, steps=steps, calls=calls, reads=reads, clock=clock, ids=ids, fence=fence)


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
def test_failure_in_second_fence_preserves_first_duration(search, monkeypatch, reason, outcome):
    def fail_second(uid, row, *args):
        if row['id'] == 'second':
            search.clock.now += 0.5
            raise ListReadBudgetExhausted(reason)
        return search.fence(uid, row, *args)

    monkeypatch.setattr(db, '_fence_mcp_multipart_read', fail_second)
    with pytest.raises(ToolExecutionError), tool_metrics.search_execution('search_conversations', 0):
        search.run()
    observed = observations(search.steps)
    assert observed['multipart_fence', outcome] == 0.75
    assert ('multipart_fence', 'ok') not in observed
    assert observed['multipart_fetch', 'ok'] == 1.0
    search.calls.labels.assert_called_once_with('1_5', '1_5', outcome)
    search.calls.labels.return_value.inc.assert_called_once_with()
    monkeypatch.setattr(db, '_fence_mcp_multipart_read', search.fence)
    search.run()
    search.calls.labels.assert_called_once()


@pytest.mark.parametrize('where', ['marker_verify', 'privacy_disclosure'])
def test_deadline_at_visibility_check(search, monkeypatch, where):
    target, name = (
        (db.conversation_markers, 'deleted_ids')
        if where == 'marker_verify'
        else (conversations.media_disclosure, 'visible_cards')
    )
    monkeypatch.setattr(target, name, Mock(side_effect=db.transcript_multipart.MultipartReadExpired()))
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


def test_parent_timeout_counts_only_snapshots_already_read(search, monkeypatch):
    error = ListReadBudgetExhausted('deadline')
    error.partial_snapshots = [object()] * 6
    monkeypatch.setattr(db, 'budgeted_get_all', Mock(side_effect=error))
    with pytest.raises(ToolExecutionError), tool_metrics.search_execution('search_conversations', 0):
        search.run()
    assert observations(search.steps) == {('parent_batch_get', 'timeout'): 0.0}
    search.calls.labels.assert_called_once_with('6_10', '0', 'timeout')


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

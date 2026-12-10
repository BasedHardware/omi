"""``omi_conversations_v3_outline_calls_total{path, miss}``: why the builder asked the model for an outline.

It counts the same calls as ``omi_conversations_v3_model_calls_total{kind="outline"}`` and is derived from the
pass's in-memory state only, so it changes no read, write or outline.
"""

from datetime import timedelta

import pytest

from config import reliability_experiments
from database import conversations_v3 as store
from tests.unit.test_conversations_v3_review import AT, builder, source  # noqa: F401 (fixture)
from utils.conversations.v3 import metrics, service

MISS_ARGS = dict(
    failed=False,
    lines_match=False,
    outlined_before=True,
    previous_derived=False,
    lines_decisive=False,
    earlier_derived=False,
)


@pytest.mark.parametrize(
    'changes, expected',
    [
        ({}, 'other'),
        ({'failed': True, 'lines_match': True, 'outlined_before': False}, 'failed'),
        ({'lines_match': True, 'outlined_before': False, 'previous_derived': True}, 'background'),
        ({'outlined_before': False, 'previous_derived': True, 'lines_decisive': True}, 'new'),
        ({'outlined_before': None}, 'other'),
        ({'previous_derived': True, 'lines_decisive': True, 'earlier_derived': True}, 'preceding'),
        ({'lines_decisive': True, 'earlier_derived': True}, 'lines'),
        ({'earlier_derived': True}, 'background'),
    ],
)
def test_the_miss_reason_takes_the_first_matching_evidence(changes, expected):
    assert metrics.outline_miss(**{**MISS_ARGS, **changes}) == expected
    assert expected in metrics.OUTLINE_CALL_MISSES


@pytest.mark.parametrize(
    'miss, on_open, ready, expected',
    [
        ('failed', True, False, 'retry'),
        ('failed', False, True, 'retry'),
        ('lines', True, False, 'on_open'),
        ('lines', True, True, 'ready'),
        ('new', False, True, 'ready'),
    ],
)
def test_the_path_is_retry_then_the_open_bypass_then_ready(miss, on_open, ready, expected):
    assert metrics.outline_path(miss, on_open=on_open, outline_ready=ready) == expected
    assert expected in metrics.OUTLINE_CALL_PATHS


def group(rid='r', start=AT, end=AT + timedelta(seconds=10), ready=True):
    return {'lines': [{'conversation_id': rid, 'start': start}], 'end': end, 'outline_ready': ready, 'fingerprint': 'g'}


def conversation(**extra):
    return {
        'v3_recording_ids': ['r'],
        'started_at': AT,
        'finished_at': AT + timedelta(seconds=10),
        'structured': {'overview': 'You made a plan.'},
        **extra,
    }


@pytest.mark.parametrize(
    'row, expected',
    [
        (conversation(), 'outlined'),
        (conversation(structured={'overview': ''}), None),  # a placeholder or a live title only
        (conversation(structured='opaque'), None),
        (conversation(v3_process_failure_reason='outline'), 'failed'),
        (conversation(deleted=True), None),
        (conversation(v3_recording_ids=['other']), None),
        (conversation(started_at=AT + timedelta(seconds=11), finished_at=AT + timedelta(seconds=20)), None),
        (conversation(finished_at=None), None),
    ],
)
def test_the_stretch_history_reads_only_overlapping_loaded_conversations(row, expected):
    assert service._stretch_history(group(), {'c': row}) == expected


def labels(stretch=None, *, evidence=(set(), set(), False, False), existing=None, **kwargs):
    args = dict(fingerprint='fp', lines_key='lk', said=([], []), index=0, derived=[], on_open=False)
    return service._outline_call_labels(
        stretch or group(), evidence, existing={} if existing is None else existing, **{**args, **kwargs}
    )


def test_call_labels_from_pass_state():
    assert labels() == ('ready', 'new')
    assert labels(existing={'c': conversation()}) == ('ready', 'other')
    assert labels(evidence=({'fp'}, set(), False, True)) == ('retry', 'failed')
    assert labels(evidence=({'lk'}, set(), False, True)) == ('retry', 'failed')
    failed_row = {'c': conversation(v3_process_failure_reason='outline')}
    assert labels(existing=failed_row, evidence=(set(), set(), False, True)) == ('retry', 'failed')
    # Without the retry the failed row is not dropped, so its failure is not why the call missed.
    assert labels(existing=failed_row, evidence=(set(), set(), False, False)) == ('ready', 'other')
    assert labels(existing={'c': conversation()}, evidence=(set(), {'lk'}, False, False)) == ('ready', 'background')
    seen = {'c': conversation()}
    assert labels(existing=seen, evidence=(set(), set(), True, False)) == ('ready', 'lines')
    assert labels(existing=seen, index=1, derived=[True]) == ('ready', 'preceding')
    assert labels(existing=seen, index=2, derived=[True, False]) == ('ready', 'background')
    assert labels(group(ready=False), existing=seen, on_open=True) == ('on_open', 'other')
    # The pass computes the lines key itself when the experiment did not.
    computed = service.context.lines_key(group(), [], [])
    assert labels(existing=seen, lines_key=None, evidence=(set(), {computed}, False, False)) == ('ready', 'background')


def test_unexpected_state_never_fails_the_pass():
    assert labels(existing={'c': None}) == ('ready', 'other')


def counts():
    calls = {
        (p, m): metrics.OUTLINE_CALLS.labels(p, m)._value.get()
        for p in ('ready', 'on_open', 'retry')
        for m in metrics.OUTLINE_CALL_MISSES
    }
    return calls, metrics.MODEL_CALLS.labels('outline')._value.get()


def delta(before):
    after = counts()
    changed = {key: after[0][key] - value for key, value in before[0].items() if after[0][key] != value}
    assert sum(changed.values()) == after[1] - before[1], 'the new counter sums to model_calls{kind=outline}'
    return changed


@pytest.fixture
def passes(builder, monkeypatch):  # noqa: F811
    committed, calls = builder
    stored = []

    async def run(recordings, *, existing=None, **kwargs):
        monkeypatch.setattr(store, 'load', lambda *a, **kw: (recordings, dict(existing or {}), list(stored)))
        await service.reconcile('u', **kwargs)
        stored[:] = committed[-1][5]
        return committed[-1]

    return run, calls


def grown():
    recording = source('r')
    recording['transcript_segments'].append({'text': 'one more late line', 'start': 11, 'end': 14})
    return {'r': recording}


@pytest.mark.asyncio
@pytest.mark.parametrize('experiment, again', [('', 'other'), ('outline_context_on_demand', 'lines')])
async def test_a_builder_pass_counts_each_outline_call_once(passes, monkeypatch, experiment, again):
    monkeypatch.setenv(reliability_experiments.ENV, experiment)
    run, calls = passes

    before = counts()
    first = await run({'r': source('r')})
    assert len(calls) == 1 and delta(before) == {('ready', 'new'): 1}

    # The same lines again: answered from the stored outline, no call and no count.
    existing = {row['id']: row for row in first[4]}
    before = counts()
    await run({'r': source('r')}, existing=existing)
    assert len(calls) == 1 and delta(before) == {}

    # A late line: the stretch was outlined before; only stored lines keys can tell that its lines changed.
    before = counts()
    await run(grown(), existing=existing)
    assert len(calls) == 2 and delta(before) == {('ready', again): 1}

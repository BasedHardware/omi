"""``OMI_V3_OUTLINE_POLICY``: a stretch's outline is stored and found by what was said alone."""

from datetime import timedelta
from pathlib import Path
import re

import pytest
import yaml

from config import conversations_v3 as config
from database import conversations_v3 as store
from tests.unit.test_conversations_v3_review import AT, builder, source  # noqa: F401 (fixture)
from utils.conversations.v3 import context, outline, service

POLICY = 'OMI_V3_OUTLINE_POLICY'
LATER = AT + timedelta(hours=1)


def row(fingerprint, **extra):
    return {'fingerprint': fingerprint, 'entries': [{'first_line': 1, 'title': fingerprint}], **extra}


def morning():
    return {'morning': source('morning')}


def afternoon():
    segments = [{'text': 'other speech about a synthetic trip', 'start': 0, 'end': 10}]
    return {
        'afternoon': source(
            'afternoon', started_at=LATER, finished_at=LATER + timedelta(seconds=10), transcript_segments=segments
        )
    }


@pytest.fixture
def passes(builder, monkeypatch):
    """Run builder passes over chosen recordings; the stored list is whatever the last pass committed."""
    committed, calls = builder
    stored = []

    async def run(recordings, *, existing=None, **kwargs):
        def load(*args, **options):
            run.loads.append(options)
            return recordings, dict(existing or {}), list(stored)

        monkeypatch.setattr(store, 'load', load)
        await service.reconcile('u', **kwargs)
        stored[:] = committed[-1][5]
        return committed[-1]

    run.loads = []
    return run, calls, stored


def titles(commit):
    return sorted((row['started_at'], row['structured']['title']) for row in commit[4])


@pytest.fixture(autouse=True)
def _lines_key_lookup_alone(monkeypatch):
    # These pin the lines-key lookup alone; settled and growth reuse on top of it (default on) are covered in
    # test_conversations_v3_outline_compact_reuse.py.
    monkeypatch.setenv('OMI_V3_OUTLINE_COMPACT_REUSE', 'off')


@pytest.mark.parametrize(
    'value, expected',
    [
        (None, 'key'),
        ('', 'key'),
        ('off', 'off'),
        (' OFF ', 'off'),
        ('key', 'key'),
        ('key_np', 'key_np'),
        ('due', 'key'),
    ],
)
def test_policy_values(monkeypatch, value, expected):
    monkeypatch.delenv(POLICY, raising=False)
    if value is not None:
        monkeypatch.setenv(POLICY, value)
    assert config.outline_policy() == expected


@pytest.mark.asyncio
async def test_off_is_the_earlier_path(passes, monkeypatch):
    monkeypatch.setenv(POLICY, 'off')
    monkeypatch.setattr(service, '_outlines_by_lines', lambda *a, **kw: pytest.fail('policy path used while off'))
    run, calls, stored = passes
    await run(morning())
    await run(afternoon())
    await run(morning())
    assert len(calls) == 3 and not any('lines_key' in row for row in stored)  # the skipped stretch is paid twice


@pytest.mark.asyncio
@pytest.mark.parametrize('policy', [None, 'key', 'key_np'])
async def test_an_outline_is_stored_under_its_lines_key_and_survives_a_pass_that_skips_it(passes, monkeypatch, policy):
    monkeypatch.delenv(POLICY, raising=False)
    if policy:
        monkeypatch.setenv(POLICY, policy)
    run, calls, stored = passes

    first = await run(morning())
    assert stored[0]['fingerprint'] == stored[0]['lines_key']
    await run(afternoon())
    assert len(calls) == 2 and len(stored) == 2
    again = await run(morning())

    assert len(calls) == 2  # off pays a third call here
    assert titles(again) == titles(first)


@pytest.mark.asyncio
async def test_changed_account_background_does_not_ask_again(passes, monkeypatch):
    monkeypatch.setenv(POLICY, 'key')
    run, calls, _ = passes
    await run(morning())
    monkeypatch.setattr(service.context, 'outline_sources', lambda *a: ({'profile_text': 'a new profile'}, [], []))
    await run(morning())
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_changed_lines_ask_again_with_the_background_in_the_prompt(passes, monkeypatch):
    monkeypatch.setenv(POLICY, 'key')
    run, calls, _ = passes
    await run(morning())
    more = [{'text': 'speech for a synthetic plan and more of it', 'start': 0, 'end': 10}]
    await run({'morning': source('morning', transcript_segments=more)})
    assert len(calls) == 2
    assert any('BACKGROUND CONTEXT' in text for _, text in calls[1])


@pytest.mark.asyncio
@pytest.mark.parametrize('policy, expected', [('key', 4), ('key_np', 3)])
async def test_a_renamed_preceding_conversation_asks_again_only_while_it_is_in_the_key(
    passes, monkeypatch, policy, expected
):
    monkeypatch.setenv(POLICY, policy)
    run, calls, _ = passes
    answers = iter(['A plan', 'A trip', 'A longer plan', 'A trip again'])

    def model(uid, prompt):
        calls.append(prompt)
        return '{"conversations":[{"first_line":1,"title":"%s","line":"You talked.","kind":"conversation"}]}' % next(
            answers
        )

    monkeypatch.setattr(service.models, 'outline', model)
    await run({**morning(), **afternoon()})
    assert len(calls) == 2
    more = [{'text': 'speech for a synthetic plan and more of it', 'start': 0, 'end': 10}]
    await run({'morning': source('morning', transcript_segments=more), **afternoon()})

    assert len(calls) == expected
    # The preceding conversation stays in the prompt of every call that has one.
    assert any('Preceding conversation: A plan' in text for _, text in calls[1])


def test_the_lines_key_leaves_the_account_background_out():
    group = {'fingerprint': 'said'}
    messages = [('system', 'rules'), ('human', 'Transcript')]
    preceding = [('human', 'Preceding conversation: Standup\n')]
    key = context.lines_key(group, messages, preceding)
    assert key == context.lines_key(group, messages, list(preceding))
    assert key != context.lines_key(group, messages, [])
    assert key != context.cache_key(group, [*messages, ('human', 'BACKGROUND CONTEXT'), *preceding])


@pytest.mark.asyncio
async def test_key_np_sends_the_same_prompts_as_key_and_only_skips_the_preceding_cascade(passes, monkeypatch):
    """Paired hermetic parity: on the same passes, key_np asks the model with byte-identical prompts and skips
    only the re-ask whose sole change is the preceding conversation's title."""
    more = [{'text': 'speech for a synthetic plan and more of it', 'start': 0, 'end': 10}]
    prompts = {}
    for policy in ('key', 'key_np'):
        monkeypatch.setenv(POLICY, policy)
        run, calls, stored = passes
        calls.clear()
        stored.clear()
        answers = iter(['A plan', 'A trip', 'A longer plan', 'A trip again'])

        def model(uid, prompt, calls=calls, answers=answers):
            calls.append(prompt)
            title = next(answers)
            return (
                '{"conversations":[{"first_line":1,"title":"%s","line":"You talked.","kind":"conversation"}]}' % title
            )

        monkeypatch.setattr(service.models, 'outline', model)
        await run({**morning(), **afternoon()})
        await run({'morning': source('morning', transcript_segments=more), **afternoon()})
        prompts[policy] = [list(prompt) for prompt in calls]

    assert len(prompts['key']) == 4 and len(prompts['key_np']) == 3
    assert prompts['key_np'] == prompts['key'][:3]


def test_a_partial_pass_keeps_every_unvisited_row_unmarked_as_before():
    cached = [row('a', preview_key='300:a'), row('b'), row('c', preview_key='300:c')]
    kept = outline.with_unvisited(cached, [row('b2')], {'300:c'}, every=True)
    assert kept == [cached[0], cached[1], row('b2')]


def test_only_reusable_model_outlines_are_kept_and_marked():
    failed = {'fingerprint': 'failed', 'entries': [{'first_line': 1, 'title': 'first words', '_outline_failed': True}]}
    cached = [row('old'), failed, row('preview', preview_key='300:x'), row('visited'), row('new')]
    visited = {'fingerprint': 'visited', 'entries': [{'first_line': 1, 'title': 'fresh answer'}]}
    kept = outline.with_unvisited(cached, [visited], set(), every=False)
    assert kept == [{**row('old'), 'kept': True}, {**row('new'), 'kept': True}, visited]


def test_kept_rows_stay_inside_the_row_and_byte_bounds_newest_first(monkeypatch):
    cached = [row(f'old-{index}') for index in range(200)]
    current = [row('current-1'), row('current-2')]
    kept = outline.with_unvisited(cached, current, set(), every=False)
    assert len(kept) == outline.STORED_OUTLINES and kept[-2:] == current
    assert [entry['fingerprint'] for entry in kept[:-2]] == [f'old-{index}' for index in range(74, 200)]

    monkeypatch.setattr(outline, 'STORED_OUTLINE_BYTES', 400)
    small = outline.with_unvisited(cached, current, set(), every=False)
    assert small[-2:] == current and 0 < len(small) < 8
    assert [entry['fingerprint'] for entry in small[:-2]] == [f'old-{index}' for index in range(202 - len(small), 200)]

    # The pass's own rows are never dropped, however many there are.
    many = [row(f'current-{index}') for index in range(150)]
    assert outline.with_unvisited(cached, many, set(), every=False) == many


@pytest.mark.parametrize('target', ['sync', 'backend_sync', 'backend_integration'])
def test_outline_counters_survive_gmp_relabeling(target):
    config = yaml.safe_load((Path(__file__).resolve().parents[2] / f'deploy/cloud_run_gmp_{target}.yaml').read_text())
    keep = next(rule for rule in config['spec']['endpoints'][0]['metricRelabeling'] if rule['action'] == 'keep')
    for counter in (
        service.metrics.OUTLINE_REUSE,
        service.metrics.OUTLINE_REPLAY,
        service.metrics.OUTLINE_REPLAY_INPUT,
    ):
        assert re.fullmatch(keep['regex'], f'{counter._name}_total')
    assert service.metrics.OUTLINE_REUSE._name == 'omi_conversations_v3_outline_reuse'

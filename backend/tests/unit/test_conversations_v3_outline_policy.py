"""``OMI_V3_OUTLINE_POLICY``: the outline key by what was said, and the one rule for an outline model call."""

from datetime import datetime, timedelta, timezone

import pytest

from config import conversations_v3 as config
from tests.unit.test_conversations_v3_review import AT, builder, source  # noqa: F401 (fixture)
from tests.unit.test_reliability_experiment_outline_keep_stored import afternoon, morning, passes, titles  # noqa: F401
from utils.conversations.v3 import context, outline, outline_due, service
from utils.conversations.v3.outline_due import BUILDER, CALL, ON_OPEN, REUSE, WAIT

POLICY, GROWTH = 'OMI_V3_OUTLINE_POLICY', 'OMI_V3_OUTLINE_DUE_GROWTH'
T0 = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    'value, expected',
    [(None, 'off'), ('', 'off'), ('off', 'off'), (' KEY ', 'key'), ('due', 'due'), ('due_np', 'due_np'), ('bc', 'off')],
)
def test_policy_values(monkeypatch, value, expected):
    monkeypatch.delenv(POLICY, raising=False)
    if value is not None:
        monkeypatch.setenv(POLICY, value)
    assert config.outline_policy() == expected


@pytest.mark.parametrize(
    'value, expected', [(None, 1.5), ('2', 2.0), ('1', 1.5), ('0.5', 1.5), ('x', 1.5), ('inf', 1.5)]
)
def test_growth_values(monkeypatch, value, expected):
    monkeypatch.delenv(GROWTH, raising=False)
    if value is not None:
        monkeypatch.setenv(GROWTH, value)
    assert config.outline_due_growth() == expected


def line(index, text='one two three four five', rid='r'):
    start = T0 + timedelta(seconds=10 * index)
    return {
        'start': start,
        'end': start + timedelta(seconds=9),
        'text': text,
        'speaker': 'S1',
        'conversation_id': rid,
        'segment': {'id': f's{index}', 'text': text},
    }


def stretch(count, *, ready=True, locked=False, **extra):
    lines = [line(index) for index in range(count)]
    return {
        'key': 'k',
        'lines': lines,
        'end': lines[-1]['end'],
        'outline_ready': ready or locked,
        'finished': locked,
        'locked': locked,
        'fingerprint': f'said-{count}',
        **extra,
    }


def entry(first_line, title):
    return {'first_line': first_line, 'title': title, 'line': '', 'kind': 'conversation', 'sections': []}


def called_on(group, entries):
    """The stored outline of a model call on ``group``, as the pass stores it for an open stretch."""
    return {
        'fingerprint': 'stored',
        'entries': entries,
        'preview_key': '1800:k',
        'anchors': outline.preview_anchors(group, entries),
        **outline_due.read(group, entries),
    }


TWO = [entry(1, 'Standup'), entry(3, 'Lunch plans')]


def test_no_stored_outline_is_called_when_ready_or_opened_and_waits_otherwise():
    assert outline_due.outline_due(stretch(4), None, BUILDER) == CALL
    assert outline_due.outline_due(stretch(4, ready=False), None, ON_OPEN) == CALL
    assert outline_due.outline_due(stretch(4, ready=False), None, BUILDER) == WAIT


def test_speech_still_arriving_waits_even_with_a_stored_outline():
    stored = called_on(stretch(4), TWO)
    assert outline_due.outline_due(stretch(40, ready=False), stored, BUILDER) == WAIT


def test_an_open_stretch_reuses_its_outline_until_its_words_reach_the_floor():
    stored = called_on(stretch(4), TWO)  # 20 words
    assert outline_due.outline_due(stretch(5), stored, BUILDER, growth=1.5) == REUSE  # 25 words
    assert outline_due.outline_due(stretch(5), stored, ON_OPEN, growth=1.5) == REUSE  # an open obeys the same rule
    assert outline_due.outline_due(stretch(6), stored, BUILDER, growth=1.5) == CALL  # 30 words
    assert outline_due.outline_due(stretch(6), stored, ON_OPEN, growth=2.0) == REUSE


def test_a_locked_stretch_never_reuses_an_outline_of_other_lines():
    stored = called_on(stretch(4), TWO)
    assert outline_due.outline_due(stretch(5, locked=True), stored, BUILDER, growth=100) == CALL


def test_a_changed_line_before_the_last_conversation_is_called():
    stored = called_on(stretch(4), TWO)
    grown = stretch(5)
    grown['lines'][1] = {**grown['lines'][1], 'text': 'revised words here'}
    assert outline_due.outline_due(grown, stored, BUILDER, growth=100) == CALL
    # A revised line inside the last, still open conversation is that conversation growing.
    tail = stretch(5)
    tail['lines'][3] = {**tail['lines'][3], 'text': 'one two three four five six'}
    assert outline_due.outline_due(tail, stored, BUILDER, growth=100) == REUSE


def test_a_late_line_before_the_last_conversation_is_called():
    stored = called_on(stretch(4), TWO)
    grown = stretch(5)
    late = {**line(0), 'start': T0 + timedelta(seconds=15), 'end': T0 + timedelta(seconds=16)}
    late['segment'] = {'id': 'late', 'text': late['text']}
    grown['lines'].insert(2, late)
    assert outline_due.outline_due(grown, stored, BUILDER, growth=100) == CALL


def test_a_lost_conversation_start_is_called():
    stored = called_on(stretch(4), TWO)
    grown = stretch(5)
    del grown['lines'][2]  # the line the second conversation started on
    assert outline_due.outline_due(grown, stored, BUILDER, growth=100) == CALL


def test_a_locked_card_inside_the_last_conversation_is_called():
    """The speech after that card would otherwise be a second card under the stored title (the bc failure)."""
    stored = called_on(stretch(4), TWO)
    grown = stretch(5)
    tail_start = grown['lines'][2]['start']
    assert outline_due.outline_due(grown, stored, BUILDER, growth=100, locked_starts=[T0]) == REUSE  # the first card
    assert outline_due.outline_due(grown, stored, BUILDER, growth=100, locked_starts=[T0, tail_start]) == CALL


def test_a_stored_outline_without_what_its_call_read_is_called():
    stored = called_on(stretch(4), TWO)
    for missing in ('words', 'head', 'anchors'):
        legacy = {k: v for k, v in stored.items() if k != missing}
        assert outline_due.outline_due(stretch(5), legacy, BUILDER, growth=100) == CALL


def test_a_reuse_carries_what_the_call_read_not_what_the_reuse_saw():
    stored = called_on(stretch(4), TWO)
    assert outline_due.carried(stored) == {'words': 20, 'head': stored['head']}
    assert outline_due.carried({'fingerprint': 'x', 'entries': []}) == {}


def test_locked_starts_are_locked_cards_on_the_stretch_recordings():
    group = stretch(2)
    existing = {
        'locked': {'started_at': T0, 'v3_recording_ids': ['r']},
        'open': {'started_at': T0, 'v3_recording_ids': ['r'], 'v3_unlocked': True},
        'live': {'started_at': T0, 'v3_recording_ids': ['r'], 'status': 'in_progress'},
        'other': {'started_at': T0 + timedelta(hours=1), 'v3_recording_ids': ['x']},
    }
    assert service._locked_starts(group, existing) == [T0]
    assert service._locked_starts(group, None) == []


@pytest.mark.asyncio
async def test_off_never_enters_the_policy_path(passes, monkeypatch):
    monkeypatch.delenv(POLICY, raising=False)
    monkeypatch.setattr(service, '_outlines_by_lines', lambda *a, **kw: pytest.fail('policy path used while off'))
    run, calls, stored = passes
    await run(morning())
    assert len(calls) == 1 and 'lines_key' not in stored[0]


@pytest.mark.asyncio
@pytest.mark.parametrize('policy', ['key', 'due', 'due_np'])
async def test_an_outline_is_stored_under_its_lines_key_and_survives_a_pass_that_skips_it(passes, monkeypatch, policy):
    monkeypatch.setenv(POLICY, policy)
    run, calls, stored = passes

    first = await run(morning())
    assert stored[0]['fingerprint'] == stored[0]['lines_key']
    await run(afternoon())
    assert len(calls) == 2 and len(stored) == 2
    again = await run(morning())

    assert len(calls) == 2  # main pays a third call here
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
@pytest.mark.parametrize('policy, expected', [('due', 4), ('due_np', 3)])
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
    group = stretch(2)
    messages = [('system', 'rules'), ('human', 'Transcript')]
    preceding = [('human', 'Preceding conversation: Standup\n')]
    key = context.lines_key(group, messages, preceding)
    assert key == context.lines_key(group, messages, list(preceding))
    assert key != context.lines_key(group, messages, [])
    assert key != context.cache_key(group, [*messages, ('human', 'BACKGROUND CONTEXT'), *preceding])

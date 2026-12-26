"""``OMI_V3_OUTLINE_POLICY``: a stretch's outline is stored and found by what was said alone."""

import pytest

from config import conversations_v3 as config
from tests.unit.test_conversations_v3_review import AT, builder, source  # noqa: F401 (fixture)
from tests.unit.test_reliability_experiment_outline_keep_stored import afternoon, morning, passes, titles  # noqa: F401
from utils.conversations.v3 import context, service

POLICY = 'OMI_V3_OUTLINE_POLICY'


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

"""Two-stage AI user profile synthesis is return-only through get_llm('memories')."""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from utils.llm import ai_user_profile, gateway_resilience, model_config


@contextmanager
def _fake_track_usage(*_args, **_kwargs):
    yield


def _patch(
    monkeypatch,
    replies: list[str],
    captured: list[list[tuple[str, str]]],
    bounds: list[dict] | None = None,
):
    bounds = bounds if bounds is not None else []

    class FakeLLM:
        def bind(self, **kwargs):
            bounds.append(kwargs)
            return self

        def invoke(self, messages):
            captured.append(messages)
            return SimpleNamespace(content=replies[len(captured) - 1])

    get_llm = Mock(return_value=FakeLLM())
    monkeypatch.setattr(ai_user_profile, 'get_llm', get_llm)
    monkeypatch.setattr(ai_user_profile, 'track_usage', _fake_track_usage)
    return get_llm


def test_stage_prompts_keep_their_hallucination_and_merge_guards():
    stage1 = ai_user_profile._STAGE1_SYSTEM_PROMPT
    assert 'third person' in stage1
    assert 'ONLY include facts that are directly evidenced' in stage1
    assert 'NEVER fabricate email addresses' in stage1
    assert 'under 2000 characters' in stage1

    stage2 = ai_user_profile._STAGE2_SYSTEM_PROMPT
    assert 'MERGE RULES' in stage2
    assert 'Do NOT hallucinate' in stage2
    assert 'under 2000 characters' in stage2


def test_no_source_items_returns_none():
    empty = ai_user_profile.ProfileSources(memories=['  '], tasks=[])
    assert ai_user_profile.synthesize_ai_user_profile('uid', empty) is None


def test_single_stage_when_no_past_profiles(monkeypatch):
    captured: list[list[tuple[str, str]]] = []
    _patch(monkeypatch, ['- User is an engineer'], captured)

    result = ai_user_profile.synthesize_ai_user_profile(
        'uid',
        ai_user_profile.ProfileSources(memories=['[work] engineer'], goals=['ship the desktop app']),
    )

    assert result is not None
    assert result.profile_text == '- User is an engineer'
    assert result.data_sources_used == ['memories', 'goals']
    assert result.item_count == 2
    assert len(captured) == 1
    stage1_user = captured[0][1][1]
    assert '## Memories about the user' in stage1_user
    assert '## Active goals' in stage1_user
    assert '## Recent tasks' not in stage1_user


def test_consolidates_with_past_profiles(monkeypatch):
    captured: list[list[tuple[str, str]]] = []
    _patch(monkeypatch, ['- fresh fact', '- merged fact'], captured)

    result = ai_user_profile.synthesize_ai_user_profile(
        'uid',
        ai_user_profile.ProfileSources(memories=['[work] engineer']),
        past_profiles=['- old fact', '  '],
    )

    assert result is not None
    assert result.profile_text == '- merged fact'
    assert len(captured) == 2
    stage2_user = captured[1][1][1]
    assert '- fresh fact' in stage2_user
    assert '- old fact' in stage2_user


def test_empty_stage1_content_returns_none(monkeypatch):
    captured: list[list[tuple[str, str]]] = []
    _patch(monkeypatch, ['   '], captured)

    assert (
        ai_user_profile.synthesize_ai_user_profile('uid', ai_user_profile.ProfileSources(memories=['[work] engineer']))
        is None
    )


def test_empty_stage2_content_does_not_return_a_partial_profile(monkeypatch):
    captured: list[list[tuple[str, str]]] = []
    _patch(monkeypatch, ['- fresh fact', ''], captured)

    result = ai_user_profile.synthesize_ai_user_profile(
        'uid',
        ai_user_profile.ProfileSources(memories=['[work] engineer']),
        past_profiles=['- old fact'],
    )

    assert result is None


def test_profile_text_is_hard_capped(monkeypatch):
    captured: list[list[tuple[str, str]]] = []
    _patch(monkeypatch, ['x' * (ai_user_profile.MAX_PROFILE_CHARS + 500)], captured)

    result = ai_user_profile.synthesize_ai_user_profile(
        'uid', ai_user_profile.ProfileSources(memories=['[work] engineer'])
    )

    assert result is not None
    assert len(result.profile_text) == ai_user_profile.MAX_PROFILE_CHARS


def test_both_stages_set_profile_timeout_and_output_cap(monkeypatch):
    captured: list[list[tuple[str, str]]] = []
    bounds: list[dict] = []
    get_llm = _patch(monkeypatch, ['- fresh fact', '- merged fact'], captured, bounds)

    ai_user_profile.synthesize_ai_user_profile(
        'uid',
        ai_user_profile.ProfileSources(memories=['[work] engineer']),
        past_profiles=['- old fact'],
    )

    assert len(captured) == 2
    assert get_llm.call_args_list == [call('memories', request_timeout=60.0)] * 2
    assert bounds == [{'max_tokens': ai_user_profile.MAX_OUTPUT_TOKENS}] * 2
    # The advertised ceiling must be far below the model's 65,535-token default.
    assert ai_user_profile.MAX_OUTPUT_TOKENS < 8_192


def test_other_memories_calls_keep_background_timeout(monkeypatch):
    monkeypatch.delenv(gateway_resilience.GATEWAY_FIRST_BYTE_TIMEOUT_SECONDS_ENV, raising=False)
    assert model_config.feature_request_timeout('memories') is None
    assert gateway_resilience.gateway_transport_timeout().read == 15.0


def test_stage1_prompt_is_bounded_for_a_full_source_dump(monkeypatch):
    captured: list[list[tuple[str, str]]] = []
    _patch(monkeypatch, ['- fresh fact'], captured)

    sources = ai_user_profile.ProfileSources(
        memories=['m' * ai_user_profile.MAX_LINE_CHARS] * ai_user_profile.MAX_LINES_PER_SOURCE,
        tasks=['t' * ai_user_profile.MAX_LINE_CHARS] * ai_user_profile.MAX_LINES_PER_SOURCE,
        goals=['g' * ai_user_profile.MAX_LINE_CHARS] * ai_user_profile.MAX_LINES_PER_SOURCE,
        conversations=['c' * ai_user_profile.MAX_LINE_CHARS] * ai_user_profile.MAX_LINES_PER_SOURCE,
        messages=['x' * ai_user_profile.MAX_LINE_CHARS] * ai_user_profile.MAX_LINES_PER_SOURCE,
    )
    ai_user_profile.synthesize_ai_user_profile('uid', sources)

    prompt = captured[0][1][1]
    assert len(prompt) <= ai_user_profile.MAX_PROMPT_CHARS
    # Every used source still contributes instead of the first one consuming the budget.
    for source in ai_user_profile.SOURCE_ORDER:
        assert f"## {ai_user_profile._SOURCE_HEADERS[source]}" in prompt


def test_stage2_prompt_is_bounded_with_maximum_past_profiles(monkeypatch):
    captured: list[list[tuple[str, str]]] = []
    _patch(monkeypatch, ['- fresh fact', '- merged fact'], captured)

    ai_user_profile.synthesize_ai_user_profile(
        'uid',
        ai_user_profile.ProfileSources(memories=['[work] engineer']),
        past_profiles=['p' * ai_user_profile.MAX_PROFILE_CHARS] * ai_user_profile.MAX_PAST_PROFILES,
    )

    assert len(captured[1][1][1]) <= ai_user_profile.MAX_PROMPT_CHARS


def test_stage2_keeps_both_ends_of_a_long_past_profile(monkeypatch):
    captured: list[list[tuple[str, str]]] = []
    _patch(monkeypatch, ['- fresh fact', '- merged fact'], captured)
    past_profile = 'old prefix fact\n' + ('x' * ai_user_profile.MAX_PAST_PROFILE_CHARS) + '\nnewest suffix fact'

    ai_user_profile.synthesize_ai_user_profile(
        'uid',
        ai_user_profile.ProfileSources(memories=['[work] engineer']),
        past_profiles=[past_profile],
    )

    assert 'old prefix fact' in captured[1][1][1]
    assert 'newest suffix fact' in captured[1][1][1]
    assert '[...middle omitted...]' in captured[1][1][1]


class _InsufficientCreditsError(Exception):
    status_code = 402


_OPENROUTER_402 = (
    "Error code: 402 - {'error': {'message': 'This request requires more credits, or fewer max_tokens. "
    "You requested up to 2048 tokens, but can only afford 512.', 'code': 402, "
    "'metadata': {'limit_source': 'openrouter_credits'}}}"
)


def test_bounded_request_refused_for_credits_raises_a_typed_outcome(monkeypatch):
    class FakeLLM:
        def bind(self, **kwargs):
            return self

        def invoke(self, messages):
            raise _InsufficientCreditsError(_OPENROUTER_402)

    before = ai_user_profile.INSUFFICIENT_CREDITS._value.get()
    monkeypatch.setattr(ai_user_profile, 'get_llm', Mock(return_value=FakeLLM()))
    monkeypatch.setattr(ai_user_profile, 'track_usage', _fake_track_usage)

    with pytest.raises(ai_user_profile.ProfileSynthesisInsufficientCredits):
        ai_user_profile.synthesize_ai_user_profile('uid', ai_user_profile.ProfileSources(memories=['[work] engineer']))

    assert ai_user_profile.INSUFFICIENT_CREDITS._value.get() == before + 1


def test_gateway_credit_refusal_during_stage2_preserves_the_existing_profile(monkeypatch):
    class GatewayQuotaError(Exception):
        status_code = 502

    class FakeLLM:
        def __init__(self):
            self.calls = 0

        def bind(self, **kwargs):
            return self

        def invoke(self, messages):
            self.calls += 1
            if self.calls == 1:
                return SimpleNamespace(content='- fresh fact')
            raise GatewayQuotaError('provider request failed: provider_402_omi_paid')

    llm = FakeLLM()
    monkeypatch.setattr(ai_user_profile, 'get_llm', Mock(return_value=llm))
    monkeypatch.setattr(ai_user_profile, 'track_usage', _fake_track_usage)

    with pytest.raises(ai_user_profile.ProfileSynthesisInsufficientCredits):
        ai_user_profile.synthesize_ai_user_profile(
            'uid',
            ai_user_profile.ProfileSources(memories=['[work] engineer']),
            past_profiles=['- user-edited fact'],
            latest_past_user_edited=True,
        )


@pytest.mark.parametrize(
    'past,edited,expected_calls,outcome',
    [
        ([], False, 1, 'no_history'),
        (['- same fact'], False, 1, 'reused'),
        (['- same fact'], True, 2, 'edited_or_multiple'),
        (['- old fact', '- same fact'], False, 2, 'edited_or_multiple'),
        (['- changed fact'], False, 2, 'different_profile'),
        (['- same fact'], False, 2, 'disabled'),
    ],
)
def test_only_identical_unedited_profile_skips_merge(monkeypatch, past, edited, expected_calls, outcome):
    monkeypatch.setenv('MEMORY_MODEL_CALL_REUSE_ENABLED', 'false' if outcome == 'disabled' else 'true')
    counter = ai_user_profile.memory_call_reuse.DECISIONS.labels('memories', outcome)
    before = counter._value.get()
    captured = []
    _patch(monkeypatch, ['- same fact', '- consolidated'], captured)
    result = ai_user_profile.synthesize_ai_user_profile(
        'uid', ai_user_profile.ProfileSources(memories=['fact']), past_profiles=past, latest_past_user_edited=edited
    )
    assert len(captured) == expected_calls
    assert counter._value.get() == before + 1
    assert result.profile_text == ('- same fact' if expected_calls == 1 else '- consolidated')

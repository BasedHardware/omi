"""Conversation topic helper is return-only through get_llm('conv_structure')."""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from database import users as users_db
from tests.unit.fixtures.byok_quota_errors import (
    gateway_quota_exhausted,
    gateway_rate_limited,
    openrouter_credits_exhausted,
)
from tests.unit.fixtures.gemini_errors import gemini_permission_denied
from utils.byok import set_byok_keys, set_byok_uid, set_validated_byok_keys
from utils.llm import conversation_topic


@contextmanager
def _fake_track_usage(*_args, **_kwargs):
    yield


def _patch(monkeypatch, content: str, capture: dict | None = None):
    class FakeLLM:
        def invoke(self, prompt, *, config=None):
            if capture is not None:
                capture['prompt'] = prompt
            return SimpleNamespace(content=content)

    features: dict[str, str] = {}

    def fake_get_llm(feature):
        features['feature'] = feature
        return FakeLLM()

    monkeypatch.setattr(conversation_topic, 'get_llm', fake_get_llm)
    monkeypatch.setattr(conversation_topic, 'track_usage', _fake_track_usage)
    return features


@pytest.fixture(autouse=True)
def no_language_preference(monkeypatch):
    monkeypatch.setattr(users_db, 'get_user_language_preference', lambda _uid: None)
    monkeypatch.setenv('EPISODE_OUTPUT_LANGUAGE_PIN', 'on')


def test_empty_transcript_returns_empty_topic():
    assert conversation_topic.generate_conversation_topic('uid', '  ') == conversation_topic.ConversationTopic(
        emoji='', title=''
    )


def test_short_transcript_answers_deterministically_without_a_model(monkeypatch):
    def fail_get_llm(_feature):
        raise AssertionError('a short transcript must not reach the model')

    monkeypatch.setattr(conversation_topic, 'get_llm', fail_get_llm)

    before = _deterministic_short_answers()

    result = conversation_topic.generate_conversation_topic('uid', 'Call mom tomorrow', conversation_language='en')

    assert result == conversation_topic.ConversationTopic(emoji='', title='Call mom tomorrow')
    assert _deterministic_short_answers() == before + 1


def test_short_transcript_without_language_keeps_the_model_call_saving(monkeypatch):
    def fail_get_llm(_feature):
        raise AssertionError('an unconfigured short transcript keeps the deterministic path')

    monkeypatch.setattr(conversation_topic, 'get_llm', fail_get_llm)
    assert conversation_topic.generate_conversation_topic('uid', 'Call mom tomorrow').title == 'Call mom tomorrow'


def test_shared_kill_switch_restores_the_legacy_topic_prompt(monkeypatch):
    capture: dict = {}
    _patch(monkeypatch, '{"emoji": "📞", "title": "Mom call"}', capture)
    monkeypatch.setenv('EPISODE_OUTPUT_LANGUAGE_PIN', 'off')

    result = conversation_topic.generate_conversation_topic(
        'uid', 'We met to review the migration plan, owners, timing, risks, and the Friday launch.'
    )

    assert result is not None
    assert 'Write all output in ' not in capture['prompt']


def test_short_transcript_still_calls_model_when_switch_is_off(monkeypatch):
    capture: dict = {}
    _patch(monkeypatch, '{"emoji": "📞", "title": "Mom call"}', capture)
    monkeypatch.setenv('CONVERSATION_TOPIC_DETERMINISTIC_SHORT_ENABLED', 'false')

    result = conversation_topic.generate_conversation_topic('uid', 'Call mom tomorrow')

    assert result is not None
    assert result.emoji == '📞'
    assert 'Call mom tomorrow' in capture['prompt']


def test_short_foreign_transcript_uses_the_resolved_title_language(monkeypatch):
    capture: dict = {}
    _patch(monkeypatch, '{"emoji": "🍽️", "title": "Lunch with Mai"}', capture)
    monkeypatch.setattr(users_db, 'get_user_language_preference', lambda _uid: 'en')

    result = conversation_topic.generate_conversation_topic(
        'uid', 'Hẹn ăn trưa với Mai ngày mai', conversation_language='vi'
    )

    assert result is not None and result.title == 'Lunch with Mai'
    assert 'Write all output in en.' in capture['prompt']
    assert 'Hẹn ăn trưa với Mai ngày mai' in capture['prompt']


def _deterministic_short_answers() -> float:
    from prometheus_client import REGISTRY

    return REGISTRY.get_sample_value('conversation_topic_deterministic_total', {'reason': 'short_transcript'}) or 0.0


def test_parses_topic_and_truncates_transcript(monkeypatch):
    capture: dict = {}
    features = _patch(monkeypatch, '{"emoji": " 🎧 ", "title": " Weekly standup "}', capture)

    # Enough words to clear the deterministic short-transcript floor, ending in
    # one unbroken block that exercises the character truncation below.
    transcript = 'more filler words to clear the deterministic short transcript word floor. ' + 'a' * 10_000
    result = conversation_topic.generate_conversation_topic('uid', transcript)

    assert result is not None
    assert result.emoji == '🎧'
    assert result.title == 'Weekly standup'
    assert features['feature'] == 'conv_structure'
    assert 'a' * 3_000 in capture['prompt']
    assert 'a' * 5_000 not in capture['prompt']
    assert 'Write all output in en.' in capture['prompt']


def test_unparseable_response_returns_none(monkeypatch):
    _patch(monkeypatch, 'no json here')
    transcript = 'some transcript that is long enough to clear the deterministic word floor'
    assert conversation_topic.generate_conversation_topic('uid', transcript) is None


def test_gemini_byok_rejection_surfaces_typed_failure(monkeypatch):
    def reject(_prompt, *, config):
        raise gemini_permission_denied()

    monkeypatch.setattr(conversation_topic, 'get_llm', lambda _: SimpleNamespace(invoke=reject))
    set_validated_byok_keys({'gemini': 'test-gemini-key'}, 'uid')
    try:
        with pytest.raises(conversation_topic.ConversationTopicByokInvalidKeyError):
            conversation_topic.generate_conversation_topic(
                'uid', 'some transcript that is long enough to clear the deterministic word floor'
            )
    finally:
        set_validated_byok_keys({}, 'uid')
        set_byok_uid(None)


@pytest.mark.parametrize('validated', [True, False], ids=['validated', 'unvalidated'])
@pytest.mark.parametrize(
    ('provider', 'error_factory', 'expected_error'),
    [
        ('openrouter', openrouter_credits_exhausted, conversation_topic.ConversationTopicByokQuotaError),
        ('openrouter', lambda: openrouter_credits_exhausted(429), conversation_topic.ConversationTopicByokQuotaError),
        ('openai', gateway_quota_exhausted, conversation_topic.ConversationTopicByokQuotaError),
        ('openai', gateway_rate_limited, conversation_topic.ConversationTopicByokRateLimitError),
    ],
)
def test_topic_account_failure_requires_validated_key(monkeypatch, validated, provider, error_factory, expected_error):
    def reject(_prompt, *, config):
        raise error_factory()

    monkeypatch.setattr(conversation_topic, 'get_llm', lambda _: SimpleNamespace(invoke=reject))
    keys = {provider: f'test-{provider}-key'}
    transcript = 'some transcript that is long enough to clear the deterministic word floor'
    if validated:
        set_validated_byok_keys(keys, 'uid')
    else:
        set_byok_keys(keys)
    try:
        if validated:
            with pytest.raises(expected_error):
                conversation_topic.generate_conversation_topic('uid', transcript)
        else:
            assert conversation_topic.generate_conversation_topic('uid', transcript) is None
    finally:
        set_validated_byok_keys({}, 'uid')
        set_byok_uid(None)

"""Untrusted message, email and folder text reaches the model in the human role only."""

from datetime import datetime, timezone
from types import SimpleNamespace

from langchain_core.runnables import RunnableLambda

from utils.llm import conversation_folder, external_integrations


def _capture(monkeypatch, module, reply):
    captured = []

    def model(prompt_value):
        captured.extend(prompt_value.to_messages())
        return reply

    monkeypatch.setattr(module, 'get_llm', lambda *_args, **_kwargs: RunnableLambda(model))
    return captured


def _assert_only_human_carries(messages, *sentinels):
    assert [message.type for message in messages] == ['system', 'human']
    for sentinel in sentinels:
        assert sentinel not in messages[0].content
        assert sentinel in messages[1].content


def test_message_text_and_source_are_human_evidence(monkeypatch):
    messages = _capture(monkeypatch, external_integrations, '{"title": "t", "overview": "o"}')

    external_integrations.get_message_structure(
        'SENTINEL_EMAIL {braces}',
        datetime(2026, 1, 1, tzinfo=timezone.utc),
        'en',
        'UTC',
        text_source_spec='SENTINEL_SOURCE',
    )

    _assert_only_human_carries(messages, 'SENTINEL_EMAIL {braces}', 'SENTINEL_SOURCE')


def test_folder_assignment_conversation_is_human_evidence(monkeypatch):
    messages = _capture(monkeypatch, conversation_folder, '{"folder_id": "f1", "confidence": 1, "reasoning": "r"}')

    folder = SimpleNamespace(id='f1', name='Work', description='', is_default=True, category_mapping=None)

    folder_id, _, _ = conversation_folder.assign_conversation_to_folder(
        'SENTINEL_TITLE', 'SENTINEL_OVERVIEW {braces}', 'work', [folder]
    )

    assert folder_id == 'f1'
    _assert_only_human_carries(messages, 'SENTINEL_TITLE', 'SENTINEL_OVERVIEW {braces}')

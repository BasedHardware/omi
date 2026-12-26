"""Only an inline upload should switch to one bounded attempt."""

from utils.other.request_deadline import own_key_upload_budget

import httpx
import pytest

from utils.byok import has_own_llm_key, set_byok_keys
from utils.conversations import lifecycle as lifecycle_service
from utils.llm import conversation_processing as notes
from utils.llm.gateway_error_contract import is_own_key_timeout


@pytest.fixture(autouse=True)
def no_keys_left_behind():
    set_byok_keys({})
    yield
    set_byok_keys({})


@pytest.mark.parametrize('provider', ['anthropic', 'openai', 'gemini', 'openrouter'])
def test_an_own_key_gets_one_attempt_that_ends_inside_the_notes_budget(provider):
    set_byok_keys({provider: 'synthetic'})

    assert has_own_llm_key()
    assert notes._notes_call_limits() == {'request_timeout': notes.CONVERSATION_STRUCTURE_TIMEOUT_SECONDS}
    with own_key_upload_budget(20):
        limits = notes._notes_call_limits()
        assert limits['max_retries'] == 0
        assert 0 < limits['request_timeout'] <= 19
    assert notes._notes_call_limits() == {'request_timeout': notes.CONVERSATION_STRUCTURE_TIMEOUT_SECONDS}


@pytest.mark.parametrize('keys', [{}, {'deepgram': 'synthetic'}], ids=['no-key', 'speech-key-only'])
def test_calls_on_omis_provider_keep_their_limits(keys):
    set_byok_keys(keys)

    assert notes._notes_call_limits() == {'request_timeout': notes.CONVERSATION_STRUCTURE_TIMEOUT_SECONDS}


@pytest.mark.parametrize(
    ('keys', 'error', 'expected'),
    [
        ({'anthropic': 'synthetic'}, httpx.ReadTimeout('slow'), True),
        ({'anthropic': 'synthetic'}, RuntimeError('other'), False),
        ({'anthropic': 'synthetic'}, None, False),
        ({'deepgram': 'synthetic'}, httpx.ReadTimeout('slow'), False),
        ({}, httpx.ReadTimeout('slow'), False),
    ],
    ids=['own-key-timeout', 'own-key-other-failure', 'no-error', 'speech-key-only', 'no-key'],
)
def test_only_a_timed_out_call_on_the_persons_key_stops_the_first_open_retry(monkeypatch, keys, error, expected):
    set_byok_keys(keys)
    sent = {}
    monkeypatch.setattr(
        lifecycle_service.jobs_db,
        'recover_deferred_processing_failure',
        lambda *_args, **kwargs: sent.update(kwargs) or True,
    )

    assert is_own_key_timeout(error) is expected
    assert lifecycle_service.recover_deferred_processing_failure('uid', 'conversation', error=error)
    assert sent.get('rearm', True) is not expected


def test_a_template_never_dispatches_with_a_spent_request_budget():
    from unittest.mock import MagicMock
    from utils.other.request_deadline import RequestDeadlineExceeded

    model = MagicMock()
    with own_key_upload_budget(0), pytest.raises(RequestDeadlineExceeded):
        notes._invoke_app_result(model, [])
    model.invoke.assert_not_called()


def test_model_permit_is_shared_with_executor_and_expires_with_the_upload():
    from contextvars import copy_context
    from utils.other.request_deadline import (
        RequestDeadlineExceeded,
        claim_upload_model_call,
        take_unused_upload_attempt,
    )

    with own_key_upload_budget(20):
        worker = copy_context()
        worker.run(claim_upload_model_call)
        assert not take_unused_upload_attempt()
        with pytest.raises(RequestDeadlineExceeded):
            claim_upload_model_call()
    with own_key_upload_budget(20):
        assert take_unused_upload_attempt()
        with pytest.raises(RequestDeadlineExceeded):
            worker.run(claim_upload_model_call)


def test_personal_upload_keeps_task_proposals_without_a_second_wake_word_model(monkeypatch):
    from importlib import import_module
    from unittest.mock import MagicMock

    coordinator = import_module('utils.conversations.process_conversation')
    conversation = MagicMock()
    conversation.structured.action_items = [object()]
    monkeypatch.setattr(coordinator, 'known_deleted', lambda *_: False)
    monkeypatch.setattr(coordinator, 'filter_extracted_items', lambda _, items: items)
    monkeypatch.setattr(coordinator, 'emit_product_event', MagicMock())
    classify, propose = MagicMock(), MagicMock()
    monkeypatch.setattr(coordinator.conversation_capture, 'prepare_wake_word_capture_gate', classify)
    monkeypatch.setattr(coordinator.conversation_capture, 'process_conversation_before_legacy', propose)

    with own_key_upload_budget(20):
        coordinator._propose_action_items('uid', conversation, [], retryable=True)
    classify.assert_not_called()
    propose.assert_called_once_with('uid', conversation, None)
    coordinator._propose_action_items('uid', conversation, [], retryable=True)
    classify.assert_called_once()


def test_personal_notes_never_buy_task_embeddings_when_vectors_enabled(monkeypatch):
    from unittest.mock import MagicMock
    from utils.conversations import notes_task_context as tasks

    vector = MagicMock(return_value=[])
    plain = MagicMock(return_value=[{'description': 'garden plan'}])
    monkeypatch.setattr(tasks, 'pinecone_enabled', lambda: True)
    monkeypatch.setattr(tasks, 'probe_recent_dedup_ids', lambda *_: ['task'])
    monkeypatch.setattr(tasks, '_lexically_related_tasks', plain)
    monkeypatch.setattr(tasks, 'find_similar_action_items', vector)
    with own_key_upload_budget(20):
        assert tasks.fetch_dedup_candidates_for_query('uid', 'garden plan') == plain.return_value
    vector.assert_not_called()
    tasks.fetch_dedup_candidates_for_query('uid', 'garden plan')
    vector.assert_called_once()

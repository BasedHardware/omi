"""Error lines of model calls carry no id of the user or the memory. Invented data only."""

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from tests.unit.test_log_error_types import (
    MEMORY,
    OWNER,
    WORDS,
    _answer as answer_with,
    _clean as clean,
    _refuse as refuse,
)
from tests.unit.test_log_error_types import log as log
from utils.llm import byok_errors, connector_synthesis, conversation_topic, fair_use_classifier, knowledge_graph


@pytest.mark.parametrize('answer', [None, 'not a graph'])
def test_knowledge_graph_rebuild(monkeypatch, log, answer):
    if answer:
        answer_with(monkeypatch, knowledge_graph, answer)
    else:
        refuse(monkeypatch, knowledge_graph)
    monkeypatch.setattr(knowledge_graph, 'require_generated_compute', lambda *_args: None)
    monkeypatch.setattr(knowledge_graph, 'kg_db', MagicMock())
    knowledge_graph.rebuild_knowledge_graph(OWNER, [{'id': MEMORY, 'content': 'Invented.'}])
    clean(log, 'OutputParserException' if answer else 'Error extracting knowledge graph: ValueError status=503')


def test_topic_and_connector_items(monkeypatch, log):
    for module in (conversation_topic, connector_synthesis):
        refuse(monkeypatch, module)
    assert conversation_topic.generate_conversation_topic(OWNER, 'An invented line. ' * 10) is None
    assert connector_synthesis.synthesize_connector_items(OWNER, 'notes', ['Invented.']) is None
    clean(log, 'conversation topic: ValueError status=503', 'connector items source=notes: ValueError status=503')


@pytest.mark.parametrize('answer', [None, 'not json'])
async def test_fair_use(monkeypatch, log, answer):
    if answer:
        answer_with(monkeypatch, fair_use_classifier, answer)
    else:
        refuse(monkeypatch, fair_use_classifier)
    monkeypatch.setattr(fair_use_classifier, '_classifier_llm', None)
    monkeypatch.setattr(fair_use_classifier, '_prepare_conversation_summaries', lambda _uid: [{'title': WORDS}])
    assert (await fair_use_classifier.classify_user_purpose(OWNER))['misuse_score'] == 0.0
    clean(log, 'classifier JSON parse error: JSONDecodeError' if answer else 'classifier error: ValueError status=503')


def test_a_spent_key_of_the_person(monkeypatch, log):
    """The warning, and every line about the push that tells the person."""
    log.set_level(logging.INFO)
    store = SimpleNamespace(get_all_tokens=lambda _uid: ['token-1'], remove_bulk_tokens=lambda _tokens: None)
    outcomes = [ConnectionError(WORDS), SimpleNamespace(success=False, exception=ConnectionError(WORDS)), None]

    def send(_messages):
        outcome = outcomes.pop(0) or SimpleNamespace(success=True, exception=None)
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(responses=[outcome])

    def fail(*_args):
        raise ConnectionError(WORDS)

    monkeypatch.setattr(byok_errors, 'messaging', MagicMock(send_each=send))
    monkeypatch.setattr(byok_errors, 'notification_db', store)
    monkeypatch.setattr(byok_errors, 'get_byok_uid', lambda: OWNER)
    monkeypatch.setattr(byok_errors, 'get_byok_key', lambda _provider: 'invented')
    monkeypatch.setattr(byok_errors, 'try_acquire_byok_llm_error_notification_lock', lambda *_args: True)
    monkeypatch.setattr(byok_errors, 'release_byok_llm_error_notification_lock', fail)
    refused = ValueError(f'insufficient_quota {WORDS}')
    refused.status_code = 429

    def spent():
        byok_errors.handle_llm_error(refused, 'openai', feature='goals')

    for _ in range(3):
        spent()
    monkeypatch.setattr(byok_errors, 'try_acquire_byok_llm_error_notification_lock', lambda *_args: False)
    spent()
    monkeypatch.setattr(byok_errors, 'try_acquire_byok_llm_error_notification_lock', fail)
    spent()
    store.get_all_tokens = lambda _uid: []
    spent()
    store.get_all_tokens = fail
    spent()
    steps = ['send failed', 'lock release failed', 'FCM send failed', 'success=1', 'already sent', 'lock failed']
    clean(log, 'failure_class=byok_quota', 'No tokens found', 'token lookup failed', *steps)

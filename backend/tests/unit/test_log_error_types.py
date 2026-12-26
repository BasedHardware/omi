"""Error lines of model calls name the type of the error, not the answer it repeats. Invented data only."""

from contextlib import nullcontext
import json
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from langchain_openai import ChatOpenAI
import pytest

from database import action_items, conversations
from database.ports.folders import FolderEntity
from utils.llm import (
    ai_user_profile,
    byok_errors,
    clients,
    connector_synthesis,
    conversation_folder,
    conversation_topic,
)
from utils.llm import fair_use_classifier, goals, knowledge_graph, memories
from utils.llm.temporal import normalize_extracted_dates
from utils.retrieval import agentic
from utils.retrieval.safety import AgentSafetyGuard
from utils.retrieval.tools.action_item_tools import create_action_item_tool, get_action_items_tool
from utils.retrieval.tools.conversation_tools import search_conversations_tool

WORDS = 'tangerine'


@pytest.fixture
def log(caplog):
    caplog.set_level(logging.DEBUG)
    return caplog


def _answer(monkeypatch, module, answer):
    """The model answers in a shape the real parser refuses, so the real parser error is raised."""
    model = RunnableLambda(lambda _prompt: AIMessage(content=answer))
    monkeypatch.setattr(module, 'get_llm', lambda _name: model)
    monkeypatch.setattr(module, 'track_usage', lambda *_args, **_kwargs: nullcontext(), raising=False)


def test_folder_answer(monkeypatch, log):
    _answer(monkeypatch, conversation_folder, json.dumps({'folder_id': [WORDS]}))
    folders = [FolderEntity(id='folder-1', name='Work', is_default=True)]
    assert conversation_folder.assign_conversation_to_folder('Title', 'Overview', 'work', folders)[0] == 'folder-1'
    assert 'OutputParserException' in log.text and WORDS not in log.text


def test_memory_answer(monkeypatch, log):
    _answer(monkeypatch, memories, json.dumps({'facts': WORDS}))
    monkeypatch.setattr(memories, '_get_language_instruction', lambda *_args: '')
    segment = memories.TranscriptSegment(
        text='An invented line that is long enough.', speaker='SPEAKER_00', is_user=True, start=0.0, end=2.0
    )
    found = memories.new_memories_extractor(
        'synthetic-uid', [segment], user_name='Ada', memories_str='', content_date='2026-12-26'
    )
    assert found == []
    assert 'OutputParserException' in log.text and WORDS not in log.text


def test_unreadable_date(log):
    assert normalize_extracted_dates([WORDS], '2026-12-26') == []
    assert 'ValueError' in log.text and WORDS not in log.text


SOURCE = 'orchid@example.invalid'
OWNER, MEMORY = 'synthetic-uid', 'synthetic-memory'


def _refuse(monkeypatch, module):
    """The call to the model fails with an error that repeats text and a link."""
    error = ValueError(f'could not read {WORDS} at https://example.invalid/?token={WORDS}')
    error.status_code = 503

    def fail(_prompt):
        raise error

    monkeypatch.setattr(module, 'get_llm', lambda *_args, **_kwargs: RunnableLambda(fail))
    monkeypatch.setattr(module, 'track_usage', lambda *_args, **_kwargs: nullcontext())
    return error


def _clean(log, *expected):
    """No record holds the text or an id: not in its message, its arguments, its extras or a traceback."""
    assert [record for record in log.records if record.levelno >= logging.ERROR]
    for record in log.records:
        assert record.exc_info is None and record.stack_info is None
        assert not [private for private in (WORDS, SOURCE, OWNER, MEMORY) if private in str(vars(record))]
    assert not [private for private in (WORDS, SOURCE, OWNER, MEMORY) if private in log.text]
    assert all(text in log.text for text in expected)


def test_memories_from_a_text(monkeypatch, log):
    _refuse(monkeypatch, memories)
    assert memories.extract_memory_log_from_text(OWNER, 'Invented.', text_source=SOURCE) is None
    _clean(log, 'memory log', 'ValueError status=503')


@pytest.mark.parametrize('stage', ['preparing', 'extracting'])
def test_facts_from_a_text(monkeypatch, log, stage):
    error = _refuse(monkeypatch, memories)
    monkeypatch.setattr(memories, '_get_language_instruction', lambda *_args: '')
    if stage == 'preparing':

        def no_model(*_args, **_kwargs):
            raise error

        monkeypatch.setattr(memories, 'get_llm', no_model)
    arguments = {'user_name': 'Ada', 'memories_str': '', 'content_date': '2026-12-26'}
    assert memories.extract_memories_from_text(OWNER, 'Invented.', SOURCE, **arguments) == []
    _clean(log, f'Error {stage}', 'ValueError status=503')


def test_knowledge_graph(monkeypatch, log):
    _refuse(monkeypatch, knowledge_graph)
    found = knowledge_graph.extract_kg_from_text(OWNER, 'Invented.', existing_nodes=[], usage_memory_id=MEMORY)
    assert found is None
    _clean(log, 'knowledge graph', 'ValueError status=503')


@pytest.mark.parametrize('answer', [None, 'not a graph'])
def test_knowledge_graph_rebuild(monkeypatch, log, answer):
    if answer:
        _answer(monkeypatch, knowledge_graph, answer)
    else:
        _refuse(monkeypatch, knowledge_graph)
    monkeypatch.setattr(knowledge_graph, 'require_generated_compute', lambda *_args: None)
    monkeypatch.setattr(knowledge_graph, 'kg_db', MagicMock())
    knowledge_graph.rebuild_knowledge_graph(OWNER, [{'id': MEMORY, 'content': 'Invented.'}])
    _clean(log, 'OutputParserException' if answer else 'Error extracting knowledge graph: ValueError status=503')


def test_topic_and_connector_items(monkeypatch, log):
    for module in (conversation_topic, connector_synthesis):
        _refuse(monkeypatch, module)
    assert conversation_topic.generate_conversation_topic(OWNER, 'An invented line. ' * 10) is None
    assert connector_synthesis.synthesize_connector_items(OWNER, 'notes', ['Invented.']) is None
    _clean(log, 'conversation topic: ValueError status=503', 'connector items source=notes: ValueError status=503')


@pytest.mark.parametrize('answer', [None, 'not json'])
async def test_fair_use(monkeypatch, log, answer):
    if answer:
        _answer(monkeypatch, fair_use_classifier, answer)
    else:
        _refuse(monkeypatch, fair_use_classifier)
    monkeypatch.setattr(fair_use_classifier, '_classifier_llm', None)
    monkeypatch.setattr(fair_use_classifier, '_prepare_conversation_summaries', lambda _uid: [{'title': WORDS}])
    assert (await fair_use_classifier.classify_user_purpose(OWNER))['misuse_score'] == 0.0
    _clean(log, 'classifier JSON parse error: JSONDecodeError' if answer else 'classifier error: ValueError status=503')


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
    _clean(log, 'failure_class=byok_quota', 'No tokens found', 'token lookup failed', *steps)


@pytest.mark.parametrize('stage', [1, 2])
def test_profile_stages_have_their_own_line(monkeypatch, log, stage):
    calls = []

    def invoke(*_args):
        calls.append(1)
        if len(calls) == stage:
            raise ValueError(WORDS)
        return '- Invented'

    monkeypatch.setattr(ai_user_profile, '_invoke', invoke)
    sources = ai_user_profile.ProfileSources(memories=['Invented'])
    assert ai_user_profile.synthesize_ai_user_profile(OWNER, sources, past_profiles=['- Earlier']) is None
    _clean(log, f'stage {stage}', 'ValueError')


def test_a_failed_model_call(monkeypatch, log):
    """The callback that every model with a key of its own reports to."""
    error = _refuse(monkeypatch, goals)
    monkeypatch.setattr(byok_errors, 'get_byok_uid', lambda: OWNER)
    clients._get_llm_error_callback('openai', model='model-1', feature='goals').on_llm_error(error)
    _clean(log, 'provider=openai', 'feature=goals', 'model=model-1', 'operation=chat', 'status_code=503', 'ValueError')


async def test_a_failed_error_handler(monkeypatch, log):
    def fail(*_args, **_kwargs):
        raise ConnectionError(WORDS)

    # The executor logs every failed background task on its own; this is about the line written here.
    monkeypatch.setattr(logging.getLogger('utils.executors'), 'disabled', True)
    monkeypatch.setattr(byok_errors, 'handle_llm_error', fail)
    await byok_errors.handle_llm_error_async(ValueError(WORDS), 'openai', feature='goals')
    _clean(log, 'provider=openai', 'feature=goals', 'ConnectionError')


@pytest.mark.parametrize('source', ['platform', 'byok'])
def test_a_refusal_from_the_provider(monkeypatch, log, source):
    """A real client gets a real refusal that repeats the question."""
    log.set_level(logging.INFO)  # below this the client library writes its own requests down
    monkeypatch.setattr(byok_errors, 'get_byok_uid', lambda: OWNER if source == 'byok' else None)
    refusal = httpx.Response(503, json={'error': {'message': f'cannot answer {WORDS}', 'type': WORDS}})
    model = ChatOpenAI(
        model='model-1',
        api_key='invented',
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(lambda _request: refusal)),
        callbacks=[clients._get_llm_error_callback('openai', model='model-1', feature='goals')],
    )
    with pytest.raises(Exception, match=WORDS):
        model.invoke(f'What about {WORDS}?')
    _clean(log, 'provider=openai', 'feature=goals', 'status_code=503', 'InternalServerError')


TOOLS = {tool.name: tool for tool in (create_action_item_tool, get_action_items_tool, search_conversations_tool)}


@pytest.mark.parametrize(
    ('name', 'arguments'),
    [
        ('create_action_item_tool', {'description': [WORDS]}),
        ('search_conversations_tool', {'query': [WORDS]}),
        ('get_action_items_tool', {'limit': WORDS}),
    ],
)
async def test_arguments_a_tool_refuses(log, name, arguments):
    """The refusal repeats what the model wrote. The model still gets it back, the log does not."""
    results = await agentic.execute_independent_tool_calls(
        [{'id': 'call-1', 'name': name, 'input': arguments}],
        name_of=lambda call: call['name'],
        input_of=lambda call: call['input'],
        id_of=lambda call: call['id'],
        tool_registry=TOOLS,
        configurable={'user_id': OWNER},
        safety_guard=AgentSafetyGuard(),
        callback=agentic.AsyncStreamingCallback(),
        full_response=[],
        result_factory=lambda _call, result: result,
    )
    assert results[0].startswith('Error executing tool: ') and WORDS in results[0]
    _clean(log, f'Tool execution error ({name}): ValidationError')


def test_a_tick_that_does_not_reach_the_conversation(monkeypatch, log):
    def fail(*_args):
        raise ConnectionError(f'could not store {WORDS}')

    monkeypatch.setattr(conversations, 'set_task_completion_on_action_items', fail)
    task = {'description': f'Buy {WORDS} jars', 'conversation_id': f'{WORDS}-conversation'}
    action_items.mirror_completion_to_conversation(OWNER, f'{WORDS}-task', True, task)
    _clean(log, 'Failed to mirror task completion to its conversation: ConnectionError')

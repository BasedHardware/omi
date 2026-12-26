"""Error lines of model calls name the type of the error, not the answer it repeats. Invented data only."""

from contextlib import nullcontext
import json
import logging
from types import SimpleNamespace

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
import pytest

from database.ports.folders import FolderEntity
from utils.llm import ai_user_profile, byok_errors, clients, conversation_folder, goals, knowledge_graph, memories
from utils.llm.temporal import normalize_extracted_dates
from utils.log_sanitizer import error_type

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


def test_type_and_status_only():
    error = RuntimeError(WORDS)
    assert error_type(error) == 'RuntimeError'
    error.response = SimpleNamespace(status_code=503, text=WORDS)
    assert error_type(error) == 'RuntimeError status=503'
    error.response = SimpleNamespace(status_code=WORDS)
    assert error_type(error) == 'RuntimeError'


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


def test_goal_advice(monkeypatch, log, capsys):
    def refuse(_prompt):
        raise ValueError(f'could not read {WORDS} jam')

    monkeypatch.setattr(goals, 'generated_compute_allowed', lambda *_args: True)
    monkeypatch.setattr(goals, 'track_usage', lambda *_args, **_kwargs: nullcontext())
    monkeypatch.setattr(goals, 'get_llm', lambda _name: SimpleNamespace(invoke=refuse))
    goal = {'id': 'goal-1', 'title': 'Read', 'is_active': True}
    monkeypatch.setattr(goals.goals_db, 'get_goal_by_id', lambda *_args: goal)
    context = dict.fromkeys(('conversation_context', 'chat_context', 'memory_context'), '')
    monkeypatch.setattr(goals, '_get_goal_context', lambda *_args: context)
    assert goals.get_goal_advice('synthetic-uid', 'goal-1')
    printed = capsys.readouterr()
    assert 'ValueError' in log.text and WORDS not in log.text + printed.out + printed.err


def test_unreadable_date(log):
    assert normalize_extracted_dates([WORDS], '2026-12-26') == []
    assert 'ValueError' in log.text and WORDS not in log.text


SOURCE = 'orchid@example.invalid'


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
    """No record holds the text: not in its message, its arguments, its extras or a traceback."""
    lines = [record for record in log.records if record.levelno >= logging.ERROR]
    assert lines
    for record in lines:
        assert record.exc_info is None and record.stack_info is None
        assert WORDS not in str(vars(record)) and SOURCE not in str(vars(record))
    assert WORDS not in log.text and SOURCE not in log.text
    assert all(text in log.text for text in expected)


def test_memories_from_a_text(monkeypatch, log):
    _refuse(monkeypatch, memories)
    assert memories.extract_memory_log_from_text('synthetic-uid', 'Invented.', text_source=SOURCE) is None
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
    assert memories.extract_memories_from_text('synthetic-uid', 'Invented.', SOURCE, **arguments) == []
    _clean(log, f'Error {stage}', 'ValueError status=503')


def test_knowledge_graph(monkeypatch, log):
    _refuse(monkeypatch, knowledge_graph)
    found = knowledge_graph.extract_kg_from_text('synthetic-uid', 'Invented.', existing_nodes=[], usage_memory_id='m-1')
    assert found is None
    _clean(log, 'm-1', 'ValueError status=503')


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
    assert ai_user_profile.synthesize_ai_user_profile('synthetic-uid', sources, past_profiles=['- Earlier']) is None
    _clean(log, f'stage {stage}', 'ValueError')


def test_a_failed_model_call(monkeypatch, log):
    """The callback that every model with a key of its own reports to."""
    error = _refuse(monkeypatch, goals)
    monkeypatch.setattr(byok_errors, 'get_byok_uid', lambda: 'synthetic-uid')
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

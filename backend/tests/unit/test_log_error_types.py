"""Error lines of model calls name the type of the error, not the answer it repeats. Invented data only."""

from contextlib import nullcontext
import json
import logging
from types import SimpleNamespace

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
import pytest

from database.ports.folders import FolderEntity
from utils.llm import conversation_folder, goals, memories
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


def test_goal_advice(monkeypatch, log):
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
    assert 'ValueError' in log.text and WORDS not in log.text


def test_unreadable_date(log):
    assert normalize_extracted_dates([WORDS], '2026-12-26') == []
    assert 'ValueError' in log.text and WORDS not in log.text

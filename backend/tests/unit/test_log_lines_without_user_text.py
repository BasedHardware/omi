"""Log lines about goals, tasks and folders carry ids and the kind of an error, not the words of a person or of a model.

Invented data only. The task tools have their own file, test_task_tool_log_lines.py.
"""

from contextlib import nullcontext
from datetime import datetime, timezone
import json
import logging
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from utils.conversations import process_conversation as pc
from utils.llm import goals
from utils.llm.action_item_normalization import normalize_action_item_due_dates
from utils.log_sanitizer import error_type, hash_log_identifier

WORDS = 'tangerine'
NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)
GOAL = {
    'id': 'goal-1',
    'title': f'Sell {WORDS} jam',
    'is_active': True,
    'current_value': 1730.0,
    'target_value': 9000.0,
}


@pytest.fixture
def log(caplog):
    caplog.set_level(logging.DEBUG)
    return caplog


def _goals(monkeypatch, answer):
    monkeypatch.setattr(goals, 'generated_compute_allowed', lambda *_args: True)
    monkeypatch.setattr(goals, 'track_usage', lambda *_args, **_kwargs: nullcontext())

    def invoke(_prompt):
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(content=answer)

    monkeypatch.setattr(goals, 'get_llm', lambda _name: SimpleNamespace(invoke=invoke))
    monkeypatch.setattr(goals.goals_db, 'get_user_goals', lambda *_args, **_kwargs: [GOAL])
    monkeypatch.setattr(goals.goals_db, 'get_goal_by_id', lambda *_args: GOAL)
    monkeypatch.setattr(goals.goals_db, 'update_goal_progress', lambda *_args, **_kwargs: None)


def test_goal_progress(monkeypatch, log):
    found = [{'goal_id': 'goal-1', 'found': True, 'value': 2500, 'reasoning': f'they sold {WORDS} jam'}]
    _goals(monkeypatch, json.dumps(found))
    result = goals.extract_and_update_goal_progress('synthetic-uid', f'I sold {WORDS} jam')
    assert result['updates'][0]['reasoning'] == f'they sold {WORDS} jam'
    assert 'goal-1' in log.text
    assert not [value for value in (WORDS, '2500', '1730') if value in log.text]


def test_goal_advice(monkeypatch, log):
    _goals(monkeypatch, f'Label the {WORDS} jars.')
    context = dict.fromkeys(('conversation_context', 'chat_context', 'memory_context'), WORDS)
    monkeypatch.setattr(goals, '_get_goal_context', lambda *_args: context)
    assert goals.get_goal_advice('synthetic-uid', 'goal-1') == f'Label the {WORDS} jars.'
    assert 'goal-1' in log.text and WORDS not in log.text


def test_past_due_task(log):
    task = SimpleNamespace(description=f'Buy {WORDS} jars', due_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    normalize_action_item_due_dates([task], user_tz=timezone.utc, now=NOW, log_past_due_clears=True)
    assert task.due_at is None
    assert '2026-01-01' in log.text and WORDS not in log.text


def test_type_and_status_only():
    error = RuntimeError(WORDS)
    assert error_type(error) == 'RuntimeError'
    error.response = SimpleNamespace(status_code=503, text=WORDS)
    assert error_type(error) == 'RuntimeError status=503'
    error.response = SimpleNamespace(status_code=WORDS)
    assert error_type(error) == 'RuntimeError'


def test_failed_goal_calls(monkeypatch, log, capfd):
    _goals(monkeypatch, ValueError(f'could not read {WORDS} jam'))
    memory = SimpleNamespace(dict=lambda: {'content': f'Sells {WORDS} jam'})
    monkeypatch.setattr(goals, 'MemoryService', lambda **_kwargs: SimpleNamespace(read=lambda *_a, **_k: [memory]))
    monkeypatch.setattr(goals, '_get_goal_context', Mock(side_effect=ValueError(WORDS)))
    assert goals.get_goal_advice('synthetic-uid', 'goal-1') == 'Focus on the next small step toward your goal.'
    assert goals.suggest_goal('synthetic-uid')['suggested_title'] == 'Make progress every day'
    assert goals.extract_and_update_goal_progress('synthetic-uid', f'I sold {WORDS} jam')['status'] == 'error'
    for line in (
        f'[GOAL-ADVICE] Error: ValueError goal: {hash_log_identifier("goal-1")}',
        'Error generating goal suggestion: ValueError',
        'Error in extract_and_update_goal_progress: ValueError',
    ):
        assert line in log.text
    assert WORDS not in log.text and WORDS not in ''.join(capfd.readouterr())


def test_failed_goal_context(monkeypatch, log):
    broken = Mock(side_effect=RuntimeError(f'could not read {WORDS} jam'))
    monkeypatch.setattr(goals, 'vector_search', broken)
    monkeypatch.setattr(goals, 'conversations_db', Mock(get_conversations=broken))
    monkeypatch.setattr(goals, 'chat_db', Mock(get_messages=broken))
    monkeypatch.setattr(goals, 'MemoryService', broken)
    assert not any(goals._get_goal_context('synthetic-uid', 'Sell jam').values())
    for part in ('Vector search', 'Recent conversations', 'Chat messages', 'Memories'):
        assert f'[GOAL-ADVICE] {part} error: RuntimeError' in log.text
    assert WORDS not in log.text

"""Log lines about goals, tasks and folders carry ids, not the words of a person or of a model. Invented data only."""

from contextlib import nullcontext
from datetime import datetime, timezone
import json
import logging
from types import SimpleNamespace

import pytest

from utils.conversations import process_conversation as pc
from utils.llm import goals
from utils.llm.action_item_normalization import normalize_action_item_due_dates
from utils.retrieval.tools.action_item_tools import get_action_items_tool, update_action_item_tool

WORDS = 'tangerine'
NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)
GOAL = {'id': 'goal-1', 'title': f'Sell {WORDS} jam', 'is_active': True, 'current_value': 1.0, 'target_value': 10.0}


@pytest.fixture
def log(caplog):
    caplog.set_level(logging.DEBUG)
    return caplog


def _goals(monkeypatch, answer):
    monkeypatch.setattr(goals, 'generated_compute_allowed', lambda *_args: True)
    monkeypatch.setattr(goals, 'track_usage', lambda *_args, **_kwargs: nullcontext())
    monkeypatch.setattr(
        goals, 'get_llm', lambda _name: SimpleNamespace(invoke=lambda _p: SimpleNamespace(content=answer))
    )
    monkeypatch.setattr(goals.goals_db, 'get_user_goals', lambda *_args, **_kwargs: [GOAL])
    monkeypatch.setattr(goals.goals_db, 'get_goal_by_id', lambda *_args: GOAL)
    monkeypatch.setattr(goals.goals_db, 'update_goal_progress', lambda *_args, **_kwargs: None)


def test_goal_progress(monkeypatch, log):
    found = [{'goal_id': 'goal-1', 'found': True, 'value': 2500, 'reasoning': f'they sold {WORDS} jam'}]
    _goals(monkeypatch, json.dumps(found))
    result = goals.extract_and_update_goal_progress('synthetic-uid', f'I sold {WORDS} jam')
    assert result['updates'][0]['reasoning'] == f'they sold {WORDS} jam'
    assert 'goal-1' in log.text and WORDS not in log.text and '2500' not in log.text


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


def test_task_tools(log):
    config = {'configurable': {}}
    update_action_item_tool.func('task-1', description=f'Buy {WORDS} jars', due_at=f'{WORDS} day', config=config)
    dates = dict.fromkeys(('start_date', 'end_date', 'due_start_date', 'due_end_date'), f'{WORDS} day')
    get_action_items_tool.func(conversation_id='conversation-1', **dates, config=config)
    assert 'task-1' in log.text and 'conversation-1' in log.text and WORDS not in log.text

"""Log lines carry ids, counts and whether a text field was given."""

import ast
import asyncio
import json
import logging
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from utils.llm import goals as goals_llm
from utils.retrieval.tools import action_item_tools, calendar_tools
from utils.wrapped import generate_2025

SAMPLE = 'zebra-quartz'


@pytest.fixture
def quiet(caplog):
    caplog.set_level(logging.DEBUG)
    yield caplog
    lines = [record.getMessage() for record in caplog.get_records('call')]
    assert lines
    assert not [line for line in lines if SAMPLE in line]


@pytest.mark.parametrize(
    ('tool', 'arguments'),
    [
        (
            calendar_tools.create_calendar_event_tool,
            {
                'title': SAMPLE,
                'start_time': '2026-01-01T10:00:00+00:00',
                'end_time': '2026-01-01T11:00:00+00:00',
                'location': SAMPLE,
                'attendees': f'{SAMPLE}@example.test',
            },
        ),
        (calendar_tools.delete_calendar_event_tool, {'event_title': SAMPLE}),
        (
            calendar_tools.update_calendar_event_tool,
            {
                'event_title': SAMPLE,
                'add_attendees': SAMPLE,
                'remove_attendees': SAMPLE,
                'set_attendees': f'{SAMPLE}@example.test',
            },
        ),
    ],
)
def test_calendar_tools(quiet, tool, arguments):
    refused = (None, None, None, 'not connected')
    with patch.object(calendar_tools, 'run_blocking', AsyncMock(return_value=refused)):
        asyncio.run(tool.coroutine(**arguments, config={}))


def test_calendar_event_creation(quiet):
    from datetime import datetime, timezone

    when = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with patch.object(calendar_tools, 'google_api_request', AsyncMock(return_value={})):
        asyncio.run(calendar_tools.create_google_calendar_event('token', 'event-1', SAMPLE, when, when))


def test_task_update(quiet):
    action_item_tools.update_action_item_tool.func(action_item_id='a1', description=SAMPLE, config={'configurable': {}})


def test_goal_progress(quiet, monkeypatch):
    goal = {'id': 'g1', 'title': SAMPLE, 'is_active': True, 'target_value': 10.0, 'current_value': 1.0}
    monkeypatch.setattr(goals_llm.goals_db, 'get_user_goals', lambda *a, **k: [goal])
    monkeypatch.setattr(goals_llm.goals_db, 'update_goal_progress', MagicMock())
    answer = json.dumps([{'found': True, 'goal_id': 'g1', 'value': 5, 'reasoning': SAMPLE}])
    monkeypatch.setattr(
        goals_llm, 'get_llm', lambda *a, **k: SimpleNamespace(invoke=lambda *a, **k: SimpleNamespace(content=answer))
    )
    result = goals_llm.extract_and_update_goal_progress('uid-1', 'I walked five kilometres today')
    assert result['updates'][0]['reasoning'] == SAMPLE


@pytest.mark.parametrize(
    'step', ['_find_funniest_event_with_llm', '_find_most_embarrassing_event_with_llm', '_find_obsessions_with_llm']
)
def test_recap_steps(quiet, monkeypatch, step):
    answer = json.dumps({'title': SAMPLE, 'story': SAMPLE, 'show': SAMPLE})
    monkeypatch.setattr(
        generate_2025, 'get_llm', lambda *a, **k: SimpleNamespace(invoke=lambda _p: SimpleNamespace(content=answer))
    )
    assert getattr(generate_2025, step)([])['title'] == SAMPLE


BACKEND = Path(__file__).resolve().parents[2]
LOG_CALLS = {'debug', 'info', 'warning', 'error', 'exception'}
USER_TEXT = {'attendees', 'description', 'event_title', 'overview', 'quote', 'reasoning', 'title', 'transcript'}
LOG_CALL = re.compile(rf"\b\w+\.({'|'.join(sorted(LOG_CALLS))})\(")
FIELD = re.compile(rf"\b({'|'.join(sorted(USER_TEXT))})\b")


def _printed_names(node):
    """Names whose value reaches the line: ``x``, ``a.x``, ``a['x']``, ``a.get('x')``, but not ``len(x)``."""
    if isinstance(node, ast.Name):
        yield node.id
    elif isinstance(node, ast.Attribute):
        yield node.attr
    elif isinstance(node, ast.Subscript):
        yield str(node.slice.value) if isinstance(node.slice, ast.Constant) else ''
    elif isinstance(node, ast.Call) and getattr(node.func, 'attr', '') == 'get' and node.args:
        yield str(getattr(node.args[0], 'value', ''))
    elif isinstance(node, (ast.JoinedStr, ast.BoolOp, ast.FormattedValue)):
        for value in getattr(node, 'values', None) or [node.value]:
            yield from _printed_names(value)


def _log_calls(source):
    """Each log call with its line. Parsing whole files takes seconds, so only the calls are parsed."""
    for match in LOG_CALL.finditer(source):
        text = source[match.start() : match.start() + 1500]
        if not FIELD.search(text.partition('\n\n')[0]):
            continue
        for end in re.finditer(r'\)', text):
            try:
                call = ast.parse(text[: end.end()], mode='eval').body
            except SyntaxError:
                continue
            yield source.count('\n', 0, match.start()) + 1, call
            break


def _logged_text(source):
    for line, call in _log_calls(source):
        for argument in call.args:
            yield from ((line, name) for name in _printed_names(argument) if name in USER_TEXT)


def test_the_reader_finds_a_text_field_in_a_log_call():
    assert list(_logged_text("logger.info(f'{row.get(\"title\")} {len(title)} {item.description}')")) == [
        (1, 'title'),
        (1, 'description'),
    ]


@pytest.mark.parametrize('folder', ['database', 'routers', 'services', 'utils/[a-l]*', 'utils/[m-z]*'])
def test_log_lines_carry_no_free_text_field(folder):
    files = {*BACKEND.glob(f'{folder}/**/*.py'), *BACKEND.glob(f'{folder}.py')}
    assert files
    found = [
        f'{path.relative_to(BACKEND)}:{line}: {name}'
        for path in sorted(files)
        for line, name in _logged_text(path.read_text(encoding='utf-8'))
    ]
    assert not found, '\n'.join(found)

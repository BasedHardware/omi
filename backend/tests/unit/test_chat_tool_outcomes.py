"""Chat tools must not report a saved write as failed, or a partial or missing read as a complete one."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

import utils.retrieval.tools.action_item_tools as action_items
import utils.retrieval.tools.apple_health_tools as health
import utils.retrieval.tools.chart_tools as charts
import utils.retrieval.tools.file_tools as files
import utils.retrieval.tools.screen_activity_tools as screens
from database import chat_edits
from utils.model_text import DisplayClock

CONFIG = {'configurable': {'user_id': 'uid-1', 'chat_session_id': 's-1'}}


@pytest.fixture
def task_db(monkeypatch):
    db = MagicMock()
    monkeypatch.setattr(action_items, 'action_items_db', db)
    monkeypatch.setattr(action_items, 'create_action_item', MagicMock(return_value='task-1'))
    monkeypatch.setattr(action_items, 'clock_for_config', lambda *a: DisplayClock.utc())
    monkeypatch.setattr(chat_edits, 'snapshot', MagicMock(return_value={}))
    return db


def test_a_saved_task_that_cannot_be_read_back_is_not_a_failure(task_db):
    task_db.get_action_item.side_effect = RuntimeError('read failed')

    text = action_items.create_action_item_tool.func('Buy milk', config=CONFIG)

    assert text.startswith('Action item created') and 'do not create it again' in text
    assert 'try again' not in text


def test_a_saved_task_change_that_cannot_be_read_back_is_not_a_failure(task_db):
    task_db.get_action_item.side_effect = [{'id': 'task-1', 'description': 'Buy milk'}, RuntimeError('read failed')]
    task_db.update_action_item.return_value = True

    text = action_items.update_action_item_tool.func('task-1', completed=True, config=CONFIG)

    assert text.startswith('Successfully updated')


def test_a_task_that_was_not_saved_is_still_an_error(task_db, monkeypatch):
    monkeypatch.setattr(action_items, 'create_action_item', MagicMock(side_effect=RuntimeError('write failed')))

    assert action_items.create_action_item_tool.func('Buy milk', config=CONFIG).startswith('Error')


def test_a_second_chart_says_the_first_will_not_be_seen(monkeypatch):
    config = {'configurable': {}}
    monkeypatch.setattr(charts, '_agent_config', lambda: config)

    first = charts.create_chart_tool.func('bar', 'Sleep', ['Mon'], [7.0])
    second = charts.create_chart_tool.func('bar', 'Steps', ['Mon'], [4000.0])

    assert 'replaces' not in first
    assert "replaces 'Sleep', which the user will not see" in second
    assert config['configurable']['chart_data']['title'] == 'Steps'


@pytest.mark.parametrize('requested, noted', [(['f-1', 'gone'], True), (['f-1'], False), (None, False)])
def test_an_answer_from_some_of_the_files_says_so(monkeypatch, requested, noted):
    session = {'id': 's-1', 'created_at': datetime.now(timezone.utc), 'file_ids': ['f-1']}
    monkeypatch.setattr(files.chat_db, 'get_chat_session_by_id', lambda *a: session)
    reader = MagicMock()
    reader.process_chat_with_file.return_value = 'The total is 12.'
    monkeypatch.setattr(files, 'FileChatTool', lambda *a: reader)

    text = files.search_files_tool.func('Total?', file_ids=requested, config=CONFIG)

    assert text.endswith('The total is 12.')
    assert ('1 of the 2 requested files are not available' in text) is noted


@pytest.mark.parametrize('scanned, start, capped, week', [(500, None, True, True), (3, '2026-12-01', False, False)])
def test_an_empty_screen_search_names_what_it_did_not_search(monkeypatch, scanned, start, capped, week):
    monkeypatch.setattr(screens, 'pinecone_enabled', lambda: False)
    monkeypatch.setattr(screens, 'conversation_scope_block', lambda *_: None)
    monkeypatch.setattr(screens, 'clock_for_config', lambda *a: DisplayClock.utc())
    monkeypatch.setattr(screens, '_keyword_screen_matches', lambda *a: ([], scanned))

    text = screens.search_screen_activity_tool.func('budget', start_date=start, config=CONFIG)

    assert text.startswith(f'No matches (keyword search over {scanned} screens in window).')
    assert ('older screens in the window were not searched' in text) is capped
    assert ('Only the last 7 days were searched' in text) is week


@pytest.fixture
def health_data(monkeypatch):
    data = {
        'period_days': 7,
        'steps': {'total': 0, 'average_per_day': 0, 'daily': [{'date': '2026-12-24', 'steps': 0}]},
        'sleep': {'total_sleep_hours': 0, 'sessions_count': 0, 'daily': []},
        'active_energy': {'total': 0, 'average_per_day': 0},
        'heart_rate': {},
        'workouts': [],
    }
    integration = {'health_data': data, 'last_synced': datetime.now(timezone.utc) - timedelta(hours=1)}
    monkeypatch.setattr(health, 'prepare_apple_health_access', lambda *a: ('uid-1', integration, None))
    monkeypatch.setattr(health, 'clock_for_config', lambda *a: DisplayClock.utc())
    return data


def test_a_health_zero_is_reported_with_both_meanings(health_data):
    steps = health.get_apple_health_steps_tool.func(config=CONFIG)
    sleep = health.get_apple_health_sleep_tool.func(config=CONFIG)
    summary = health.get_apple_health_summary_tool.func(config=CONFIG)

    for text in (steps, sleep, summary):
        assert 'can be a real zero' in text and 'no access to that data' in text
    assert 'Total Steps: 0' in steps and 'does not mean zero' not in steps
    assert summary.count('can be a real zero') == 3  # steps, active energy, sleep


def test_sleep_sessions_prove_that_the_phone_could_read(health_data):
    health_data['sleep']['sessions_count'] = 2

    text = health.get_apple_health_sleep_tool.func(config=CONFIG)

    assert '2 session(s), none of them marked as asleep' in text and 'no access' not in text


def test_health_data_the_phone_never_sent_is_not_a_zero(health_data):
    health_data.update(steps={}, sleep={}, active_energy={})

    assert health.get_apple_health_steps_tool.func(config=CONFIG).startswith('No step data found')
    summary = health.get_apple_health_summary_tool.func(config=CONFIG)
    assert 'NO DATA: steps, active energy, sleep.' in summary and 'real zero' not in summary


def test_recorded_health_data_is_still_reported(health_data):
    health_data['sleep'].update(total_sleep_hours=14.0, daily=[{'date': '2026-12-24', 'sleepHours': 7.0}] * 2)
    health_data['steps']['total'] = 700

    assert 'Total Sleep: 14.0 hours' in health.get_apple_health_sleep_tool.func(config=CONFIG)
    steps = health.get_apple_health_steps_tool.func(config=CONFIG)
    assert 'Total Steps: 700' in steps and 'real zero' not in steps
    assert 'NO DATA' not in health.get_apple_health_summary_tool.func(config=CONFIG)

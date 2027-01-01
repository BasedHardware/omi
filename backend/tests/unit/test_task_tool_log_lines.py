"""The task tools log a hashed reference and the kind of an error, never what the model or the person wrote.

An id reaches these tools as text from the model, so it can be a title. Invented data only.
"""

from datetime import datetime, timedelta, timezone
import logging
import re
from unittest.mock import Mock

import pytest

from database import chat_edits
from utils.log_sanitizer import hash_log_identifier
from utils.retrieval.tools import action_item_tools as tools

TITLE = 'Selling tangerine jam'
WORDS = 'tangerine'
SCOPE = {'conversation_id': 'conversation-attached'}
DUE = datetime.now(timezone.utc) + timedelta(days=3)


@pytest.fixture
def log(caplog):
    caplog.set_level(logging.DEBUG)
    return caplog


@pytest.fixture
def tasks(monkeypatch):
    """Fake task storage. Its ids carry the word as well: a stored id was once given by a client."""
    store = Mock()
    store.get_action_items.return_value = []
    store.get_action_item.return_value = {'description': f'Buy {WORDS} jars', 'due_at': DUE}

    def update(_uid, _task_id, _data, *, expected_chat_state):
        expected_chat_state['after'] = expected_chat_state['before']
        return True

    store.update_action_item.side_effect = update
    monkeypatch.setattr(tools, 'action_items_db', store)
    monkeypatch.setattr(tools, 'create_action_item', store.create)
    store.create.return_value = TITLE
    monkeypatch.setattr(tools, 'record_write', lambda *_args: '')
    monkeypatch.setattr(chat_edits, 'snapshot', store.snapshot)
    store.snapshot.return_value = {}
    for name in ('created_notification', 'completed_notification', 'data_message'):
        monkeypatch.setattr(tools, f'send_action_item_{name}', getattr(store, name))
    monkeypatch.setattr(tools, 'sync_action_item_reminder', store.reminder)
    return store


def _invoke(tool, scope=None, **arguments):
    configurable = {'user_id': 'synthetic-uid', 'user_timezone': 'UTC'}
    if scope:
        configurable['chat_scope'] = scope
    return tool.invoke(arguments, config={'configurable': configurable})


def _clean(log, *expected):
    assert WORDS not in log.text and 'Traceback' not in log.text
    for part in expected:
        assert part in log.text


REFERENCE = hash_log_identifier(TITLE)


def test_reference():
    """Long enough to tell tasks apart, the same for the same task, and nothing of the text in it."""
    references = {hash_log_identifier(f'{TITLE} {number}') for number in range(2000)}
    assert len(references) == 2000
    assert all(re.fullmatch('[0-9a-f]{12}', reference) for reference in references)
    assert hash_log_identifier(TITLE) == REFERENCE


def test_refused_conversation(tasks, log):
    answer = _invoke(tools.get_action_items_tool, SCOPE, conversation_id=TITLE)
    assert answer.startswith('Error: Chat is scoped to conversation')
    assert tasks.mock_calls == []
    _clean(log, 'has_conversation_id: True')


def test_no_conversation(tasks, log):
    assert not _invoke(tools.get_action_items_tool).startswith('Error')
    _clean(log, 'has_conversation_id: False', 'conversation: None')


FILTERS = ['start_date', 'end_date', 'due_start_date', 'due_end_date']


@pytest.mark.parametrize('names', [*([name] for name in FILTERS), FILTERS], ids='+'.join)
@pytest.mark.parametrize('readable', [True, False])
def test_dates(tasks, log, names, readable):
    """No filter is written as it was typed. Each has a mark of its own, so none can hide behind another."""
    marks = {name: f'20{31 + FILTERS.index(name)}' for name in names}
    typed = {name: f'{year}-04-05T06:07:08+00:00' if readable else f'{year} {WORDS}' for name, year in marks.items()}
    answer = _invoke(tools.get_action_items_tool, **typed)
    assert answer.startswith('Error: Invalid') is not readable
    for text in typed.values() if readable else marks.values():
        assert text not in log.text
    _clean(log, 'has_conversation_id: False')


def test_accepted_conversation(tasks, log):
    _invoke(tools.get_action_items_tool, conversation_id=TITLE)
    assert tasks.get_action_items.call_args.kwargs['conversation_id'] == TITLE
    _clean(log, 'has_conversation_id: True', f'conversation: {REFERENCE}')


@pytest.mark.parametrize(
    ('change', 'flags'),
    [
        ({'description': f'Buy {WORDS} jars'}, 'has_description: True, has_due_at: False'),
        ({'due_at': f'{WORDS} day'}, 'has_description: False, has_due_at: True'),
        ({'completed': True}, 'has_description: False, has_due_at: False'),
        ({'completed': True, 'due_at': f'{WORDS} day'}, 'has_description: False, has_due_at: True'),
        ({'completed': True, 'description': WORDS}, 'has_description: True, has_due_at: False'),
    ],
)
def test_refused_task(tasks, log, change, flags):
    answer = _invoke(tools.update_action_item_tool, SCOPE, action_item_id=TITLE, **change)
    assert 'unseen_record_ref' in answer
    assert tasks.mock_calls == []
    _clean(log, f'task: {REFERENCE}', flags)


def test_updated_task(tasks, log):
    change = {'description': f'Buy {WORDS} jars', 'completed': True}
    answer = _invoke(tools.update_action_item_tool, action_item_id=TITLE, **change)
    assert answer.startswith('Successfully updated action item')
    assert tasks.update_action_item.call_args.args[1] == TITLE
    _clean(log, f'successfully updated action item {REFERENCE}')


def test_created_task(tasks, log):
    answer = _invoke(tools.create_action_item_tool, description=f'Buy {WORDS} jars')
    assert answer.startswith(f'✅ Added: Buy {WORDS} jars')
    _clean(log, f'successfully created action item {REFERENCE}')


def _create():
    return _invoke(tools.create_action_item_tool, description=f'Buy {WORDS} jars')


def _update():
    return _invoke(tools.update_action_item_tool, action_item_id=TITLE, completed=True)


def _list():
    return _invoke(tools.get_action_items_tool, conversation_id=TITLE)


@pytest.mark.parametrize(
    ('run', 'failing', 'line', 'reference', 'answer'),
    [
        (_list, 'get_action_items', 'Error getting action items', False, 'Error retrieving'),
        (_create, 'create', 'Error creating action item', False, 'Error creating'),
        (_create, 'data_message', 'Failed to send notification', True, '✅ Added'),
        (_create, 'created_notification', 'Failed to send creation notification', True, '✅ Added'),
        (_update, 'snapshot', 'Error updating action item', True, 'Error updating'),
        (_update, 'completed_notification', 'Failed to send completion notification', True, 'Successfully updated'),
        (_update, 'reminder', 'Failed to sync action item reminder', True, 'Successfully updated'),
    ],
)
def test_failure(tasks, log, run, failing, line, reference, answer):
    getattr(tasks, failing).side_effect = RuntimeError(f'could not store {TITLE}')
    assert run().startswith(answer)
    _clean(log, f'{line}: RuntimeError' + (f' task: {REFERENCE}' if reference else ''))


@pytest.mark.parametrize(
    ('tool', 'arguments'),
    [
        (tools.get_action_items_tool, {}),
        (tools.create_action_item_tool, {'description': 'Buy jars'}),
        (tools.update_action_item_tool, {'action_item_id': 'task-1'}),
    ],
)
def test_unreadable_settings(log, tool, arguments):
    class Settings(dict):
        def get(self, *_args):
            raise TypeError(TITLE)

    assert tool.func(**arguments, config={'configurable': Settings()}).startswith('Error: Configuration')
    _clean(log, 'error accessing config: TypeError')

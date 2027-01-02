"""A partial task list cannot safely replace the tasks stored for a conversation."""

import pytest
from pydantic import ValidationError

from utils.llm.notes_output import NotesOutput, OpenLoopNotesOutput


@pytest.mark.parametrize('schema', [NotesOutput, OpenLoopNotesOutput])
def test_invalid_action_rejects_list_and_logs_only_count(schema, caplog):
    items = [
        {'description': 'Private valid task'},
        {'description': 'Private invalid task', 'capture_confidence': 1.1, 'owner_name': 'Private owner'},
    ]
    with pytest.raises(ValidationError, match='notes_action_items_rejected dropped=1'):
        schema.model_validate({'title': 'Planning session', 'action_items': items})
    assert caplog.messages == ['notes_action_items_rejected dropped=1']


def test_explicit_empty_actions_are_valid():
    assert NotesOutput.model_validate({'action_items': []}).action_items == []


def test_invalid_optional_children_still_leave_usable_content():
    notes = NotesOutput.model_validate({'title': 'Meeting', 'sections': [42], 'events': [42]})
    assert notes.title == 'Meeting'
    assert notes.sections == notes.events == []

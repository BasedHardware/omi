"""Hermetic check of the memory_accuracy live notes arm: the production notes agent runs with an injected model.

No network: the model is a fake that returns one canned notes payload. Its own file, because the arm swaps the notes
model, clock and profile-name lookup on the production modules (restored after each test).
"""

import json
from typing import Any

import pytest

from evals.memory_accuracy import notes_arm
from evals.memory_accuracy.claude_cli import split_messages
from evals.memory_accuracy.contracts import DAYS_DIR, load_day
from evals.memory_accuracy.metrics import score_conversation
from utils.llm import conversation_processing


class FakeNotesModel:
    def __init__(self, action_items: list[dict[str, Any]]):
        self.action_items = action_items
        self.user = ''

    def invoke(self, messages: Any) -> str:
        _, self.user = split_messages(messages)
        return json.dumps(
            {
                'title': 'Billing migration',
                'overview': 'Launch notes and a schema review.',
                'emoji': '📝',
                'category': 'work',
                'sections': [],
                'action_items': self.action_items,
                'events': [],
                'delegated_by_user': [],
                'commitments_by_others': [{'who': 'Dan', 'what': 'Read the launch notes before Lisbon'}],
                'observed_issue_or_blocker': None,
            }
        )


@pytest.fixture(autouse=True)
def _restore_seams():
    original_llm = conversation_processing.get_llm
    yield
    notes_arm.restore()
    assert conversation_processing.get_llm is original_llm


def test_notes_arm_runs_production_notes_and_scores_action_items():
    day = load_day(DAYS_DIR / 'day_01.json')
    conversation = day.conversations[0]
    model = FakeNotesModel(
        [
            {'description': 'Send Dan the launch notes', 'owner_name': 'Maya Lindqvist'},
            {'description': 'Ask Tomasz to review the schema change', 'due_at': '2026-11-05T17:00:00Z'},
        ]
    )

    items = notes_arm.extract_action_items(day, conversation, model)

    # The production packet carries the transcript, the owner from the profile seam and the conversation clock.
    packet = json.loads(model.user)
    assert packet['account_owner_name'] == 'Maya Lindqvist'
    assert packet['started_at'].startswith('2026-11-03T09:30')
    assert 'Tomasz' in packet['capture_evidence']
    assert [(item['list'], item['description']) for item in items] == [
        ('action_items', 'Send Dan the launch notes'),
        ('action_items', 'Ask Tomasz to review the schema change'),
        ('commitments_by_others', 'Read the launch notes before Lisbon'),
    ]
    # A due date after the conversation started survives past-due clearing because the clock is the conversation's.
    assert items[1]['due'] == '2026-11-05'

    row = score_conversation(day, conversation, {'memories': [], 'action_items': items})
    actions = row['action_items']
    assert actions['found'] == 2 and actions['missed'] == []
    assert actions['owner_correct'] == 2
    assert actions['due_correct'] == 1 and actions['due_left_empty'] == 1
    # Both gold items are Maya's own tasks and both landed on her task list.
    assert actions['owner_gold'] == 2 and actions['owner_on_task_list'] == 2
    assert actions['task_list_items'] == 2 and actions['task_list_correct'] == 2

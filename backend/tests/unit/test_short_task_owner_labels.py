"""Short cards label the owner's lines "You"; the ownership filter must not read that label as another person.

Invented talks run through the real short-task step and the real task writer projection; only the model reply is fixed.
"""

from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest

from config.action_item_extraction_policy import clearly_other_owner
from models.conversation import Conversation
from utils.conversations import action_item_extraction as extraction
from utils.conversations.v3 import models as v3_models

START = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)
OWNER, FIRST, SECOND = {'speaker_id': 0, 'is_user': True}, {'speaker_id': 1}, {'speaker_id': 2}
FIRST_TAGGED_OWNER = {**FIRST, 'is_user': True}

FLYER_TALK = ['Can you design the flyer by Friday?', "Sure, I'll do the flyer.", "Then I'll book the hall."]
GARAGE_NOTE = ['The van is making that grinding noise again.', "I'll call the garage tomorrow."]


@pytest.fixture
def written_tasks(monkeypatch):
    """The tasks (description, owner) a short card writes, given its voices and the model's reply."""

    def run(turns, reply):
        seen = {}

        class Model:
            def bind(self, **_kwargs):
                return self

            def invoke(self, messages):
                seen['transcript'] = messages[1][1]
                return SimpleNamespace(content=json.dumps({'action_items': reply}))

        monkeypatch.setattr(v3_models, 'require_current_generated_compute', lambda *a, **kw: None)
        monkeypatch.setattr(v3_models, 'get_or_create_omi_gateway_llm', lambda *a, **kw: Model())
        monkeypatch.setattr(v3_models, 'blocks_personal_extraction', lambda *a, **kw: False)
        monkeypatch.setattr(extraction, 'get_user_full_name', lambda _uid: 'Dana Whitfield')
        conversation = Conversation(
            id='c',
            created_at=START,
            started_at=START,
            finished_at=START,
            transcript_segments=[
                {'text': text, 'start': index * 6.0, 'end': index * 6.0 + 5, 'is_user': False, **voice}
                for index, (voice, text) in enumerate(turns)
            ],
            v3_derived=True,
            structured={},
        )
        conversation.structured = v3_models.short_tasks('synthetic-owner', conversation)
        rows = extraction.action_items_for_write(
            'synthetic-owner', conversation, START, lambda item, _: {'owner': item.capture_owner}
        )
        return [(row['description'], row['owner']) for row in rows], seen['transcript']

    return run


def test_the_owners_own_voice_label_keeps_the_task_and_the_other_voice_does_not(written_tasks):
    tasks, transcript = written_tasks(
        zip([FIRST, OWNER, FIRST], FLYER_TALK),
        [
            {'description': 'Design the flyer', 'owner_name': 'You'},
            {'description': 'Book the hall', 'owner_name': 'Speaker A'},
        ],
    )
    assert "You: Sure, I'll do the flyer." in transcript and "Speaker A: Then I'll book the hall." in transcript
    assert tasks == [('Design the flyer', 'user')]


@pytest.mark.parametrize('voices', [[FIRST_TAGGED_OWNER, FIRST], [FIRST, FIRST_TAGGED_OWNER]])
@pytest.mark.parametrize('owner_name, expected', [('You', [('Call the garage', 'user')]), ('Speaker A', [])])
def test_one_voice_with_owner_and_unlabelled_lines(written_tasks, voices, owner_name, expected):
    # The owner can tag a single line, so the same voice shows both labels, in either order.
    tasks, transcript = written_tasks(
        zip(voices, GARAGE_NOTE), [{'description': 'Call the garage', 'owner_name': owner_name}]
    )
    assert 'You: ' in transcript and 'Speaker A: ' in transcript
    assert tasks == expected


def test_a_label_the_model_put_in_capture_owner_is_stored_as_the_owner(written_tasks):
    tasks, _ = written_tasks(
        zip([OWNER, FIRST], GARAGE_NOTE), [{'description': 'Call the garage', 'capture_owner': 'You'}]
    )
    assert tasks == [('Call the garage', 'user')]


@pytest.mark.parametrize('voices', [[FIRST, SECOND, FIRST], [FIRST, FIRST, FIRST]])
@pytest.mark.parametrize('owner_name', ['You', 'Speaker A', 'Morgan Vale'])
def test_without_an_owner_line_no_label_or_name_is_taken_as_the_owner(written_tasks, voices, owner_name):
    tasks, transcript = written_tasks(
        zip(voices, FLYER_TALK), [{'description': 'Design the flyer', 'owner_name': owner_name}]
    )
    assert 'You:' not in transcript
    assert tasks == []


@pytest.mark.parametrize('label', ['You', 'Speaker A'])
def test_the_shared_filter_itself_never_accepts_a_voice_label(label):
    assert clearly_other_owner(label, 'Dana Whitfield')

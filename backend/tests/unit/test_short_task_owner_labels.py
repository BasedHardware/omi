"""Short cards show voices as "You" or "Speaker A"; the ownership filter must not read those labels as other people.

Invented talks run through the real short-task step and the real task writer projection; only the model reply is fixed.
"""

from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest

from config.action_item_extraction_policy import clearly_other_owner, is_sole_voice_label
from models.conversation import Conversation
from utils.conversations import action_item_extraction as extraction
from utils.conversations.v3 import models as v3_models

START = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)
OWNER, FIRST, SECOND, OMI = {'speaker_id': 0, 'is_user': True}, {'speaker_id': 1}, {'speaker_id': 2}, {'speaker_id': 99}

FLYER_TALK = ['Can you design the flyer by Friday?', "Sure, I'll do the flyer.", "Then I'll book the hall."]
GARAGE_NOTE = ['The van is making that grinding noise again.', "I'll call the garage tomorrow."]


@pytest.fixture
def written_tasks(monkeypatch):
    """The task descriptions a short card writes, given its voices and the model's reply."""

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
        rows = extraction.action_items_for_write('synthetic-owner', conversation, START, lambda *_: {})
        return [row['description'] for row in rows], seen['transcript']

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
    assert tasks == ['Design the flyer']


@pytest.mark.parametrize('voices', [[FIRST, FIRST], [FIRST, FIRST, OMI]])
def test_the_only_voice_keeps_its_task(written_tasks, voices):
    tasks, transcript = written_tasks(
        zip(voices, [*GARAGE_NOTE, 'Noted.']), [{'description': 'Call the garage', 'owner_name': 'Speaker A'}]
    )
    assert "Speaker A: I'll call the garage tomorrow." in transcript
    assert tasks == ['Call the garage']


def test_with_several_unknown_voices_no_label_is_taken_as_the_owner(written_tasks):
    tasks, _ = written_tasks(
        zip([FIRST, SECOND, FIRST], FLYER_TALK),
        [
            {'description': 'Design the flyer', 'owner_name': 'Speaker B'},
            {'description': 'Book the hall', 'owner_name': 'Speaker A'},
        ],
    )
    assert tasks == []


def test_a_named_other_person_is_still_dropped_when_only_one_voice_speaks(written_tasks):
    tasks, _ = written_tasks(
        zip([FIRST, FIRST], GARAGE_NOTE), [{'description': 'Call the garage', 'owner_name': 'Morgan Vale'}]
    )
    assert tasks == []


@pytest.mark.parametrize(
    'owner_name, labels, expected',
    [
        ('Speaker A', {'Speaker A'}, True),
        ('speaker a', {'Speaker A'}, True),
        ('Speaker B', {'Speaker A'}, False),
        ('Speaker A', {'Speaker A', 'Speaker B'}, False),
        ('Speaker A', {'Speaker A', 'You'}, False),
        ('Speaker A', {'Speaker A', 'Morgan Vale'}, False),
        ('Morgan Vale', {'Morgan Vale'}, False),
        ('Unknown speaker', {'Unknown speaker'}, False),
        (None, {'Speaker A'}, False),
    ],
)
def test_when_an_anonymous_label_is_the_only_voice(owner_name, labels, expected):
    assert is_sole_voice_label(owner_name, labels) is expected


def test_the_filter_itself_accepts_you_and_never_a_letter_label():
    assert not clearly_other_owner('You', 'Dana Whitfield')
    assert clearly_other_owner('Speaker A', 'Dana Whitfield')

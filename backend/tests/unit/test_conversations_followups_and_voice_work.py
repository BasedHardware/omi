"""H12 voice-work task rule and H19 Arm A "Follow-ups mentioned" notes section. All examples are synthetic."""

import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from config import conversations_v3 as v3_config
from models.structured import ActionItem, Section, Structured
from utils.conversations import followups_section, quality_levers, quality_text
from utils.conversations.v3.word_floor import MIN_HOME_WORDS
from utils.llm.conversation_notes_prompts import ACTION_ITEM_EXTRACTION_RULES, VOICE_WORK_ACTION_ITEM_RULE
from utils.llm.conversation_prompt_context import ConversationPromptPrefix

START = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)
LONG = ' '.join(['word'] * MIN_HOME_WORDS)
SHORT = ' '.join(['word'] * (MIN_HOME_WORDS - 1))


@pytest.fixture(autouse=True)
def default_switches(monkeypatch):
    monkeypatch.delenv(v3_config.OWNER_PERSPECTIVE_GUARD_ENV, raising=False)


def card(text=LONG, **fields):
    return {'transcript_segments': [{'text': text, 'start': 0.0, 'end': 1.0, 'speaker': 'SPEAKER_01'}], **fields}


def section(heading, body):
    return Section(heading=heading, body_markdown=body)


# --- H12: voice-work task rule -----------------------------------------------------------------------------------


def test_voice_work_rule_separates_tool_instructions_from_self_commitments():
    assert 'addressed to an AI assistant, agent, or software tool' in VOICE_WORK_ACTION_ITEM_RULE
    assert "that tool's work, not the speaker's task" in VOICE_WORK_ACTION_ITEM_RULE
    assert "'remind me to...', 'I need to call...'" in VOICE_WORK_ACTION_ITEM_RULE
    # The shared rules every card reads are unchanged by H12.
    assert VOICE_WORK_ACTION_ITEM_RULE not in ACTION_ITEM_EXTRACTION_RULES


@pytest.mark.parametrize('kind', ['voice_work', 'conversation', None])
def test_voice_work_rule_reaches_only_voice_work_notes(kind):
    rules = quality_levers.notes_inputs(card(**({'kind': kind} if kind else {})))['quality_rules']
    assert (VOICE_WORK_ACTION_ITEM_RULE in rules) is (kind == 'voice_work')
    assert (followups_section.VOICE_WORK_FOLLOWUPS_RULE.strip() in rules) is (kind == 'voice_work')


def _short_tasks_prompt(monkeypatch, kind, reply):
    from utils.conversations.v3 import models as v3_models
    from models.conversation import Conversation

    seen = {}

    class Model:
        def bind(self, **kwargs):
            return self

        def invoke(self, messages):
            seen['system'] = messages[0][1]
            return SimpleNamespace(content=json.dumps({'action_items': reply}))

    monkeypatch.setattr(v3_models, 'require_current_generated_compute', lambda *a, **kw: None)
    monkeypatch.setattr(v3_models, 'get_or_create_omi_gateway_llm', lambda *a, **kw: Model())
    monkeypatch.setattr(v3_models, 'blocks_personal_extraction', lambda *a, **kw: False)
    short = Conversation(
        id='c',
        created_at=START,
        started_at=START,
        finished_at=START,
        transcript_segments=[{'text': 'remind me to call the supplier', 'start': 0, 'end': 4, 'is_user': True}],
        v3_derived=True,
        kind=kind,
        structured={},
    )
    return seen, v3_models.short_tasks('u', short)


def test_short_tasks_adds_the_voice_work_rule_only_on_voice_work_and_keeps_self_commitments(monkeypatch):
    kept = [{'description': 'Call the supplier about the quote'}]
    seen, structured = _short_tasks_prompt(monkeypatch, 'voice_work', kept)
    assert VOICE_WORK_ACTION_ITEM_RULE in seen['system']
    assert seen['system'].startswith(ACTION_ITEM_EXTRACTION_RULES)
    # An explicit self-commitment the model returns on a voice-work card is still written as a task.
    assert [item.description for item in structured.action_items] == ['Call the supplier about the quote']
    seen, _ = _short_tasks_prompt(monkeypatch, 'conversation', [])
    assert VOICE_WORK_ACTION_ITEM_RULE not in seen['system']


def test_short_tasks_anchors_relative_times_and_stores_due_at_in_utc(monkeypatch):
    from utils.conversations.v3 import models as v3_models
    from models.conversation import Conversation

    seen = {}

    class Model:
        def bind(self, **kwargs):
            return self

        def invoke(self, messages):
            seen['human'] = messages[1][1]
            # The model answers in the supplied local wall time, as the prompt asks.
            # 2099 stays in the future as the wall clock moves; 2030 was cleared once now passed it.
            reply = [{'description': 'Call the exterminator', 'due_at': '2099-01-06T09:00:00'}]
            return SimpleNamespace(content=json.dumps({'action_items': reply}))

    monkeypatch.setattr(v3_models, 'require_current_generated_compute', lambda *a, **kw: None)
    monkeypatch.setattr(v3_models, 'get_or_create_omi_gateway_llm', lambda *a, **kw: Model())
    monkeypatch.setattr(v3_models, 'blocks_personal_extraction', lambda *a, **kw: False)
    start = datetime(2099, 1, 5, 9, 0, tzinfo=timezone.utc)  # in the future, so the due time is not cleared as past
    short = Conversation(
        id='c',
        created_at=start,
        started_at=start,
        finished_at=start,
        transcript_segments=[
            {'text': 'remind me to call the exterminator tomorrow at nine', 'start': 0, 'end': 3, 'is_user': False}
        ],
        v3_derived=True,
        structured={},
    )
    structured = v3_models.short_tasks('u', short, tz='America/Los_Angeles')
    assert seen['human'].startswith('Conversation started at 2099-01-05T01:00 local time (America/Los_Angeles).\n')
    assert structured.action_items[0].due_at == datetime(2099, 1, 6, 17, 0, tzinfo=timezone.utc)


# --- H19 Arm A: follow-ups section --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    'fields, expected',
    [
        ({'kind': 'conversation'}, True),
        ({'kind': 'voice_work'}, True),
        ({}, True),
        ({'kind': 'media'}, False),
        ({'kind': 'background'}, False),
        ({'kind': 'conversation', 'content_kind': 'media'}, False),
        ({'kind': 'conversation', 'home_hidden_reason': 'below_word_minimum'}, False),
        ({'kind': 'conversation', 'text': SHORT}, False),
    ],
)
def test_followups_rule_skips_media_background_and_sub_minimum_cards(fields, expected):
    fields = dict(fields)
    rules = quality_levers.notes_inputs(card(fields.pop('text', LONG), **fields))['quality_rules']
    assert (followups_section.FOLLOWUPS_RULE in rules) is expected


def test_sub_minimum_conversation_rules_are_byte_identical_to_the_owner_rule():
    rules = quality_levers.notes_inputs(card(SHORT, kind='conversation'))['quality_rules']
    assert rules == quality_text.notes_owner_rule(quality_text.OWNER_UNIDENTIFIED)


def test_followups_rule_is_unattributed_capped_and_not_a_task_list():
    rule = followups_section.FOLLOWUPS_RULE
    assert '"Follow-ups mentioned"' in rule and 'at most 5' in rule
    assert 'never write "you", "your"' in rule
    assert 'adds nothing to action_items' in rule
    assert 'Leave the section out entirely' in rule


def test_guard_off_sends_no_followups_rule(monkeypatch):
    monkeypatch.setenv(v3_config.OWNER_PERSPECTIVE_GUARD_ENV, 'off')
    assert quality_levers.notes_inputs(card(kind='voice_work')) == {}


def test_enforce_caps_bullets_drops_second_person_and_keeps_other_sections():
    rules = quality_levers.notes_inputs(card(kind='conversation'))['quality_rules']
    body = '\n'.join(
        [
            '- You should send the draft',
            '- Follow up on the supplier quote',
            '- Your team checks the build',
            '- Check the shipping date',
            '- Someone agreed to send the draft',
            '- Confirm the venue',
            '- Review the budget line',
            '- Ask about the invoice',
            'A stray sentence without a bullet',
        ]
    )
    item = ActionItem(description='Existing owner task')
    structured = Structured(sections=[section('Plan', '- A point'), section('Follow-ups mentioned', body)])
    structured.action_items = [item]
    followups_section.enforce(structured, rules)
    assert [s.heading for s in structured.sections] == ['Plan', 'Follow-ups mentioned']
    kept = structured.sections[1].body_markdown.splitlines()
    assert kept == [
        '- Follow up on the supplier quote',
        '- Check the shipping date',
        '- Someone agreed to send the draft',
        '- Confirm the venue',
        '- Review the budget line',
    ]
    assert len(kept) <= followups_section.MAX_FOLLOWUPS
    assert not any(followups_section.SECOND_PERSON.search(line) for line in kept)
    assert structured.sections[0].body_markdown == '- A point'
    assert structured.action_items == [item]


@pytest.mark.parametrize('kind', ['media', 'background'])
def test_enforce_strips_the_section_when_the_rule_was_not_sent(kind):
    rules = quality_levers.notes_inputs(card(kind=kind))['quality_rules']
    structured = Structured(sections=[section('Plan', '- A point'), section('Follow-ups mentioned:', '- Check it')])
    followups_section.enforce(structured, rules)
    assert [s.heading for s in structured.sections] == ['Plan']
    structured = Structured(sections=[section('follow ups mentioned', '- Check it')])
    assert followups_section.enforce(structured, None).sections == []


def test_enforce_drops_a_section_left_empty():
    rules = quality_levers.notes_inputs(card())['quality_rules']
    structured = Structured(sections=[section('Follow-ups mentioned', '- You will call them')])
    assert followups_section.enforce(structured, rules).sections == []


class _CaptureModel:
    model_name = 'openai/gpt-5.6-luna'

    def __init__(self, reply):
        self.reply = reply
        self.messages = None

    async def ainvoke(self, messages):
        self.messages = messages
        return SimpleNamespace(content=json.dumps(self.reply))


def _notes(monkeypatch, reply, *, language_code='en', output_language_code='en', transcript_body='', **extra):
    from utils.llm import conversation_processing, notes_packet

    monkeypatch.setattr(notes_packet, 'notes_prompt_time', lambda: START)

    @asynccontextmanager
    async def passthrough(model):
        yield model

    monkeypatch.setattr(conversation_processing, 'isolated_notes_model', passthrough)
    monkeypatch.setenv('OMI_SHAPED_AGENT_MODE', 'on')
    model = _CaptureModel(reply)
    monkeypatch.setattr(conversation_processing, 'get_llm', lambda *a, **k: model)
    structured = conversation_processing.get_conversation_notes(
        ConversationPromptPrefix(
            conversation_id='conv-synthetic',
            context=transcript_body or 'FULL TRANSCRIPT\nhello there',
            shaped_context=transcript_body or 'hello there',
            transcript_body=transcript_body,
            has_usable_content=True,
        ),
        started_at=START,
        language_code=language_code,
        output_language_code=output_language_code,
        tz='UTC',
        task_intelligence_capture=False,
        **extra,
    )
    return model.messages, structured


@pytest.mark.parametrize(
    ('packet_mode', 'output_language_code'),
    [('off', 'en'), ('serve', 'en'), pytest.param('off', 'multi', id='invalid-output-language-falls-back-to-english')],
)
def test_notes_carry_the_rule_and_produce_no_task_rows(monkeypatch, packet_mode, output_language_code):
    monkeypatch.setenv('NOTES_PACKET_V2_MODE', packet_mode)
    bullets = '\n'.join(f'- Check item {n}' for n in range(7)) + '\n- You owe a reply'
    reply = {
        'title': 'Supplier review',
        'overview': 'o',
        'emoji': '📝',
        'category': 'work',
        'sections': [
            {'heading': 'Supplier review', 'body_markdown': '- The quote was discussed.', 'source_segment_ids': []},
            {'heading': 'Follow-ups mentioned', 'body_markdown': bullets, 'source_segment_ids': []},
        ],
        'action_items': [],
        'events': [],
    }
    messages, structured = _notes(
        monkeypatch,
        reply,
        output_language_code=output_language_code,
        **quality_levers.notes_inputs(card(kind='conversation')),
    )
    assert messages is not None
    evidence = json.loads(next(m['content'] for m in messages if '"capture_evidence"' in str(m.get('content'))))
    assert followups_section.FOLLOWUPS_RULE in evidence['writer_rules']
    assert structured.action_items == []
    followups = [s for s in structured.sections if s.heading == 'Follow-ups mentioned']
    assert len(followups) == 1
    lines = followups[0].body_markdown.splitlines()
    assert lines == [f'- Check item {n}' for n in range(5)]
    assert 'You owe' not in structured.overview

    # Without the rule (a background card), the same reply loses the section.
    _, structured = _notes(monkeypatch, reply, **quality_levers.notes_inputs(card(kind='background')))
    assert [s.heading for s in structured.sections] == ['Supplier review']
    assert structured.action_items == []


def test_followups_drop_named_subjects_and_ungrounded_proper_nouns():
    structured = SimpleNamespace(
        sections=[
            SimpleNamespace(
                heading='Follow-ups mentioned',
                body_markdown='\n'.join(
                    [
                        '- Follow up on the Acme invoice before Monday',
                        '- Alice agreed to send the updated draft',
                        '- Check the pricing sheet with PhantomCorp',
                        '- Someone agreed to share the timeline',
                    ]
                ),
            )
        ]
    )
    followups_section.enforce(
        structured,
        followups_section.FOLLOWUPS_RULE,
        transcript='We reviewed the Acme invoice and timeline today.',
    )
    assert structured.sections[0].body_markdown.splitlines() == [
        '- Follow up on the Acme invoice before Monday',
        '- Someone agreed to share the timeline',
    ]


def test_non_english_output_omits_followups_rule_and_drops_section(monkeypatch):
    reply = {
        'title': 'Revisión',
        'overview': 'o',
        'emoji': '📝',
        'category': 'work',
        'sections': [
            {'heading': 'Resumen', 'body_markdown': '- Se habló del plan.', 'source_segment_ids': []},
            {'heading': 'Follow-ups mentioned', 'body_markdown': '- Check item 1', 'source_segment_ids': []},
        ],
        'action_items': [],
        'events': [],
    }
    monkeypatch.setenv('NOTES_PACKET_V2_MODE', 'serve')
    messages, structured = _notes(
        monkeypatch,
        reply,
        language_code='es',
        output_language_code='es',
        transcript_body='Hablamos del plan.',
        **quality_levers.notes_inputs(card(kind='conversation')),
    )
    assert messages is not None
    evidence = json.loads(next(m['content'] for m in messages if '"capture_evidence"' in str(m.get('content'))))
    assert followups_section.FOLLOWUPS_RULE not in str(evidence.get('writer_rules') or '')
    assert [s.heading for s in structured.sections] == ['Resumen']


def test_end_to_end_notes_pass_prefix_transcript_and_clear_overview_if_only_followups_removed(monkeypatch):
    monkeypatch.setenv('NOTES_PACKET_V2_MODE', 'serve')
    reply = {
        'title': 'Invoice review',
        'overview': 'You should follow up with PhantomCorp.',
        'emoji': '📝',
        'category': 'work',
        'sections': [
            {
                'heading': 'Follow-ups mentioned',
                'body_markdown': '- Send the draft to PhantomCorp\n- You should follow up',
                'source_segment_ids': [],
            }
        ],
        'action_items': [],
        'events': [],
    }
    _, structured = _notes(
        monkeypatch,
        reply,
        transcript_body='We reviewed the Acme invoice today.',
        **quality_levers.notes_inputs(card(kind='conversation')),
    )
    assert structured.sections == []
    assert structured.overview == ''


def test_followups_drop_named_reporting_verbs_and_keep_generic_and_imperatives():
    structured = SimpleNamespace(
        sections=[
            SimpleNamespace(
                heading='Follow-ups mentioned',
                body_markdown='\n'.join(
                    [
                        '- Jordan said they would send the revised quote',
                        '- Sam asked about the shipping schedule',
                        '- Taylor mentioned following up next week',
                        '- Someone said they would share the revised quote',
                        '- Send the revised quote',
                    ]
                ),
            )
        ]
    )
    followups_section.enforce(
        structured,
        followups_section.FOLLOWUPS_RULE,
        transcript='Jordan, Sam, and Taylor talked about the revised quote and shipping schedule.',
    )
    assert structured.sections[0].body_markdown.splitlines() == [
        '- Someone said they would share the revised quote',
        '- Send the revised quote',
    ]

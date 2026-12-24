"""One-shot notes written in the wrong script are rewritten once (``CONVERSATION_NOTES_LANGUAGE_RETRY_ENABLED``)."""

import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import google.auth.credentials  # noqa: F401
import pytest
from prometheus_client import REGISTRY

from utils.conversations.v3 import models as v3_models, pass_budget
from utils.llm import conversation_processing, notes_language_repair
from utils.llm.conversation_prompt_context import ConversationPromptPrefix
from utils.llm.output_language import script_mismatch

SWITCH = 'CONVERSATION_NOTES_LANGUAGE_RETRY_ENABLED'
CHINESE = '他们讨论了新电脑的到货时间以及下一步的测试计划和分工安排'
ENGLISH = 'They discussed when the new computer arrives and how to split the test plan.'


def notes(body, title='New computer', ids=('s1',)):
    section = {'heading': 'Plan', 'body_markdown': f'- {body}', 'source_segment_ids': list(ids)}
    return json.dumps(
        {'title': title, 'overview': body, 'category': 'work', 'sections': [section], 'action_items': [], 'events': []},
        ensure_ascii=False,
    )


class Model:
    model_name = 'openai/gpt-5.6-luna'

    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def bind(self, **kwargs):
        return self

    async def ainvoke(self, messages):
        self.asked.append(messages)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(content=reply)


@pytest.fixture(autouse=True)
def transport(monkeypatch):
    @asynccontextmanager
    async def passthrough(model, **kwargs):
        yield model

    for module in (conversation_processing, notes_language_repair):
        monkeypatch.setattr(module, 'isolated_notes_model', passthrough)
    monkeypatch.setenv('OMI_SHAPED_AGENT_MODE', 'on')
    monkeypatch.setenv('CONVERSATION_NOTES_AGENT_ENABLED', 'false')
    monkeypatch.setenv('NOTES_PACKET_V2_MODE', 'off')
    monkeypatch.delenv(SWITCH, raising=False)


def write(monkeypatch, model, language='en'):
    monkeypatch.setattr(conversation_processing, 'get_llm', lambda *a, **k: model)
    return conversation_processing.get_conversation_notes(
        ConversationPromptPrefix(
            conversation_id='c',
            context='FULL TRANSCRIPT\nhello there',
            shaped_context='hello there',
            has_usable_content=True,
            transcript_segment_ids=('s1',),
        ),
        started_at=datetime(2026, 12, 23, tzinfo=timezone.utc),
        language_code='en',
        output_language_code=language,
        tz='UTC',
        task_intelligence_capture=False,
    )


def count(outcome):
    labels = {'check': 'output_language', 'outcome': outcome}
    return REGISTRY.get_sample_value('omi_notes_refactor_results_total', labels) or 0


@pytest.mark.parametrize(
    'text,language,expected',
    [
        (CHINESE, 'en', True),
        (CHINESE, 'pt-BR', True),
        ('Они обсудили план работы на неделю', 'de', True),
        ('मीटिंग में अगले सप्ताह की योजना पर चर्चा हुई थी', 'en', True),
        (ENGLISH, 'en', False),
        (ENGLISH * 2 + ' 東京', 'en', False),  # a quoted word: about 2% of the letters
        ('Họ đã thảo luận về kế hoạch thử nghiệm', 'vi', False),
        (CHINESE[:19], 'en', False),  # under 20 letters
        ('a' * 15 + '東' * 5, 'en', False),  # exactly 25%
        ('a' * 14 + '東' * 6, 'en', True),
        (CHINESE, 'zh', False),
        (CHINESE, 'ja', False),
        (ENGLISH, 'ja', False),  # only Latin-script languages are checked
        (CHINESE, 'az-cyrl', False),
        (CHINESE, '', False),
        ('', 'en', False),
    ],
)
def test_script_mismatch(text, language, expected):
    assert script_mismatch(text, language) is expected


def test_chinese_notes_on_an_english_card_are_rewritten_once(monkeypatch):
    before = count('repaired')
    model = Model(notes(CHINESE), notes(ENGLISH))
    result = write(monkeypatch, model)
    assert ENGLISH in result.overview and not script_mismatch(result.overview, 'en')
    assert len(model.asked) == 2 and count('repaired') == before + 1
    packet = json.loads(model.asked[1][-1]['content'])
    assert packet['output_language'] == 'en' and CHINESE in packet['notes']['overview']


@pytest.mark.parametrize('fenced', [False, True])
def test_wrapped_notes_reply_is_unwrapped_and_repaired(monkeypatch, fenced):
    before = count('repaired')
    wrapped = json.dumps({'output_language': 'en', 'notes': json.loads(notes(ENGLISH))}, ensure_ascii=False)
    if fenced:
        wrapped = f'```json\n{wrapped}\n```'
    model = Model(notes(CHINESE), wrapped)
    result = write(monkeypatch, model)
    assert ENGLISH in result.overview and not script_mismatch(result.overview, 'en')
    assert len(model.asked) == 2 and count('repaired') == before + 1


@pytest.mark.parametrize(
    'body,language', [(ENGLISH * 2 + ' 東京', 'en'), ('你好', 'en'), (CHINESE, 'zh'), (CHINESE, 'ja')]
)
def test_notes_in_their_language_buy_no_second_call(monkeypatch, body, language):
    model = Model(notes(body, title='计划' if language != 'en' else 'Plan'))
    assert body in write(monkeypatch, model, language).overview
    assert len(model.asked) == 1


@pytest.mark.parametrize(
    'reply,outcome',
    [
        (RuntimeError('provider down'), 'error'),
        ('not json', 'error'),
        (notes(CHINESE), 'accepted_with_problems'),  # still the wrong script
        (notes(ENGLISH, ids=()), 'accepted_with_problems'),  # lost its sources
        ('{}', 'accepted_with_problems'),  # empty JSON defaults must never wipe notes
        (notes(ENGLISH, title=''), 'accepted_with_problems'),  # omitted non-empty title
        (notes(CHINESE[:8], title='Ok'), 'accepted_with_problems'),  # short foreign reply under 20 letters
        (
            json.dumps({**json.loads(notes(ENGLISH)), 'category': 'personal'}),
            'accepted_with_problems',
        ),  # changed non-prose category
    ],
)
def test_a_failed_rewrite_keeps_the_first_notes(monkeypatch, reply, outcome):
    before = count(outcome)
    model = Model(notes(CHINESE), reply)
    assert CHINESE in write(monkeypatch, model).overview
    assert len(model.asked) == 2 and count(outcome) == before + 1


def test_action_item_wrong_script_triggers_rewrite(monkeypatch):
    before = count('repaired')
    first = json.dumps(
        {
            'title': 'Plan',
            'overview': 'Short plan.',
            'category': 'work',
            'sections': [],
            'action_items': [{'description': CHINESE, 'source_segment_ids': ['s1']}],
            'events': [],
        },
        ensure_ascii=False,
    )
    second = json.dumps(
        {
            'title': 'Plan',
            'overview': 'Short plan.',
            'category': 'work',
            'sections': [],
            'action_items': [{'description': ENGLISH, 'source_segment_ids': ['s1']}],
            'events': [],
        },
        ensure_ascii=False,
    )
    model = Model(first, second)
    result = write(monkeypatch, model)
    assert result.action_items[0].description == ENGLISH
    assert len(model.asked) == 2 and count('repaired') == before + 1


def test_empty_json_reply_cannot_wipe_sectionless_notes(monkeypatch):
    before = count('accepted_with_problems')
    first = json.dumps(
        {
            'title': '计划',
            'overview': CHINESE,
            'category': 'work',
            'sections': [],
            'action_items': [],
            'events': [],
        },
        ensure_ascii=False,
    )
    model = Model(first, '{}')
    result = write(monkeypatch, model)
    assert result.overview == CHINESE and result.title == '计划'
    assert len(model.asked) == 2 and count('accepted_with_problems') == before + 1


@pytest.mark.parametrize('dropped', ['capture_confidence', 'ownership_confidence', 'owner_name', 'context'])
def test_dropped_action_item_metadata_rejects_rewrite(monkeypatch, dropped):
    before = count('accepted_with_problems')
    item = {
        'description': CHINESE,
        'capture_confidence': 0.9,
        'ownership_confidence': 0.8,
        'owner_name': 'Alice',
        'context': 'Q4 planning sync',
        'source_segment_ids': ['s1'],
    }
    first = json.dumps(
        {
            'title': '计划',
            'overview': CHINESE,
            'category': 'work',
            'sections': [],
            'action_items': [item],
            'events': [],
        },
        ensure_ascii=False,
    )
    rew_item = {**item, 'description': ENGLISH}
    rew_item.pop(dropped)
    second = json.dumps(
        {
            'title': 'Plan',
            'overview': ENGLISH,
            'category': 'work',
            'sections': [],
            'action_items': [rew_item],
            'events': [],
        },
        ensure_ascii=False,
    )
    model = Model(first, second)
    result = write(monkeypatch, model)
    assert result.overview == CHINESE and getattr(result.action_items[0], dropped) == item[dropped]
    assert len(model.asked) == 2 and count('accepted_with_problems') == before + 1


def test_shorter_than_original_rewrite_is_rejected(monkeypatch):
    before = count('accepted_with_problems')
    long_chinese = CHINESE * 2
    short_english = 'Short English summary text.'  # >=20 letters, but shorter than original
    model = Model(notes(long_chinese), notes(short_english))
    result = write(monkeypatch, model)
    assert long_chinese in result.overview
    assert len(model.asked) == 2 and count('accepted_with_problems') == before + 1


def test_off_keeps_the_first_notes(monkeypatch):
    monkeypatch.setenv(SWITCH, 'off')
    model = Model(notes(CHINESE))
    assert CHINESE in write(monkeypatch, model).overview
    assert len(model.asked) == 1


@pytest.mark.parametrize('lane', ['notes_operation_active', 'held_summary_active'])
def test_a_lane_that_owns_one_provider_call_is_never_rewritten(monkeypatch, lane):
    monkeypatch.setattr(conversation_processing, lane, lambda: True)
    model = Model(notes(CHINESE))
    assert CHINESE in write(monkeypatch, model).overview
    assert len(model.asked) == 1


def test_a_builder_pass_with_no_time_left_keeps_the_first_notes(monkeypatch):
    model = Model(notes(CHINESE))
    monkeypatch.setattr(pass_budget, 'PASS_SECONDS', notes_language_repair.PASS_RESERVE_SECONDS)
    with pass_budget.limit():
        assert CHINESE in write(monkeypatch, model).overview
    assert len(model.asked) == 1


def test_a_v3_rewrite_is_not_streamed_to_the_reader(monkeypatch):
    first, second, asked = Model(notes(CHINESE)), Model(notes(ENGLISH)), []

    def client(*, stream=True):
        asked.append(stream)
        return first if stream else second

    monkeypatch.setattr(v3_models, 'notes_client', client)
    with v3_models.notes_mode('u', foreground=True, emit=lambda text: None):
        assert ENGLISH in write(monkeypatch, first).overview
    assert asked == [True, False] and len(second.asked) == 1

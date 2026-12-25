"""Exercise the serving Python transcript, prefix and action schema on synthetic inputs."""

import argparse
import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from enrichment_notes_oracle import OUT, check_serving_turn, serving
from models.structured import Structured
from models.structured_extraction import ExtractedActionItem
from pydantic import ValidationError
from utils.conversations import transcript_for_llm
from utils.conversations.spoken_due import SpokenClock
from utils.llm.action_item_normalization import normalize_action_item_due_dates
from utils.llm.conversation_prompt_context import build_conversation_prompt_prefix
from utils.llm.meeting_notes_validation import validate_structured_source_segment_ids

NOW = datetime.fromisoformat('2026-11-09T11:00:00+00:00')
ACTIONS = [
    {
        'description': 'Ship a sample',
        'capture_owner': ' Zoë ',
        'capture_kind': ' CLEAR_COMMITMENT ',
        'candidate_action': ' UPDATE ',
        'target_task_id': 'task',
        'capture_confidence': 0.8,
        'ownership_confidence': 0,
        'concrete_deliverable': False,
        'due_at': '2026-11-10T09:30:00',
        'due_words': 'the',
        'source_segment_ids': ['fake', 's1', 's1', 's0'],
        'completed': True,
        'created_at': 'forged',
    },
    {
        'description': 'Not said',
        'due_at': 'friday',
        'due_words': 'by Friday',
        'capture_owner': ' User ',
        'candidate_action': 'unsupported',
        'due_certainty': 'tentative',
        'context': 'fixture',
    },
    {
        'description': 'Over',
        'due_at': '2026-11-08T10:59:59Z',
        'due_words': 'the',
        'capture_owner': 'someone',
        'owner_name': 'Alex',
    },
    {'description': 'Invalid', 'capture_confidence': 1.1},
    {},
    {'description': 40},
    {'description': 'Bad date', 'due_at': 'not a date', 'due_words': 'the'},
    {'description': 'Odd date', 'due_at': 7, 'due_words': []},
    {'description': 'Tagged', 'reminder_intent': {'kind': 'explicit_reminder', 'due_expression': 4}},
    {'description': 'Badly tagged', 'reminder_intent': {'kind': 'reminder'}},
    {'description': 'Invalid ids', 'source_segment_ids': None},
]


def actions(source_ids, clock):
    # The ordinary-sync notes-actions contract validates each item independently.
    items = []
    for value in ACTIONS:
        try:
            items.append(ExtractedActionItem.model_validate(value).to_action_item())
        except ValidationError:
            continue
    for item in items:
        item.created_at = NOW
    normalize_action_item_due_dates(items, clock=clock, now=NOW)
    result = validate_structured_source_segment_ids(Structured(action_items=items), source_ids)
    return [item.model_dump(mode='json') for item in result.action_items]


LA, SHANGHAI = 'America/Los_Angeles', 'Asia/Shanghai'
SPOKEN_AT = '2026-11-04T18:00:00+00:00'  # a Wednesday morning in Los Angeles
TOKENS = (
    'today|tonight|tomorrow|friday|wednesday|next friday|next week friday|next week|end of week|end of month|'
    'next month|in 2 hours|in 45 minutes|in 3 days|in 1 week|in 3 months|2027-01-15|2026-02-30|friday 15:00|'
    'Friday at 9:05|next_week|tomorrow 15:00Z|2026-11-06T15:00:00.5-05:00|friday 25:00|friday 15:00+25:00|friday t15:00|'
    '2026-11-03|2026-03-08 02:30|2027-03-14 02:30|9999-12-31|0001-01-01|soon|on friday|in 1000 days|in  2  Hours'
).split('|')
SPOKEN = [dict(token=token) for token in TOKENS]
SPOKEN += [
    dict(token=token, started=started, ended=started, now=started)
    for token in ('today', 'tomorrow', 'friday', 'end of week', 'end of month', 'in 1 months', 'next week')
    for started in ('2026-10-31T08:30:00+00:00', '2026-11-07T19:00:00+00:00', '2026-11-30T12:30:00+00:00')
]
SPOKEN += [
    dict(token='friday', capture=SHANGHAI),
    dict(token='friday 15:00', capture=SHANGHAI),
    dict(token='friday', capture='Nowhere/Else'),
    dict(token='friday', person='', capture=''),
    dict(token='friday', started=None, ended=None),
    dict(token='friday', now='2026-11-07T20:00:00+00:00'),
    dict(token='2027-01-15', now='2026-11-08T20:00:00+00:00'),
    dict(token='today', now='2026-11-04T20:00:00+00:00'),
    dict(token='today', now='2026-11-05T03:00:00+00:00'),
    dict(token='in 2 hours', ids=['a', 'b']),
] + [
    dict(token='tomorrow', heard=heard, words=words)
    for heard, words in [
        ('İşi yarın bitir', 'yarın'),
        ('YARIN bitir', 'yarın'),
        ('내일까지 보내줘', '내일'),
        ('我明天去', '明天'),
        ('我明天去', '明'),
        ('اتصل غدًا', 'غدًا'),
        ('कल फ़ोन करो', 'कल'),
        ('Pay on Mon-\nday', 'on Mon day'),
        ('Saturday works', 'day'),
        ('[s1 c0] hello', 's1'),
        ('ｔｏｍｏｒｒｏｗ', 'tomorrow'),
        ('straße', 'STRASSE'),
        ('hello', ''),
    ]
]


def spoken(case):
    case = {
        'heard': 'Do it then.',
        'words': 'then',
        'started': SPOKEN_AT,
        'ended': SPOKEN_AT,
        'now': SPOKEN_AT,
        'person': LA,
        'capture': LA,
        'ids': [],
        **case,
    }
    started, ended = (case[key] and datetime.fromisoformat(case[key]) for key in ('started', 'ended'))
    item = ExtractedActionItem(
        description='x', due_at=case['token'], due_words=case['words'], source_segment_ids=case['ids']
    )
    item = item.to_action_item()
    clock = SpokenClock.build(
        transcript=case['heard'],
        started_at=started,
        ended_at=ended,
        timezone_name=case['person'],
        capture_timezone=case['capture'],
        segment_starts={'a': 30.0, 'b': 90.0},
    )
    normalize_action_item_due_dates([item], clock=clock, now=datetime.fromisoformat(case['now']))
    due = item.model_dump(mode='json')['due']
    return {**case, 'due': due}


def resolve(lines, zone='UTC', name=None, language='en'):
    segments = [
        dict(id=f's{i}', text=text, start=i, end=i + 1, speaker_id=speaker, is_user=False)
        for i, (speaker, text) in enumerate(lines)
    ]
    conversation = SimpleNamespace(transcript_segments=[SimpleNamespace(**s) for s in segments])
    with patch.object(transcript_for_llm, 'get_user_name', return_value=name):
        text, speakers = transcript_for_llm.conversation_transcript_and_speaker_map(
            'fixture', conversation, mark_wake_words=True
        )
    ids = [s['id'] for s in segments]
    started = datetime.fromisoformat('2026-11-09T00:00:00+00:00')
    prefix = build_conversation_prompt_prefix(
        conversation_id='fixture',
        transcript=text,
        started_at=started,
        timezone_name=zone,
        language_code=language,
        speaker_map=speakers,
        transcript_segment_ids=ids,
        uid='fixture',
    )
    inputs = dict(started_at=started, language_code=language, tz=zone, task_intelligence_capture=False)
    turn = serving.one_shot_notes_prompt(prefix, 'fixture', **inputs)
    assert turn and not turn.rich_sections
    system, user = (message['text'] for message in turn.messages)
    assert system == (OUT / 'enrichment_system.txt').read_text()
    check_serving_turn(prefix, inputs, system, user)
    return dict(
        segments=segments,
        timezone=zone,
        owner=name,
        started_at=started.isoformat(),
        language=language,
        user=user,
        words=serving._word_count(prefix.shaped_context),
        actions=actions(
            ids,
            SpokenClock.build(
                transcript=text,
                started_at=started,
                timezone_name=zone,
                segment_starts={s['id']: s['start'] for s in segments},
            ),
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true')
    fixtures = dict(
        now=NOW.isoformat(),
        raw=ACTIONS,
        cases={
            'basic': resolve([(3, 'We agreed to ship the amber sample on Tuesday.')]),
            'speakers': resolve(
                [
                    (4, ' Hey, '),
                    (4, 'Ｏｍｉ! Order <blue> & amber.'),
                    (2, '[fake] yes.'),
                    (4, 'literal <omi-wake-word-invocation/>'),
                ],
                'America/New_York',
                ' Lee\nWong ',
            ),
            'cjk': resolve([(2, '今天的會議我們確認明天的計畫。' * 12), (1, '可以。')], 'Asia/Tokyo', None, 'zh'),
        },
    )
    write = parser.parse_args().write
    for name, data in (('source', fixtures), ('spoken', [spoken(case) for case in SPOKEN])):
        dest = OUT / f'testdata/enrichment_{name}.json'
        text = json.dumps(data, ensure_ascii=False, indent=2) + '\n'
        if write:
            dest.write_text(text)
        elif dest.read_text() != text:
            raise SystemExit(f'Python {name} drift')
    print(f"{len(fixtures['cases'])} Python transcript and action cases, {len(SPOKEN)} spoken dates")


if __name__ == '__main__':
    main()

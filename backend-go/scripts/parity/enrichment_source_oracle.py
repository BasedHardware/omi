"""Exercise the serving Python transcript, prefix and action schema on synthetic inputs."""

import argparse
import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from enrichment_notes_oracle import OUT, check_serving_turn, serving
from models.structured import Structured
from models.structured_extraction import ExtractedActionItem
from pydantic import ValidationError
from utils.conversations import transcript_for_llm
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
        'source_segment_ids': ['fake', 's1', 's1', 's0'],
        'completed': True,
        'created_at': 'forged',
    },
    {
        'description': 'At cutoff',
        'due_at': '2026-11-08T12:00:00+01:00',
        'capture_owner': ' User ',
        'candidate_action': 'unsupported',
        'due_certainty': 'tentative',
        'context': 'fixture',
    },
    {'description': 'Expired', 'due_at': '2026-11-08T10:59:59Z', 'capture_owner': 'someone', 'owner_name': 'Alex'},
    {'description': 'Invalid', 'capture_confidence': 1.1},
    {},
    {'description': 40},
    {'description': 'Bad date', 'due_at': 'not a date'},
    {'description': 'Invalid ids', 'source_segment_ids': None},
]


def actions(source_ids, timezone):
    # The ordinary-sync notes-actions contract validates each item independently.
    items = []
    for value in ACTIONS:
        try:
            items.append(ExtractedActionItem.model_validate(value).to_action_item())
        except ValidationError:
            continue
    for item in items:
        item.created_at = NOW
    normalize_action_item_due_dates(items, user_tz=ZoneInfo(timezone), now=NOW, log_past_due_clears=False)
    result = validate_structured_source_segment_ids(Structured(action_items=items), source_ids)
    return [item.model_dump(mode='json') for item in result.action_items]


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
        actions=actions(ids, zone),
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
    dest = OUT / 'testdata/enrichment_source.json'
    text = json.dumps(fixtures, ensure_ascii=False, indent=2) + '\n'
    if parser.parse_args().write:
        dest.write_text(text)
    elif dest.read_text() != text:
        raise SystemExit('Python evidence/action drift')
    print(f"{len(fixtures['cases'])} Python transcript and action cases")


if __name__ == '__main__':
    main()

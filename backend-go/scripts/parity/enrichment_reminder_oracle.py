"""Pin the existing reminder-enabled serving mount and direct-claim policy."""

import argparse
import hashlib
import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from enrichment_source_oracle import (
    OUT,
    NOW,
    serving,
    transcript_for_llm,
    build_conversation_prompt_prefix,
    ExtractedActionItem,
)
from utils.task_intelligence import reminder_policy


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('--write', action='store_true')
    write = args.parse_args().write
    zone = 'America/New_York'
    started = datetime.fromisoformat('2026-11-01T02:00:00+00:00')
    cases = [
        ('Remind me tomorrow to order the parts.', 'tomorrow', 'explicit_reminder'),
        ('Remind me on 2026-11-01T01:30 to call.', '2026-11-01T01:30', 'explicit_reminder'),
        ('Please remind me to review it at 2026-11-02T09:00.', '2026-11-02T09:00', 'explicit_reminder'),
        ('Remind me next week to pack.', 'next week', 'explicit_reminder'),
        ('Remind me to pack.', None, 'explicit_reminder'),
        ('She said remind me today.', 'today', 'explicit_reminder'),
        ('Remind me to pack.', 'today', 'explicit_reminder'),
        ('Remind me today.', 'today', 'quoted'),
        ('Remind me on 2026-03-08T02:30.', '2026-03-08T02:30', 'explicit_reminder'),
        ('Remind me by 2026-11-01T01:30-05:00.', 'by 2026-11-01T01:30-05:00', 'explicit_reminder'),
        ('Remind me on 2026-11-01T01:30+03:00.', '2026-11-01T01:30+03:00', 'explicit_reminder'),
        ('Remind me February 30.', 'February 30', 'explicit_reminder'),
        ('Remind me on February 29th.', 'February 29th', 'explicit_reminder'),
    ]
    segments = [
        dict(id=f's{i}', text=text, start=float(i), end=float(i + 1), speaker_id=2, is_user=False)
        for i, (text, _, _) in enumerate(cases)
    ]
    conversation = SimpleNamespace(
        started_at=started, capture_timezone=zone, transcript_segments=[SimpleNamespace(**s) for s in segments]
    )
    raw, actions = [], []
    for i, (_, when, kind) in enumerate(cases):
        value = dict(
            description='Test reminder',
            source_segment_ids=[f's{i}'],
            reminder_intent=dict(kind=kind, due_expression=when),
        )
        raw.append(value)
        item = ExtractedActionItem.model_validate(value).to_action_item()
        prepared = reminder_policy.prepare_reminder(item, conversation=conversation, extracted_at=NOW)
        if prepared is not None:
            prepared.created_at = NOW
            actions.append(prepared.model_dump(mode='json'))
    with patch.object(transcript_for_llm, 'get_user_name', return_value=None):
        text, speakers = transcript_for_llm.conversation_transcript_and_speaker_map(
            'fixture', conversation, mark_wake_words=True
        )
    prefix = build_conversation_prompt_prefix(
        conversation_id='fixture',
        transcript=text,
        started_at=started,
        timezone_name=zone,
        language_code='en',
        speaker_map=speakers,
        transcript_segment_ids=[s['id'] for s in segments],
        uid='fixture',
    )
    turn = serving.one_shot_notes_prompt(
        prefix,
        'fixture',
        started_at=started,
        language_code='en',
        tz=zone,
        task_intelligence_capture=True,
        reminder_source=reminder_policy.source_input(conversation),
    )
    system, user = (m['text'] for m in turn.messages)
    existing = (OUT / 'enrichment_system.txt').read_text()
    extra = '\n\n' + reminder_policy.REMINDER_RULES
    assert system.replace(extra, '', 1) == existing
    anchor = system.index(extra)
    fixture = dict(
        now=NOW.isoformat(),
        started=started.isoformat(),
        zone=zone,
        segments=segments,
        raw=raw,
        actions=actions,
        system_hash=hashlib.sha256(system.encode()).hexdigest(),
        user=user,
    )
    for path, data in [
        (OUT / 'testdata/enrichment_reminders.json', json.dumps(fixture, ensure_ascii=False, indent=2) + '\n'),
        (OUT / 'enrichment_reminder_rules.txt', reminder_policy.REMINDER_RULES),
    ]:
        if write:
            path.write_text(data)
        elif path.read_text() != data:
            raise SystemExit('Reminder drift')
    print(len(actions), 'retained reminders; insertion anchor', repr(existing[anchor : anchor + 65]))


if __name__ == '__main__':
    main()

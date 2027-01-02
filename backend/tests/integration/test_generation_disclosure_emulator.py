"""Real stored sources and deletion races at generation and join boundaries."""

from contextlib import nullcontext
from datetime import timedelta
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from routers import users
from tests.integration.test_smart_merge_deleted_marker_emulator import EARLIER, NEWER, assert_apart, pair
from utils.conversations import teaching_placement
from utils.llm import followup


@pytest.mark.parametrize('at_dispatch', [False, True])
@pytest.mark.parametrize('change', [{'v3_audio_erased': True}, {'is_locked': True}, {'v3_recording_ids': ['absent']}])
def test_join_checks_both_before_asking_and_before_absorbing(pair, change, at_dispatch):
    before = pair.speech()

    def revoke():
        pair.row(EARLIER).update(change)

    if at_dispatch:
        pair.on_ask = revoke
    else:
        revoke()
    pair.finish()
    assert pair.asked == int(at_dispatch)
    assert_apart(pair, before)


def removed_copy(pair, *, earlier=False):
    row = pair.read(NEWER)
    start = row['started_at']
    span = dict(start=start, end=start + timedelta(seconds=61), conversation_id='removed')
    pair.user.collection('deleted_conversations').document('removed').set({'erases_voice_samples': True})
    pair.row('original').set(
        dict(
            id='original',
            started_at=start,
            finished_at=row['finished_at'],
            recording=True,
            transcript_segments=[dict(row['transcript_segments'][0], speaker_id_scope='socket:original')],
            deleted_spans=[span],
        )
    )
    # The shared rule uses Firestore create_time, never an editable timestamp in the document.
    if not earlier:
        stored = pair.row(NEWER).get().to_dict()
        pair.row(NEWER).delete()
        pair.row(NEWER).set(stored)
    pair.row(NEWER).update(
        {
            'transcript_segments_compressed': False,
            'transcript_segments': [dict(line, speaker_id_scope='sync:example') for line in row['transcript_segments']],
        }
    )


@pytest.mark.parametrize(
    'case', ['deleted_spans', 'send_blocked_spans', 'marker', 'copy', 'earlier', 'mixed', 'erased', 'locked', 'clean']
)
def test_followup_dispatch(pair, monkeypatch, case):
    if case in ('copy', 'earlier'):
        removed_copy(pair, earlier=case == 'earlier')
    elif case == 'mixed':
        pair.row(NEWER).update(
            {
                'v3_recording_ids': ['missing'],
                'external_data': {'merge_metadata': {'source_details': [{'speech': 'ordinary'}]}},
            }
        )
    elif case == 'marker':
        pair.mark_deleted(NEWER)
    elif case in ('erased', 'locked'):
        pair.row(NEWER).update({'is_locked' if case == 'locked' else 'v3_audio_erased': True})
    elif case != 'clean':
        row = pair.read(NEWER)
        pair.row(NEWER).update({case: [dict(start=row['started_at'], end=row['finished_at'], conversation_id='part')]})
    model = Mock()
    monkeypatch.setattr(followup, 'get_llm', lambda *a: model)
    monkeypatch.setattr(followup, 'track_usage', lambda *a: nullcontext())
    try:
        users.delete_followup_question_endpoint(NEWER, pair.uid)
    except HTTPException as exc:
        assert exc.status_code in (402, 404)
    assert model.invoke.call_count == int(case in ('clean', 'earlier'))
    if case == 'clean':
        assert 'synthetic' in model.invoke.call_args.args[0]


def test_second_copy_not_admitted_for_teaching_or_join(pair):
    removed_copy(pair)
    row = pair.read(NEWER)
    selected, _, _ = teaching_placement.teaching_source(pair.uid, NEWER, row, [row['transcript_segments'][0]['id']])
    assert selected is None
    before = pair.speech()
    pair.finish()
    assert pair.asked == 0
    assert_apart(pair, before)


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['copy', 'marker', 'waiting', 'locked', 'clean'])
async def test_late_notes_and_profile_projections(pair, monkeypatch, case):
    from types import SimpleNamespace

    from utils import ai_profile_refresh as profile
    from utils.conversations import late_meeting_notes as late

    source = pair.read(NEWER)
    pair.row(NEWER).update(
        {
            'status': 'completed',
            'structured': {'title': 'Synthetic private title', 'overview': 'Synthetic private note'},
        }
    )
    if case == 'copy':
        removed_copy(pair)
    if case == 'marker':
        pair.mark_deleted(NEWER)
    if case == 'waiting':
        pair.row(NEWER).update(
            {
                'send_blocked_spans': [
                    dict(start=source['started_at'], end=source['finished_at'], conversation_id='removed')
                ]
            }
        )
    if case == 'locked':
        pair.row(NEWER).update({'is_locked': True})
    monkeypatch.setattr(late, 'trusted_content_window', lambda row: (row['started_at'], row['finished_at']))
    monkeypatch.setattr(late, 'configured_screen_frames_bucket', lambda: 'synthetic')
    monkeypatch.setattr(late.screen_frames_db, 'get_conversation_screen_frames_marker', lambda *a, **kw: (1, 'match'))
    monkeypatch.setattr(late, 'selection_fingerprint', lambda *a: 'match')
    monkeypatch.setattr(late, '_claim', lambda *a: True)
    notes = Mock(
        return_value=(
            SimpleNamespace(_notes_identity='identity', model_dump=lambda: {'title': 'generated', 'overview': 'note'}),
            False,
        )
    )
    monkeypatch.setattr(late, 'get_structured', notes)
    monkeypatch.setattr(
        late.lifecycle,
        'persist_processed_conversation',
        lambda uid, payload: pair.row(NEWER).update({'structured': payload['structured']}),
    )
    monkeypatch.setattr(
        profile.conversations_db,
        'get_conversations_without_photos',
        lambda *a, **kw: [] if case == 'marker' else [pair.read(NEWER)],
    )
    monkeypatch.setattr(profile, '_strict_memory_gate_enabled', lambda: False)
    assert pair.read(NEWER)['structured']['title'] == 'Synthetic private title'
    titles, _ = profile._conversations(pair.uid, source['finished_at'])
    await late.refresh_notes_after_evidence(pair.uid, NEWER)
    assert notes.call_count == int(case == 'clean')
    assert bool(titles) == (case == 'clean')
    assert pair.read(NEWER)['structured']['title'] == ('generated' if case == 'clean' else 'Synthetic private title')


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['waiting', 'copy', 'clean'])
async def test_notification_uses_only_current_memory_sources(pair, monkeypatch, case):
    from utils.llm import notifications

    if case == 'copy':
        removed_copy(pair)
    elif case == 'waiting':
        pair.row(NEWER).update({'send_blocked_spans': [{}]})
    from types import SimpleNamespace

    record = SimpleNamespace(is_locked=False, source_conversation_id=NEWER, dict=Mock())
    record.dict.return_value = {'content': 'synthetic memory', 'source_conversation_id': NEWER}
    service = Mock()
    service.return_value.read.return_value = [record]
    monkeypatch.setattr(notifications, 'MemoryService', service)
    messages = await notifications.get_relevant_memories(pair.uid)
    assert messages == ([record.dict()] if case == 'clean' else [])

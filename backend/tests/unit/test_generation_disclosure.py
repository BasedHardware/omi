"""Exercise generation inputs and downstream effects with synthetic speech."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from models.conversation import Conversation
from tests.unit.test_translation_onopen import FakeService, configure, conversation
from utils.conversations import meeting_context_pack, onopen_translation, process_conversation as processing
from utils.conversations.v3 import outline
from utils.llm import goals

NOW = datetime.now(timezone.utc)
END = NOW + timedelta(seconds=5)
TEXT = 'withheld sentence from a demonstration'


def row(**fields):
    return dict(
        id='sample',
        created_at=NOW,
        started_at=NOW,
        finished_at=END,
        structured={'title': TEXT, 'overview': TEXT, 'action_items': [{'description': TEXT}]},
        transcript_segments=[dict(id='line', text=TEXT, start=0, end=4, is_user=True)],
        **fields,
    )


@pytest.mark.parametrize('field', ['deleted_spans', 'send_blocked_spans', 'v3_audio_erased', 'v3_audio_purge_pending'])
def test_translation_never_dispatches_unavailable_speech(monkeypatch, field):
    configure(monkeypatch)
    service = FakeService()
    source = conversation()
    source[field] = True if field.startswith('v3') else [{'start': NOW, 'end': END}]
    onopen_translation.translate_open_page('owner', source, service=service)
    assert not service.calls


@pytest.mark.parametrize('change', [{'v3_audio_erased': True}, {'is_locked': True}, {'send_blocked_spans': [{}]}])
def test_model_construction_does_not_lose_task_and_memory_refusals(monkeypatch, change):
    item = Conversation(**row(**change))
    dispatch = Mock(return_value=SimpleNamespace(count=0, path='test'))
    monkeypatch.setattr(processing, 'deleted_ids', lambda *a: set())
    monkeypatch.setattr(processing.conversation_capture, 'prepare_wake_word_capture_gate', dispatch)
    monkeypatch.setattr(processing.conversation_capture, 'process_conversation_before_legacy', dispatch)
    monkeypatch.setattr(processing, 'filter_extracted_items', lambda uid, items: items)
    monkeypatch.setattr(processing, 'no_side_calls', dispatch)
    monkeypatch.setattr(processing, 'known_deleted', lambda *a: False, raising=False)
    processing._propose_action_items('owner', item, [], retryable=False)
    processing.extract_memories('owner', item)
    assert dispatch.call_count == 0


def test_prior_meeting_and_goal_inputs_isolate_a_bad_row(monkeypatch):
    prior = row(deleted_spans=[{'start': NOW, 'end': END}])
    clean = {**row(), 'id': 'next', 'structured': {'title': 'Retained', 'overview': 'Retained'}}
    records = [prior, row(v3_recording_ids=[{}]), clean]
    for record in records:
        record['external_data'] = {'calendar_meeting_context': {'calendar_event_id': 'demo'}}
    pack = meeting_context_pack
    monkeypatch.setattr(pack, '_roster_identity', lambda r: ({'sample'}, set(), set()))
    monkeypatch.setattr(
        pack.calendar_db,
        'list_meetings',
        lambda *a, **kw: [{'calendar_event_id': 'demo', 'participants': [{'name': 'sample'}]}],
    )
    monkeypatch.setattr(pack.conversations_db, 'get_conversations_without_photos', lambda *a, **kw: records)
    monkeypatch.setattr(pack.action_items_db, 'get_action_items', lambda *a, **kw: [])
    monkeypatch.setattr(goals, 'vector_search', lambda **kw: ['sample'])
    monkeypatch.setattr(goals.conversations_db, 'get_conversations_by_id', lambda *a: records)
    monkeypatch.setattr(goals.conversations_db, 'get_conversations', lambda **kw: records)
    monkeypatch.setattr(goals.chat_db, 'get_messages', lambda *a, **kw: [])
    monkeypatch.setattr(goals, 'MemoryService', Mock())
    notes = pack.gather_prior_meetings('owner', SimpleNamespace(id='current'), Mock(), END, 'UTC')
    context = goals._get_goal_context('owner', 'demo')['conversation_context']
    assert [n.gist for n in notes] == ['Retained']
    assert context == '[Relevant] Retained'


@pytest.mark.parametrize('change', [{'is_locked': True}, {'v3_audio_erased': True}, {'deleted': True}, {}])
def test_outline_render_omits_unsafe_lines(change):
    source = row(**change)
    segment = source['transcript_segments'][0]
    if not change:
        segment['speaker_id_scope'] = 'sync:example'
    line = dict(conversation_id=source['id'], segment=segment, start=NOW, end=END, text=TEXT, speaker='ME')
    group = dict(end=END, lines=[line], fingerprint='synthetic')
    selected = outline.selected_groups([group], {source['id']: source}, {source['id']: None}, {})
    assert TEXT not in str(outline.messages(selected[0], timezone.utc))
    assert segment['text'] == TEXT


@pytest.mark.parametrize('withdrawal', ['marker', 'is_locked', 'v3_recording_text_erased'])
def test_flatten_rechecks_ancestor_during_the_join(monkeypatch, withdrawal):
    from tests.unit.test_conversation_smart_merge import UID, World

    monkeypatch.setenv('CONVERSATION_SMART_MERGE_FLATTEN_ENABLED', 'on')
    group = World(monkeypatch)
    group.add('first', 0, 10)
    group.add('middle', 15, 10)
    assert group.finish('middle')
    group.add('later', 30, 10)

    def withdraw():
        if withdrawal == 'marker':
            group.store.rows[('users', UID, 'deleted_conversations', 'middle')] = {'erases_voice_samples': True}
        else:
            group.raw('middle')[withdrawal] = True

    group.jev_calls.clear()
    group.on_ask = withdraw
    assert not group.finish('later')
    assert len(group.jev_calls) == 1
    assert not group.raw('later').get('sync_merged_into')

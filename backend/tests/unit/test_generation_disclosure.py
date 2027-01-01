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


@pytest.mark.parametrize(
    'change',
    [
        {'v3_audio_erased': True},
        {'v3_text_erased': True},
        {'processing_deferred': True},
        {'deleted': True},
        {'send_blocked_spans': [dict(start=NOW, end=END)]},
    ],
)
def test_model_construction_does_not_lose_task_and_memory_refusals(monkeypatch, change):
    item = Conversation(**row(**change))
    dispatch = Mock(return_value=SimpleNamespace(count=0, path='test'))
    monkeypatch.setattr(processing.conversation_capture, 'prepare_wake_word_capture_gate', dispatch)
    monkeypatch.setattr(processing.conversation_capture, 'process_conversation_before_legacy', dispatch)
    monkeypatch.setattr(processing, 'no_side_calls', dispatch)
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


@pytest.mark.parametrize(
    'withdrawal',
    ['marker', 'is_locked', 'v3_recording_text_erased', 'is_deleted', 'v3_text_erased', 'processing_deferred'],
)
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


@pytest.mark.parametrize('field', ['deleted_spans', 'send_blocked_spans'])
def test_translation_disjoint_and_overlapping_intervals(monkeypatch, field):
    configure(monkeypatch)
    service = FakeService()
    source = dict(conversation(), started_at=NOW, finished_at=END)
    source[field] = [dict(start=NOW + timedelta(hours=5), end=NOW + timedelta(hours=6))]
    onopen_translation.translate_open_page('owner', source, service=service)
    assert service.calls
    service = FakeService()
    source[field] = [dict(start=NOW, end=END)]
    onopen_translation.translate_open_page('owner', source, service=service)
    assert not service.calls


def test_unavailable_owner_evidence_never_records_deletion(monkeypatch):
    from database.conversation_markers import ConversationMarkersUnavailable
    from google.api_core.exceptions import ServiceUnavailable

    item = Conversation(**row())
    monkeypatch.setattr(processing, 'deleted_ids', lambda *a: set())
    monkeypatch.setattr(processing.search_disclosure, 'whole', Mock(side_effect=ServiceUnavailable('unavailable')))
    with pytest.raises(ConversationMarkersUnavailable):
        processing._deleted('owner', item)


def test_locked_owner_can_generate_without_becoming_context():
    from utils.conversations import generation_disclosure

    raw = row(is_locked=True)
    item = Conversation(**raw)
    assert generation_disclosure.conversation_allowed('owner', item)
    assert item.is_locked and not generation_disclosure.context('owner', [raw])


def test_replay_cannot_resume_or_supply_titles_across_a_restricted_group():
    from utils.conversations.v3 import outline_replay

    groups = [{'_restricted': True}, {}]
    entries = [[{'title': TEXT}], [{'title': 'Next', 'resumes_previous': True}]]
    replay = outline_replay.lookup({'prior': {'entries': entries[0]}}, 'prior', [])
    assert replay and not outline.preceding(groups, [replay], groups[1])
    assert outline.earlier_titles(groups, entries) == ['Next']
    outline.separate_restricted(groups, entries)
    assert not entries[1][0]['resumes_previous']


def test_revision_change_is_a_sync_fence(monkeypatch):
    from utils.conversations import generation_disclosure

    item = Conversation(**row(sync_content_revision=1))
    monkeypatch.setattr(
        processing.search_disclosure.conversations,
        'get_conversation_raw_snapshot',
        lambda *a, **kw: {'sync_content_revision': 2},
    )
    with pytest.raises(processing.SyncConversationPersistenceFenced):
        generation_disclosure.current('owner', item, check_marker=False)


@pytest.mark.parametrize('kind', ['ordinary', 'v3', 'unknown'])
def test_generation_requires_recording_evidence_only_for_recorded_parts(kind):
    from utils.conversations import generation_disclosure

    parts = [
        dict(id=key, started_at=NOW.isoformat(), finished_at=END.isoformat(), speech=speech)
        for key, speech in [('left', 'ordinary'), ('right', kind)]
    ]
    merged = row(
        merge_target_job_id='merge',
        external_data={'merge_metadata': dict(source_conversation_ids=['left', 'right'], source_details=parts)},
    )
    assert bool(generation_disclosure.context('owner', [merged])) == (kind == 'ordinary')


@pytest.mark.parametrize(
    'trigger', [processing.ProcessingTrigger.SERVER_RECOVERY, processing.ProcessingTrigger.SILENT_BACKFILL]
)
def test_undecodable_recovery_has_no_generation_checkpoint(trigger):
    item = Conversation(**row(_recovery_transcript_decoded=False))
    step = Mock(side_effect=AssertionError('model checkpoint reached'))
    structured, discarded = processing._get_structured(
        'owner', 'en', item, trigger=trigger, recovery_transcript_decoded=False, revision_checkpoint=step
    )
    assert not structured.title and not structured.overview and not discarded
    step.assert_not_called()


@pytest.mark.parametrize('outage', ['conversation', 'task', None])
def test_wrapped_rechecks_task_provenance_and_aborts_on_unavailable(monkeypatch, outage):
    from utils.wrapped import generate_2025 as wrapped
    from database.conversation_markers import ConversationMarkersUnavailable
    from utils.action_item_visibility import TASK_SOURCE_FIELDS
    from utils.conversations import media_disclosure

    monkeypatch.setattr(wrapped, 'generated_compute_allowed', Mock(return_value=True))
    monkeypatch.setattr(wrapped, '_update_progress', Mock())
    rows = [{'id': 'note'}] if outage == 'conversation' else []
    monkeypatch.setattr(wrapped.conversations_db, 'get_conversations_without_photos', Mock(return_value=rows))
    monkeypatch.setattr(media_disclosure, 'read_card', Mock(side_effect=media_disclosure.CardUnreadable))
    lookup = Mock(return_value=[], side_effect=ConversationMarkersUnavailable if outage == 'task' else None)
    monkeypatch.setattr(wrapped.conversations_db, 'get_conversations_by_id_without_photos', lookup)

    def tasks(**kwargs):
        row = {'description': 'Removed task'}
        if kwargs.get('extra_fields') == TASK_SOURCE_FIELDS:
            row['evidence_refs'] = [{'kind': 'conversation', 'id': 'removed'}]
        return [row]

    monkeypatch.setattr(wrapped.action_items_db, 'get_action_items', tasks)
    stats = Mock(side_effect=RuntimeError('stop before generation'))
    monkeypatch.setattr(wrapped, '_compute_all_stats', stats)
    update = Mock()
    monkeypatch.setattr(wrapped.wrapped_db, 'update_wrapped_status', update)
    wrapped.generate_wrapped_2025('owner')
    if outage:
        stats.assert_not_called()
        assert update.call_args.args[2] == wrapped.WrappedStatus.ERROR
    else:
        stats.assert_called_once_with([], [])

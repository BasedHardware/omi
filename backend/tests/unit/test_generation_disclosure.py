"""Exercise generation inputs and downstream effects with synthetic speech."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from models.conversation import Conversation
from routers import conversations_v3_tasks as tasks
from tests.unit.test_translation_onopen import FakeService, configure, conversation
from utils.conversations import generation_disclosure, media_disclosure, meeting_context_pack, onopen_translation
from utils.conversations import process_conversation as processing
from utils.conversations.v3 import outline
from utils.llm import goals, working_observations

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
    item = Conversation(**row(sync_content_revision=1))
    monkeypatch.setattr(
        processing.search_disclosure.conversations,
        'get_conversation_raw_snapshot',
        lambda *a, **kw: {'sync_content_revision': 2},
    )
    with pytest.raises(processing.SyncConversationPersistenceFenced):
        generation_disclosure.current('owner', item, check_marker=False)


def assert_reconcile_fenced(monkeypatch, caplog, run, reason='persistence_fenced'):
    async def reconcile(uid, *, background):
        run(uid)
        pytest.fail('processing continued after the disclosure fence')

    monkeypatch.setattr(tasks.service, 'reconcile', reconcile)
    app = FastAPI()
    app.include_router(tasks.router)
    app.dependency_overrides[tasks.verify_cloud_tasks_oidc] = lambda: 0
    races = tasks.metrics.RACES.labels('processing_source_changed')
    before = races._value.get()
    with TestClient(app) as client:
        response = client.post('/v1/conversations-v3/reconcile', json={'uid': 'owner'})
    assert response.status_code == 409
    assert response.json() == {'status': 'retry', 'reason': reason}
    assert races._value.get() == before + (reason == 'persistence_fenced')
    assert not any(record.exc_info for record in caplog.records)


@pytest.mark.parametrize('change', [{'sync_content_revision': 2}, {'deleted': True}], ids=['revision', 'deleted'])
def test_reconcile_fences_memory_at_l1_dispatch(monkeypatch, caplog, change):
    current = row(sync_content_revision=1, v3_recording_ids=['recording'])
    item = Conversation(**current)
    model, store = Mock(), Mock()
    monkeypatch.setattr(processing, 'require_active_account', Mock())
    monkeypatch.setattr(media_disclosure, 'get_firestore_client', Mock())
    monkeypatch.setattr(media_disclosure, 'is_visible', lambda *a, **kw: True)
    monkeypatch.setattr(media_disclosure, 'generation_page', lambda *a: (current, {}))
    monkeypatch.setattr(
        media_disclosure, 'read_card', lambda uid, cid, evidence, **kw: media_disclosure.CardRead(evidence)
    )

    def extract(uid):
        with generation_disclosure.processing_pass():
            assert generation_disclosure.conversation_allowed(uid, item)
            guard = processing._memory_model_dispatch_guard(uid, Mock(), Mock(), conversation=item)
            current.update(change)
            items = working_observations.extract_l1_memory_archive_items_from_text(
                uid=uid, source_id=item.id, source_type='conversation', text=TEXT, llm=model, before_model_call=guard
            )
            store(items)

    assert_reconcile_fenced(monkeypatch, caplog, extract)
    model.invoke.assert_not_called()
    store.assert_not_called()


@pytest.mark.parametrize(
    'change,reason',
    [({'sync_content_revision': 2}, 'persistence_fenced'), ({'v3_audio_purge_pending': True}, 'dependency_warming')],
)
def test_reconcile_fences_changed_speech_at_summary_dispatch(monkeypatch, caplog, change, reason):
    current = row(sync_content_revision=1)
    item = Conversation(**current)
    model, persist = Mock(), Mock()
    monkeypatch.setattr(processing, 'deleted_ids', lambda *a: set())
    monkeypatch.setattr(
        processing.search_disclosure.conversations, 'get_conversation_raw_snapshot', lambda *a, **kw: current
    )
    monkeypatch.setattr(processing.funded_processing, 'enabled', lambda *a: False)
    monkeypatch.setattr(processing, '_enrich_meeting_context', lambda *a: None)
    monkeypatch.setattr(processing, 'resolve_speakers_for_processing', lambda *a, **kw: False)
    monkeypatch.setattr(processing.lifecycle_service, 'persist_processed_conversation', persist)

    def structured(*args, revision_checkpoint, **kwargs):
        current.update(change)
        revision_checkpoint('pre_notes')
        return model()

    monkeypatch.setattr(processing, '_get_structured', structured)
    assert_reconcile_fenced(monkeypatch, caplog, lambda uid: processing.process_conversation(uid, 'en', item), reason)
    model.assert_not_called()
    persist.assert_not_called()


@pytest.mark.parametrize('kind', ['ordinary', 'v3', 'unknown'])
def test_generation_requires_recording_evidence_only_for_recorded_parts(kind):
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
    monkeypatch.setattr(wrapped.notification_db, 'get_user_time_zone', Mock(return_value='UTC'))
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
        assert stats.call_args.args[:3] == ([], 0, 0)

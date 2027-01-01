"""Exercise derived task, graph and meeting inputs against stored conversation evidence."""

from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from database import conversation_tombstones
from routers import knowledge_graph as graph, users
from testing.firestore_read_budget import delta_reads, snapshot_reads
from tests.integration.test_generation_disclosure_emulator import removed_copy
from tests.integration.test_manual_merge_speech_firestore import run_merge, seed
from tests.integration.test_merge_own_audio_firestore import world as world
from tests.integration.test_smart_merge_deleted_marker_emulator import EARLIER, NEWER, pair
from utils.enrichment.admission import ConversationAbsorbed
from utils import ai_profile_refresh
from utils.conversations import generation_disclosure, notes_task_context, process_conversation
from utils.conversations.factory import deserialize_conversation
from utils.llm import followup

pytestmark = pytest.mark.integration


def test_bounded_mixed_speech_at_dispatch(world, monkeypatch):
    seed(world)
    for key in ('plain', 'card'):
        ref = world.documents.document(key)
        lines = ref.get().get('transcript_segments')
        lines[0]['text'] += ' We agreed to meet again on Thursday.'
        ref.update({'transcript_segments': lines})
    cid = run_merge(world, ('plain', 'card'))
    model = Mock()
    monkeypatch.setattr(followup, 'get_llm', lambda *a: model)
    monkeypatch.setattr(followup, 'track_usage', lambda *a: nullcontext())
    users.delete_followup_question_endpoint(cid, world.uid)
    sent = model.invoke.call_args.args[0]
    assert 'line plain' in sent and 'line card' in sent
    conversation_tombstones.record_deletion(world.uid, 'plain')
    with pytest.raises(HTTPException) as refused:
        users.delete_followup_question_endpoint(cid, world.uid)
    assert refused.value.status_code == 404
    model.invoke.assert_called_once()


@pytest.mark.parametrize(
    'case', ['cut', 'waiting', 'copy', 'missing', 'locked', 'erased', 'unreadable', 'marker', 'clean']
)
def test_graph_and_related_tasks_revalidate_provenance(pair, monkeypatch, case):
    if case == 'copy':
        removed_copy(pair)
    elif case == 'marker':
        pair.mark_deleted(NEWER)
    elif case != 'clean':
        pair.row(NEWER).update(
            {
                'cut': {'deleted_spans': [{}]},
                'waiting': {'send_blocked_spans': [{}]},
                'missing': {'v3_recording_ids': ['absent']},
                'locked': {'is_locked': True},
                'erased': {'v3_audio_erased': True},
                'unreadable': {'transcript_segments_compressed': True, 'transcript_segments': b'broken'},
            }[case]
        )
    items = [
        dict(conversation_id=cid, description=text, created_at=datetime.now(timezone.utc))
        for cid, text in [(EARLIER, 'Prepare slides'), (NEWER, 'Invite musicians')]
    ]
    memories = [
        SimpleNamespace(
            id=item['conversation_id'], content=item['description'], source_conversation_id=item['conversation_id']
        )
        for item in items
    ]
    memory_service = Mock()
    memory_service.return_value.read.return_value = memories
    monkeypatch.setattr(graph, 'MemoryService', memory_service)
    monkeypatch.setattr(graph, 'generated_compute_allowed', lambda *args: True)
    monkeypatch.setattr(graph, '_legacy_graph_mutation_decision', lambda uid: graph.LegacyGraphMutation.ALLOWED)
    graph_dispatch = Mock()
    monkeypatch.setattr(graph, '_run_rebuild_knowledge_graph', graph_dispatch)
    monkeypatch.setattr(notes_task_context, 'read_dedup_probe_items', lambda *a: items)
    monkeypatch.setattr(ai_profile_refresh.action_items_db, 'get_action_items', lambda *a, **kw: items)
    graph._rebuild_graph_task(pair.uid, 'Owner')
    graph_inputs = [m['content'] for m in graph_dispatch.call_args.args[1]]
    task_inputs = notes_task_context._mentioned_tasks(pair.uid, [], 'prepare slides and invite musicians', set())
    profile_inputs = ai_profile_refresh._tasks(pair.uid)
    expected = ['Prepare slides', 'Invite musicians'] if case == 'clean' else ['Prepare slides']
    # A released fact survives a paywall on its source. Tasks still require visible speech.
    assert graph_inputs == (['Prepare slides', 'Invite musicians'] if case == 'locked' else expected)
    assert [item['description'] for item in task_inputs] == expected
    assert [item.split('] ')[1] for item in profile_inputs] == expected


@pytest.mark.parametrize('case', ['copy', 'marker', 'waiting', 'locked', 'clean'])
def test_task_dispatch_uses_only_current_speech(pair, monkeypatch, case):
    if case == 'copy':
        removed_copy(pair)
    if case == 'marker':
        pair.mark_deleted(NEWER)
    if case == 'waiting':
        pair.row(NEWER).update({'send_blocked_spans': [{}]})
    if case == 'locked':
        pair.row(NEWER).update({'is_locked': True})
    row = pair.read(NEWER)
    row['structured'] = {'action_items': [{'description': 'Send a reminder'}]}
    capture = process_conversation.conversation_capture
    monkeypatch.setattr(capture, 'prepare_wake_word_capture_gate', lambda *a: None)

    def offer(uid, conversation, gate):
        data = conversation.structured.action_items[0]
        pair.user.collection('action_items').document('proposal').set({'description': data.description})

    monkeypatch.setattr(capture, 'process_conversation_before_legacy', offer)
    from database.conversation_markers import ConversationMarkersUnavailable

    try:
        process_conversation._propose_action_items(pair.uid, deserialize_conversation(row), [], retryable=True)
    except ConversationMarkersUnavailable:
        assert case in ('copy', 'waiting')
    stored = pair.user.collection('action_items').document('proposal').get()
    assert stored.exists == (case in ('clean', 'locked'))
    if stored.exists:
        assert stored.get('description') == 'Send a reminder'


def test_plain_context_has_no_incremental_reads(pair, monkeypatch):
    row = pair.read(EARLIER)
    monkeypatch.setattr(ai_profile_refresh.conversations_db, 'get_conversations_without_photos', lambda *a, **kw: [row])
    monkeypatch.setattr(ai_profile_refresh, '_strict_memory_gate_enabled', lambda: False)
    before = snapshot_reads()
    titles, _ = ai_profile_refresh._conversations(pair.uid, row['finished_at'])
    # The pre-existing profile check reads the durable marker once. No source or interval reads.
    delta = delta_reads(before)
    assert delta.reads == 1 and all('conversation_tombstones:is_deleted' in key for key in delta.by_caller)
    assert titles == ['Earlier: Synthetic']


@pytest.mark.parametrize('released', [False, True])
def test_transferred_task_uses_the_verified_survivor(pair, released):
    with pytest.raises(ConversationAbsorbed):
        pair.finish()
    task = dict(conversation_id=EARLIER, provenance=[dict(kind='conversation', id=NEWER)], description='Write report')
    assert generation_disclosure.sourced(pair.uid, [task], tasks=True, released=released) == [task]
    pair.row(NEWER).update({'sync_merged_into': 'unrelated'})
    assert not generation_disclosure.sourced(pair.uid, [task], tasks=True, released=released)
    pair.row(NEWER).update({'sync_merged_into': EARLIER})
    pair.row(EARLIER).update({'v3_text_erased': True})
    assert not generation_disclosure.sourced(pair.uid, [task], tasks=True, released=released)


def test_manual_merge_keeps_original_task_citation(world):
    seed(world)
    cid = run_merge(world, ('plain', 'card'))
    task = dict(conversation_id=cid, source_conversation_id='plain', description='Write report')
    assert notes_task_context._sourced(world.uid, [task]) == [task]
    marker = world.documents.parent.collection('deleted_conversations').document('plain')
    marker.set({'erases_voice_samples': True})
    assert not notes_task_context._sourced(world.uid, [task])
    marker.delete()
    world.documents.document(cid).update({'is_locked': True})
    assert not notes_task_context._sourced(world.uid, [task])

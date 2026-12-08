"""The reference adapter must hold a lost side effect under its original operation."""

import os
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from routers import sync_finalization_reference as reference
from database import memory_apply_store
from database.conversation_effect_fence import ConversationEffectSourceChanged, GoConversationEffectSource
from models.conversation import Conversation
from models.memory_apply import MemoryControlState
from models.memory_operations import MemoryOperation, MemoryOperationType
from utils.conversations import process_conversation as processor

pytestmark = pytest.mark.integration


@pytest.fixture
def claim():
    endpoint = os.getenv('FIRESTORE_EMULATOR_HOST', '')
    if not endpoint.startswith('127.0.0.1:'):
        pytest.skip('requires a loopback Firestore emulator')
    client = firestore.Client(project=f'demo-sync-reference-{uuid4().hex[:12]}', credentials=AnonymousCredentials())
    row = client.collection('users').document('fixture').collection('conversations').document('capture')
    job = client.collection('conversation_finalization_jobs').document('job')
    owner = {'finalization_engine': 'go', 'finalization_owner_epoch': 2, 'finalization_revision': 1}
    row.set(owner | {'finalization_job_id': 'job', 'sync_content_revision': 3, 'status': 'completed'})
    job.set(
        owner
        | {
            'status': 'leased',
            'processing_trigger': 'sync_update',
            'uid': 'fixture',
            'conversation_id': 'capture',
            'go_queue_epoch': 5,
            'go_lease_epoch': 3,
            'lease_epoch': 3,
            'fanout_status': 'leased',
            'fanout_lease_epoch': 3,
            'go_fanout_sync_revision': 3,
        }
    )
    req = reference.ReferenceRequest(
        owner='fixture',
        conversation='capture',
        job='job',
        revision=1,
        sync_revision=3,
        queue_epoch=5,
        step='effects',
        operation='op_' + '0' * 40,
    )
    req.operation = req.expected_operation()
    try:
        yield client, row, job, req
    finally:
        row.delete()
        job.delete()
        client.close()


def test_lost_response_blocks_reexecution_across_takeover_and_append(claim):
    client, row, job, req = claim
    assert reference._read_or_reserve(client, req, reserve=True)[0] == 'owned'
    job.update({'go_queue_epoch': 6})
    req.queue_epoch = 6
    assert reference._read_or_reserve(client, req, reserve=True) == ('operation_unsettled', None)
    row.update({'sync_content_revision': 4})
    assert reference._read_or_reserve(client, req, reserve=True) == ('source_changed', None)
    job.update({'go_fanout_sync_revision': 4})
    appended = req.model_copy(update={'sync_revision': 4})
    appended.operation = appended.expected_operation()
    assert reference._read_or_reserve(client, appended, reserve=True) == ('operation_unsettled', None)
    assert reference._settle(client, req)
    assert reference._read_or_reserve(client, appended, reserve=True)[0] == 'owned'


def test_handback_denies_previous_worker_even_if_its_job_tag_is_unchanged(claim):
    client, row, job, req = claim
    row.update({'finalization_engine': 'python', 'finalization_owner_epoch': 3})
    assert reference._read_or_reserve(client, req, reserve=True) == ('ownership_changed', None)
    assert reference.RECEIPTS not in job.get().to_dict()


def test_eager_go_memory_commit_refuses_a_conversation_deleted_during_extraction(claim, monkeypatch):
    client, row, _, req = claim
    monkeypatch.setattr(processor, '_conversation_people', lambda *args: [])
    monkeypatch.setattr(processor, 'trigger_conversation_apps', lambda *args, **kwargs: None)
    monkeypatch.setattr(processor, 'exclude_from_derived', lambda *args, **kwargs: False)
    monkeypatch.setattr(processor, 'serving_for', lambda *args: False)
    monkeypatch.setattr(processor.l1_admission, 'skip', lambda *args: False)
    monkeypatch.setattr(processor, '_sweep_owned_writer_mode', lambda uid: None)
    monkeypatch.setattr(processor, '_memory_extraction_client', lambda source: client)
    monkeypatch.setattr(
        processor, 'MemoryService', lambda **kwargs: SimpleNamespace(ensure_canonical_mutation_ready=lambda uid: None)
    )
    monkeypatch.setattr(memory_apply_store, 'require_canonical_intake_enabled', lambda: None)
    replacement_id = 'replace-fixture'
    control = MemoryControlState(uid=req.owner, head_commit_id='head0', account_generation=1, source_generation=1)
    operation = MemoryOperation.new(
        uid=req.owner,
        operation_type=MemoryOperationType.source_replacement,
        source_packet_id=req.conversation,
        target_memory_id=None,
        evidence_ids=[],
        logical_payload={
            'decision': 'source_replace',
            'replacement_id': replacement_id,
            'replacement_digest': 'fixture',
        },
        account_generation=1,
        source_generation=2,
        observed_head_commit_id=control.head_commit_id,
    )
    tombstone = row.parent.parent.collection('deleted_conversations').document(req.conversation)

    def commit(uid, conversation, *, effect_source=None, **kwargs):
        tombstone.set({'deleted': True})
        memory_apply_store.replace_conversation_source_firestore(
            uid=uid,
            conversation_id=conversation.id,
            replacement_id=replacement_id,
            replacement_digest='fixture',
            replacement_operation=operation,
            observed_control=control,
            expected_source_items=[],
            expected_reactivation_items=[],
            writes=[],
            require_deletion_gate=False,
            effect_source=effect_source,
            db_client=client,
        )
        pytest.fail('a deleted Go source committed a replacement')

    monkeypatch.setattr(processor, '_extract_memories_canonical', commit)
    conversation = Conversation(
        id=req.conversation,
        created_at=datetime.now(timezone.utc),
        started_at=None,
        finished_at=None,
        structured={'overview': 'Fixture'},
    )
    try:
        with pytest.raises(ConversationEffectSourceChanged):
            processor.apply_eager_sync_enrichment(
                req.owner,
                conversation,
                effect_source=GoConversationEffectSource(req.conversation, req.sync_revision, 2, req.job, req.revision),
            )
        assert not row.parent.parent.collection('memory_source_replacements').document(replacement_id).get().exists
    finally:
        tombstone.delete()


def test_folded_receipt_stays_on_conversation_and_obeys_epoch_and_deletion(claim):
    client, row, job, req = claim
    custody = job.get().to_dict() | {'generation': 'conversation_v1', 'job_id': req.job}
    row.update({reference.CUSTODY: custody})
    assert reference._read_or_reserve(client, req, reserve=True) == ('ownership_changed', None)
    folded = req.model_copy(update={'owner_epoch': 2})
    assert reference._read_or_reserve(client, folded, reserve=True)[0] == 'owned'
    assert row.get().to_dict()[reference.CUSTODY][reference.RECEIPTS] == {req.operation: 'reserved'}
    assert reference._read_or_reserve(client, folded, reserve=True) == ('operation_unsettled', None)
    assert reference._settle(client, folded)
    assert reference._read_or_reserve(client, folded, reserve=True) == ('settled', None)
    assert reference.RECEIPTS not in job.get().to_dict()

    user = client.collection('users').document(req.owner)
    tombstone = user.collection('deleted_conversations').document(req.conversation)
    tombstone.set({'deleted': True})
    assert reference._read_or_reserve(client, folded, reserve=True) == ('ownership_changed', None)
    tombstone.delete()
    marker = client.collection('account_deletions').document(req.owner)
    marker.set({'wipe_status': 'running'})
    assert reference._read_or_reserve(client, folded, reserve=True) == ('ownership_changed', None)
    marker.delete()
    row.update({'finalization_engine': 'python', 'finalization_owner_epoch': 3})
    assert reference._read_or_reserve(client, folded, reserve=True) == ('ownership_changed', None)
    assert not reference._settle(client, folded)


def test_effects_refuse_before_the_fanout_claim(claim):
    client, _, job, req = claim
    job.update({'fanout_status': 'pending'})
    assert reference._read_or_reserve(client, req, reserve=True) == ('ownership_changed', None)
    assert reference.RECEIPTS not in job.get().to_dict()


def test_targets_respect_ordinary_sync_creation_policy(claim):
    client, row, job, req = claim
    req.step = 'targets'
    req.operation = req.expected_operation()

    assert reference._adapt(client, req) == {'targets': []}
    assert reference.RECEIPTS not in job.get().to_dict()

    row.update({'sync_content_revision': req.sync_revision + 1})
    assert reference._adapt(client, req).status_code == 409


@pytest.mark.parametrize(
    'concurrent_change', [None, 'append', 'app_edit', 'transcript_edit', 'account_deletion', 'tombstone']
)
def test_eager_effects_commit_only_current_outputs(claim, monkeypatch, concurrent_change):
    from models.conversation import AppResult
    from utils.conversations import process_conversation as processor
    from utils.conversations.reprocess_contract import (
        DERIVED_EFFECTS_TRANSCRIPT_FIELD,
        derived_effects_transcript_digest,
    )

    client, row, job, req = claim
    captured = datetime(2026, 1, 1, tzinfo=timezone.utc)
    transcript = [
        {
            'id': 'synthetic-segment',
            'text': 'Original text',
            'speaker': 'SPEAKER_00',
            'is_user': True,
            'start': 0,
            'end': 2,
        }
    ]
    row.update(
        {
            'id': req.conversation,
            'created_at': captured,
            'started_at': captured,
            'finished_at': captured,
            'structured': {'title': 'Synthetic notes', 'overview': 'Synthetic preview', 'emoji': '💬'},
            'transcript_segments': transcript,
        }
    )
    calls = []
    marker = client.collection('account_deletions').document(req.owner)
    tombstone = row.parent.parent.collection('deleted_conversations').document(req.conversation)

    def apps(uid, conversation, *, is_reprocess, people):
        assert is_reprocess and people == []
        assert job.get().to_dict()[reference.RECEIPTS] == {req.operation: 'reserved'}
        calls.append(('apps', uid))
        conversation.apps_results = [AppResult(app_id='fixture-app', content='Synthetic result')]
        if concurrent_change == 'append':
            row.update({'sync_content_revision': req.sync_revision + 1})
        elif concurrent_change == 'app_edit':
            row.update({'apps_results': [{'app_id': 'fixture-app', 'content': 'Owner edit'}]})
        elif concurrent_change == 'transcript_edit':
            row.update({'transcript_segments': [{**transcript[0], 'text': 'Updated text'}]})
        elif concurrent_change == 'account_deletion':
            marker.set({'wipe_status': 'pending'})
        elif concurrent_change == 'tombstone':
            tombstone.set({'deleted': True})

    monkeypatch.setattr(processor, 'trigger_conversation_apps', apps)

    def extract(uid, conversation, *, effect_source):
        assert isinstance(effect_source, GoConversationEffectSource)
        calls.append(('memories', uid))

    monkeypatch.setattr(processor, 'extract_memories', extract)
    monkeypatch.setattr(processor, '_save_action_items', lambda uid, *_: calls.append(('tasks', uid)))
    monkeypatch.setattr(processor, 'save_structured_vector', lambda *_: calls.append(('vector', req.owner)))

    def goals(uid, conversation):
        assert conversation.id == req.conversation
        assert job.get().to_dict()[reference.RECEIPTS] == {req.operation: 'reserved'}
        calls.append(('goals', uid))
        # Eager goal progress is fail-open in the Python sync callback.
        return False

    monkeypatch.setattr(processor, 'update_goal_progress', goals)

    try:
        assert reference._adapt(client, req) == {}
        replayed = reference._adapt(client, req)
        stored = row.get().to_dict()
    finally:
        if concurrent_change == 'account_deletion':
            marker.delete()
        if concurrent_change == 'tombstone':
            tombstone.delete()
    superseded = concurrent_change in {'append', 'account_deletion', 'tombstone'}
    assert ('home_display' in stored) is not superseded
    if superseded or concurrent_change == 'transcript_edit':
        assert 'apps_results' not in stored
        assert DERIVED_EFFECTS_TRANSCRIPT_FIELD not in stored
        if concurrent_change == 'append':
            assert replayed.status_code == 409
        else:
            assert replayed == {}
    else:
        assert replayed == {}
        content = 'Owner edit' if concurrent_change == 'app_edit' else 'Synthetic result'
        assert stored['apps_results'] == [{'app_id': 'fixture-app', 'content': content}]
        assert stored[DERIVED_EFFECTS_TRANSCRIPT_FIELD] == derived_effects_transcript_digest(transcript)
    assert calls == [(step, req.owner) for step in ('apps', 'memories', 'tasks', 'goals')]
    assert job.get().to_dict()[reference.RECEIPTS] == {req.operation: 'settled'}


def test_handback_rejects_stale_replay_and_preserves_the_go_receipt(claim):
    client, row, job, req = claim
    assert reference._read_or_reserve(client, req, reserve=True)[0] == 'owned'
    assert reference._settle(client, req)
    row.update({'finalization_engine': 'python', 'finalization_owner_epoch': 3})
    assert reference._read_or_reserve(client, req, reserve=True) == ('ownership_changed', None)
    assert job.get().to_dict()[reference.RECEIPTS] == {req.operation: 'settled'}


def test_relevance_replays_settled_provider_answer_and_refuses_new_revision(claim):
    client, row, job, effects = claim
    notes = effects.model_copy(update={'step': 'notes'})
    operation = reference._RelevanceOperation(client, notes)
    calls = []

    def discard():
        calls.append('discard')
        return True

    assert operation('nano', discard) is True
    assert operation('nano', discard) is True
    assert calls == ['discard']
    settled = dict(job.get().to_dict()[reference.RECEIPTS])
    assert list(settled.values()) == ['settled']
    row.update({'sync_content_revision': notes.sync_revision + 1})
    assert operation('nano', discard) is None
    assert operation.refusal == 'source_changed'
    assert calls == ['discard']
    assert job.get().to_dict()[reference.RECEIPTS] == settled


def test_notes_actions_bind_provider_evidence_to_the_stored_revision(claim, monkeypatch):
    from database import notifications

    client, row, job, effects = claim
    occurred = datetime(2026, 1, 1, tzinfo=timezone.utc)
    row.update(
        {
            'id': effects.conversation,
            'created_at': occurred,
            'started_at': occurred,
            'finished_at': occurred,
            'transcript_segments': [{'id': 'real', 'text': 'Send the test notes', 'start': 0, 'end': 1}],
        }
    )
    monkeypatch.setattr(notifications, 'get_user_time_zone', lambda _: 'UTC')

    def unexpected(*args):
        pytest.fail('action normalization must not read deletion markers')

    monkeypatch.setattr(reference, '_deletion_blocks', unexpected)
    req = effects.model_copy(update={'step': 'notes-actions'})
    req.operation = req.expected_operation()
    req.action_items = [
        {'description': 'Send the test notes', 'source_segment_ids': ['invented', 'real', 'real'], 'completed': True},
        {'description': None},
    ]
    actions = reference._adapt(client, req)['action_items']
    assert len(actions) == 1
    assert actions[0]['source_segment_ids'] == ['real']
    assert actions[0]['completed'] is False
    assert reference.RECEIPTS not in job.get().to_dict()
    row.update({'sync_content_revision': req.sync_revision + 1})
    assert reference._adapt(client, req).status_code == 409


def test_relevance_replay_uses_the_fenced_notes_snapshot(claim, monkeypatch):
    client, _, _, effects = claim
    notes = effects.model_copy(update={'step': 'notes'})
    initial = reference._RelevanceOperation(client, notes)
    assert initial('nano', lambda: False) is False
    loaded = reference._JobVersion()
    assert reference._read_or_reserve(client, notes, reserve=False, job_version=loaded)[0] == 'owned'

    def unexpected(*args, **kwargs):
        pytest.fail('settled relevance must not read Firestore or call the provider again')

    monkeypatch.setattr(reference, '_read_or_reserve', unexpected)
    assert reference._RelevanceOperation(client, notes, loaded)('nano', unexpected) is False


def test_relevance_cas_refuses_a_takeover_before_the_provider_call(claim):
    client, _, job, req = claim
    req = req.model_copy(update={'step': 'notes'})
    version = reference._JobVersion()
    assert reference._read_or_reserve(client, req, reserve=False, job_version=version)[0] == 'owned'
    job.update({'go_queue_epoch': req.queue_epoch + 1})

    def unexpected():
        pytest.fail('stale snapshot paid for relevance')

    operation = reference._RelevanceOperation(client, req, job_version=version)
    assert operation('nano', unexpected) is None
    assert operation.refusal == 'ownership_changed'
    assert reference.RECEIPTS not in job.get().to_dict()


@pytest.mark.parametrize('task_failure', [False, True])
def test_kept_minimum_waits_for_task_settlement(claim, monkeypatch, task_failure):
    from utils.conversations import process_conversation as processor
    from utils.conversations.minimum_derived import is_server_minimum

    client, row, job, req = claim
    timestamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    row.update(
        {
            'created_at': timestamp,
            'started_at': timestamp,
            'finished_at': timestamp,
            'go_sync_minimum_revision': req.sync_revision,
            'go_sync_minimum_discarded': False,
            'structured': {'title': 'Short recording', 'title_provenance': 'server_minimum'},
            'relevance_decision': {'verdict': 'keep', 'decided_by': 'rule', 'reason': 'content_below_floor'},
        }
    )
    calls = []

    def settle(owner, conversation, *, include_vector, effect_source):
        assert owner == req.owner and is_server_minimum(conversation)
        assert not include_vector and conversation.structured.action_items == []
        assert effect_source.revision == req.sync_revision
        assert reference.DERIVED_EFFECTS_TRANSCRIPT_FIELD not in row.get().to_dict()
        calls.append(owner)
        if task_failure:
            raise RuntimeError('task reconciliation failed')

    monkeypatch.setattr(processor, 'apply_settled_enrichment', settle)
    if task_failure:
        with pytest.raises(RuntimeError, match='task reconciliation failed'):
            reference._adapt(client, req)
        assert reference.DERIVED_EFFECTS_TRANSCRIPT_FIELD not in row.get().to_dict()
        assert job.get().to_dict()[reference.RECEIPTS][req.operation] == 'reserved'
        assert reference._adapt(client, req).status_code == 409
    else:
        assert reference._adapt(client, req) == {}
        assert row.get().to_dict()[
            reference.DERIVED_EFFECTS_TRANSCRIPT_FIELD
        ] == reference.derived_effects_transcript_digest([])
        assert reference._adapt(client, req) == {}
    assert calls == [req.owner]

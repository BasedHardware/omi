"""A live row whose only words came from a Go upload finishes without a live audio registration."""

import pytest

from database.go_conversation_purge import GO_SESSION_BINDING
from models.conversation_enums import ConversationStatus
from tests.unit.test_conversation_smart_merge_finalizer import harness, _Conversation, _finalize  # noqa: F401
from utils.conversations import finalizer

GO_ONLY = {
    GO_SESSION_BINDING: 'bss_upload',
    'record_lane_owner': 'batch_live_v1',
    'record_audio_closed': True,
    'server_batch_only': True,
    'server_batch_audio_received': False,
    'private_cloud_sync_enabled': True,
    'has_content': True,
    'status': 'processing',
}


@pytest.mark.asyncio
@pytest.mark.parametrize('initial', [ConversationStatus.processing, ConversationStatus.completed])
@pytest.mark.parametrize(
    'change, finishes',
    [
        ({}, True),
        ({GO_SESSION_BINDING: None}, False),
        ({'record_audio_closed': False}, False),
        ({'server_batch_audio_received': True}, False),
    ],
    ids=['go only', 'no go session', 'live audio still open', 'live audio received'],
)
async def test_go_only_row_owes_no_live_registration(harness, monkeypatch, initial, change, finishes):  # noqa: F811
    calls, row = harness
    row.update({**GO_ONLY, 'status': initial.value, **change})
    conversation = _Conversation()
    conversation.status = initial
    conversation.discarded = False
    conversation.transcript_segments = ['words from Go']
    conversation.photos = []
    conversation.model_dump = lambda: {'id': 'n', 'status': conversation.status, 'discarded': False}
    monkeypatch.setattr(finalizer, 'deserialize_conversation', lambda _: conversation)
    original = finalizer.run_blocking

    async def no_wait(*args, **kwargs):
        return 'not_applicable'

    async def absorbed(*args, **kwargs):
        return True

    async def run(executor, function, *args, **kwargs):
        if function is finalizer.process_conversation:
            kwargs['before_persist'](conversation)
            conversation.status = ConversationStatus.completed
            row['status'] = 'completed'
            kwargs['persistence_observer'](True)
            return conversation
        if function is finalizer.register_recording:
            return function(*args, **kwargs)  # The real registrar refuses before it opens a store.
        return await original(executor, function, *args, **kwargs)

    monkeypatch.setattr(finalizer, 'await_meeting_evidence', no_wait)
    monkeypatch.setattr(finalizer, 'warm_rollout_cohorts', no_wait)
    monkeypatch.setattr(finalizer, 'smart_merge_step', absorbed)
    monkeypatch.setattr(finalizer, 'trigger_external_integrations', no_wait)
    monkeypatch.setattr(finalizer, 'schedule_person_voice_learning_retry', lambda *_: None)
    monkeypatch.setattr(finalizer, 'run_blocking', run)
    refused = finalizer.RECORD_REGISTER_REFUSED._value.get()
    if finishes:
        assert await _finalize() is finalizer.ConversationFinalizationDisposition.completed
        assert finalizer.lifecycle_service.complete_finalization_fanout in calls
    else:
        with pytest.raises(finalizer.ConversationFinalizationError):
            await _finalize()
    assert finalizer.RECORD_REGISTER_REFUSED._value.get() == refused + (not finishes)

"""A live row whose only words came from a Go upload finishes without a live audio registration."""

import pytest

from config import listen_reconnect
from config.capture_retention import RETAINED_AT
from database import server_batch_audio
from database.go_conversation_purge import GO_SESSION_BINDING
from models.conversation_enums import ConversationStatus
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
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
    listen_reconnect.FIELD: {'version': 1, 'phase': 'active', 'token': 'live', 'drained': False},
}


@pytest.mark.asyncio
@pytest.mark.parametrize('initial', [ConversationStatus.processing, ConversationStatus.completed])
@pytest.mark.parametrize(
    'change, finishes',
    [
        ({}, True),
        ({GO_SESSION_BINDING: None}, False),
        ({listen_reconnect.FIELD: None}, False),
        ({'record_audio_closed': False}, False),
        ({'server_batch_audio_received': True}, False),
        ({'server_batch_audio_start': 1.0, 'server_batch_audio_end': 9.0, 'has_content': False}, False),
        ({'record_upload_revision': 1}, False),
        ({'record_wal_handoff_present': True}, False),
        ({'record_upload_failed': True}, False),
        ({'record_upload_sessions': {'token': {'pod': 'p'}}}, False),
        ({'record_audio_partial': {'generation': 1}}, False),
        ({RETAINED_AT: None}, False),
    ],
    ids=[
        'go only',
        'no go session',
        'no reconnect producer',
        'pusher upload still open',
        'live audio received',
        'live audio bounds',
        'accepted pusher upload',
        'phone file handed to record',
        'failed upload',
        'open upload',
        'partial audio',
        'held for a paused account',
    ],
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


def test_in_progress_row_keeps_its_registration():
    row = {'id': 'n', **GO_ONLY, 'status': 'in_progress'}
    assert finalizer._record_registration_required(row)  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize('status', ['processing', 'completed'])
def test_failed_first_frame_mark_cannot_commit_live_audio_later(monkeypatch, status):
    """The exemption's proof: after the row leaves in_progress, the live archive's writes are refused."""
    path = ('users', 'u', 'conversations', 'n')
    held = {'id': 'n', **GO_ONLY, 'status': 'in_progress'}  # The mark failed, so received is still false.
    store = StrictFirestore({path: dict(held)})
    store.rows[path]['status'] = status
    before = dict(store.rows[path])
    assert not finalizer._record_registration_required(before)  # pyright: ignore[reportPrivateUsage]
    late = dict(firestore_client=store, producer_token='live')
    assert server_batch_audio.note_server_batch_audio('u', 'n', 1.0, 9.0, **late) is False
    assert server_batch_audio.note_server_batch_audio_received('u', 'n', **late) is False
    assert server_batch_audio.note_server_batch_audio('u', 'n', 1.0, 9.0, firestore_client=store) is False
    assert store.rows[path] == before
    # The same commit succeeds while the row is in progress, so the refusal above is the status fence.
    store.rows[path] = dict(held)
    assert server_batch_audio.note_server_batch_audio('u', 'n', 1.0, 9.0, **late) is True
    assert store.rows[path]['server_batch_audio_received'] is True
    assert finalizer._record_registration_required({**store.rows[path], 'status': status})

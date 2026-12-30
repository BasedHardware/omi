from datetime import datetime, timezone
from copy import deepcopy
import pytest
from tests.support.transcript_correction_store import install_store, target_updates, read

import database.conversations as conversations_db
from database.conversation_effect_fence import AccountUnavailable
from models.conversation import Conversation, ConversationMutationResponse
from models.conversation_photo import ConversationPhoto
from models.structured import Structured


class _Snapshot:
    def __init__(self, data, update_time=None, exists=True):
        self._data = data
        self.update_time = update_time
        self.exists = exists

    def to_dict(self):
        return None if self._data is None else dict(self._data)


class _TimestampLike:
    def __init__(self, seconds, nanos):
        self.seconds = seconds
        self.nanos = nanos


class _ConversationRef:
    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.set_calls = []
        self.update_calls = []
        self.create_calls = []

    def get(self, transaction=None):
        return self.snapshot

    def set(self, data, **kwargs):
        self.set_calls.append((data, kwargs))

    def update(self, data):
        self.update_calls.append(data)

    def create(self, data):
        self.create_calls.append(data)


def _existing_write(ref):
    """The processing write to an existing row, as one nested mapping.

    SCA-3508 step a sends it as a field-masked update (leaf paths); the kill
    switch restores the legacy merge. Both must carry the same leaves.
    """
    from google.cloud.firestore_v1.field_path import FieldPath

    if not ref.update_calls:
        written, options = ref.set_calls[-1]
        assert options == {'merge': True}
        return written
    assert not ref.set_calls
    nested = {}
    for path, value in ref.update_calls[-1].items():
        parts = FieldPath.from_api_repr(path).parts
        node = nested
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
    return nested


class _DocumentPath:
    def __init__(self, ref, account=True):
        self.ref = ref
        self.account = account
        # The recurring-voice privacy fence reads user.id off the users/{uid}
        # reference during processing writes.
        self.id = 'user-1'

    def collection(self, name):
        if name in ('pipeline_ledger', 'deleted_conversations', 'recording_facts'):
            return _DocumentPath(_ConversationRef(_Snapshot(None, exists=False)), account=False)
        return self

    def document(self, document_id):
        return self if self.account and document_id == 'user-1' else self.ref


class _Firestore:
    def __init__(self, ref, deletion=None):
        self.path = _DocumentPath(ref)
        self.deletion = deletion

    def collection(self, name):
        if name == 'account_deletions':
            return _DocumentPath(
                _ConversationRef(_Snapshot(self.deletion, exists=self.deletion is not None)), account=False
            )
        return self.path

    def transaction(self):
        return _Transaction()


class _Transaction:
    def set(self, ref, data, **kwargs):
        ref.set(data, **kwargs)

    def update(self, ref, data):
        ref.update(data)

    def create(self, ref, data):
        ref.create(data)


class _PhotoRef:
    def __init__(self):
        self.set_calls = []

    def set(self, data, **kwargs):
        self.set_calls.append((data, kwargs))


class _PhotoCollection:
    def __init__(self):
        self.refs = {}

    def document(self, photo_id):
        return self.refs.setdefault(photo_id, _PhotoRef())


class _PhotoConversationRef(_ConversationRef):
    def __init__(self, snapshot):
        super().__init__(snapshot)
        self.photos = _PhotoCollection()

    def collection(self, name):
        assert name == 'photos'
        return self.photos


@pytest.mark.parametrize(
    'writer', ['upsert_conversation_with_lifecycle', 'create_conversation_if_absent_with_lifecycle']
)
@pytest.mark.parametrize(
    'segments', [[], [{'speaker_id_scope': 'stream:1', 'speaker': 'SPEAKER_0', 'text': 'Fixture'}]]
)
def test_scope_index_provenance_is_stamped_only_on_actual_creation(monkeypatch, writer, segments):
    ref = _ConversationRef(_Snapshot(None, exists=False))
    monkeypatch.setattr(conversations_db, 'db', _Firestore(ref))
    monkeypatch.setattr(conversations_db.firestore, 'transactional', lambda function: function)
    getattr(conversations_db, writer)(
        'user-1',
        {'id': 'conversation-1', 'transcript_segments': segments, 'data_protection_level': 'standard'},
    )
    written = ref.create_calls[0] if ref.create_calls else ref.set_calls[0][0]
    assert written['recording_speaker_scopes'] == (['stream:1'] if segments else [])
    assert written['recording_speaker_scopes_at_creation'] is True


@pytest.mark.parametrize('existing_marker', [None, True])
def test_existing_upsert_cannot_promote_or_overwrite_scope_creation_provenance(monkeypatch, existing_marker):
    existing = {'id': 'conversation-1', 'data_protection_level': 'standard'}
    if existing_marker is not None:
        existing['recording_speaker_scopes_at_creation'] = existing_marker
    ref = _ConversationRef(_Snapshot(existing))
    monkeypatch.setattr(conversations_db, 'db', _Firestore(ref))
    monkeypatch.setattr(conversations_db.firestore, 'transactional', lambda function: function)
    conversations_db.upsert_conversation_with_lifecycle(
        'user-1',
        {
            'id': 'conversation-1',
            'transcript_segments': [],
            'recording_speaker_scopes_at_creation': not bool(existing_marker),
            'data_protection_level': 'standard',
        },
    )
    written = _existing_write(ref)
    assert written['recording_speaker_scopes'] == []
    assert 'recording_speaker_scopes_at_creation' not in written


@pytest.mark.parametrize(
    'writer', ['upsert_conversation_with_lifecycle', 'create_conversation_if_absent_with_lifecycle']
)
def test_no_conversation_is_written_once_the_account_is_being_erased(monkeypatch, writer):
    ref = _ConversationRef(_Snapshot(None, exists=False))
    monkeypatch.setattr(conversations_db, 'db', _Firestore(ref, deletion={'wipe_status': 'completed'}))
    monkeypatch.setattr(conversations_db.firestore, 'transactional', lambda function: function)
    with pytest.raises(AccountUnavailable):
        getattr(conversations_db, writer)(
            'user-1', {'id': 'conversation-1', 'transcript_segments': [], 'data_protection_level': 'standard'}
        )
    assert not ref.create_calls and not ref.set_calls and not ref.update_calls


def test_create_without_transcript_index_has_no_creation_proof(monkeypatch):
    ref = _ConversationRef(_Snapshot(None, exists=False))
    monkeypatch.setattr(conversations_db, 'db', _Firestore(ref))
    monkeypatch.setattr(conversations_db.firestore, 'transactional', lambda function: function)
    conversations_db.create_conversation_if_absent_with_lifecycle(
        'user-1',
        {'id': 'conversation-1', 'recording_speaker_scopes_at_creation': True, 'data_protection_level': 'standard'},
    )
    assert 'recording_speaker_scopes_at_creation' not in ref.create_calls[0]


def test_document_update_time_is_exposed_as_server_revision():
    revision = datetime(2026, 7, 9, 12, 0, tzinfo=timezone.utc)

    result = conversations_db.document_data_with_revision(_Snapshot({'id': 'conversation-1'}, update_time=revision))

    assert result == {'id': 'conversation-1', 'updated_at': revision}


def test_protobuf_like_document_update_time_is_normalized_for_api_models():
    result = conversations_db.document_data_with_revision(
        _Snapshot({'id': 'conversation-1'}, update_time=_TimestampLike('1783598400', '125000'))
    )

    assert result == {
        'id': 'conversation-1',
        'updated_at': datetime(2026, 7, 9, 12, 0, 0, 125000, tzinfo=timezone.utc),
    }


def test_protobuf_nanoseconds_use_the_official_integer_scale():
    result = conversations_db.document_data_with_revision(
        _Snapshot({'id': 'conversation-1'}, update_time=_TimestampLike(1783598400, 125_000_000))
    )

    assert result['updated_at'] == datetime(2026, 7, 9, 12, 0, 0, 125000, tzinfo=timezone.utc)


def test_user_title_override_is_the_read_projection():
    result = conversations_db.prepare_conversation_for_read(
        {
            'structured': {'title': 'Generated title', 'overview': 'Fresh summary'},
            'user_title': 'My durable title',
            'data_protection_level': 'standard',
        },
        'user-1',
    )

    assert result['structured']['title'] == 'My durable title'
    assert result['structured']['overview'] == 'Fresh summary'


def test_processing_upsert_preserves_every_user_owned_field(monkeypatch):
    existing = {
        'id': 'conversation-1',
        'structured': {'title': 'My title', 'overview': 'Old summary'},
        'user_title': 'My title',
        'starred': True,
        'folder_id': 'important',
        'visibility': 'shared',
        'data_protection_level': 'standard',
        'record_audio_partial': {
            'version': 1,
            'reason': 'tail_lagging',
            'upload_revision': 4,
            'generation': 2,
            'applied_generation': 1,
        },
    }
    ref = _ConversationRef(_Snapshot(existing))
    monkeypatch.setattr(conversations_db, 'db', _Firestore(ref))
    monkeypatch.setattr(conversations_db.firestore, 'transactional', lambda function: function)
    incoming = {
        'id': 'conversation-1',
        'structured': {'title': 'Generated replacement', 'overview': 'Fresh summary'},
        'starred': False,
        'folder_id': None,
        'visibility': 'private',
        'record_audio_partial': None,
        'status': 'completed',
        'data_protection_level': 'standard',
    }

    conversations_db.upsert_conversation_with_lifecycle('user-1', incoming)

    assert len(ref.set_calls) + len(ref.update_calls) == 1
    written = _existing_write(ref)
    assert written['structured'] == {'title': 'My title', 'overview': 'Fresh summary'}
    assert written['user_title'] == 'My title'
    assert written['starred'] is True
    assert written['folder_id'] == 'important'
    assert written['visibility'] == 'shared'
    assert written['status'] == 'completed'
    assert written['record_audio_partial'] == existing['record_audio_partial']


def test_processing_upsert_fills_user_fields_the_stub_left_null(monkeypatch):
    """Regression: the in-progress stub written at transcribe time dumps
    folder_id/user_title as None. A null existing value means "never user-set"
    and must not revert the AI folder assignment made during processing."""
    existing = {
        'id': 'conversation-1',
        'structured': {'title': 'In progress'},
        'starred': False,
        'folder_id': None,
        'visibility': 'private',
        'user_title': None,
        'data_protection_level': 'standard',
    }
    ref = _ConversationRef(_Snapshot(existing))
    monkeypatch.setattr(conversations_db, 'db', _Firestore(ref))
    monkeypatch.setattr(conversations_db.firestore, 'transactional', lambda function: function)
    incoming = {
        'id': 'conversation-1',
        'structured': {'title': 'Generated title'},
        'folder_id': 'ai-assigned-folder',
        'status': 'completed',
        'data_protection_level': 'standard',
    }

    conversations_db.upsert_conversation_with_lifecycle('user-1', incoming)

    written = _existing_write(ref)
    assert written['folder_id'] == 'ai-assigned-folder'
    # Non-null user-owned values are still preserved.
    assert written['starred'] is False
    assert written['visibility'] == 'private'
    assert written['structured']['title'] == 'Generated title'


def test_first_processing_write_still_creates_complete_document(monkeypatch):
    ref = _ConversationRef(_Snapshot(None, exists=False))
    monkeypatch.setattr(conversations_db, 'db', _Firestore(ref))
    monkeypatch.setattr(conversations_db.firestore, 'transactional', lambda function: function)
    incoming = {
        'id': 'conversation-1',
        'updated_at': datetime(2026, 7, 9, 12, 0, tzinfo=timezone.utc),
        'structured': {'title': 'Generated title'},
        'status': 'completed',
        'data_protection_level': 'standard',
    }

    conversations_db.upsert_conversation_with_lifecycle('user-1', incoming)

    written, options = ref.set_calls[0]
    assert options == {}
    assert 'updated_at' not in written
    assert written['structured']['title'] == 'Generated title'
    assert written['has_photos'] is False


def test_create_if_absent_never_persists_firestore_revision_metadata(monkeypatch):
    monkeypatch.setattr(conversations_db.firestore, 'transactional', lambda function: function)
    ref = _ConversationRef(_Snapshot(None, exists=False))
    monkeypatch.setattr(conversations_db, 'db', _Firestore(ref))
    revision = datetime(2026, 7, 9, 12, 0, tzinfo=timezone.utc)

    conversations_db.create_conversation_if_absent_with_lifecycle(
        'user-1',
        {
            'id': 'conversation-1',
            'updated_at': revision,
            'structured': {'title': 'Generated title'},
            'data_protection_level': 'standard',
        },
    )

    assert len(ref.create_calls) == 1
    assert 'updated_at' not in ref.create_calls[0]
    assert ref.create_calls[0]['has_photos'] is False


def test_storing_photos_sets_authoritative_parent_marker(monkeypatch):
    ref = _PhotoConversationRef(_Snapshot({'data_protection_level': 'standard'}))
    client = _Firestore(ref)
    monkeypatch.setattr(conversations_db.firestore, 'transactional', lambda function: function)

    stored = conversations_db.store_conversation_photos(
        'user-1',
        'conversation-1',
        [ConversationPhoto(id='photo-1', base64='encoded')],
        firestore_client=client,
    )

    assert stored is True
    assert ref.update_calls == [{'has_content': True, 'has_photos': True}]
    assert ref.photos.refs['photo-1'].set_calls[0][0]['id'] == 'photo-1'


def test_processing_transaction_reloads_user_fields_when_firestore_retries(monkeypatch):
    ref = _ConversationRef(
        _Snapshot(
            {
                'id': 'conversation-1',
                'structured': {'title': 'Generated'},
                'starred': False,
                'data_protection_level': 'standard',
            }
        )
    )
    monkeypatch.setattr(conversations_db, 'db', _Firestore(ref))

    def retry_once(function):
        def wrapper(transaction):
            function(transaction)
            ref.snapshot = _Snapshot(
                {
                    'id': 'conversation-1',
                    'structured': {'title': 'User renamed'},
                    'user_title': 'User renamed',
                    'starred': True,
                    'folder_id': 'user-folder',
                    'data_protection_level': 'standard',
                }
            )
            function(transaction)

        return wrapper

    monkeypatch.setattr(conversations_db.firestore, 'transactional', retry_once)
    incoming = {
        'id': 'conversation-1',
        'structured': {'title': 'Generated replacement', 'overview': 'Fresh summary'},
        'starred': False,
        'folder_id': None,
        'status': 'completed',
        'data_protection_level': 'standard',
    }

    conversations_db.upsert_conversation_with_lifecycle('user-1', incoming)

    retried_write = _existing_write(ref)
    assert retried_write['structured']['title'] == 'User renamed'
    assert retried_write['structured']['overview'] == 'Fresh summary'
    assert retried_write['starred'] is True
    assert retried_write['folder_id'] == 'user-folder'


def test_title_mutation_records_a_durable_override(monkeypatch):
    monkeypatch.setattr(conversations_db.firestore, "transactional", lambda fn: fn)
    ref = _ConversationRef(_Snapshot({'id': 'conversation-1'}))
    monkeypatch.setattr(conversations_db, 'db', _Firestore(ref))

    conversations_db.update_conversation_title('user-1', 'conversation-1', 'Renamed')

    assert ref.update_calls == [{'structured.title': 'Renamed', 'user_title': 'Renamed', 'summary_due_at': None}]


def test_mutation_response_contract_carries_canonical_revision_and_state():
    revision = datetime(2026, 7, 9, 12, 0, tzinfo=timezone.utc)
    canonical = Conversation(
        id='conversation-1',
        created_at=revision,
        updated_at=revision,
        started_at=revision,
        finished_at=revision,
        structured=Structured(title='Renamed', overview='Processing finished'),
        starred=True,
    )

    result = ConversationMutationResponse(status='Ok', conversation=canonical)

    assert result.conversation.updated_at == revision
    assert result.conversation.structured.title == 'Renamed'
    assert result.conversation.structured.overview == 'Processing finished'
    assert result.conversation.starred is True


def _segment_snapshot(segments, *, is_locked=False, exists=True):
    return _Snapshot(
        {
            'data_protection_level': 'standard',
            'is_locked': is_locked,
            'transcript_segments': segments,
        },
        exists=exists,
    )


def test_segment_text_edit_reads_and_writes_inside_a_transaction(monkeypatch):
    segments = [{'id': 's1', 'text': 'old'}, {'id': 's2', 'text': 'keep'}]
    database = install_store(monkeypatch, 'user-1', 'conv-1', {'transcript_segments': segments})
    original = deepcopy(database.rows[('users', 'user-1', 'conversations', 'conv-1')]['transcript_segments'])
    assert conversations_db.update_conversation_segment_text('user-1', 'conv-1', 's1', 'new text') == 'ok'
    assert len(database.transactions) == 1
    assert len(target_updates(database, 'user-1', 'conv-1')) == 1
    assert database.rows[('users', 'user-1', 'conversations', 'conv-1')]['transcript_segments'] == original
    assert {s['id']: s['text'] for s in read(database, 'user-1', 'conv-1')['transcript_segments']} == {
        's1': 'new text',
        's2': 'keep',
    }


def test_segment_text_edit_missing_segment_does_not_write(monkeypatch):
    database = install_store(monkeypatch, 'user-1', 'conv-1', {'transcript_segments': [{'id': 's1', 'text': 'old'}]})
    assert conversations_db.update_conversation_segment_text('user-1', 'conv-1', 'missing', 'x') == 'segment_not_found'
    assert not database.transactions


def test_segment_text_edit_rejects_locked_conversation(monkeypatch):
    database = install_store(
        monkeypatch, 'user-1', 'conv-1', {'is_locked': True, 'transcript_segments': [{'id': 's1', 'text': 'old'}]}
    )
    assert conversations_db.update_conversation_segment_text('user-1', 'conv-1', 's1', 'x') == 'locked'
    assert not database.transactions


def test_segment_text_edit_missing_conversation_returns_not_found(monkeypatch):
    database = install_store(monkeypatch, 'user-1', 'conv-1', None)
    assert conversations_db.update_conversation_segment_text('user-1', 'conv-1', 's1', 'x') == 'not_found'
    assert not database.transactions


def test_processing_upsert_preserves_explicit_user_unfile_on_completed_conversation(monkeypatch):
    """Regression (PR review): a user can explicitly move a conversation to no
    folder (PATCH /v1/conversations/{id}/folder with folder_id null). That
    write stamps folder_user_set, so the explicit-null state is user-owned and
    must not be overwritten by an AI folder assignment replayed by upsert."""
    existing = {
        'id': 'conversation-1',
        'structured': {'title': 'My title'},
        'starred': False,
        'folder_id': None,
        'folder_user_set': True,
        'visibility': 'private',
        'status': 'completed',
        'data_protection_level': 'standard',
    }
    ref = _ConversationRef(_Snapshot(existing))
    monkeypatch.setattr(conversations_db, 'db', _Firestore(ref))
    monkeypatch.setattr(conversations_db.firestore, 'transactional', lambda function: function)
    incoming = {
        'id': 'conversation-1',
        'structured': {'title': 'Generated title'},
        'folder_id': 'ai-assigned-folder',
        'status': 'completed',
        'data_protection_level': 'standard',
    }

    conversations_db.upsert_conversation_with_lifecycle('user-1', incoming)

    written = _existing_write(ref)
    assert written['folder_id'] is None


def test_processing_upsert_preserves_unfile_raced_against_in_flight_processing(monkeypatch):
    """Regression (PR review): the user clears the folder while processing is
    still in flight — the stored doc is still the in-progress stub, but the
    folder_user_set marker makes the explicit null win over the AI assignment.
    A status-based guard would miss this case; the marker must not."""
    existing = {
        'id': 'conversation-1',
        'structured': {'title': 'In progress'},
        'folder_id': None,
        'folder_user_set': True,
        'visibility': 'private',
        'status': 'in_progress',
        'data_protection_level': 'standard',
    }
    ref = _ConversationRef(_Snapshot(existing))
    monkeypatch.setattr(conversations_db, 'db', _Firestore(ref))
    monkeypatch.setattr(conversations_db.firestore, 'transactional', lambda function: function)
    incoming = {
        'id': 'conversation-1',
        'structured': {'title': 'Generated title'},
        'folder_id': 'ai-assigned-folder',
        'status': 'completed',
        'data_protection_level': 'standard',
    }

    conversations_db.upsert_conversation_with_lifecycle('user-1', incoming)

    written = _existing_write(ref)
    assert written['folder_id'] is None


def test_processing_upsert_still_fills_stub_null_when_user_never_touched_folder(monkeypatch):
    """The original fix stays intact: without folder_user_set, a stub's null
    folder_id is "never user-set" and the AI assignment wins."""
    existing = {
        'id': 'conversation-1',
        'structured': {'title': 'In progress'},
        'folder_id': None,
        'visibility': 'private',
        'status': 'in_progress',
        'data_protection_level': 'standard',
    }
    ref = _ConversationRef(_Snapshot(existing))
    monkeypatch.setattr(conversations_db, 'db', _Firestore(ref))
    monkeypatch.setattr(conversations_db.firestore, 'transactional', lambda function: function)
    incoming = {
        'id': 'conversation-1',
        'structured': {'title': 'Generated title'},
        'folder_id': 'ai-assigned-folder',
        'status': 'completed',
        'data_protection_level': 'standard',
    }

    conversations_db.upsert_conversation_with_lifecycle('user-1', incoming)

    written = _existing_write(ref)
    assert written['folder_id'] == 'ai-assigned-folder'


def _processing_upsert(monkeypatch, existing, incoming):
    ref = _ConversationRef(_Snapshot(existing))
    monkeypatch.setattr(conversations_db, 'db', _Firestore(ref))
    monkeypatch.setattr(conversations_db.firestore, 'transactional', lambda function: function)
    conversations_db.upsert_conversation_with_lifecycle('user-1', incoming)
    return ref


def test_processing_upsert_omits_unchanged_authority_fields_so_token_stays(monkeypatch):
    """SCA-3508 step a: unchanged privacy fields leave the masked update's field mask."""
    monkeypatch.delenv('BPP_FENCE_PRECONDITION_EXEMPT', raising=False)
    existing = {
        'id': 'conversation-1',
        'status': 'completed',
        'record_lane_owner': 'lane-a',
        'private_cloud_sync_enabled': True,
        'data_protection_level': 'standard',
    }
    incoming = {
        'id': 'conversation-1',
        'status': 'completed',
        'private_cloud_sync_enabled': True,
        'data_protection_level': 'standard',
    }
    ref = _processing_upsert(monkeypatch, existing, incoming)
    assert not ref.set_calls and len(ref.update_calls) == 1
    paths = {path.split('.', 1)[0].strip('`') for path in ref.update_calls[0]}
    assert not paths & {'record_lane_owner', 'private_cloud_sync_enabled', 'deleted', 'sync_merged_into'}


def test_processing_upsert_keeps_a_real_authority_change_in_the_mask(monkeypatch):
    monkeypatch.delenv('BPP_FENCE_PRECONDITION_EXEMPT', raising=False)
    existing = {'id': 'conversation-1', 'status': 'completed', 'private_cloud_sync_enabled': True}
    incoming = {'id': 'conversation-1', 'status': 'completed', 'private_cloud_sync_enabled': False}
    ref = _processing_upsert(monkeypatch, existing, incoming)
    assert ref.update_calls[0]['private_cloud_sync_enabled'] is False


def test_processing_upsert_kill_switch_restores_merge(monkeypatch):
    monkeypatch.setenv('BPP_FENCE_PRECONDITION_EXEMPT', 'false')
    existing = {'id': 'conversation-1', 'status': 'completed', 'record_lane_owner': 'lane-a'}
    ref = _processing_upsert(monkeypatch, existing, {'id': 'conversation-1', 'status': 'completed'})
    assert not ref.update_calls
    written, options = ref.set_calls[0]
    assert options == {'merge': True} and written['record_lane_owner'] == 'lane-a'

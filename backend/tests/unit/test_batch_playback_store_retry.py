"""Batch playback chunk storage: a transient store failure keeps an audio_required receipt
unfinished for the existing finish retry; anything else closes as before, and a strict upload
never overwrites different committed bytes."""

import io
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import Forbidden, PreconditionFailed, ServiceUnavailable, Unauthorized
from pydub import AudioSegment

from database import conversations as conversations_db
from database.legal_holds import DestructiveOperationInProgress, LegalHoldAuthorityUnavailable
from utils.batch_pipeline import projection, record_projection_rebuild
from utils.batch_pipeline.contracts import Priority, WorkItem
from utils.other import storage
from utils.sync import merge_audio

_REAL_UPLOAD = storage.upload_audio_chunk
CAPTURE_AT = 1_790_000_000.0
ITEM = WorkItem(
    segment_id='seg-1',
    owner_id='owner-1',
    capture_at=CAPTURE_AT,
    audio_uri='gs://bucket/owner/audio/seg-1/' + '0' * 32 + '.enc#1',
    duration_seconds=30.0,
    priority=Priority.FRESH,
    unit_kind='capture_span',
    conversation_id='conv-1',
    privacy_generation=0,
)
BINDING = SimpleNamespace(
    owner_id='owner-1',
    data_protection_level='standard',
    record_origin=True,
    native_record=False,
    private_cloud_sync_enabled=True,
)
RECEIPT = {
    'state': 'persisted',
    'conversation_id': 'conv-1',
    'audio_required': True,
    'enrichment_required': False,
    'speaker_scope': 'sync:seg-1',
    'incoming_segment_count': 2,
}


class _Doc:
    def __init__(self, row):
        self.row = row

    def get(self, **_options):  # the owner's cloud-sync read passes field_paths/transaction
        return SimpleNamespace(exists=True, to_dict=lambda: self.row)

    def collection(self, _name):
        return self

    def document(self, _key):
        return self


def _wav(seconds=30):
    out = io.BytesIO()
    AudioSegment.silent(duration=seconds * 1000, frame_rate=16000).set_channels(1).set_sample_width(2).export(
        out, format='wav'
    )
    return out.getvalue()


@pytest.fixture
def world(monkeypatch):
    segments = [
        {'speaker_id_scope': 'sync:seg-1', 'start': 1.0, 'end': 4.0, 'text': 'a'},
        {'speaker_id_scope': 'sync:seg-1', 'start': 6.0, 'end': 9.0, 'text': 'b'},
    ]
    monkeypatch.setattr(conversations_db, 'decode_transcript_segments_verified', lambda *_args: segments)
    row = {
        'started_at': datetime.fromtimestamp(CAPTURE_AT, timezone.utc),
        'transcript_segments': b'',
        'transcript_segments_compressed': False,
    }
    calls = SimpleNamespace(ready=[], uploads=[], projected=[], error=None)

    def upload(*args, **kwargs):
        calls.uploads.append(kwargs)
        if calls.error is not None:
            raise calls.error
        return 'chunks/path'

    monkeypatch.setattr(storage, 'upload_audio_chunk', upload)
    monkeypatch.setattr(
        record_projection_rebuild, 'persist_sync_playback', lambda uid, cid, row: calls.projected.append(cid)
    )
    projector = projection.Projector.__new__(projection.Projector)
    user = {'private_cloud_sync_enabled': True}
    # users/{uid} is the owner's sync setting; users/{uid}/conversations/{cid} is the row.
    owner = SimpleNamespace(get=_Doc(user).get, collection=lambda _name: _Doc(row))
    projector.store = SimpleNamespace(
        client=SimpleNamespace(collection=lambda _name: SimpleNamespace(document=lambda _key: owner)),
        settle_deleted_output=lambda *a, **k: None,
        ready=lambda *a, **k: calls.ready.append(a[0]),
    )
    projector.clock = lambda: CAPTURE_AT + 100
    projector.playback = None
    projector.fetch_audio = lambda _item: _wav()
    calls.user, calls.row = user, row
    return projector, calls


def _finish(projector, receipt=RECEIPT):
    projector.finish_part(ITEM, BINDING, dict(receipt), None, policy=SimpleNamespace(projection_timing=False))


@pytest.mark.parametrize(
    'error',
    [ServiceUnavailable('gcs 503'), TimeoutError('slow'), Forbidden('gcs 403'), Unauthorized('gcs 401')],
    ids=['gcs_503', 'timeout', 'gcs_403', 'gcs_401'],
)
def test_transient_upload_failure_keeps_receipt_persisted(world, error):
    # Before the fix the warning swallowed this, no chunk existed and the receipt settled ready.
    projector, calls = world
    calls.error = error

    with pytest.raises(type(error)):
        _finish(projector)

    assert calls.uploads and all(kwargs.get('strict') is True for kwargs in calls.uploads)
    assert calls.projected == [] and calls.ready == []


def test_fence_read_failure_wrapping_a_transient_error_retries(world):
    projector, calls = world
    try:
        raise ServiceUnavailable('firestore 503')
    except ServiceUnavailable as cause:
        wrapped = LegalHoldAuthorityUnavailable('account deletion authority is unreadable')
        wrapped.__cause__ = cause
    calls.error = wrapped

    with pytest.raises(merge_audio.StoreRetryable) as raised:
        _finish(projector)
    assert raised.value.__cause__ is wrapped and calls.ready == []
    # The sync owner walk's head rule must see the same retryable failure, never poison.
    assert not projection.head_holds_without_retry(raised.value, None)


def test_exhausted_sdk_retry_on_upload_retries(world):
    from google.api_core.exceptions import RetryError

    projector, calls = world
    calls.error = RetryError('deadline exceeded', ServiceUnavailable('gcs 503'))

    with pytest.raises(merge_audio.StoreRetryable) as raised:
        _finish(projector)
    assert isinstance(raised.value.__cause__, RetryError) and calls.ready == []
    assert not projection.head_holds_without_retry(raised.value, None)


@pytest.mark.parametrize(
    'make_error',
    [
        lambda: storage.StoredChunkConflict('stored chunk holds different bytes'),
        lambda: LegalHoldAuthorityUnavailable('x'),
    ],
    ids=['conflict', 'malformed_authority'],
)
def test_non_transient_store_failure_closes_as_before(world, caplog, make_error):
    projector, calls = world
    calls.error = make_error()

    _finish(projector)

    assert 'sync: failed to store audio chunk' in caplog.text
    assert calls.projected == ['conv-1'] and calls.ready == ['seg-1']


def test_partial_survivor_store_is_strict_and_retries_transient(world):
    projector, calls = world
    calls.error = ServiceUnavailable('gcs 503')

    with pytest.raises(ServiceUnavailable):
        _finish(projector, {**RECEIPT, 'incoming_segment_count': 3})  # 2 of 3 survived: partial path
    assert calls.uploads == [{'playback_start': CAPTURE_AT + 1.0, 'strict': True}]
    assert calls.ready == []


@pytest.mark.parametrize('switch', ['on', 'off'])
def test_one_conflicting_chunk_in_the_middle_of_a_recording(world, monkeypatch, switch):
    monkeypatch.setenv('PARTIAL_PLAYBACK_CONFLICT_SKIP_ENABLED', switch)
    projector, calls = world
    survivors = [
        {'speaker_id_scope': 'sync:seg-1', 'start': start, 'end': start + 2.0, 'text': 'x'}
        for start in (1.0, 6.0, 11.0)
    ]
    monkeypatch.setattr(conversations_db, 'decode_transcript_segments_verified', lambda *_args: survivors)
    path = 'chunks/owner-1/conv-1/{:.3f}.opus'.format
    taken = path(CAPTURE_AT + 6)
    blobs = {taken: _Blob(b'other writer')}

    class Fresh(_Blob):
        def upload_from_string(self, payload, content_type=None, **kwargs):
            self.writes.append(kwargs)
            self.stored = payload

    bucket = SimpleNamespace(blob=lambda name: blobs.setdefault(name, Fresh(None)))
    monkeypatch.setattr(storage, 'upload_audio_chunk', _REAL_UPLOAD)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: Mock(bucket=lambda _name: bucket))
    monkeypatch.setattr(storage, 'encode_pcm_to_opus', lambda pcm: pcm)
    counter = merge_audio.PARTIAL_CHUNK_CONFLICTS
    before = {name: counter.labels(name)._value.get() for name in ('conflict', 'stored_after', 'skipped')}

    _finish(projector, {**RECEIPT, 'incoming_segment_count': 4})  # 3 of 4 survived: partial path

    assert blobs[taken].stored == b'other writer' and blobs[taken].writes == [{'if_generation_match': 0}]
    stored = {name for name, blob in blobs.items() if blob.writes and name != taken}
    first, last = path(CAPTURE_AT + 1), path(CAPTURE_AT + 11)
    assert stored == ({first, last} if switch == 'on' else {first})
    after = {name: counter.labels(name)._value.get() - value for name, value in before.items()}
    kept = switch == 'on'
    assert after == {'conflict': 1, 'stored_after': int(kept), 'skipped': int(not kept)}
    assert calls.projected == ['conv-1'] and calls.ready == ['seg-1']


def test_legacy_intake_store_stays_best_effort_and_non_strict(world, caplog):
    _projector, calls = world
    calls.error = ServiceUnavailable('gcs 503')

    merge_audio.store_intake_audio('owner-1', CAPTURE_AT, _wav(), 'standard', [{'start': 0, 'end': 1}], 1, True, 'c')

    assert calls.uploads == [{'playback_start': None}]
    assert 'sync: failed to store audio chunk' in caplog.text


class _Blob:
    def __init__(self, stored, *, read_error=None):
        self.stored, self.read_error = stored, read_error
        self.generation, self.metadata, self.writes = 7, {}, []

    def upload_from_string(self, payload, content_type=None, **kwargs):
        self.writes.append(kwargs)
        if kwargs.get('if_generation_match') == 0:
            raise PreconditionFailed('exists')
        self.stored = payload

    def reload(self, **_kwargs):
        if self.read_error is not None:
            raise self.read_error

    def download_as_bytes(self, **_kwargs):
        return self.stored

    def patch(self, **_kwargs):
        pass


class _Bucket:
    def __init__(self, blob):
        self.target = blob

    def blob(self, _path):
        return self.target


def _upload(monkeypatch, blob, **kwargs):
    monkeypatch.setattr(storage, '_get_storage_client', lambda: Mock(bucket=lambda _name: _Bucket(blob)))
    monkeypatch.setattr(storage, 'encode_pcm_to_opus', lambda pcm: pcm)
    return storage.upload_audio_chunk(b'\x01\x00' * 8, 'owner-1', 'conv-1', CAPTURE_AT, 'standard', **kwargs)


def test_strict_upload_refuses_to_overwrite_different_bytes(monkeypatch):
    blob = _Blob(b'other writer')

    with pytest.raises(storage.StoredChunkConflict):
        _upload(monkeypatch, blob, strict=True)
    assert blob.writes == [{'if_generation_match': 0}] and blob.stored == b'other writer'


def test_strict_upload_reraises_a_failed_verification_read(monkeypatch):
    blob = _Blob(b'other writer', read_error=ServiceUnavailable('gcs 503'))

    with pytest.raises(ServiceUnavailable):
        _upload(monkeypatch, blob, strict=True)
    assert blob.writes == [{'if_generation_match': 0}] and blob.stored == b'other writer'


def test_strict_upload_accepts_identical_committed_bytes(monkeypatch):
    blob = _Blob(b'\x01\x00' * 8)

    assert _upload(monkeypatch, blob, strict=True).endswith('.opus')
    assert blob.writes == [{'if_generation_match': 0}]


@pytest.mark.parametrize('read_error', [None, ServiceUnavailable('gcs 503')], ids=['differs', 'read_failed'])
def test_legacy_upload_keeps_update_in_place(monkeypatch, read_error):
    blob = _Blob(b'other writer', read_error=read_error)

    _upload(monkeypatch, blob)
    assert blob.writes == [{'if_generation_match': 0}, {}] and blob.stored == b'\x01\x00' * 8


def test_owner_who_turned_sync_off_after_the_receipt_gets_no_playback_audio(world, caplog):
    # SCA-9622: the receipt asked for audio while sync was on; a delayed or retried follow-up must
    # re-check the owner's live setting before it stores anything.
    projector, calls = world
    calls.user['private_cloud_sync_enabled'] = False
    with caplog.at_level('INFO', logger=projection.__name__):
        _finish(projector)
    assert calls.uploads == [] and calls.projected == []
    assert calls.ready == ['seg-1']  # closes like a no-survivor input
    assert 'event=batch_projection_playback outcome=skipped_sync_off' in caplog.text


def test_owner_who_turns_sync_off_during_the_audio_fetch_gets_no_playback_audio(world, monkeypatch):
    # SCA-9622 owner OBJECT: sync flips off while the audio is fetched and sliced. The live re-check
    # sits at the write boundary, so neither the chunk store nor the playback projection runs.
    projector, calls = world
    store = Mock()
    monkeypatch.setattr(merge_audio, 'store_intake_audio', store)
    project = Mock()
    monkeypatch.setattr(record_projection_rebuild, 'persist_sync_playback', project)

    def fetch_then_opt_out(_item):
        calls.user['private_cloud_sync_enabled'] = False
        return _wav()

    projector.fetch_audio = fetch_then_opt_out
    row = projector.store.client.collection('users').document('owner-1').collection('conversations').row
    transcript = dict(row)
    _finish(projector)
    store.assert_not_called()
    project.assert_not_called()
    assert calls.uploads == [] and calls.projected == []
    assert row == transcript and calls.ready == ['seg-1']  # the transcript stays; the unit closes


class _GcsBlob:
    """One object of an in-memory bucket that honours the create-only precondition."""

    def __init__(self, objects, path):
        self.objects, self.path, self.metadata, self.generation = objects, path, {}, None

    def upload_from_string(self, payload, content_type=None, **kwargs):
        if kwargs.get('if_generation_match') == 0 and self.path in self.objects:
            raise PreconditionFailed('exists')
        self.objects.setdefault(self.path, []).append(payload)

    def reload(self, **_kwargs):
        self.generation = len(self.objects[self.path])

    def download_as_bytes(self, **_kwargs):
        return self.objects[self.path][-1]

    def patch(self, **_kwargs):
        pass


@pytest.fixture
def gated(world, monkeypatch):
    """The real chunk upload behind an account write gate that refuses while ``gate.refusal`` is set."""
    projector, calls = world
    gate = SimpleNamespace(refusal=None, admits=0, checks=0, objects={})

    @contextmanager
    def write_gate(_uid, _bucket=None):
        gate.checks += 1
        if gate.refusal is not None and gate.checks > gate.admits:
            raise DestructiveOperationInProgress(gate.refusal)
        yield None

    bucket = SimpleNamespace(blob=lambda path: _GcsBlob(gate.objects, path))
    monkeypatch.setattr(storage, 'upload_audio_chunk', _REAL_UPLOAD)
    monkeypatch.setattr(storage, 'owner_storage_write_gate', write_gate)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda _name: bucket))
    monkeypatch.setattr(storage, 'encode_pcm_to_opus', lambda pcm: pcm)
    return projector, calls, gate


@pytest.mark.parametrize('incoming, chunks', [(2, 1), (3, 2)], ids=['full', 'partial'])
def test_deletion_gate_refusal_then_release_stores_the_audio_once(gated, incoming, chunks):
    # SCA-10493: a deletion of another conversation holds the account gate for a while. The refused
    # chunk must keep its receipt unfinished, not settle it without audio.
    projector, calls, gate = gated
    receipt = {**RECEIPT, 'incoming_segment_count': incoming}
    gate.refusal = 'external data write blocked by destructive operation'

    for _attempt in range(2):
        with pytest.raises(DestructiveOperationInProgress) as raised:
            _finish(projector, receipt)
    assert not projection.head_holds_without_retry(raised.value, None)  # the owner walk waits too
    assert gate.objects == {} and calls.projected == [] and calls.ready == []

    gate.refusal = None
    _finish(projector, receipt)
    assert len(gate.objects) == chunks and calls.ready == ['seg-1']

    _finish(projector, receipt)  # a replay after a lost reply writes nothing new
    assert [len(versions) for versions in gate.objects.values()] == [1] * chunks


def test_gate_that_closes_between_survivor_chunks_keeps_the_stored_one_and_adds_the_rest(gated):
    projector, calls, gate = gated
    receipt = {**RECEIPT, 'incoming_segment_count': 3}
    gate.refusal, gate.admits = 'external data write blocked by destructive operation', 1

    with pytest.raises(DestructiveOperationInProgress):
        _finish(projector, receipt)
    assert len(gate.objects) == 1 and calls.ready == []

    gate.refusal = None
    _finish(projector, receipt)
    assert [len(versions) for versions in gate.objects.values()] == [1, 1] and calls.ready == ['seg-1']


def test_conversation_deleted_behind_the_gate_is_never_stored(gated):
    projector, calls, gate = gated
    gate.refusal = 'external data write blocked by destructive operation'
    with pytest.raises(DestructiveOperationInProgress):
        _finish(projector)

    gate.refusal = None  # the deletion finished, and it was this conversation's
    checks = gate.checks
    calls.row['deleted'] = True
    with pytest.raises(projection.ProjectionBlocked, match='playback target deleted'):
        _finish(projector)
    assert gate.objects == {} and gate.checks == checks and calls.projected == []


def test_account_deletion_refusal_never_stores(gated):
    # The follow-up's own account fence blocks later attempts; this proves the write gate alone holds too.
    projector, calls, gate = gated
    gate.refusal = 'external data write blocked by account deletion'
    for _attempt in range(3):
        with pytest.raises(DestructiveOperationInProgress):
            _finish(projector)
    assert gate.objects == {} and calls.projected == [] and calls.ready == []

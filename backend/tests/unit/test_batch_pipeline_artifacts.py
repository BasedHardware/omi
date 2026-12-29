"""Encrypted artifact boundary tests; synthetic identities and fake object IO."""

from dataclasses import replace
import hashlib
import json
import time
from types import SimpleNamespace

from cryptography.exceptions import InvalidTag
from google.api_core.exceptions import NotFound, PreconditionFailed
from requests.exceptions import ReadTimeout
import pytest

from utils.batch_pipeline.artifacts import (
    ArtifactStore,
    ProtectionContext,
    RESULT_RESERVATION_METADATA,
    RESULT_LIMIT,
    UPLOAD_CHUNK_BYTES,
    UPLOAD_TIMEOUT,
    UPLOAD_RETRY,
)
from utils.batch_pipeline.contracts import Priority, WorkItem
from utils.batch_pipeline import artifacts, upload_policy
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, ArtifactReadLimit
from utils.batch_pipeline.source_audio import MAGIC
from utils.other import gcs_read_reuse


class ObjectClient:
    def __init__(self):
        self.objects = {}
        self.metadata = {}
        self.uploads = 0
        self.downloads = 0
        self.download_kwargs = []
        self.reloads = []
        self.metageneration = 1
        self.upload_metadata = lambda blob, size: None
        self.before_download = lambda: None
        self.after_upload = lambda: None
        self.after_download = lambda: None
        self.reported_size = None
        self.soft_delete_policy = SimpleNamespace(retention_duration_seconds=0)
        self.default_event_based_hold = False
        self.retention_period = None

    def reload(self, **kwargs):
        """Synthetic bucket metadata; blob metadata reload is separate below."""
        pass

    def bucket(self, name):
        return self

    def blob(self, name, generation=None):
        client = self

        class Blob:
            def __init__(self):
                self.name = name
                self.generation = generation
                self.metageneration = None
                self.size = None
                self.metadata = None

            def upload_from_file(self, stream, **kw):
                body = stream.read()
                assert kw['if_generation_match'] == 0
                assert kw['retry'] is UPLOAD_RETRY and kw['timeout'] == UPLOAD_TIMEOUT
                assert 'size' not in kw  # SDK must choose resumable even for small objects
                assert self.chunk_size == UPLOAD_CHUNK_BYTES and self.chunk_size % 262144 == 0
                assert name not in client.objects
                client.uploads += 1
                self.generation = client.uploads
                client.objects[name] = (self.generation, body)
                client.metadata[name] = self.metadata
                client.after_upload()
                client.upload_metadata(self, len(body))

            def reload(self, **kw):
                client.reloads.append(kw)
                if name not in client.objects:
                    raise NotFound('synthetic absent object')
                stored_generation, body = client.objects[name]
                self.generation = stored_generation
                self.metageneration = client.metageneration
                if kw.get('if_generation_match', stored_generation) != stored_generation:
                    raise ValueError('generation mismatch')
                self.size = client.reported_size or len(body)
                self.metadata = client.metadata.get(name)

            def download_as_bytes(self, **kw):
                client.downloads += 1
                client.download_kwargs.append(kw)
                client.before_download()
                if name not in client.objects:
                    raise NotFound('synthetic erased object')
                if kw.get('if_metageneration_match', client.metageneration) != client.metageneration:
                    raise PreconditionFailed('metadata changed')
                stored_generation, body = client.objects[name]
                assert stored_generation == kw['if_generation_match']
                client.after_download()
                return body

            def delete(self, **kw):
                assert kw['if_generation_match'] == client.objects[name][0]
                del client.objects[name]

        return Blob()


def item(**kwargs):
    return WorkItem(
        'synthetic-segment', 'synthetic-owner', 100.0, 'pending', 1.0, Priority.FRESH, privacy_generation=0, **kwargs
    )


def setup(level='enhanced'):
    client = ObjectClient()
    state = SimpleNamespace(context=ProtectionContext(level, 0), registered=[])
    store = ArtifactStore(
        client,
        bucket='synthetic-batch-bucket',
        namespace='batch_pipeline_test_artifacts',
        authorize=lambda i: state.context,
        key_for_owner=lambda uid: (b'a' if uid == 'synthetic-owner' else b'b') * 32,
        register_artifact=lambda *args, record_origin=None: state.registered.append(args),
    )
    return store, client, state


def test_recover_result_binds_generation_from_original_upload_metadata(monkeypatch):
    monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', 'batch_result_attach_retirement')
    store, client, _ = setup()
    reserved = {}
    bound = []

    def register(work, uri, kind, context, *, result_reservation_id):
        reserved[uri] = result_reservation_id

    def bind(work, uri, reservation_id):
        assert reserved[uri.split('#')[0]] == reservation_id
        bound.append((uri, reservation_id))

    def lost_upload_reply():
        raise TimeoutError('synthetic lost response after the object was stored')

    store.register_artifact = register
    store.bind_result_generation = bind
    client.after_upload = lost_upload_reply
    work, token, payload = item(), '1' * 32, {'words': []}
    with pytest.raises(TimeoutError, match='lost response'):
        store.persist_recovery_result(work, payload, token)
    assert bound == []
    name, metadata = next(iter(client.metadata.items()))
    uri = f'gs://{store.bucket_name}/{name}#1'
    assert store.recover_result(work, token) == (uri, payload)
    assert bound == [(uri, metadata[RESULT_RESERVATION_METADATA])]


def test_missing_audio_proof_is_generation_pinned_metadata_only():
    store, client, _ = setup()
    original = item()
    uri = store.stage_audio(original, b'synthetic audio')
    staged = replace(original, audio_uri=uri)
    assert store.missing_audio_evidence(staged, now=100) is None
    client.objects.clear()
    proof = store.missing_audio_evidence(staged, now=101)
    assert proof == {
        'status': 404,
        'generation': 1,
        'uri_sha256': __import__('hashlib').sha256(uri.encode()).hexdigest(),
        'verified_at': 101,
    }
    assert client.downloads == 0


@pytest.mark.parametrize('failure', [PermissionError, TimeoutError, ValueError])
def test_missing_audio_proof_never_treats_other_errors_as_absence(failure):
    store, client, _ = setup()
    original = item()
    uri = store.stage_audio(original, b'synthetic audio')
    client.blob = lambda *a, **kw: SimpleNamespace(reload=lambda **kwargs: (_ for _ in ()).throw(failure()))
    with pytest.raises(failure):
        store.missing_audio_evidence(replace(original, audio_uri=uri), now=100)
    assert client.downloads == 0


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_audio_and_results_are_encrypted_generation_pinned_and_round_trip(level):
    store, client, state = setup(level)
    original = item()
    audio_uri = store.stage_audio(original, b'RIFF synthetic cleartext audio')
    staged = replace(original, audio_uri=audio_uri)
    result_uri = store.persist_result(staged, {'words': [{'word': 'synthetic-private-text'}]})
    assert '#1' in audio_uri and '#2' in result_uri and audio_uri != result_uri
    assert store.fetch_audio(staged) == b'RIFF synthetic cleartext audio'
    assert store.load_result(staged, result_uri) == {'words': [{'word': 'synthetic-private-text'}]}
    assert all(
        b'cleartext' not in body and b'synthetic-private-text' not in body for _, body in client.objects.values()
    )
    assert all('synthetic-owner' not in name for name in client.objects)
    assert len(state.registered) == 2
    assert state.registered[0][2] == 'audio' and state.registered[1][2] == 'results'
    assert all('#' not in args[1] for args in state.registered)  # reserved, create-only random names


def test_owner_segment_capture_and_source_are_authenticated():
    store, client, state = setup()
    original = item()
    staged = replace(original, audio_uri=store.stage_audio(original, b'audio'))
    result = store.persist_result(staged, {'words': []})
    with pytest.raises(ValueError):
        store.fetch_audio(replace(staged, owner_id='other-owner'))
    with pytest.raises(ValueError):
        store.load_result(replace(staged, segment_id='other-segment'), result)
    with pytest.raises(InvalidTag):
        store.fetch_audio(replace(staged, capture_at=101.0))
    with pytest.raises(InvalidTag):
        store.load_result(replace(staged, audio_uri=staged.audio_uri + '0'), result)
    name = next(iter(client.objects))
    gen, encrypted = client.objects[name]
    client.objects[name] = (gen, encrypted[:-1] + bytes([encrypted[-1] ^ 1]))
    with pytest.raises(InvalidTag):
        store.fetch_audio(staged)


def test_privacy_generation_or_level_change_cannot_read_old_payload():
    store, client, state = setup()
    original = item()
    staged = replace(original, audio_uri=store.stage_audio(original, b'audio'))
    state.context = ProtectionContext('standard', 0)
    with pytest.raises(InvalidTag):
        store.fetch_audio(staged)
    state.context = ProtectionContext('enhanced', 1)
    with pytest.raises(PermissionError):
        store.fetch_audio(staged)
    with pytest.raises(PermissionError):
        store.stage_audio(replace(original, privacy_generation=None), b'audio')


@pytest.mark.parametrize('level', ['e2ee', 'unknown', '', None])
def test_unsupported_protection_never_silently_downgrades(level):
    with pytest.raises(ValueError):
        ProtectionContext(level, 0)


def test_deletion_during_upload_removes_exact_object_and_returns_no_reference():
    store, client, state = setup()
    client.after_upload = lambda: setattr(state, 'context', ProtectionContext('enhanced', 1))
    with pytest.raises(PermissionError):
        store.stage_audio(item(), b'audio')
    assert client.objects == {} and client.uploads == 1 and len(state.registered) == 1


def test_deletion_during_download_returns_no_plaintext():
    store, client, state = setup()
    original = item()
    staged = replace(original, audio_uri=store.stage_audio(original, b'audio'))
    client.after_download = lambda: setattr(state, 'context', ProtectionContext('enhanced', 1))
    with pytest.raises(PermissionError):
        store.fetch_audio(staged)


def test_registration_precedes_upload_and_revocation_after_registration_prevents_io():
    store, client, state = setup()

    def register(*args):
        assert client.uploads == 0
        state.context = ProtectionContext('enhanced', 1)

    store.register_artifact = register
    with pytest.raises(PermissionError):
        store.stage_audio(item(), b'audio')
    assert client.uploads == 0


def test_no_arbitrary_urls_unversioned_objects_or_unbounded_downloads():
    store, client, state = setup()
    original = item()
    staged = replace(original, audio_uri=store.stage_audio(original, b'audio'))
    for uri in [
        'https://example.com/audio',
        staged.audio_uri.split('#')[0],
        staged.audio_uri + '?x=1',
        staged.audio_uri.replace('synthetic-batch-bucket', 'foreign-bucket'),
    ]:
        with pytest.raises(ValueError):
            store.fetch_audio(replace(staged, audio_uri=uri))
    assert client.downloads == 0
    client.reported_size = RESULT_LIMIT * 100
    with pytest.raises(ValueError, match='bounded'):
        store.fetch_audio(staged)
    assert client.downloads == 0


def test_invalid_result_json_fails_before_storage():
    store, client, state = setup()
    with pytest.raises(ValueError):
        store.persist_result(item(), {'words': float('nan')})
    assert not client.objects and not state.registered


def test_stale_registration_never_starts_upload(monkeypatch):
    import utils.batch_pipeline.artifacts as module

    store, client, state = setup()
    values = iter([0, 31])
    monkeypatch.setattr(module.time, 'monotonic', lambda: next(values))
    with pytest.raises(TimeoutError, match='too old'):
        store.stage_audio(item(), b'audio')
    assert client.uploads == 0 and len(state.registered) == 1


def test_slow_upload_stops_new_chunks_before_deletion_outbox_can_drop_the_name(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(upload_policy.time, 'monotonic', lambda: clock[0])
    stream = upload_policy.UploadStream(b'synthetic audio')
    assert stream.read(4) == b'synt'
    clock[0] = upload_policy.UPLOAD_STREAM_SECONDS
    with pytest.raises(TimeoutError, match='upload deadline'):
        stream.read(4)
    assert upload_policy.UPLOAD_PENDING_SECONDS > (
        upload_policy.UPLOAD_STREAM_SECONDS
        + upload_policy.UPLOAD_RETRY_SECONDS
        + sum(upload_policy.UPLOAD_TIMEOUT)
        + 30
    )


def test_recovery_upload_lost_reply_reconciles_same_encrypted_generation():
    store, client, state = setup()
    original = item()
    staged = replace(original, audio_uri=store.stage_audio(original, b'synthetic audio'))
    token = 'a' * 32
    assert store.recover_result(staged, token) is None
    payload = {'words': [{'word': 'synthetic-private-text'}]}

    def lost_reply():
        raise TimeoutError('synthetic')

    client.after_upload = lost_reply
    with pytest.raises(TimeoutError):
        store.persist_recovery_result(staged, payload, token)
    uri, recovered = store.recover_result(staged, token)
    assert uri.endswith(f'/{token}.enc#2')
    assert recovered == payload
    assert client.uploads == 2  # one audio, one result; no reupload or new STT
    assert all(b'synthetic-private-text' not in body for _, body in client.objects.values())
    state.context = ProtectionContext('enhanced', 1)
    with pytest.raises(PermissionError):
        store.recover_result(staged, token)


@pytest.mark.parametrize('limit', ['bytes', 'objects', 'time'])
def test_invocation_read_budget_refuses_before_object_download(limit):

    store, client, _ = setup()
    original = item()
    staged = replace(original, audio_uri=store.stage_audio(original, b'audio'))
    budget = ArtifactReadBudget(time.monotonic() + 180, 1024, 2)
    if limit == 'bytes':
        budget.max_bytes = 1
    elif limit == 'objects':
        budget.max_objects = 0
    else:
        budget.deadline = time.monotonic() - 1
    with pytest.raises(ArtifactReadLimit):
        store.fetch_audio(staged, read_budget=budget)
    assert client.downloads == 0


def test_gcs_read_timeout_at_the_budget_deadline_is_a_typed_read_limit():
    store, client, _ = setup()
    original = item()
    staged = replace(original, audio_uri=store.stage_audio(original, b'audio'))
    budget = ArtifactReadBudget(time.monotonic() + 0.02, 1024, 2)

    def timeout_after_deadline():
        time.sleep(0.03)
        raise ReadTimeout('synthetic GCS read timeout')

    client.before_download = timeout_after_deadline
    with pytest.raises(ArtifactReadLimit, match='deadline'):
        store.fetch_audio(staged, read_budget=budget)


def test_result_and_audio_share_one_download_budget():

    store, client, _ = setup()
    original = item()
    staged = replace(original, audio_uri=store.stage_audio(original, b'audio'))
    uri = store.persist_result(staged, {'words': []})
    budget = ArtifactReadBudget(time.monotonic() + 180, 1024, 1)
    assert store.load_result(staged, uri, read_budget=budget) == {'words': []}
    assert budget.received_bytes == budget.downloaded_bytes > 0
    with pytest.raises(ArtifactReadLimit):
        store.fetch_audio(staged, read_budget=budget)
    assert budget.objects == client.downloads == 1


@pytest.mark.parametrize('max_objects', [1, 2])
def test_manifest_source_reads_share_the_staging_budget(max_objects):

    store, client, state = setup()
    original = item(conversation_id='synthetic-conversation')
    pcm = b'\x01\0' * 16000
    path = 'chunks/synthetic-owner/synthetic-conversation/source.batch'
    client.objects[path] = (7, pcm)
    manifest = (
        MAGIC
        + json.dumps(
            {
                'owner_id': original.owner_id,
                'conversation_id': original.conversation_id,
                'capture_at': original.capture_at,
                'context': {},
                'references': [
                    {
                        'bucket': 'omi-private-cloud-sync',
                        'path': path,
                        'generation': 7,
                        'pcm_sha256': hashlib.sha256(pcm).hexdigest(),
                        'start_frame': 0,
                        'offset_frame': 0,
                        'frames': 16000,
                    }
                ],
            }
        ).encode()
    )
    staged = replace(original, audio_uri=store.stage_audio(original, manifest))
    checks = []

    def authorize_read(item, *, read_budget):
        checks.append(read_budget)
        return state.context

    store.authorize_read = authorize_read
    budget = ArtifactReadBudget(time.monotonic() + 180, 1024 * 1024, max_objects)
    if max_objects == 1:
        with pytest.raises(ArtifactReadLimit):
            store.fetch_audio(staged, read_budget=budget)
    else:
        assert store.fetch_audio(staged, read_budget=budget)
    assert client.downloads == budget.objects == max_objects
    manifest_size = sum(len(body) for _, body in client.objects.values()) - len(pcm)
    assert budget.received_bytes == budget.downloaded_bytes == manifest_size + (len(pcm) if max_objects == 2 else 0)
    assert checks == [budget] * (3 if max_objects == 2 else 2)


@pytest.mark.parametrize('mode', ['on', 'off', 'metadata_race'])
def test_recovery_metadata_reuse_keeps_generation_and_authorization(monkeypatch, mode):
    store, client, state = setup()
    original = item()
    token = 'a' * 32
    uri = store.persist_recovery_result(original, {'words': []}, token)
    if mode == 'off':
        monkeypatch.setenv('BATCH_ARTIFACT_METADATA_REUSE_ENABLED', 'false')
    if mode == 'metadata_race':
        client.before_download = lambda: setattr(client, 'metageneration', 2)
    assert store.recover_result(original, token) == (uri, {'words': []})
    assert len(client.reloads) == {'on': 1, 'off': 3, 'metadata_race': 2}[mode]
    assert client.downloads == (3 if mode == 'metadata_race' else 2)
    client.after_download = lambda: setattr(state, 'context', ProtectionContext('enhanced', 1))
    with pytest.raises(PermissionError):
        store.recover_result(original, token)


@pytest.mark.parametrize('mode', ['on', 'off', 'metadata_race', 'erase', 'revoke', 'oversize'])
def test_staging_recovery_second_read_preserves_bounds_live_access_and_rollback(monkeypatch, mode):
    store, client, state = setup()
    original = item()
    token = 'b' * 32
    payload = {'words': []}
    uri = store.persist_recovery_result(original, payload, token)
    monkeypatch.delenv('BATCH_ARTIFACT_METADATA_REUSE_ENABLED', raising=False)
    monkeypatch.setenv('BATCH_STAGING_RECOVERY_METADATA_REUSE_ENABLED', 'false' if mode == 'off' else 'true')
    checks = []

    def authorize(item):
        checks.append(item)
        if mode == 'revoke' and len(checks) == 4:
            raise PermissionError('synthetic live privacy revocation')
        return state.context

    def after_download():
        if client.downloads == 1 and mode == 'metadata_race':
            client.metageneration = 2
            client.reported_size = len(next(iter(client.objects.values()))[1])
        if client.downloads == 1 and mode == 'erase':
            client.objects.clear()

    store.authorize = authorize
    client.after_download = after_download
    if mode == 'oversize':
        client.reported_size = RESULT_LIMIT * 2
    change = 'staging_recovery_metadata'
    counters = (
        gcs_read_reuse.REPLACEMENT_CALLS.labels(change, 'metadata')._value,
        gcs_read_reuse.REPLACEMENT_CALLS.labels(change, 'payload')._value,
        gcs_read_reuse.WAVE1_EVENTS.labels(change, 'retry')._value,
        gcs_read_reuse.WAVE1_EVENTS.labels(change, 'fallback')._value,
    )
    before = [counter.get() for counter in counters]
    if mode in {'erase', 'revoke', 'oversize'}:
        expected = {'erase': NotFound, 'revoke': PermissionError, 'oversize': ValueError}[mode]
        with pytest.raises(expected):
            store.recover_result(original, token)
        assert client.downloads == {'erase': 2, 'revoke': 1, 'oversize': 0}[mode]
    else:
        assert store.recover_result(original, token) == (uri, payload)
        assert len(client.reloads) == (1 if mode == 'on' else 2)
        assert len(checks) == 5
        assert [kw.get('if_metageneration_match') for kw in client.download_kwargs] == {
            'on': [1, 1],
            'off': [1, None],
            'metadata_race': [1, 1, None],
        }[mode]
    assert all(kw['if_generation_match'] == 1 and kw['retry'] is None for kw in client.download_kwargs)
    assert [counter.get() - start for counter, start in zip(counters, before)] == (
        [1, 1, 1, 1] if mode == 'metadata_race' else [0, 0, 0, 0]
    )


@pytest.fixture
def verified_upload(monkeypatch):
    monkeypatch.delenv('BATCH_STAGING_VERIFIED_SIZE_REUSE_ENABLED', raising=False)
    monkeypatch.setattr(artifacts, '_upload_sizes', artifacts.TTLCache(maxsize=8, ttl=600))
    store, client, state = setup()

    def metadata(blob, size):
        blob.size = size
        blob.metageneration = client.metageneration

    client.upload_metadata = metadata
    return store, client, state


@pytest.mark.parametrize('kind', ['audio', 'results', 'plan'])
@pytest.mark.parametrize('disabled', [False, True])
def test_verified_size_is_only_a_metadata_shortcut(verified_upload, monkeypatch, kind, disabled):
    store, client, state = verified_upload
    original = item()
    if kind == 'results':
        uri = store.persist_result(original, {'ok': True})
    elif kind == 'plan':
        uri = store.stage_record_plan(original, {'ok': True})
    else:
        uri = store.stage_audio(original, b'audio')
    if disabled:
        monkeypatch.setenv('BATCH_STAGING_VERIFIED_SIZE_REUSE_ENABLED', 'false')
    checks = []

    def authorize(item):
        checks.append(item)
        return state.context

    # A second ArtifactStore may read the object on this process. Only the
    # size and versions survive. Both authorization checks still run.
    reader = ArtifactStore(
        client,
        bucket=store.bucket_name,
        namespace=store.namespace,
        authorize=authorize,
        key_for_owner=store.key_for_owner,
        register_artifact=store.register_artifact,
    )
    avoided = gcs_read_reuse.CALLS_AVOIDED.labels('staging_upload_size', 'metadata')._value
    before = avoided.get()
    if kind == 'results':
        assert reader.load_result(original, uri) == {'ok': True}
    elif kind == 'plan':
        assert reader.load_record_plan(original, uri) == {'ok': True}
    else:
        assert reader.fetch_audio(replace(original, audio_uri=uri)) == b'audio'
    assert len(checks) == 2 and client.downloads == 1
    assert len(client.reloads) == int(disabled)
    assert avoided.get() - before == int(not disabled)
    assert client.download_kwargs[0]['if_generation_match'] == 1
    assert client.download_kwargs[0].get('if_metageneration_match') == (None if disabled else 1)


@pytest.mark.parametrize('mode', ['missing', 'wrong_size', 'invalid_meta', 'disabled_at_upload', 'restart', 'expired'])
def test_unverified_or_lost_upload_observation_reloads(verified_upload, monkeypatch, mode):
    store, client, _ = verified_upload
    ticks = [0]
    monkeypatch.setattr(artifacts, '_upload_sizes', artifacts.TTLCache(maxsize=8, ttl=600, timer=lambda: ticks[0]))
    if mode in {'missing', 'wrong_size', 'invalid_meta'}:

        def metadata(blob, size):
            blob.size = {'missing': None, 'wrong_size': size - 1, 'invalid_meta': size}[mode]
            blob.metageneration = True if mode == 'invalid_meta' else 1

        client.upload_metadata = metadata
    if mode == 'disabled_at_upload':
        monkeypatch.setenv('BATCH_STAGING_VERIFIED_SIZE_REUSE_ENABLED', '0')
    original = item()
    staged = replace(original, audio_uri=store.stage_audio(original, b'synthetic'))
    monkeypatch.delenv('BATCH_STAGING_VERIFIED_SIZE_REUSE_ENABLED', raising=False)
    if mode == 'restart':
        artifacts._upload_sizes.clear()
    if mode == 'expired':
        ticks[0] = 601
    assert store.fetch_audio(staged) == b'synthetic'
    assert len(client.reloads) == 1 and client.downloads == 1
    assert 'if_metageneration_match' not in client.download_kwargs[0]


def test_stale_upload_falls_back_once_and_discards_proof(verified_upload):
    store, client, _ = verified_upload
    original = item()
    staged = replace(original, audio_uri=store.stage_audio(original, b'audio'))
    client.metageneration = 2
    assert store.fetch_audio(staged) == b'audio'
    assert store.fetch_audio(staged) == b'audio'
    assert len(client.reloads) == 2
    assert [d.get('if_metageneration_match') for d in client.download_kwargs] == [1, None, None]
    assert all(d['if_generation_match'] == 1 and d['retry'] is None for d in client.download_kwargs)


@pytest.mark.parametrize(
    'mode', ['budget', 'objects', 'deadline', 'erased', 'revoked', 'changed', 'corrupt', 'foreign', 'owner', 'aad']
)
def test_verified_upload_cannot_bypass_bounds_or_custody(verified_upload, mode):
    store, client, state = verified_upload
    original = item()
    staged = replace(original, audio_uri=store.stage_audio(original, b'audio'))
    name, (generation, body) = next(iter(client.objects.items()))
    budget = ArtifactReadBudget(time.monotonic() + 30, len(body), 1)
    if mode == 'budget':
        budget.max_bytes -= 1
    elif mode == 'objects':
        budget.max_objects = 0
    elif mode == 'deadline':
        budget.deadline = time.monotonic() - 1
    elif mode == 'erased':
        client.objects.clear()
    elif mode == 'revoked':
        state.context = ProtectionContext('enhanced', 1)
    elif mode == 'changed':
        client.after_download = lambda: setattr(state, 'context', ProtectionContext('standard', 0))
    elif mode == 'corrupt':
        client.objects[name] = generation, body[:-1] + bytes([body[-1] ^ 1])
    elif mode == 'foreign':
        staged = replace(staged, segment_id='another-segment')
    elif mode == 'owner':
        staged = replace(staged, owner_id='another-owner')
    elif mode == 'aad':
        staged = replace(staged, capture_at=101)
    expected = {
        'budget': ArtifactReadLimit,
        'objects': ArtifactReadLimit,
        'deadline': ArtifactReadLimit,
        'erased': NotFound,
        'revoked': PermissionError,
        'changed': PermissionError,
        'corrupt': InvalidTag,
        'foreign': ValueError,
        'owner': ValueError,
        'aad': InvalidTag,
    }
    with pytest.raises(expected[mode]):
        store.fetch_audio(staged, read_budget=budget)
    assert not client.reloads
    assert client.downloads == int(mode in {'erased', 'changed', 'corrupt', 'aad'})
    if client.downloads:
        assert budget.downloaded_bytes == len(body) and budget.objects == 1


def test_replacement_generation_cannot_spend_an_older_upload_size(verified_upload):
    store, client, _ = verified_upload
    original = item()
    uri = store.stage_audio(original, b'audio')
    name, (_, body) = next(iter(client.objects.items()))
    client.objects[name] = 2, body + b'changed'
    budget = ArtifactReadBudget(time.monotonic() + 30, len(body), 1)
    with pytest.raises(ArtifactReadLimit):
        store.fetch_audio(replace(original, audio_uri=uri.replace('#1', '#2')), read_budget=budget)
    assert len(client.reloads) == 1 and client.downloads == 0
    assert client.reloads[0]['if_generation_match'] == 2


def test_stale_size_retry_cannot_overdraw_existing_budget(verified_upload):
    store, client, _ = verified_upload
    original = item()
    staged = replace(original, audio_uri=store.stage_audio(original, b'audio'))
    _, body = next(iter(client.objects.values()))
    client.metageneration = 2
    budget = ArtifactReadBudget(time.monotonic() + 30, len(body), 1)
    with pytest.raises(ArtifactReadLimit, match='byte limit'):
        store.fetch_audio(staged, read_budget=budget)
    assert len(client.reloads) == client.downloads == 1
    assert budget.downloaded_bytes == len(body) and budget.received_bytes == 0
    assert 0 < client.download_kwargs[0]['timeout'] <= 30


def test_changed_protection_context_cannot_reuse_upload_observation(verified_upload):
    store, client, state = verified_upload
    original = item()
    staged = replace(original, audio_uri=store.stage_audio(original, b'audio'))
    state.context = ProtectionContext('standard', 0)
    with pytest.raises(InvalidTag):
        store.fetch_audio(staged)
    assert len(client.reloads) == 1 and client.downloads == 1


def test_disabled_unattached_upload_and_authenticated_recovery(monkeypatch):
    from prometheus_client import REGISTRY

    def candidates(stage):
        value = REGISTRY.get_sample_value('omi_batch_pipeline_result_reservation_candidates_total', {'stage': stage})
        assert value is not None
        return value

    monkeypatch.setattr(artifacts, 'result_attach_retirement_enabled', lambda: False)
    store, client, state = setup()
    store.bind_result_generation = lambda *args: pytest.fail('disabled bind')
    work, token, payload = item(), '2' * 32, {'words': []}
    upload = candidates('upload')
    recover = candidates('recover')
    store.stage_audio(work, b'audio')
    store.persist_result(work, payload)
    uri = store.persist_recovery_result(work, payload, token)
    assert len(state.registered) == 3
    assert candidates('upload') == upload + 2
    assert store.recover_result(work, '3' * 32) is None
    assert store.recover_result(work, token) == (uri, payload)
    assert client.downloads == 2
    assert candidates('recover') == recover + 1
    monkeypatch.setattr(artifacts, 'result_attach_retirement_enabled', lambda: True)
    # Enabled recovery of legacy metadata has neither a bind nor a disabled candidate.
    assert store.recover_result(work, token) == (uri, payload)
    assert candidates('recover') == recover + 1


@pytest.mark.parametrize('revoke', ['register', 'before', 'during'])
def test_handback_manifest_rechecks_generation_around_upload(revoke):
    store, client, state = setup()

    def register(work, uri, kind, context, **kwargs):
        assert context is None
        if revoke == 'register':
            raise PermissionError('privacy revoked')
        registered = state.context
        if revoke == 'before':
            state.context = ProtectionContext('enhanced', 1)
        return registered

    store.register_artifact = register
    client.after_upload = lambda: setattr(state, 'context', ProtectionContext('enhanced', 1))
    with pytest.raises(PermissionError):
        store.stage_audio(item(), b'manifest', record_origin=True, handback=True)
    assert not client.objects
    assert client.uploads == int(revoke == 'during')

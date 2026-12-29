"""The shared GCS client's pool matches executor concurrency; the drain cap is bounded."""

import inspect
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import storage
from requests import Response

from utils.other import local_storage
from utils.other import private_sync_get_metrics as usage


@pytest.mark.parametrize('raw,expected', [(None, 128), ('64', 64), ('3', 10), ('9999', 512), ('bad', 128)])
def test_pool_size_setting_is_bounded(monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv('GCS_HTTP_POOL_MAXSIZE', raising=False)
    else:
        monkeypatch.setenv('GCS_HTTP_POOL_MAXSIZE', raw)
    assert local_storage.gcs_http_pool_maxsize() == expected


def test_client_session_uses_the_sized_https_adapter(monkeypatch):
    monkeypatch.setenv('GCS_HTTP_POOL_MAXSIZE', '96')
    client = local_storage._size_http_pool(storage.Client(project='synthetic', credentials=AnonymousCredentials()))
    adapter = client._http.get_adapter('https://storage.googleapis.com/')
    assert adapter._pool_maxsize == 96


def test_pool_sizing_failure_keeps_the_client(caplog):
    class Broken:
        @property
        def _http(self):
            raise RuntimeError('synthetic')

    client = Broken()
    assert local_storage._size_http_pool(client) is client
    assert 'event=gcs_http_pool outcome=default exception_type=RuntimeError' in caplog.text


def test_a_non_default_adapter_is_kept():
    import requests.adapters

    class MutualTls(requests.adapters.HTTPAdapter):
        pass

    client = storage.Client(project='synthetic', credentials=AnonymousCredentials())
    keep = MutualTls()
    client._http.mount('https://', keep)
    local_storage._size_http_pool(client)
    assert client._http.get_adapter('https://storage.googleapis.com/') is keep


@pytest.fixture
def private_sync_readers():
    from utils.other import storage as storage_helpers
    from utils.other.audio_chunks import AudioChunkReadSession

    return storage_helpers, AudioChunkReadSession('synthetic', 'conversation')


def test_private_sync_gets_count_prepared_sdk_requests_and_restore_reader(monkeypatch, private_sync_readers):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from urllib.parse import parse_qs, urlsplit

    from requests import Response

    from utils.other import private_sync_get_metrics as usage

    storage_helpers, speaker_session = private_sync_readers
    client = storage.Client(project='synthetic', credentials=AnonymousCredentials())
    bucket = client.bucket('private-synthetic')
    counter = Mock()
    monkeypatch.setattr(usage, 'OBJECT_GETS', counter)
    monkeypatch.setenv('BUCKET_PRIVATE_CLOUD_SYNC', bucket.name)

    def respond(request, **kwargs):
        response = Response()
        response.request = request
        response.status_code = 200
        response._content_consumed = True
        if 'alt=media' in request.url:
            query = parse_qs(urlsplit(request.url).query)
            assert query['ifGenerationMatch'] == ['3']
            if 'audio-outbox' in request.url:
                assert query['ifMetagenerationMatch'] == ['2']
            assert 'generation' not in query
            response.raw = SimpleNamespace(headers={})
            response._content = b'payload'
            response.headers['Content-Length'] = '7'
        else:
            response._content = b'{"generation":"3","metageneration":"2","size":"7"}'
        return response

    monkeypatch.setattr(client._http, 'send', Mock(side_effect=respond))
    local_storage._configure_storage_transport(client)
    blob = bucket.blob('audio-outbox/synthetic/frame')
    with usage.object_get_reader(usage.Reader.PLAYBACK_INVENTORY):
        blob.reload(retry=None)
        newest = bucket.blob(blob.name)
        assert newest.download_as_bytes(if_generation_match=3, if_metageneration_match=2, retry=None) == b'payload'
        with pytest.raises(RuntimeError):
            with usage.object_get_reader(usage.Reader.BATCH_SOURCE):
                raise RuntimeError('synthetic')
        blob.reload(retry=None)
    list(bucket.list_blobs(retry=None))
    client.bucket('other-bucket').blob(blob.name).reload(retry=None)
    blob.reload(retry=None)
    playback_blob = bucket.blob('playback/synthetic/conversation/artifact.mp3')
    monkeypatch.setattr(storage_helpers, '_playback_artifact_blob', lambda *_: playback_blob)
    monkeypatch.setattr(storage_helpers, '_get_signed_url', lambda *_: 'https://example.invalid/playback')
    assert storage_helpers.get_playback_artifact_signed_url('synthetic', 'conversation', 'artifact')
    chunk_path = 'audio-chunks/synthetic/capture.pcm'
    speaker_session._chunks = [{'path': chunk_path, 'generation': 3, 'size': 7}]
    monkeypatch.setattr(storage_helpers, 'get_private_cloud_sync_bucket', lambda: bucket)

    def decode_downloaded(selected, path, *_args, **_kwargs):
        return selected.blob(path).download_as_bytes()

    monkeypatch.setattr(storage_helpers, 'download_and_decode_chunk_blob', decode_downloaded)
    assert speaker_session.fetch(chunk_path) == b'payload'
    assert [call.args for call in counter.labels.call_args_list] == [
        ('playback_inventory', 'metadata'),
        ('playback_inventory', 'payload'),
        ('playback_inventory', 'metadata'),
        ('other', 'metadata'),
        ('playback_media', 'metadata'),
        ('speaker_evidence', 'payload'),
    ]


def test_private_sync_counter_failure_does_not_mask_storage_result(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from utils.other import private_sync_get_metrics as usage

    result = object()
    send = Mock(return_value=result)
    session = SimpleNamespace(send=send)
    request = SimpleNamespace(
        method='GET', url='https://storage.googleapis.com/download/storage/v1/b/private-synthetic/o/obj?alt=media'
    )
    monkeypatch.setattr(usage, 'OBJECT_GETS', Mock(labels=Mock(side_effect=RuntimeError('synthetic'))))
    usage.instrument_storage_session(session, 'private-synthetic')
    assert session.send(request, timeout=3) is result
    send.assert_called_once_with(request, timeout=3)


def test_private_sync_calls_count_gets_and_lists_by_first_party_caller(monkeypatch):
    calls = Mock()
    monkeypatch.setattr(usage, 'CALLS', calls)
    monkeypatch.setattr(usage, 'OBJECT_GETS', Mock())
    monkeypatch.setattr(usage, '_callers', set())
    session = SimpleNamespace(send=Mock(return_value='ok'))
    usage.instrument_storage_session(session, 'private-synthetic')
    base = 'https://storage.googleapis.com'

    def read_inventory():
        with usage.object_get_reader(usage.Reader.PLAYBACK_INVENTORY):
            session.send(
                SimpleNamespace(method='GET', url=f'{base}/storage/v1/b/private-synthetic/o?prefix=raw-live/u/c/')
            )
            session.send(
                SimpleNamespace(method='GET', url=f'{base}/download/storage/v1/b/private-synthetic/o/obj?alt=media')
            )
            session.send(SimpleNamespace(method='GET', url=f'{base}/storage/v1/b/other-bucket/o?prefix=x'))
            session.send(SimpleNamespace(method='POST', url=f'{base}/upload/storage/v1/b/private-synthetic/o'))

    read_inventory()
    caller = f'{__name__}:read_inventory'
    assert [c.args for c in calls.labels.call_args_list] == [
        ('playback_inventory', caller, 'list', 'none'),
        ('playback_inventory', caller, 'payload', 'none'),
    ]


def _gcs_response(request, status=200, headers=None, body=b''):
    response = Response()
    response.request = request
    response.status_code = status
    response.headers.update(headers or {})
    response._content = body
    return response


def test_private_sync_calls_label_the_object_storage_class(monkeypatch):
    calls = Mock()
    monkeypatch.setattr(usage, 'CALLS', calls)
    monkeypatch.setattr(usage, 'OBJECT_GETS', Mock())
    monkeypatch.setattr(usage, '_callers', set())
    base = 'https://storage.googleapis.com/'
    media = base + 'download/storage/v1/b/private-synthetic/o/chunk?alt=media'
    metadata = base + 'storage/v1/b/private-synthetic/o/chunk'
    listing = base + 'storage/v1/b/private-synthetic/o?prefix=chunks/'
    replies = {
        # A LIST op is billed by the bucket, whatever classes its items have.
        listing: dict(body=b'{"items": [{"name": "chunk", "storageClass": "COLDLINE"}]}'),
        media: dict(headers={'x-goog-storage-class': 'COLDLINE'}, body=b'pcm'),
        metadata: dict(body=b'{"name": "chunk", "storageClass": "STANDARD", "metadata": {"span": "1"}}'),
    }
    session = SimpleNamespace(
        send=Mock(side_effect=lambda request, **kw: _gcs_response(request, **replies[request.url]))
    )
    usage.instrument_storage_session(session, 'private-synthetic')

    def read_old_batch_chunk():
        for url in (listing, media, metadata):
            session.send(SimpleNamespace(method='GET', url=url))
        # A streamed metadata body is never read by the metric.
        streamed = session.send(SimpleNamespace(method='GET', url=metadata), stream=True)
        assert streamed.status_code == 200
        replies[media] = dict(headers={'x-goog-storage-class': 'MYSTERY'})
        session.send(SimpleNamespace(method='GET', url=media))
        replies[media] = dict(status=404, headers={'x-goog-storage-class': 'COLDLINE'})
        session.send(SimpleNamespace(method='GET', url=media))

    read_old_batch_chunk()
    caller = f'{__name__}:read_old_batch_chunk'
    assert [c.args for c in calls.labels.call_args_list] == [
        ('other', caller, 'list', 'none'),
        ('other', caller, 'payload', 'coldline'),
        ('other', caller, 'metadata', 'standard'),
        ('other', caller, 'metadata', 'none'),
        ('other', caller, 'payload', 'other'),
        ('other', caller, 'payload', 'none'),
    ]


def test_private_sync_call_is_counted_when_the_transport_raises(monkeypatch):
    calls = Mock()
    monkeypatch.setattr(usage, 'CALLS', calls)
    monkeypatch.setattr(usage, 'OBJECT_GETS', Mock())
    monkeypatch.setattr(usage, '_callers', set())
    session = SimpleNamespace(send=Mock(side_effect=ConnectionError('reset')))
    usage.instrument_storage_session(session, 'private-synthetic')
    request = SimpleNamespace(
        method='GET', url='https://storage.googleapis.com/download/storage/v1/b/private-synthetic/o/x?alt=media'
    )
    with pytest.raises(ConnectionError):
        session.send(request)
    assert calls.labels.call_args.args[2:] == ('payload', 'none')


def test_private_sync_caller_label_is_bounded(monkeypatch):
    monkeypatch.setattr(usage, '_callers', {f'c{i}' for i in range(usage._MAX_CALLERS)})
    assert usage._first_party_caller(inspect.currentframe()) == 'overflow'
    monkeypatch.setattr(usage, '_callers', set())
    assert usage._first_party_caller(inspect.currentframe()) == f'{__name__}:test_private_sync_caller_label_is_bounded'


def test_private_sync_caller_skips_sdk_frames_through_a_real_client(monkeypatch):
    from utils.other import storage as storage_helpers

    calls = Mock()
    monkeypatch.setattr(usage, 'CALLS', calls)
    monkeypatch.setattr(usage, '_callers', set())
    client = storage.Client(project='synthetic', credentials=AnonymousCredentials())
    bucket = client.bucket('private-synthetic')

    def respond(request, **kwargs):
        response = Response()
        response.request = request
        response.status_code = 200
        response._content = b'{"items": []}'
        return response

    monkeypatch.setattr(client._http, 'send', Mock(side_effect=respond))
    monkeypatch.setenv('BUCKET_PRIVATE_CLOUD_SYNC', bucket.name)
    monkeypatch.delenv('BUCKET_AUDIO_DERIVED', raising=False)
    monkeypatch.setattr(storage_helpers, 'private_cloud_sync_bucket', bucket.name)
    local_storage._configure_storage_transport(client)

    def list_for_playback():
        return storage_helpers.list_audio_chunks('u', 'c', client=client, include_archive=False)

    assert list_for_playback() == []
    calls.labels.assert_called_once_with('playback_inventory', f'{__name__}:list_for_playback', 'list', 'none')


def test_private_sync_caller_skips_shared_batch_readers(monkeypatch):
    root = usage._BACKEND_ROOT
    namespace = {'inspect': inspect}

    def plumbing(module, name, body):
        code = compile(body, root + module.replace('.', '/') + '.py', 'exec')
        scope = {'__name__': module, **namespace}
        exec(code, scope)  # noqa: S102 - builds frames that look like the shared batch readers
        namespace[name] = scope[name]

    # The GCS request happens inside the timing wrapper, called from the shared reader.
    plumbing('utils.batch_pipeline.leaf_timings', 'call', 'def call(walk):\n    return walk(inspect.currentframe())\n')
    plumbing(
        'utils.batch_pipeline.source_audio', 'read_reference', 'def read_reference(walk):\n    return call(walk)\n'
    )
    # Framed raw-live reads fetch custody manifests inside the shared frame table.
    plumbing(
        'utils.other.audio_frame_table', '_manifest', 'def _manifest(walk):\n    return walk(inspect.currentframe())\n'
    )

    def playback_workload():
        return namespace['_manifest'](usage._first_party_caller)

    def record_language_workload():
        return namespace['read_reference'](usage._first_party_caller)

    monkeypatch.setattr(usage, '_callers', set())
    assert record_language_workload() == f'{__name__}:record_language_workload'
    assert playback_workload() == f'{__name__}:playback_workload'
    monkeypatch.setattr(usage, '_PLUMBING_MODULES', frozenset({usage.__name__}))
    assert record_language_workload() == 'utils.batch_pipeline.leaf_timings:call'


def test_retained_reads_report_the_consumer_not_the_shared_generator(monkeypatch):
    scope = {'__name__': 'utils.batch_pipeline.live', 'inspect': inspect}
    code = compile(
        'def retained_record_units(walk):\n    yield walk(inspect.currentframe())\n',
        usage._BACKEND_ROOT + 'utils/batch_pipeline/live.py',
        'exec',
    )
    exec(code, scope)  # noqa: S102 - synthetic first-party generator frame
    monkeypatch.setattr(usage, '_callers', set())

    def next_admission_unit():
        return next(scope['retained_record_units'](usage._first_party_caller))

    assert next_admission_unit() == f'{__name__}:next_admission_unit'


@pytest.mark.parametrize(
    'module,purpose',
    [
        ('utils.sync.playback', 'playback'),
        ('utils.batch_pipeline.live', 'admission'),
        ('utils.batch_pipeline.record_retry_audio', 'retry'),
        ('utils.batch_pipeline.record_orphan_repair', 'repair'),
        ('utils.batch_pipeline.no_speech', 'close'),
        ('utils.batch_pipeline.recording_coverage', 'late_upload'),
        ('utils.batch_pipeline.record_retained_ack', 'ack'),
        ('utils.conversations.merge_conversations', 'merge'),
        ('unclassified', 'other'),
    ],
)
def test_regional_metadata_attempts_have_fixed_purposes(monkeypatch, module, purpose):
    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', 'regional')
    session = SimpleNamespace(send=Mock(return_value='ok'))
    usage.instrument_storage_session(session, 'private-synthetic')
    calls = Mock()
    monkeypatch.setattr(usage, 'REGIONAL_METADATA', calls)
    code = SimpleNamespace(co_name='read')
    frame = SimpleNamespace(f_globals={'__name__': module}, f_code=code, f_back=None)
    monkeypatch.setattr(usage, 'inspect', SimpleNamespace(currentframe=lambda: frame))
    base = 'https://storage.googleapis.com/storage/v1/b/'
    for suffix in (
        'regional/o?prefix=x',
        'regional/o/a%2Fb?alt=media',
        'elsewhere/o/a',
        'regional/o/a%2Fb?generation=1',
    ):
        assert session.send(SimpleNamespace(method='GET', url=base + suffix)) == 'ok'
    calls.labels.assert_called_once_with(purpose)
    calls.labels.return_value.inc.assert_called_once_with()


@pytest.mark.parametrize(
    'consumer,purpose',
    [
        ('utils.batch_pipeline.live', 'admission'),
        ('utils.batch_pipeline.record_seal_repair', 'repair'),
        ('utils.batch_pipeline.record_lease_append', 'repair'),
    ],
)
def test_regional_purpose_names_the_consumer_of_the_retained_walker(consumer, purpose):
    def frame(module, name, back=None):
        return SimpleNamespace(f_globals={'__name__': module}, f_code=SimpleNamespace(co_name=name), f_back=back)

    walker = frame('utils.batch_pipeline.live', 'retained_record_units', frame(consumer, 'read'))
    assert usage._regional_purpose(walker) == purpose

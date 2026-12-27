"""Synthetic SDK and playback coverage for operation-scoped GCS discovery and reads."""

from datetime import datetime
import json
from pathlib import Path
import re
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

from google.api_core.exceptions import NotFound, PreconditionFailed
from google.api_core.retry import Retry
from google.auth.credentials import AnonymousCredentials
from google.cloud import storage as gcs
import pytest
from requests import Response
import yaml

from scripts.check_prometheus_gmp_keep import effective_rules
from utils.other import gcs_read_reuse as reuse
from utils.other import raw_audio_read, storage
from utils.other.playback_identity import PlaybackSourceChanged, source_fingerprint
from utils.other.private_sync_get_metrics import GCS_READ_HTTP, instrument_storage_session
from utils.sync import playback

OWNER, CONVERSATION = 'synthetic-owner', 'synthetic-conversation'
PREFIX = f'chunks/{OWNER}/{CONVERSATION}/'
PRIVATE, DERIVED = 'synthetic-private', 'synthetic-derived'
LIST_SWITCH = 'PLAYBACK_GCS_LIST_REUSE_ENABLED'
DERIVED_SWITCH = 'PLAYBACK_GCS_DERIVED_LIST_SKIP_ENABLED'
METADATA_SWITCH = 'PRIVATE_SYNC_VERIFIED_METADATA_REUSE_ENABLED'


class Bucket:
    def __init__(self, name):
        self.name = name
        self.objects = {}
        self.lists = []
        self.reloads = []
        self.gets = []

    def add(self, timestamp, *, generation=3, metadata=None):
        path = f'{PREFIX}{timestamp:.3f}.bin'
        self.objects[path] = SimpleNamespace(
            bucket=self, name=path, size=4, generation=generation, metageneration=2, metadata=metadata or {}
        )
        return path

    def list_blobs(self, *, prefix, **kwargs):
        self.lists.append((prefix, kwargs))
        return [blob for path, blob in self.objects.items() if path.startswith(prefix)]

    def blob(self, path):
        bucket = self

        class Blob:
            def reload(self, **kwargs):
                bucket.reloads.append(kwargs)
                self.metadata = bucket.objects[path].metadata

            def download_as_bytes(self, **kwargs):
                bucket.gets.append(kwargs)
                if path not in bucket.objects:
                    raise NotFound('synthetic missing object')
                current = bucket.objects[path]
                if (
                    kwargs.get('if_generation_match', current.generation) != current.generation
                    or kwargs.get('if_metageneration_match', current.metageneration) != current.metageneration
                ):
                    raise PreconditionFailed('synthetic version changed')
                return b'\0' * 4

        return Blob()


@pytest.fixture
def buckets(monkeypatch):
    private, derived = Bucket(PRIVATE), Bucket(DERIVED)
    client = SimpleNamespace(bucket={PRIVATE: private, DERIVED: derived}.__getitem__)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', PRIVATE)
    monkeypatch.setattr(storage.audio_archive, 'admitted', lambda *_: False)
    monkeypatch.setenv('BUCKET_AUDIO_DERIVED', DERIVED)
    for key in (LIST_SWITCH, DERIVED_SWITCH, METADATA_SWITCH):
        monkeypatch.delenv(key, raising=False)
    # These tests cover derived discovery, which is now the rollback mode (SCA-6215).
    monkeypatch.setenv('AUDIO_DERIVED_CHUNKS_SKIP_ENABLED', 'false')
    return private, derived


@pytest.mark.parametrize('disable', [False, True])
def test_completed_discovery_is_local_and_exact(buckets, monkeypatch, disable):
    private, derived = buckets
    private.add(1.0)
    if disable:
        monkeypatch.setenv(LIST_SWITCH, 'false')
    memo = reuse.ReadMemo()
    count = reuse.CALLS_AVOIDED.labels('playback_list', 'list')._value
    before = count.get()
    args = {'raw_memo': memo, 'max_count': 20}
    first = storage.list_audio_chunks(OWNER, CONVERSATION, **args)
    first[0]['timestamp'] = -1  # No parsed result is shared with the caller.
    assert storage.list_audio_chunks(OWNER, CONVERSATION, **args)[0]['timestamp'] == 1.0
    assert (len(private.lists), len(derived.lists)) == ((2, 2) if disable else (1, 1))
    assert count.get() - before == (0 if disable else 2)
    previous = len(private.lists)
    storage.list_audio_chunks(OWNER, CONVERSATION, raw_memo=memo, max_count=21)
    storage.list_audio_chunks(OWNER, CONVERSATION, strict_refresh=True, **args)
    storage.list_audio_chunks(OWNER, 'another-conversation', **args)
    storage.list_audio_chunks('different-owner', CONVERSATION, **args)
    storage.list_audio_chunks(OWNER, CONVERSATION, raw_memo=reuse.ReadMemo(), max_count=20)
    assert len(private.lists) == len(derived.lists) == previous + 5


def test_abandoned_or_expired_inventory_is_never_replayed(buckets, monkeypatch):
    private, _ = buckets
    private.add(1.0)
    private.add(2.0)
    memo = reuse.ReadMemo()
    args = {'bounds': (None, None), 'kwargs': {}, 'memo': memo}
    partial = reuse.completed_listing(private, OWNER, CONVERSATION, PREFIX, **args)
    next(partial)
    partial.close()
    assert len(list(reuse.completed_listing(private, OWNER, CONVERSATION, PREFIX, **args))) == 2
    blank_prefix = f'{PREFIX}nested/'
    assert not list(reuse.completed_listing(private, OWNER, CONVERSATION, blank_prefix, **args))
    assert len(private.lists) == 3
    clock = reuse.time.monotonic()
    monkeypatch.setattr(reuse.time, 'monotonic', lambda: clock + reuse.LIST_PROOF_SECONDS + 1)
    stale = reuse.WAVE1_EVENTS.labels('playback_list', 'stale')._value
    before = stale.get()
    assert len(list(reuse.completed_listing(private, OWNER, CONVERSATION, PREFIX, **args))) == 2
    assert len(private.lists) == 4 and stale.get() - before == 1


@pytest.mark.parametrize(
    'mode', ['complete', 'stale', 'ambiguous', 'unstamped', 'strict', 'disabled', 'raw_unavailable']
)
def test_derived_discovery_requires_full_current_artifact_identity(buckets, monkeypatch, mode):
    private, derived = buckets
    private.add(1.0)
    derived.add(2.0)
    primary = storage.list_audio_chunks(OWNER, CONVERSATION, source_identity=True)[:1]
    stamp = {'chunk_timestamps': [1.0], 'source_fingerprint': source_fingerprint(primary)}
    sources = [stamp]
    if mode == 'stale':
        private.add(1.0, generation=4)
    if mode == 'ambiguous':
        sources[0] = {**stamp, 'chunk_timestamps': [1.0, 2.0], 'source_fingerprint': 'incomplete'}
    if mode == 'unstamped':
        sources.append({'chunk_timestamps': [2.0]})
    if mode == 'disabled':
        monkeypatch.setenv(DERIVED_SWITCH, 'false')
    if mode == 'raw_unavailable':
        monkeypatch.setattr(storage.audio_archive, 'admitted', lambda *_: True)
        monkeypatch.setattr(storage, 'list_packs', Mock(side_effect=TimeoutError('synthetic raw inventory timeout')))

    skipped = reuse.CALLS_AVOIDED.labels('playback_derived', 'list')._value
    fallback = reuse.WAVE1_EVENTS.labels('playback_derived', 'fallback')._value
    before_skip, before_fallback = skipped.get(), fallback.get()
    result = storage.list_audio_chunks(
        OWNER, CONVERSATION, source_identity=True, playback_sources=sources, strict_refresh=mode == 'strict'
    )
    assert [chunk['timestamp'] for chunk in result] == ([1.0] if mode == 'complete' else [1.0, 2.0])
    assert len(derived.lists) == (1 if mode == 'complete' else 2)
    assert skipped.get() - before_skip == (mode == 'complete')
    assert fallback.get() - before_fallback == (mode in {'stale', 'ambiguous', 'raw_unavailable'})


@pytest.mark.parametrize('disable', [False, True])
def test_multipart_builder_reuses_physical_discovery(buckets, monkeypatch, disable):
    private, derived = buckets
    private.add(1.0)
    private.add(9.0)
    if disable:
        monkeypatch.setenv(LIST_SWITCH, 'false')
    export = Mock(side_effect=lambda target, **kwargs: target.write(b'mp3'))
    monkeypatch.setattr(playback, 'AudioSegment', Mock(return_value=SimpleNamespace(export=export)))
    data, spans = playback.build_conversation_playback_artifact(
        OWNER,
        CONVERSATION,
        [{'id': 'first', 'chunk_timestamps': [1.0]}, {'id': 'second', 'chunk_timestamps': [9.0]}],
        0,
    )
    assert data == b'mp3' and [span['file_id'] for span in spans] == ['first', 'second']
    assert len(private.lists) == len(derived.lists) == (2 if disable else 1)


def test_strict_publication_detects_derived_overwrite_after_primary_proof(buckets, monkeypatch):
    private, derived = buckets
    private.add(1.0)
    stamp = source_fingerprint(storage.list_audio_chunks(OWNER, CONVERSATION, source_identity=True))
    merge = playback._merge_playback_sources

    def merge_then_race(*args, **kwargs):
        pcm = merge(*args, **kwargs)
        derived.add(1.0, generation=4)
        return pcm

    monkeypatch.setattr(playback, '_merge_playback_sources', merge_then_race)
    with pytest.raises(PlaybackSourceChanged):
        playback.build_playback_artifact(OWNER, CONVERSATION, [1.0], source_fingerprint=stamp)
    assert len(private.lists) == 3
    assert len(derived.lists) == 2  # Stamp and final validation, not the proven initial route.


@pytest.mark.parametrize('mode', ['on', 'off', 'stale', 'projection', 'missing', 'other_generation'])
def test_private_metadata_reuse_preserves_fences_and_live_projection_checks(buckets, monkeypatch, mode):
    private, _ = buckets
    path = private.add(1.0)
    if mode == 'projection':
        private.objects[path].metadata['framed_receipt'] = '{}'
        monkeypatch.setattr(storage, 'pcm_for_projection', Mock(return_value=b'\0' * 4))
    if mode == 'off':
        monkeypatch.setenv(METADATA_SWITCH, 'false')
    memo = reuse.ReadMemo()
    # Record metadata from the scoped operation's real discovery path.
    if mode == 'projection':
        reuse.remember_chunk_metadata(memo, PRIVATE, OWNER, private.objects[path], reuse.time.monotonic() + 10)
    else:
        storage.list_audio_chunks(OWNER, CONVERSATION, raw_memo=memo)
    monkeypatch.setattr(storage.audio_archive, 'admitted', lambda uid, action: uid == OWNER and action == 'READ')
    if mode == 'stale':
        private.objects[path].metageneration += 1
    if mode == 'missing':
        private.objects.pop(path)
        monkeypatch.delenv('BUCKET_AUDIO_DERIVED')
    replacement_metadata = reuse.REPLACEMENT_CALLS.labels('private_sync_metadata', 'metadata')._value
    replacement_payload = reuse.REPLACEMENT_CALLS.labels('private_sync_metadata', 'payload')._value
    retries = reuse.WAVE1_EVENTS.labels('private_sync_metadata', 'retry')._value
    before = replacement_metadata.get(), replacement_payload.get(), retries.get()
    kwargs = {'if_generation_match': 3, 'end': 3, 'timeout': 1, 'retry': None}
    result = storage.download_and_decode_chunk_blob(
        private,
        path,
        OWNER,
        16000,
        download_kwargs=kwargs,
        raw_memo=memo,
        observed_generation=4 if mode == 'other_generation' else 3,
    )
    assert result == (None if mode == 'missing' else b'\0' * 4)
    if mode in {'on', 'stale', 'missing'}:
        assert private.gets[0] == {**kwargs, 'if_metageneration_match': 2}
    if mode == 'on':
        assert not private.reloads and len(private.gets) == 1
    else:
        assert private.reloads == [kwargs]
        if mode == 'projection':
            storage.pcm_for_projection.assert_called_once()
            assert not private.gets
        else:
            assert private.gets[-1] == kwargs
    actual = replacement_metadata.get(), replacement_payload.get(), retries.get()
    assert tuple(a - b for a, b in zip(actual, before)) == ((1, 1, 1) if mode in {'stale', 'missing'} else (0, 0, 0))


def test_real_sdk_counts_successful_pages_and_retry_attempts_without_identifiers():
    client = gcs.Client(project='synthetic', credentials=AnonymousCredentials())
    bucket = client.bucket(PRIVATE)
    replies = iter([(503, {'error': {'message': 'retry'}}), (200, {'nextPageToken': 'two'}), (200, {})])
    urls = []

    def send(request, **kwargs):
        urls.append(request.url)
        status, body = next(replies)
        response = Response()
        response.request = request
        response.status_code = status
        response._content = json.dumps(body).encode()
        response._content_consumed = True
        return response

    client._http.send = send
    instrument_storage_session(client._http, PRIVATE)
    children = [GCS_READ_HTTP.labels('private_sync', 'list', event)._value for event in ('page', 'attempt', 'retry')]
    before = [counter.get() for counter in children]
    assert not list(
        reuse.completed_listing(
            bucket,
            OWNER,
            CONVERSATION,
            PREFIX,
            bounds=(1, 30),
            memo=None,
            kwargs={'retry': Retry(initial=0.001, maximum=0.001, timeout=1), 'timeout': 1},
        )
    )
    assert [counter.get() - start for counter, start in zip(children, before)] == [2, 3, 1]
    assert urls[0] == urls[1] and parse_qs(urlsplit(urls[2]).query)['pageToken'] == ['two']
    observed = [sample for metric in GCS_READ_HTTP.collect() for sample in metric.samples]
    assert all(set(sample.labels) == {'bucket_role', 'method', 'event'} for sample in observed)


@pytest.mark.parametrize(
    'profile',
    [
        'cloud_run_gmp_backend_sync.yaml',
        'cloud_run_gmp_sidecar.yaml',
        'cloud_run_gmp_sync.yaml',
    ],
)
def test_wave1_counters_pass_gmp_keep_rules(profile):
    deploy = Path(__file__).resolve().parents[2] / 'deploy'
    config = yaml.safe_load((deploy / profile).read_text())
    filters = [
        rule['regex']
        for rule in effective_rules(config['spec']['endpoints'][0]['metricRelabeling'])
        if rule['action'] == 'keep' and rule['sourceLabels'] == ['__name__']
    ]
    for name in (
        'omi_gcs_read_http_total',
        'omi_gcs_read_calls_avoided_total',
        'omi_gcs_read_replacement_calls_total',
        'omi_gcs_read_payload_bytes_avoided_total',
        'omi_gcs_wave1_events_total',
    ):
        assert any(re.fullmatch(pattern, name) for pattern in filters), name


def test_discovery_fields_across_sdk_pages_buckets_and_rollback(monkeypatch):
    client = gcs.Client(project='synthetic', credentials=AnonymousCredentials())
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', PRIVATE)
    monkeypatch.setenv('BUCKET_AUDIO_DERIVED', DERIVED)
    monkeypatch.setenv('AUDIO_DERIVED_CHUNKS_SKIP_ENABLED', 'false')
    monkeypatch.delenv('PRIVATE_SYNC_LIST_FIELDS_ENABLED', raising=False)
    calls = []
    mask = 'nextPageToken,prefixes,items(name,bucket,generation,metageneration,size,metadata,timeCreated,md5Hash,crc32c,storageClass)'

    def send(request, **kwargs):
        url = urlsplit(request.url)
        query = parse_qs(url.query)
        bucket = url.path.split('/b/')[1].split('/')[0]
        page = query.get('pageToken', ['one'])[0]
        calls.append((bucket, page, query.get('fields')))
        assert query['prefix'] == [PREFIX]
        ts = (1 if bucket == PRIVATE else 3) + int(page == 'two')
        obj = {
            'name': f'{PREFIX}{ts}.bin',
            'bucket': bucket,
            'generation': str(ts),
            'metageneration': '5',
            'size': '123',
            'metadata': {'custom': 'retained'},
            'md5Hash': 'hash',
            'crc32c': 'crc',
            'storageClass': 'STANDARD',
            'timeCreated': '2026-01-01T00:00:00Z',
        }
        body = {'items': [obj]}
        if page == 'one':
            body['nextPageToken'] = 'two'
        response = Response()
        response.request = request
        response.status_code = 200
        response._content = json.dumps(body).encode()
        response._content_consumed = True
        return response

    client._http.send = send
    opts = dict(source_identity=True, source_metadata=True, include_archive=False, listing_memo=reuse.ReadMemo())
    projected = storage.list_audio_chunks(OWNER, CONVERSATION, **opts)
    assert [c['generation'] for c in projected] == [1, 2, 3, 4]
    assert all(
        c['size'] == 123 and c['metageneration'] == 5 and c['metadata']['custom'] == 'retained' for c in projected
    )
    assert all(c['crc32c'] == 'crc' and c['md5_hash'] == 'hash' for c in projected)
    assert [c.get('bucket', PRIVATE) for c in projected] == [PRIVATE, PRIVATE, DERIVED, DERIVED]
    monkeypatch.setenv('PRIVATE_SYNC_LIST_FIELDS_ENABLED', 'false')
    full = storage.list_audio_chunks(OWNER, CONVERSATION, **opts)
    assert full == projected and source_fingerprint(full) == source_fingerprint(projected)
    assert calls == [(b, p, f) for f in ([mask], None) for b in (PRIVATE, DERIVED) for p in ('one', 'two')]


@pytest.mark.parametrize('disabled', [False, True])
def test_raw_and_custody_discovery_keep_capture_clocks_and_full_metadata(buckets, monkeypatch, disabled):
    private, _ = buckets
    monkeypatch.setenv('PRIVATE_SYNC_LIST_FIELDS_ENABLED', 'off' if disabled else 'true')
    prefix = f'{OWNER}/{CONVERSATION}/'
    media = f'raw-live/{prefix}pack/media.bin'
    manifest = f'audio-outbox/{prefix}pack/manifest.bin'
    private.objects[media] = SimpleNamespace(
        name=media,
        generation=2,
        metageneration=3,
        size=42,
        time_created=datetime.fromisoformat('2026-01-01T00:00:00+00:00'),
        metadata={'capture_start': '100', 'capture_end': '101', 'channels': '1', 'codec': 'opus', 'gap_count': '0'},
    )
    private.objects[manifest] = SimpleNamespace(name=manifest, metadata={'format': 'audio-custody-manifest-v1'})
    packs = raw_audio_read.list_packs(private, OWNER, CONVERSATION, fresh=True, source_metadata=True)
    assert packs[0]['raw_created_at'] == 1767225600 and packs[0]['metadata']['capture_start'] == '100'
    assert raw_audio_read._custody_manifests(private, OWNER, CONVERSATION) == {
        f'{CONVERSATION}/pack': private.objects[manifest]
    }
    assert [prefix for prefix, _ in private.lists] == [f'raw-live/{prefix}', f'audio-outbox/{prefix}']
    for _, kwargs in private.lists:
        assert kwargs.get('fields') == (None if disabled else reuse._DISCOVERY_FIELDS)
        assert kwargs['retry'] is None and kwargs['timeout'] == 10

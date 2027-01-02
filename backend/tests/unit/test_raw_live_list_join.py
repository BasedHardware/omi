"""One LIST may answer for committed receipts, and must never change what the inventory says.

The real storage SDK talks to an in-memory JSON API, so pagination, field
masks, generations and preconditions are the ones production sends.
"""

import hashlib
import io
import json
from collections import Counter
from urllib.parse import parse_qs, quote, unquote, urlsplit

import pytest
import requests
from google.auth.credentials import AnonymousCredentials
from google.cloud import storage
from urllib3 import HTTPResponse

from database import raw_live_routes
from utils.batch_pipeline import no_speech
from utils.other import audio_frame_table, raw_audio_read, raw_live_source
from utils.other.gcs_read_reuse import CALLS_AVOIDED, REPLACEMENT_CALLS, WAVE1_EVENTS
from utils.metrics import OMI_FALLBACK_TOTAL

UID, CID, REGIONAL, PRIVATE = 'owner', 'capture', 'regional', 'private'
FLAG = raw_live_source.LIST_JOIN_FLAG_KEY
LISTED_FIELDS = {'name', 'bucket', 'generation', 'metageneration', 'size', 'metadata', 'timeCreated', 'storageClass'}


class Store:
    """Versioned objects behind the GCS JSON API."""

    def __init__(self):
        self.live, self.old, self.calls = {}, {}, Counter()
        self.page_size, self.fail_page, self.drop_after = 1000, None, None
        self.after_list = None
        self.headers, self.is_mtls = {}, False

    def put(self, name, body, metadata, generation):
        row = {
            'kind': 'storage#object',
            'name': name,
            'bucket': REGIONAL,
            'generation': str(generation),
            'metageneration': '3',
            'size': str(len(body)),
            'metadata': dict(metadata),
            'timeCreated': '2026-12-01T00:00:00.000Z',
            'storageClass': 'STANDARD',
            'mediaLink': f'https://storage.googleapis.com/download/storage/v1/b/{REGIONAL}/o/{quote(name, safe="")}?generation={generation}&alt=media',
        }
        self.live[name] = (row, body)

    def request(self, method, url, **kwargs):
        assert method == 'GET'
        parts = urlsplit(url)
        query = {key: values[0] for key, values in parse_qs(parts.query).items()}
        bucket, _, key = parts.path.partition('/b/')[2].partition('/o')
        if not key:
            return self.list(bucket, query)
        name = unquote(key[1:])
        kind = 'payload' if query.get('alt') == 'media' else 'metadata'
        self.calls[f'{kind}:{name.split("/")[0]}'] += 1
        found = self.live.get(name)
        if found is None or query.get('generation', found[0]['generation']) != found[0]['generation']:
            found = self.old.get((name, query.get('generation')))
        if found is None:
            return self.answer(404)
        for condition, field in (('ifGenerationMatch', 'generation'), ('ifMetagenerationMatch', 'metageneration')):
            if query.get(condition, found[0][field]) != found[0][field]:
                return self.answer(412)
        return self.answer(200, found[1]) if kind == 'payload' else self.answer(200, found[0])

    def list(self, bucket, query):
        if bucket == PRIVATE:
            return self.answer(200, {'items': []})
        prefix = query['prefix']
        self.calls[f'list:{prefix.split("/")[0]}'] += 1
        start = int(query.get('pageToken', 0))
        if self.fail_page == start // self.page_size:
            return self.answer(403)
        names = sorted(name for name in self.live if name.startswith(prefix))
        page = names[start : start + self.page_size][: self.drop_after]
        body = {'items': [{k: v for k, v in self.live[name][0].items() if k in LISTED_FIELDS} for name in page]}
        if start + self.page_size < len(names) and self.drop_after is None:
            body['nextPageToken'] = str(start + self.page_size)
        answer = self.answer(200, body)
        if self.after_list:
            self.after_list(prefix)
        return answer

    @staticmethod
    def answer(status, body=b''):
        response = requests.Response()
        response.status_code = status
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        response.raw = HTTPResponse(body=io.BytesIO(data), status=status, preload_content=False)
        response.request = requests.Request('GET', 'https://storage.googleapis.com/').prepare()
        return response


def media_path(i):
    return f'raw-live/{UID}/{CID}/{i:04d}/pack.bin'


def manifest_path(i):
    return f'audio-outbox/{UID}/{CID}/{i:04d}/manifest.bin'


def publish(store, i):
    """Store one two-frame pack and return the receipt its writer would commit."""
    body = i.to_bytes(4, 'big') * 160
    digest = hashlib.sha256(body).hexdigest()
    start = 1000.0 + i * 10
    framed = i % 2 == 0
    metadata = {
        'codec': 'pcm16',
        'format': 'pcm16le',
        'channels': '1',
        'sample_rate': '16000',
        'capture_start': str(start),
        'capture_end': str(start + 3.01),
        'gap_count': '1',
        'sha256': digest,
        **({'frame_schema': 'audio_frames_v1'} if framed else {}),
    }
    store.put(media_path(i), body, metadata, 100 + i)
    ref = {'bucket': REGIONAL, 'path': media_path(i), 'generation': str(100 + i), 'sha256': digest}
    frames = [
        {'start': start, 'samples': 160, 'sequence': 1, 'gap_before': False},
        {'start': start + 3, 'samples': 160, 'sequence': 2, 'gap_before': True},
    ]
    manifest = json.dumps(
        {'schema': 'audio_custody_v1', 'media': ref, 'capture': {**metadata, 'sample_rate': 16000}, 'frames': frames}
    ).encode()
    manifest_digest = hashlib.sha256(manifest).hexdigest()
    listed = {'format': 'audio-custody-manifest-v1', 'sha256': manifest_digest, 'encrypted': 'false'}
    store.put(manifest_path(i), manifest, listed, 5000 + i)
    return {
        **ref,
        'manifest_path': manifest_path(i),
        'manifest_generation': str(5000 + i),
        'manifest_sha256': manifest_digest,
        'pcm_sha256': digest,
        'sample_rate': 16000,
        'samples': 320,
    }


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setenv('BUCKET_PRIVATE_CLOUD_SYNC', PRIVATE)
    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', REGIONAL)
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED', 'true')
    monkeypatch.delenv(FLAG, raising=False)

    class World:
        def __init__(self):
            self.store = Store()
            self.receipts = []
            self.client = storage.Client(project='synthetic', credentials=AnonymousCredentials(), _http=self.store)

        def commit(self, count):
            self.receipts = [publish(self.store, i) for i in range(count)]
            return self

        def read(self, call, *, joined):
            monkeypatch.setenv(FLAG, 'true' if joined else 'false')
            audio_frame_table._inventory_bodies.clear()
            self.store.calls.clear()
            try:
                return call(self.client.bucket(PRIVATE))
            except Exception as error:
                return type(error), str(error)

    state = World()

    def committed(uid, cid, *, limit, timeout):
        assert (uid, cid) == (UID, CID)
        return state.receipts[:limit]

    monkeypatch.setattr(raw_live_routes, 'committed_receipts', committed)
    return state


def strict_packs(bucket):
    return raw_audio_read.list_packs(bucket, UID, CID, fresh=True, strict=True, source_metadata=True)


def tolerant_packs(bucket):
    refusals = []
    return raw_audio_read.list_packs(bucket, UID, CID, fresh=True, refusals=refusals), refusals


def assert_same_inventory(world):
    """Both switch settings give one answer, or one error, for every reader."""
    for call in (tolerant_packs, strict_packs):
        before = world.read(call, joined=False)
        assert not any(key.startswith('list:') for key in world.store.calls)
        after = world.read(call, joined=True)
        assert after == before
    return after


def event(change, name):
    return WAVE1_EVENTS.labels(change, name)._value.get()


@pytest.mark.parametrize(
    ('count', 'expected'),
    [
        (1, {'metadata:raw-live': 1, 'metadata:audio-outbox': 1, 'payload:audio-outbox': 1}),
        (12, {'metadata:raw-live': 12, 'metadata:audio-outbox': 12, 'payload:audio-outbox': 12}),
        (13, {'list:raw-live': 1, 'list:audio-outbox': 1, 'payload:audio-outbox': 13}),
        (200, {'list:raw-live': 1, 'list:audio-outbox': 1, 'payload:audio-outbox': 200}),
    ],
)
def test_store_calls_on_both_sides_of_the_threshold(world, count, expected):
    world.commit(count)
    packs = world.read(strict_packs, joined=True)
    assert len(packs) == count * 2
    assert world.store.calls == expected
    assert world.read(strict_packs, joined=False) == packs
    assert world.store.calls == {
        'metadata:raw-live': count,
        'metadata:audio-outbox': count,
        'payload:audio-outbox': count,
    }


def test_full_match_is_counted_and_unpublished_objects_stay_invisible(world):
    world.commit(20)
    publish(world.store, 20)  # Uploaded, but its receipt was never committed.
    avoided = [CALLS_AVOIDED.labels(c, 'metadata') for c in ('regional_media_list', 'regional_manifest_list')]
    lists = REPLACEMENT_CALLS.labels('regional_media_list', 'list')
    before = [counter._value.get() for counter in (*avoided, lists)]
    packs = world.read(strict_packs, joined=True)
    assert [counter._value.get() for counter in (*avoided, lists)] == [before[0] + 20, before[1] + 20, before[2] + 1]
    assert {pack['path'] for pack in packs} == {media_path(i) for i in range(20)}
    assert assert_same_inventory(world) == packs


def test_request_memo_and_warm_body_cache_keep_the_same_inventory(world):
    world.commit(20)
    memo = raw_audio_read.ReadMemo()

    def read(bucket):
        raw_audio_read.invalidate_pack_index(bucket, UID, CID)
        first = raw_audio_read.list_packs(bucket, UID, CID, memo=memo)
        raw_audio_read.invalidate_pack_index(bucket, UID, CID)
        assert raw_audio_read.list_packs(bucket, UID, CID, memo=memo) == first
        return first

    assert world.read(read, joined=True) == world.read(read, joined=False)

    world.read(strict_packs, joined=True)
    world.store.calls.clear()
    strict_packs(world.client.bucket(PRIVATE))
    assert world.store.calls == {'list:raw-live': 1, 'list:audio-outbox': 1}


def remove(store, name):
    del store.live[name]


def replace(store, name, *, keep_old):
    """A newer generation is live. The receipt still names the previous one."""
    row, body = store.live[name]
    if keep_old:
        store.old[(name, row['generation'])] = (row, body)
    store.put(name, b'other' + body, row['metadata'], int(row['generation']) + 1)


def rehash(store, name):
    store.live[name][0]['metadata']['sha256'] = 'f' * 64


FAULTS = {
    'missing': remove,
    'superseded': lambda store, name: replace(store, name, keep_old=False),
    'superseded_but_retained': lambda store, name: replace(store, name, keep_old=True),
    'wrong_hash': rehash,
}


@pytest.mark.parametrize('path', [media_path, manifest_path])
@pytest.mark.parametrize('fault', FAULTS)
def test_an_inexact_object_gets_exactly_todays_answer(world, path, fault):
    world.commit(20)
    FAULTS[fault](world.store, path(7))
    change = 'regional_media_list' if path is media_path else 'regional_manifest_list'
    before = event(change, 'unmatched')
    result = assert_same_inventory(world)
    assert event(change, 'unmatched') == before + 2
    kind = path(7).split('/')[0]
    assert world.store.calls[f'metadata:{kind}'] == 1
    if fault == 'superseded_but_retained':
        assert len(result) == 40
    elif path is media_path:
        assert isinstance(result, tuple)


@pytest.mark.parametrize('page_size', [7, 20])
def test_every_page_is_joined(world, page_size):
    world.commit(20)
    world.store.page_size = page_size
    assert len(assert_same_inventory(world)) == 40
    assert world.store.calls['list:raw-live'] == -(-20 // page_size)
    assert not world.store.calls['metadata:raw-live']


def test_objects_absent_from_a_truncated_listing_are_read_individually(world):
    world.commit(20)
    world.store.drop_after = 15
    assert len(assert_same_inventory(world)) == 40
    assert world.store.calls['metadata:raw-live'] == world.store.calls['metadata:audio-outbox'] == 5


@pytest.mark.parametrize('fail_page', [0, 1])
def test_a_failed_listing_uses_none_of_its_rows(world, fail_page):
    world.commit(20)
    world.store.page_size, world.store.fail_page = 10, fail_page
    fallback = OMI_FALLBACK_TOTAL.labels(
        component='audio_custody',
        from_mode='regional_media_list',
        to_mode='object_get',
        reason='other',
        outcome='recovered',
    )
    before = fallback._value.get()
    assert len(assert_same_inventory(world)) == 40
    assert fallback._value.get() == before + 2
    assert world.store.calls['metadata:raw-live'] == world.store.calls['metadata:audio-outbox'] == 20


def test_a_listing_past_the_row_bound_falls_back(world):
    world.commit(20)
    for i in range(20, 30):
        publish(world.store, i)  # Unreceipted objects share the prefix.

    def bounded(bucket):
        return raw_audio_read.list_packs(bucket, UID, CID, fresh=True, strict=True, max_count=25)

    world.receipts = world.receipts[:13]  # Two entries per pack must fit the caller's bound.
    before = world.read(bounded, joined=False)
    assert world.read(bounded, joined=True) == before == (TimeoutError, 'raw capture index budget exhausted')

    def media(bucket):
        return [row[1].name for row in raw_live_source.regional_objects(bucket, UID, CID, limit=25)]

    assert world.read(media, joined=True) == [media_path(i) for i in range(13)]
    assert world.store.calls == {'list:raw-live': 1, 'metadata:raw-live': 13}


def test_a_slow_listing_leaves_time_for_the_object_reads(world, monkeypatch):
    world.commit(20)
    clock = [1000.0]
    monkeypatch.setattr(raw_live_source.time, 'monotonic', lambda: clock[0])

    def slow(prefix):
        clock[0] += 6

    world.store.after_list = slow

    def media(bucket):
        return [row[1].name for row in raw_live_source.regional_objects(bucket, UID, CID, deadline=clock[0] + 10)]

    assert world.read(media, joined=True) == [media_path(i) for i in range(20)]
    assert world.store.calls == {'list:raw-live': 1, 'metadata:raw-live': 20}


def test_a_slow_second_page_is_not_requested(world, monkeypatch):
    world.commit(20)
    world.store.page_size = 7
    clock = [1000.0]
    monkeypatch.setattr(raw_live_source.time, 'monotonic', lambda: clock[0])

    def slow(prefix):
        clock[0] += 2.5

    world.store.after_list = slow

    def media(bucket):
        return [row[1].name for row in raw_live_source.regional_objects(bucket, UID, CID, deadline=clock[0] + 10)]

    assert world.read(media, joined=True) == [media_path(i) for i in range(20)]
    assert world.store.calls == {'list:raw-live': 1, 'metadata:raw-live': 20}


def test_the_row_bound_holds_when_the_caller_allows_more(world, monkeypatch):
    assert raw_live_source.LIST_JOIN_MAX_ROWS == 10000
    monkeypatch.setattr(raw_live_source, 'LIST_JOIN_MAX_ROWS', 19)
    world.commit(20)

    def media(bucket):
        return [row[1].name for row in raw_live_source.regional_objects(bucket, UID, CID, limit=50000)]

    assert world.read(media, joined=True) == [media_path(i) for i in range(20)]
    assert world.store.calls == {'list:raw-live': 1, 'metadata:raw-live': 20}


def test_a_manifest_patched_after_the_listing_is_read_again(world):
    world.commit(20)

    def patch(prefix):
        if prefix.startswith('audio-outbox'):
            world.store.live[manifest_path(3)][0]['metageneration'] = '4'

    expected = world.read(strict_packs, joined=False)
    world.store.after_list = patch
    before = event('regional_manifest_list', 'stale')
    assert world.read(strict_packs, joined=True) == expected
    assert event('regional_manifest_list', 'stale') == before + 1
    assert world.store.calls['metadata:audio-outbox'] == 1


def test_receipt_scope_and_overflow_errors_are_unchanged(world):
    world.commit(20)
    world.receipts[4] = {**world.receipts[4], 'path': f'raw-live/{UID}/other/pack.bin'}
    assert assert_same_inventory(world) == (ValueError, 'regional raw-live inventory scope mismatch')
    world.commit(20)

    def bounded(bucket):
        return list(raw_live_source.regional_objects(bucket, UID, CID, limit=19))

    overflow = (TimeoutError, 'regional raw-live index budget exhausted')
    assert world.read(bounded, joined=True) == world.read(bounded, joined=False) == overflow


def test_media_only_reader_never_lists_manifests(world, monkeypatch):
    world.commit(20)
    monkeypatch.setattr(no_speech, 'private_cloud_sync_bucket', PRIVATE)
    before = world.read(lambda _: no_speech._raw_refs(world.client, UID, CID), joined=False)
    assert len(before) == 20
    assert world.read(lambda _: no_speech._raw_refs(world.client, UID, CID), joined=True) == before
    assert world.store.calls == {'list:raw-live': 1}

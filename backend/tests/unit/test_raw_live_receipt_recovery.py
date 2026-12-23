"""Audio stored in the regional bucket is found even if its writer stopped before the receipt."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import Forbidden, ServiceUnavailable
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1 import _helpers
from google.cloud.firestore_v1.types import Document, RunQueryResponse

from database import raw_live_route_writes, raw_live_routes
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_audio_custody_frames import frame
from tests.unit.test_audio_durable_outbox import Blob, Bucket, remote  # noqa: F401 (fixture)
from utils.observability.fallback import OMI_FALLBACK_TOTAL
from utils.other import audio_outbox, raw_audio_read, raw_live_recovery, storage
from utils.other.audio_outbox_metrics import RECOVERED_PACKS, UNRECOVERED_PACKS

UID, CID = 'owner', 'conversation'
MEDIA = b'\x04\x17' * 160
FLAG = 'RAW_LIVE_RECEIPT_RECOVERY_ENABLED'


class Died(BaseException):
    """The process stops; no handler in the writer runs."""


def _counts():
    failed = {
        sample.labels['reason']: sample.value
        for metric in UNRECOVERED_PACKS.collect()
        for sample in metric.samples
        if sample.name.endswith('_total')
    }
    return RECOVERED_PACKS._value.get(), failed


def _fallbacks():
    return sum(
        sample.value
        for metric in OMI_FALLBACK_TOTAL.collect()
        for sample in metric.samples
        if sample.name.endswith('_total') and sample.labels['from_mode'] == 'regional_receipt_recovery'
    )


@pytest.fixture
def world(remote, monkeypatch):  # noqa: F811
    regional = Bucket()
    regional.name = 'canonical-regional'
    buckets = {bucket.name: bucket for bucket in (remote, regional)}
    client = SimpleNamespace(bucket=buckets.__getitem__)
    remote.client = regional.client = client
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    monkeypatch.setattr(Blob, 'exists', lambda blob, **kwargs: blob.data is not None, raising=False)
    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', regional.name)
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT', '100')
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED', 'true')
    monkeypatch.delenv(FLAG, raising=False)
    # Transactions run against the ordered fake; queries read the same rows.
    db = StrictFirestore()
    reserved = SimpleNamespace(ago=timedelta(0))
    monkeypatch.setattr(raw_live_route_writes, 'get_firestore_client', lambda: db)

    def rows(*fields):
        return [
            {key: row[key] for key in ('path', 'receipt') if key in row}
            | {'reserved_at': datetime.now(timezone.utc) - reserved.ago}
            for path, row in sorted(db.rows.items())
            if path[-2] == 'raw_live_routes' and any(row.get(field) == CID for field in fields)
        ]

    monkeypatch.setattr(
        raw_live_routes,
        'committed_receipts',
        lambda uid, cid, *, limit, timeout: [row['receipt'] for row in rows('published_for')][:limit],
    )
    monkeypatch.setattr(
        raw_live_routes,
        'committed_and_pending_routes',
        lambda uid, cid, *, limit, timeout: rows('published_for', 'pending_for')[:limit],
    )

    def receipt_for_path(uid, path, *, timeout):
        return next((row['receipt'] for row in rows('published_for') if row['path'] == path), None)

    monkeypatch.setattr(raw_audio_read, 'receipt_for_path', receipt_for_path)
    listings = []
    list_blobs = regional.list_blobs

    def listed(prefix, **kwargs):
        listings.append(prefix)
        return list_blobs(prefix, **kwargs)

    monkeypatch.setattr(regional, 'list_blobs', listed)
    return SimpleNamespace(
        private=remote, regional=regional, db=db, listings=listings, reserved=reserved, monkeypatch=monkeypatch
    )


def _commit(framed=True, sequence=0, level='standard'):
    frames = [frame(MEDIA, 1000), frame(MEDIA, 1003, 1, len(MEDIA), True)]
    return audio_outbox.commit_pcm_window(
        UID,
        MEDIA * 2,
        CID,
        1000,
        16000,
        'root',
        sequence,
        frames,
        data_protection_level=level,
        framed=framed,
    )


def _die(world, point, **commit):
    """Stop the writer at one point of the real commit, then let later calls run normally."""
    archive = storage.archive_capture_bytes

    def dying_archive(uid, raw, prefix, *args, **kwargs):
        if point == 'before_media' or (point == 'after_media' and prefix == 'audio-outbox'):
            raise Died()
        path = archive(uid, raw, prefix, *args, **kwargs)
        if point == 'after_manifest' and prefix == 'audio-outbox':
            raise Died()
        return path

    def dying_publish(*args):
        raise Died()

    with world.monkeypatch.context() as patch:
        patch.setattr(storage, 'archive_capture_bytes', dying_archive)
        if point == 'before_receipt':
            patch.setattr(raw_live_route_writes, 'publish', dying_publish)
        with pytest.raises(Died):
            _commit(**commit)


def _strict(world, **kwargs):
    return raw_audio_read.list_packs(world.private, UID, CID, fresh=True, strict=True, **kwargs)


def _route(world):
    (row,) = [row for path, row in world.db.rows.items() if path[-2] == 'raw_live_routes']
    # The transaction fake stores the delete sentinel; Firestore removes the field.
    return {key: value for key, value in row.items() if value is not firestore.DELETE_FIELD}


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
@pytest.mark.parametrize('framed', [True, False])
@pytest.mark.parametrize('point', ['after_manifest', 'before_receipt'])
def test_complete_pack_is_published_exactly_as_its_writer_would_have(world, point, framed, level):
    _die(world, point, framed=framed, level=level)
    before, failed = _counts()
    objects = {name: (blob.data, blob.generation) for name, blob in world.regional.blobs.items()}

    packs = _strict(world)
    assert packs and {pack['bucket'] for pack in packs} == {world.regional.name}
    assert _counts() == (before + 1, failed)
    row = _route(world)
    assert row['published_for'] == CID and 'pending_for' not in row
    assert world.listings == [f'raw-live/{UID}/{CID}/']
    assert raw_audio_read.read_pack(world.private, packs[0]['path'], UID) == MEDIA * 2

    # A second run changes nothing and needs no listing.
    receipt = dict(row['receipt'])
    with world.monkeypatch.context() as patch:
        patch.setattr(raw_live_route_writes, 'publish', None)
        assert _strict(world) == packs
    assert _route(world)['receipt'] == receipt
    assert _counts() == (before + 1, failed)
    assert len(world.listings) == 1
    # A producer that resends the same window gets the same receipt, not a conflict.
    assert _commit(framed=framed, level=level).to_dict() == receipt
    assert {name: (blob.data, blob.generation) for name, blob in world.regional.blobs.items()} == objects


def test_media_without_a_manifest_is_counted_kept_and_recovered_by_its_writer(world):
    _die(world, 'after_media')
    before, failed = _counts()
    fallbacks = _fallbacks()
    assert _strict(world) == []
    assert _counts() == (before, {**failed, 'missing_manifest': failed['missing_manifest'] + 1})
    assert _fallbacks() == fallbacks + 1
    assert _route(world)['pending_for'] == CID and 'receipt' not in _route(world)
    assert any(blob.data for blob in world.regional.blobs.values())
    receipt = _commit()
    assert {pack['path'] for pack in _strict(world)} == {receipt.path}


def test_gzip_manifest_is_recovered_like_a_plain_one(world):
    world.monkeypatch.setenv('AUDIO_CUSTODY_MANIFEST_GZIP_PERCENT', '100')
    _die(world, 'before_receipt')
    (manifest,) = [blob for name, blob in world.regional.blobs.items() if name.startswith('audio-outbox/')]
    assert manifest.data[:2] == b'\x1f\x8b'
    packs = _strict(world)
    assert packs and raw_audio_read.read_pack(world.private, packs[0]['path'], UID) == MEDIA * 2
    assert _commit().to_dict() == _route(world)['receipt']


@pytest.mark.parametrize('point, empty', [(None, True), ('before_media', False), ('before_receipt', False)])
def test_quiet_check_never_calls_a_recording_empty_while_a_pack_is_pending(world, point, empty):
    from utils.conversations import quiet_finalization

    world.monkeypatch.setattr(quiet_finalization, 'assert_batch_write_allowed', lambda *a, **kw: None)
    if point:
        _die(world, point)
    assert quiet_finalization._empty_storage_proof(None, UID, CID, firestore_client=world.db) is empty


def test_merge_publishes_a_stopped_writers_pack_or_stops_before_the_sources_are_deleted(world):
    from utils.other.raw_live_source import publish_pending_packs

    _die(world, 'before_receipt')
    with world.monkeypatch.context() as patch:

        def refuse(*args):
            raise ServiceUnavailable('down')

        patch.setattr(raw_live_route_writes, 'publish', refuse)
        with pytest.raises(RuntimeError, match='could not be published'):
            publish_pending_packs(world.private, UID, CID)
    publish_pending_packs(world.private, UID, CID)
    assert _route(world)['published_for'] == CID


def test_merge_waits_for_media_without_a_manifest_and_succeeds_once_it_is_written(world):
    from utils.other.raw_live_source import publish_pending_packs

    _die(world, 'after_media')
    with pytest.raises(RuntimeError, match='could not be published'):
        publish_pending_packs(world.private, UID, CID)
    assert any(blob.data for blob in world.regional.blobs.values())
    _die(world, 'before_receipt')  # The writer returns and stores the manifest, then stops again.
    publish_pending_packs(world.private, UID, CID)
    packs = _strict(world)
    assert packs and raw_audio_read.read_pack(world.private, packs[0]['path'], UID) == MEDIA * 2


def test_merge_waits_for_a_reserved_pack_whose_writer_may_still_upload_it(world):
    from utils.other.raw_live_source import publish_pending_packs

    _commit(sequence=5)  # Audio that is already published does not hide the one still missing.
    _die(world, 'before_media', sequence=6)
    with pytest.raises(RuntimeError, match='may still be uploading'):
        publish_pending_packs(world.private, UID, CID, require_uploaded=True)
    publish_pending_packs(world.private, UID, CID)  # An automatic merge keeps the original, so it does not wait.
    late = _commit(sequence=6)  # Storage accepts the held pack on a later retry.
    publish_pending_packs(world.private, UID, CID, require_uploaded=True)
    assert late.path in {pack['path'] for pack in _strict(world)}


def test_a_reservation_that_never_stores_audio_stops_a_merge_only_until_its_writer_must_be_gone(world):
    from utils.other import live_audio_hold
    from utils.other.raw_live_source import publish_pending_packs

    longest = timedelta(seconds=live_audio_hold.HOLD_SECONDS + 60)  # Pod shutdown only cuts a hold short.
    assert raw_live_recovery.WRITER_MAY_RETURN >= 5 * longest

    _die(world, 'before_media')
    for ago in (timedelta(0), longest):
        world.reserved.ago = ago
        with pytest.raises(RuntimeError, match='may still be uploading'):
            publish_pending_packs(world.private, UID, CID, require_uploaded=True)
    world.reserved.ago = raw_live_recovery.WRITER_MAY_RETURN + timedelta(minutes=1)
    publish_pending_packs(
        world.private, UID, CID, require_uploaded=True
    )  # The same merge now goes through; nothing had to be cleaned up.


def test_pack_paths_show_audio_that_arrived_after_a_copy(world):
    from utils.other.raw_live_source import regional_pack_paths

    first = _commit(sequence=5)
    before = regional_pack_paths(UID, CID)
    assert before == {first.path}
    _die(world, 'before_media', sequence=6)  # Reserved is enough: its audio may land at any time.
    assert len(regional_pack_paths(UID, CID) - before) == 1
    world.monkeypatch.setenv(FLAG, 'false')
    world.monkeypatch.setattr(raw_live_routes, 'committed_and_pending_routes', None)
    assert regional_pack_paths(UID, CID) == set()


def test_reservation_without_media_is_not_a_lost_pack(world):
    _die(world, 'before_media')
    counts = _counts()
    assert _strict(world) == []
    assert _counts() == counts


def test_one_unrecoverable_pack_does_not_hide_the_others(world):
    published = _commit(sequence=5)
    _die(world, 'after_media', sequence=6)
    _die(world, 'before_receipt', sequence=7)
    before, failed = _counts()
    paths = {pack['path'] for pack in _strict(world)}
    assert published.path in paths and len(paths) == 2
    assert _counts() == (before + 1, {**failed, 'missing_manifest': failed['missing_manifest'] + 1})


@pytest.mark.parametrize('prefix', ['raw-live', 'audio-outbox'])
def test_changed_bytes_are_never_published(world, prefix):
    _die(world, 'before_receipt')
    for name, blob in world.regional.blobs.items():
        if name.startswith(prefix):
            blob.data = blob.data[:-2] + b'\x00\x01'
    before, failed = _counts()
    assert _strict(world) == []
    assert _counts() == (before, {**failed, 'invalid': failed['invalid'] + 1})
    assert 'receipt' not in _route(world)


def test_deleted_recording_is_never_republished(world):
    _die(world, 'before_receipt')
    world.db.document(f'users/{UID}/deleted_conversations/{CID}').create({})
    before, failed = _counts()
    assert _strict(world) == []
    assert _counts() == (before, {**failed, 'refused': failed['refused'] + 1})
    assert 'receipt' not in _route(world) and 'published_for' not in _route(world)


def test_recording_deleted_during_verification_is_never_republished(world):
    _die(world, 'before_receipt')
    verify = raw_live_recovery.receipt_frames

    def delete_then_verify(*args, **kwargs):
        world.db.document(f'users/{UID}/deleted_conversations/{CID}').create({})
        return verify(*args, **kwargs)

    world.monkeypatch.setattr(raw_live_recovery, 'receipt_frames', delete_then_verify)
    assert _strict(world) == []
    assert 'receipt' not in _route(world)


def test_owner_fence_refusal_is_never_republished(world):
    from contextlib import contextmanager

    _die(world, 'before_receipt')

    @contextmanager
    def deleting(*args, **kwargs):
        raise RuntimeError('account deletion in progress')
        yield

    world.monkeypatch.setattr(raw_live_route_writes, 'external_write_fence', deleting)
    before, failed = _counts()
    assert _strict(world) == []
    assert _counts() == (before, {**failed, 'refused': failed['refused'] + 1})
    assert 'receipt' not in _route(world)


@pytest.mark.parametrize('error', [Forbidden('no list permission'), ServiceUnavailable('down')])
def test_failed_listing_keeps_committed_audio_and_is_counted(world, error):
    published = _commit(sequence=5)
    _die(world, 'before_receipt', sequence=6)

    def refuse(prefix, **kwargs):
        raise error

    world.monkeypatch.setattr(world.regional, 'list_blobs', refuse)
    before, failed = _counts()
    assert {pack['path'] for pack in _strict(world)} == {published.path}
    assert _counts() == (before, {**failed, 'unavailable': failed['unavailable'] + 1})


def test_private_and_fully_published_recordings_are_not_listed(world):
    _commit(sequence=1)
    world.monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT', '0')
    _commit(sequence=2)
    assert len({pack['path'] for pack in _strict(world)}) == 2
    assert world.listings == []
    assert all(row.get('pending_for') != CID for path, row in world.db.rows.items() if path[-2] == 'raw_live_routes')


def test_ordinary_playback_listing_does_not_publish(world):
    _die(world, 'before_receipt')
    assert raw_audio_read.list_packs(world.private, UID, CID, fresh=True) == []
    assert world.listings == [] and 'receipt' not in _route(world)


def test_refusal_listing_used_by_finalization_recovers(world):
    _die(world, 'before_receipt')
    refusals = []
    assert raw_audio_read.list_packs(world.private, UID, CID, fresh=True, refusals=refusals)
    assert refusals == [] and 'receipt' in _route(world)


def test_switch_off_restores_the_previous_reservation_and_inventory(world):
    world.monkeypatch.setenv(FLAG, 'false')
    world.monkeypatch.setattr(raw_live_routes, 'committed_and_pending_routes', None)
    _die(world, 'before_receipt')
    assert _route(world) == {
        'conversation_id': CID,
        'bucket': world.regional.name,
        'path': _route(world)['path'],
    }
    counts = _counts()
    assert _strict(world) == [] and world.listings == [] and _counts() == counts


def test_switch_off_after_marking_still_publishes_and_clears_the_marker(world):
    _die(world, 'before_receipt')
    world.monkeypatch.setenv(FLAG, 'false')
    assert _strict(world) == [] and world.listings == []
    _commit()
    assert _route(world)['published_for'] == CID and 'pending_for' not in _route(world)


@pytest.mark.parametrize('count', [2, 3])
def test_route_query_reads_both_sets_once_and_refuses_overflow(monkeypatch, count):
    reserved_at = datetime(2026, 12, 23, tzinfo=timezone.utc)
    client = firestore.Client(project='synthetic-routes', credentials=AnonymousCredentials())
    queries = []

    def run_query(request, metadata, timeout, retry):
        queries.append(request['structured_query'])
        for i in range(count):
            name = f'{client._database_string}/documents/users/owner/raw_live_routes/{i}'
            fields = {'path': f'p{i}', 'receipt': {'path': f'p{i}'}}
            yield RunQueryResponse(
                document=Document(name=name, fields=_helpers.encode_dict(fields), create_time=reserved_at)
            )

    client._firestore_api_internal = SimpleNamespace(run_query=run_query)
    monkeypatch.setattr(raw_live_routes, 'get_firestore_client', lambda: client)

    def read():
        return raw_live_recovery.receipts_after_recovery(None, UID, CID, deadline=None, timeout=10, limit=2)

    if count > 2:
        with pytest.raises(TimeoutError, match='index budget exhausted'):
            read()
    else:
        assert read() == [{'path': 'p0'}, {'path': 'p1'}]
        rows = raw_live_routes.committed_and_pending_routes(UID, CID, limit=3, timeout=10)
        assert [row['reserved_at'] for row in rows] == [reserved_at] * 2
        queries.pop()
    (query,) = queries
    assert query.limit == 3
    filters = query.where.composite_filter
    assert filters.op.name == 'OR'
    assert [(f.field_filter.field.field_path, f.field_filter.value.string_value) for f in filters.filters] == [
        ('published_for', CID),
        ('pending_for', CID),
    ]

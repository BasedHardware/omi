"""A merged conversation that is merged again keeps the audio it owns.

Merging an ordinary conversation with a v3 one copies the ordinary audio under the new conversation's own
folder and only references the v3 audio, which stays with its recordings. The result is itself v3. Merging it
again must copy that own audio forward: the source folder is erased at the end of the merge.

The merge, chunk listing, copy, erase and playback assembly are the real code over the local storage adapter.
Conversation rows are in memory; tests/integration/test_merge_own_audio_firestore.py runs the same chain on
Firestore.
"""

from contextlib import nullcontext
from copy import deepcopy
from unittest.mock import MagicMock
from typing import cast
from datetime import datetime, timedelta, timezone

import pytest

from database import conversations as conversations_db
from database import conversation_tombstones, conversations_v3, review_overlay_merge
from database.audio_timeline import span_blob_metadata
from utils import notification_dispatch
from utils.conversations import merge_conversations as merge
from utils.conversations.v3 import audio as v3_audio
from utils.other import storage
from utils.other.local_storage import LocalBucket, LocalStorageClient
from utils.sync import playback

UID = 'owner'
AT = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
RATE = 100  # samples a second: small enough to checksum in pure Python within the fast-unit CPU limit


class Bucket(LocalBucket):
    """The local adapter plus the metadata a Cloud Storage copy carries, with an injectable copy failure."""

    def copy_blob(self, blob, destination_bucket, new_name, *args, **kwargs):
        client = cast('Storage', self.client)
        client.before_copy(blob.name)
        blob.reload()
        copied = super().copy_blob(blob, destination_bucket, new_name, *args, **kwargs)
        copied.metadata = blob.metadata
        copied.patch()
        client.copies.append((blob.name, new_name))
        return copied


class Storage(LocalStorageClient):
    def __init__(self, root):
        super().__init__(root)
        self.copies = []
        self.before_copy = lambda name: None

    def bucket(self, name):
        return Bucket(self.root, name, client=self)


class CaptureSegment:
    """Stands in for pydub: the 'encoded' artifact is the PCM itself."""

    def __init__(self, data, **_format):
        self.data = data

    def export(self, buf, **_format):
        buf.write(self.data)


class World:
    def __init__(self, client, uid=UID):
        self.client = client
        self.uid = uid
        self.rows = {}
        self.failures = []

    @property
    def bucket(self):
        return self.client.bucket(storage.private_cloud_sync_bucket)

    def chunk(self, cid, offset, seconds, value):
        """One stored chunk whose PCM is all ``value``, starting ``offset`` seconds after AT."""
        start = AT.timestamp() + offset
        blob = self.bucket.blob(f'chunks/{self.uid}/{cid}/{start:.3f}.bin')
        blob.metadata = span_blob_metadata({'start': start, 'samples': seconds * RATE, 'sample_rate': RATE})
        blob.upload_from_string(bytes([value]) * (seconds * RATE * 2))

    def _row(self, cid, offset, seconds):
        return {
            'id': cid,
            'created_at': AT + timedelta(seconds=offset),
            'started_at': AT + timedelta(seconds=offset),
            'finished_at': AT + timedelta(seconds=offset + seconds),
            'language': 'en',
            'source': 'omi',
            'status': 'completed',
            'transcript_segments': [],
        }

    def ordinary(self, cid, *chunks):
        for chunk in chunks:
            self.chunk(cid, *chunk)
        self.rows[cid] = self._row(cid, chunks[0][0], chunks[-1][0] + chunks[-1][1] - chunks[0][0]) | {
            'audio_files': [af.model_dump() for af in conversations_db.create_audio_files_from_chunks(self.uid, cid)]
        }

    def v3(self, cid, rid, offset, seconds, value):
        """A conversation derived from the hidden recording that holds its audio."""
        self.chunk(rid, offset, seconds, value)
        [recorded] = [af.model_dump() for af in conversations_db.create_audio_files_from_chunks(self.uid, rid)]
        row = self._row(rid, offset, seconds)
        claim = {'conversation_id': cid, 'start': row['started_at'], 'end': row['finished_at']}
        self.rows[rid] = row | {'recording': True, 'claims': [claim], 'audio_files': [recorded]}
        self.rows[cid] = self._row(cid, offset, seconds) | {
            'v3_derived': True,
            'transcript_segments': [dict(start=0, end=1, text='Synthetic', is_user=True)],
            'v3_recording_ids': [rid],
            'audio_files': [
                {**recorded, 'id': f'{cid}-alias', 'recording_id': rid, 'recording_file_id': recorded['id']}
            ],
            'recording_pieces': [
                {'recording_id': rid, 'audio_file_id': recorded['id'], 'start': 0.0, 'end': recorded['duration']}
            ],
        }

    def merge(self, target, *sources):
        merge.perform_merge_async(self.uid, list(sources), reprocess=False, merge_target_id=target)

    def heard(self, cid):
        """What playback serves: (seconds after AT, seconds, sample byte) for every stretch, in order."""
        snapshot = v3_audio.playback_snapshot(self.uid, {'id': cid})
        pcm, spans = v3_audio.build_artifact(self.uid, snapshot)
        origin = (snapshot['started_at'] - AT).total_seconds()
        heard = []
        for span in spans:
            data = pcm[int(span['artifact_offset'] * RATE) * 2 :][: int(span['len'] * RATE) * 2]
            assert len(set(data)) == 1
            heard.append((origin + span['wall_offset'], span['len'], data[0]))
        return heard

    def stored(self, cid):
        return sorted(blob.name.rsplit('/', 1)[1] for blob in self.bucket.list_blobs(f'chunks/{self.uid}/{cid}/'))

    def assert_every_file_readable(self, cid):
        row = conversations_db.get_conversation(self.uid, cid)
        assert row
        for af in row['audio_files']:
            holder = af.get('recording_id') or cid
            assert storage.download_audio_chunks_and_merge(self.uid, holder, af['chunk_timestamps'])


@pytest.fixture
def world(monkeypatch, tmp_path):
    for name in ('BUCKET_CANONICAL_AUDIO', 'BUCKET_AUDIO_DERIVED'):
        monkeypatch.delenv(name, raising=False)
    client = Storage(tmp_path / 'objects')
    world = World(client)
    rows = world.rows
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    monkeypatch.setattr(merge, '_get_storage_client', lambda: client)
    monkeypatch.setattr(playback, 'AudioSegment', CaptureSegment)
    monkeypatch.setattr(playback, 'AUDIO_SAMPLE_RATE', RATE)
    monkeypatch.setattr(conversations_db, 'get_conversation', lambda uid, cid, **_kw: deepcopy(rows.get(cid)))
    monkeypatch.setattr(merge, '_collect_all_photos', lambda *_args: [])
    monkeypatch.setattr(merge, 'canonical_intake_is_fenced', lambda: False)
    monkeypatch.setattr(
        merge.lifecycle_service,
        'create_processing_conversation',
        lambda uid, row: rows.__setitem__(row['id'], deepcopy(row)),
    )
    monkeypatch.setattr(
        merge.lifecycle_service, 'complete', lambda uid, cid: rows[cid].__setitem__('status', 'completed')
    )
    monkeypatch.setattr(review_overlay_merge, 'transfer', lambda *_args, **_kw: True)

    def transfer_claims(uid, sources, target):
        moved = {row['id'] for row in sources}
        for row in rows.values():
            for claim in row.get('claims') or []:
                if claim['conversation_id'] in moved:
                    claim['conversation_id'] = target['id']

    monkeypatch.setattr(conversations_v3, 'transfer_claims', transfer_claims)

    deleted = set()

    monkeypatch.setattr(storage, 'audio_purge_gate', lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(storage.kept_originals, 'leave', lambda *args, **kwargs: None)
    monkeypatch.setattr(storage.kept_originals, 'check_cleanup', lambda *args, **kwargs: None)

    def delete_source(uid, cid, *, merged_into, **_kw):
        storage.delete_conversation_audio_files(uid, cid, merged_into=merged_into)
        del rows[cid]
        deleted.add(cid)

    monkeypatch.setattr(conversation_tombstones, 'is_deleted', lambda uid, cid, **kw: cid in deleted)
    run_merge = world.merge

    def scoped_merge(target, *sources):
        fake_client = MagicMock()
        with monkeypatch.context() as patch:
            patch.setattr(merge.media_disclosure, 'get_firestore_client', lambda: fake_client)
            patch.setattr(
                merge.media_disclosure,
                '_load',
                lambda client, user, ids, **limits: {
                    rid: (dict(rows[rid], updated_at=AT), rid in deleted) for rid in ids
                },
            )
            return run_merge(target, *sources)

    world.merge = scoped_merge

    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', delete_source)
    monkeypatch.setattr(
        merge, '_handle_merge_failure', lambda uid, ids, **kw: world.failures.append(kw['failure_phase'])
    )
    monkeypatch.setattr(notification_dispatch, 'dispatch_merge_completed', lambda *_args: None)
    return world


def first_merge(world):
    world.ordinary('a', (0, 10, 1))
    world.v3('b', 'rec', 200, 10, 2)
    world.merge('m1', 'a', 'b')
    assert world.failures == [] and world.rows['m1']['v3_derived']
    assert world.heard('m1') == [(0, 10, 1), (200, 10, 2)]


@pytest.mark.parametrize('third', ['ordinary', 'v3'])
def test_second_merge_keeps_the_audio_the_first_one_copied(world, third):
    first_merge(world)
    if third == 'ordinary':
        world.ordinary('c', (400, 10, 3))
    else:
        world.v3('c', 'rec2', 400, 10, 3)

    world.merge('m2', 'm1', 'c')

    assert world.failures == [] and world.stored('m1') == []
    world.assert_every_file_readable('m2')
    assert world.heard('m2') == [(0, 10, 1), (200, 10, 2), (400, 10, 3)]
    # Recording audio is still referenced in place, never copied.
    assert not any(source.startswith(f'chunks/{UID}/rec') for source, _target in world.client.copies)


def test_a_v3_sources_stored_chunk_without_a_record_is_kept(world):
    """A save can stop after its upload and before the record: the folder decides, not ``audio_files``."""
    world.v3('a', 'rec', 0, 10, 1)
    world.chunk('a', 100, 10, 4)
    world.v3('b', 'rec2', 200, 10, 2)

    world.merge('m1', 'a', 'b')

    assert world.failures == [] and world.stored('a') == []
    world.assert_every_file_readable('m1')
    assert world.heard('m1') == [(0, 10, 1), (100, 10, 4), (200, 10, 2)]


def test_several_own_files_and_recording_audio_keep_their_playback_offsets(world):
    # 300 s apart: the ordinary source holds two separate files around the recording's audio.
    world.ordinary('a', (0, 10, 1), (300, 20, 4))
    world.v3('b', 'rec', 100, 10, 2)
    world.merge('m1', 'a', 'b')
    before = world.heard('m1')
    assert before == [(0, 10, 1), (100, 10, 2), (300, 20, 4)]
    # An earlier source moves the merged conversation's start; every stretch stays at its own time.
    world.v3('c', 'rec2', -500, 10, 3)

    world.merge('m2', 'm1', 'c')

    assert world.failures == [] and world.rows['m2']['started_at'] == AT - timedelta(seconds=500)
    world.assert_every_file_readable('m2')
    assert world.heard('m2') == [(-500, 10, 3), *before]
    row = world.rows['m2']
    assert len(row['audio_files']) == len(row['recording_pieces']) == 4
    own = [af for af in row['audio_files'] if not af['recording_id']]
    assert [(af['conversation_id'], af['duration']) for af in own] == [('m2', 10), ('m2', 20)]
    assert {p['recording_id'] for p in row['recording_pieces']} == {'m2', 'rec', 'rec2'}


def test_own_audio_survives_a_third_merge(world):
    first_merge(world)
    world.ordinary('c', (400, 10, 3))
    world.merge('m2', 'm1', 'c')
    world.ordinary('d', (600, 10, 5))

    world.merge('m3', 'd', 'm2')

    assert world.failures == [] and world.stored('m2') == []
    assert world.heard('m3') == [(0, 10, 1), (200, 10, 2), (400, 10, 3), (600, 10, 5)]


def test_failed_copy_keeps_every_source_and_a_retry_copies_only_the_rest(world):
    world.ordinary('a', (0, 10, 1), (300, 20, 4))
    world.v3('b', 'rec', 100, 10, 2)
    world.merge('m1', 'a', 'b')
    world.ordinary('c', (600, 10, 3))
    rows, heard = deepcopy(world.rows), world.heard('m1')
    second = f'chunks/{UID}/m1/{AT.timestamp() + 300:.3f}.bin'

    def fail(name):
        if name == second:
            raise ConnectionError('synthetic copy failure')

    world.client.before_copy = fail
    world.client.copies.clear()
    world.merge('m2', 'm1', 'c')

    assert world.failures == [merge.MergeFailurePhase.BEFORE_SOURCE_DELETION]
    assert world.rows == rows and world.heard('m1') == heard
    assert len(world.stored('c')) == 1
    assert len(world.client.copies) == 1

    world.client.before_copy = lambda name: None
    world.merge('m2', 'm1', 'c')

    assert world.heard('m2') == [*heard, (600, 10, 3)]
    copied = [target for _source, target in world.client.copies]
    assert len(copied) == len(set(copied)) == 3


def test_deleting_the_second_merge_removes_its_audio(world):
    first_merge(world)
    world.ordinary('c', (400, 10, 3))
    world.merge('m2', 'm1', 'c')
    assert len(world.stored('m2')) == 2

    storage.delete_conversation_audio_files(UID, 'm2')

    assert not [cid for cid in ('a', 'c', 'm1', 'm2') if world.stored(cid)]
    assert world.stored('rec')  # released through its claims, not by this prefix


def test_audio_already_lost_by_an_earlier_merge_does_not_block_a_new_one(world):
    """Before this fix a second merge left records naming the erased folder. They stay as they were."""
    world.v3('m2', 'rec', 0, 10, 1)
    lost = {**world.rows['m2']['audio_files'][0], 'id': 'lost', 'conversation_id': 'm1'}
    lost.update(recording_id=None, recording_file_id=None)
    piece = {'recording_id': 'm1', 'audio_file_id': 'lost', 'start': 0.0, 'end': 10.0}
    world.rows['m2']['audio_files'].append(lost)
    world.rows['m2']['recording_pieces'].append(piece)
    world.ordinary('c', (400, 10, 3))

    world.merge('m3', 'm2', 'c')

    assert world.failures == []
    assert world.heard('m3') == [(0, 10, 1), (400, 10, 3)]
    assert piece in world.rows['m3']['recording_pieces']
    assert ('lost', 'm1') in {(af['id'], af['conversation_id']) for af in world.rows['m3']['audio_files']}


def test_merge_retains_damaged_alias_and_healthy_audio(world):
    world.ordinary('a', (0, 10, 1))
    world.v3('b', 'rec', 200, 10, 2)
    alias = world.rows['b']['audio_files'][0]
    alias.update(chunk_spans='z1:bad', retained='original')
    expected = dict(alias)
    world.merge('m1', 'a', 'b')
    assert world.failures == []
    assert world.rows['m1']['audio_files'][1] == expected
    assert len(world.rows['m1']['recording_pieces']) == 2
    assert world.heard('m1') == [(0, 10, 1)]

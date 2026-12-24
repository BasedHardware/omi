from types import SimpleNamespace

import pytest

from tests.unit import test_go_session_audio as fixture
from tests.unit.test_go_session_audio import Bucket, UID, SESSION, save, world as world
from utils.batch_pipeline import go_session_audio, record_projection_rebuild
from utils.other import storage


@pytest.mark.parametrize('merged', [False, True])
def test_saver_only_lists_go_chunks(world, monkeypatch, merged):
    monkeypatch.setenv('GO_BATCH_AUDIO_SAVER_CHUNKS_ONLY', 'true')
    CID = SESSION
    monkeypatch.setattr(fixture, 'CID', CID)
    world.client.rows[('users', UID, 'conversations', CID)] = world.client.rows.pop(
        ('users', UID, 'conversations', 'conversation')
    )
    world.row['id'] = CID
    if merged:
        world.row['sync_merged_from'] = []
    requests = []

    class Restricted(Bucket):
        def check(self, name):
            requests.append(name)
            assert name.startswith(f'chunks/{UID}/')

        def blob(self, name):
            self.check(name)
            return super().blob(name)

        def list_blobs(self, prefix, **options):
            self.check(prefix)
            blobs = super().list_blobs(prefix, **options)
            for blob in blobs:
                blob.size = 1234
                blob.metadata = self.metadata[blob.name]
            return blobs

    def bucket(name):
        assert name == storage.private_cloud_sync_bucket
        return world.bucket

    world.bucket = Restricted()
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=bucket))
    monkeypatch.setattr(go_session_audio, 'persist_sync_playback', record_projection_rebuild.persist_sync_playback)
    monkeypatch.setattr(record_projection_rebuild.jobs, 'preflight_projection', lambda *_: True)
    monkeypatch.setattr(
        record_projection_rebuild.conversations_db, 'get_conversation_raw_snapshot', lambda *a, **kw: world.row
    )
    monkeypatch.setattr(
        record_projection_rebuild.jobs,
        'apply_projection',
        lambda u, c, payload, **kw: world.row.update(payload) or True,
    )
    assert save()['saved'] == 1
    assert world.finished == 1
    assert all(name.startswith(f'chunks/{UID}/') for name in requests)
    assert requests.count(f'chunks/{UID}/{CID}/') == int(not merged)
    assert world.relisted == ([(UID, CID)] if merged else [])
    assert bool(world.row.get('audio_files')) == (not merged)


def test_merge_during_listing_defers_projection(world):
    # The list began before the merge. Its snapshot of audio_files still matches.
    world.row['sync_batch_session_id'] = fixture.CID
    world.row['sync_merged_from'] = ['other']
    assert (
        record_projection_rebuild.jobs.apply_projection(
            UID,
            fixture.CID,
            {'audio_files': [{'id': 'partial'}]},
            expected_audio_files=[],
            firestore_client=world.client,
            chunks_only=True,
        )
        is None
    )
    assert 'audio_files' not in world.row

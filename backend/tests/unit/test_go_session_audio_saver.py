from types import SimpleNamespace

import pytest

from tests.unit import test_go_session_audio as fixture
from tests.unit.test_go_session_audio import CID, Bucket, UID, SESSION, save, world as world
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
    handed_back = []
    monkeypatch.setattr(go_session_audio.go_session, 'hand_back_audio', lambda *owner: handed_back.append(owner))
    if merged:
        # Its conversation may hold raw audio. The repair queue is not drained, so nothing may be left to it.
        assert save() == {'stored': 2, 'handed_back': 1}
        assert (world.finished, world.relisted, handed_back) == (0, [], [(UID, SESSION)])
        assert all(name.startswith(f'chunks/{UID}/') for name in requests)
        assert f'chunks/{UID}/{CID}/' not in requests and not world.row.get('audio_files')
        # Cloud Run finds every piece saved, lists the conversation and frees the session.
        monkeypatch.delenv('GO_BATCH_AUDIO_SAVER_CHUNKS_ONLY')
        monkeypatch.setattr(go_session_audio, 'persist_sync_playback', lambda *a, **kw: world.projected.append(a[1]))
        assert save() == {'saved': 1}
        assert (world.finished, world.projected) == (1, [CID])
        return
    assert save()['saved'] == 1
    assert (world.finished, world.relisted, handed_back) == (1, [], [])
    assert all(name.startswith(f'chunks/{UID}/') for name in requests)
    assert requests.count(f'chunks/{UID}/{CID}/') == 1
    assert world.row['audio_files']


@pytest.mark.parametrize('listed', [False, True])
def test_a_save_is_paid_for_before_it_is_handed_back_and_only_then(world, monkeypatch, listed):
    """Cloud Run starts on it at once, and its work counts for the daily limit."""
    done = []
    monkeypatch.setattr(go_session_audio.Save, '_publish', lambda _save: 'handed_back')
    monkeypatch.setattr(go_session_audio.go_session, 'hand_back_audio', lambda *_: done.append('handed back'))
    if listed:
        world.listed.add(CID)
    save(before_hand_back=lambda: done.append('paid'))
    assert done == ([] if listed else ['paid', 'handed back'])


@pytest.mark.parametrize('outcome', ['deferred', 'error'])
def test_a_list_the_saver_could_not_write_is_handed_back(world, monkeypatch, outcome):
    monkeypatch.setenv('GO_BATCH_AUDIO_SAVER_CHUNKS_ONLY', 'true')
    monkeypatch.setattr(go_session_audio, '_go_only', lambda *_: True)
    monkeypatch.setattr(go_session_audio, 'persist_sync_playback', lambda *_, **__: outcome)
    handed_back = []
    monkeypatch.setattr(go_session_audio.go_session, 'hand_back_audio', lambda *owner: handed_back.append(owner))
    assert save() == {'stored': 2, 'handed_back': 1}
    # The pieces are recorded, and the session stays owed until Cloud Run has listed them.
    assert (len(world.states), world.finished, handed_back) == (2, 0, [(UID, SESSION)])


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

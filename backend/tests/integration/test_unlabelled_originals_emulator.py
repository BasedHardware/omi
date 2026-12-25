"""Original phone uploads that carry no conversation label, on the Firestore emulator with local buckets.

The real delete request, purge and batch purge runner decide from the intake, the ledger and the recordings.
"""

import asyncio
from datetime import datetime, timezone
import json
import time

from google.cloud import firestore
import pytest

from database import batch_unlabelled_originals as originals, conversations
from database.batch_kept_files import KEPT_FIELD, STATE_FIELD
from database.sync_content_documents import sync_content_document
from tests.integration.test_conversation_batch_purge_emulator import plane, route  # noqa: F401
from tests.integration.test_deleted_recording_text_emulator import (  # noqa: F401
    ALL,
    AT,
    MINUTE,
    OTHER,
    RID,
    SECRET,
    _batch,
    _batch_left,
    _card,
    _claim,
    _finish,
    _line,
    _recording,
    _row,
    _run_batch_purges,
    _said,
    delete,
    world,
)
from tests.integration.test_session_audio_purge_emulator import bucket  # noqa: F401
from utils.conversations.v3 import service
from utils.other import local_storage, storage
from utils.sync.assignment_errors import SyncAssignmentSuperseded

pytestmark = pytest.mark.integration


@pytest.fixture
def archive(world, monkeypatch):  # noqa: F811
    monkeypatch.setenv('BUCKET_PRIVATE_CLOUD_SYNC', 'private')
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', 'private')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    client = local_storage.create_storage_client()
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    return client.bucket('private')


def _original(plane, archive, name='file', **metadata):
    blob = archive.blob(f'raw-mobile-batch/{plane.uid}/{name}/digest.bin')
    blob.metadata = {'conversation_id': 'unknown', **metadata}
    blob.upload_from_string(b'synthetic speech')
    return blob


def _upload(plane, blob, fed, segment='unit', arrived=None, **result):
    """The completed upload that stored ``blob`` and fed the recordings ``fed``."""
    content_id = f'content-{segment}'
    plane.client.collection('batch_pipeline_prod_intakes').document(f'bp_{segment}').update(
        {
            'raw_capture_paths': [blob.name],
            'content_id': content_id,
            'upload_arrived_at': time.time() if arrived is None else arrived,
        }
    )
    done = {'failed_segments': 0, 'total_segments': 1, 'errors': [], 'new_memories': fed, 'updated_memories': []}
    sync_content_document(plane.client, plane.uid, content_id).set(
        {'status': 'completed', 'result': {**done, **result}}
    )


def _spoken(plane, rid, cid, segment):
    _recording(plane, [_claim(cid, 0, 5)], [_line(rid, 0)], rid=rid)
    _card(plane, cid, 0, 5, recordings=(rid,))
    _batch(plane, plane.files, rid, segment)


def _noted(plane, rid=RID):
    kept = _row(plane, rid).get().to_dict().get(KEPT_FIELD) or []
    return [(entry['path'], entry['content_id'], entry['reason']) for entry in kept]


def _settled(plane, rid=RID):
    """The last state of the recording. In every last state the sweep, which reads only pending rows, leaves it."""
    row = _row(plane, rid).get().to_dict()
    assert row['deleted'] is True and row['v3_audio_erased'] is True and row['v3_audio_purge_pending'] is False
    return row[STATE_FIELD]


def _counted(outcome):
    return originals.ORIGINALS.labels(outcome)._value.get()


@pytest.mark.parametrize('dispatched', [True, False])
def test_the_original_goes_with_the_only_recording_it_fed(
    world, archive, delete, monkeypatch, dispatched  # noqa: F811
):
    from utils import cloud_tasks

    monkeypatch.setattr(cloud_tasks, 'is_conversation_batch_purge_dispatch_configured', lambda: dispatched)
    _spoken(world, RID, 'card', 'unit')
    blob, unrelated = _original(world, archive), _original(world, archive, 'unrelated')
    _upload(world, blob, [RID])
    before = _counted('erased')
    delete('card')
    _finish(world, monkeypatch)
    assert not blob.exists() and unrelated.exists() and _counted('erased') == before + 1
    assert _noted(world) == [] and _settled(world) == 'erased' and SECRET not in _said(world)


def test_the_original_of_two_recordings_waits_for_the_second(world, archive, delete, monkeypatch):  # noqa: F811
    """Two units of one upload went to two recordings, which share its intake."""
    _spoken(world, RID, 'card', 'unit')
    _spoken(world, OTHER, 'living', 'living-unit')
    blob = _original(world, archive)
    _upload(world, blob, [RID, OTHER])
    intakes = world.client.collection('batch_pipeline_prod_intakes')
    intakes.document('bp_living-unit').delete()
    intakes.document('bp_unit').update({'segment_ids': ['unit', 'living-unit'], 'conversation_id': None})
    delete('card')
    _finish(world, monkeypatch)
    assert blob.exists() and intakes.document('bp_unit').get().to_dict()['raw_capture_paths'] == [blob.name]
    assert _noted(world) == [(blob.name, 'content-unit', 'kept_other_conversation')]
    assert _settled(world) == 'files_kept'
    delete('living')
    _finish(world, monkeypatch, OTHER)
    assert not blob.exists() and _noted(world) == [] == _noted(world, OTHER)
    assert _settled(world) == _settled(world, OTHER) == 'erased'


def test_an_original_that_another_upload_names_waits_for_its_living_recording(
    world, archive, delete, monkeypatch  # noqa: F811
):
    _spoken(world, RID, 'card', 'unit')
    _spoken(world, OTHER, 'living', 'living-unit')
    blob = _original(world, archive)
    _upload(world, blob, [RID])
    _upload(world, blob, [OTHER], segment='living-unit')
    before = _counted('kept_other_conversation')
    delete('card')
    _finish(world, monkeypatch)
    assert blob.exists() and _counted('kept_other_conversation') == before + 1
    assert _noted(world) == [(blob.name, 'content-unit', 'kept_other_conversation')]
    assert _settled(world) == 'files_kept'
    delete('living')
    _finish(world, monkeypatch, OTHER)
    assert not blob.exists() and _noted(world) == [] == _noted(world, OTHER)
    assert _settled(world) == _settled(world, OTHER) == 'erased'


def test_the_original_of_an_upload_that_never_landed_stays_for_the_living_recording_that_names_it(
    world, archive, delete, monkeypatch  # noqa: F811
):
    """The first upload was sent to the deleted recording and names no destination. The second one landed elsewhere."""
    _spoken(world, RID, 'card', 'unit')
    _spoken(world, OTHER, 'living', 'living-unit')
    blob = _original(world, archive)
    _upload(world, blob, [RID])
    _upload(world, blob, [OTHER], segment='living-unit')
    for table in ('jobs', 'results'):
        sent = {'conversation_id': RID, 'conversation_ids': firestore.DELETE_FIELD}
        sent['projection_binding'] = {'target_conversation_id': RID, 'owner_id': world.uid}
        world.client.collection(f'batch_pipeline_prod_{table}').document('unit').update(sent)
    world.client.collection('batch_pipeline_prod_artifacts').document('unit-result').update({'conversation_ids': [RID]})
    delete('card')
    _finish(world, monkeypatch)
    assert blob.exists() and _batch_left(world, world.files, 'living-unit') == ALL('living-unit')
    assert not _batch_left(world, world.files, 'unit') and SECRET in _said(world, OTHER)
    assert _noted(world) == [(blob.name, 'content-unit', 'kept_other_conversation')]
    assert _settled(world) == 'files_kept'


@pytest.mark.parametrize(
    'result, arrived',
    [
        ({'new_memories': []}, None),
        ({'deleted_output_segments': 1}, None),
        ({'superseded_segments': 1}, None),
        ({'failed_segments': 1}, None),
        ({}, time.time() + 86400),  # Stored a day before this upload arrived, so by another one.
    ],
    ids=['names nobody', 'lost a name', 'speech is elsewhere', 'not complete', 'older than its upload'],
)
def test_without_proof_the_original_stays_and_is_counted(
    world, archive, delete, monkeypatch, result, arrived  # noqa: F811
):
    _spoken(world, RID, 'card', 'unit')
    blob = _original(world, archive)
    _upload(world, blob, [RID], arrived=arrived, **result)
    before = _counted('kept_unproven')
    delete('card')
    _finish(world, monkeypatch)
    assert blob.exists() and _counted('kept_unproven') == before + 1
    # The intake is gone, and the recording says where the file is, and why. So it never counts as finished.
    assert _noted(world) == [(blob.name, 'content-unit', 'kept_unproven')] and _settled(world) == 'files_kept'
    assert not world.client.collection('batch_pipeline_prod_intakes').document('bp_unit').get().exists
    assert SECRET not in _said(world)


def test_a_kept_original_goes_with_a_later_deletion_once_it_is_proven(
    world, archive, delete, monkeypatch  # noqa: F811
):
    _spoken(world, RID, 'card', 'unit')
    _spoken(world, OTHER, 'unrelated', 'other-unit')
    blob = _original(world, archive)
    _upload(world, blob, [RID], failed_segments=1)
    delete('card')
    _finish(world, monkeypatch)
    assert blob.exists() and _settled(world) == 'files_kept'
    sync_content_document(world.client, world.uid, 'content-unit').update({'result.failed_segments': 0})
    delete('unrelated')
    _finish(world, monkeypatch, OTHER)
    assert not blob.exists() and _noted(world) == []
    assert _settled(world) == _settled(world, OTHER) == 'erased'


def test_a_recording_whose_original_stayed_is_left_by_the_sweep_and_refuses_late_uploads(
    world, archive, delete, monkeypatch  # noqa: F811
):
    _spoken(world, RID, 'card', 'unit')
    _upload(world, _original(world, archive), [RID], failed_segments=1)
    delete('card')
    _finish(world, monkeypatch)
    row, purged = _row(world, RID).get().to_dict(), []
    monkeypatch.setattr(service, 'purge_audio', lambda uid, rid: purged.append((uid, rid)))
    asyncio.run(service._sweep_audio_purges(world.client, datetime.now(timezone.utc)))
    assert (world.uid, RID) not in purged and _settled(world) == 'files_kept'
    late = {'recording': True, 'source': 'omi', 'status': 'completed', 'data_protection_level': 'enhanced'}
    late |= {'started_at': AT, 'finished_at': AT + 5 * MINUTE, 'transcript_segments': [_line('late', 0)]}
    for incoming, target in ((RID, None), ('late', RID)):
        with pytest.raises(SyncAssignmentSuperseded):
            conversations.assign_sync_conversation(
                world.uid, {**late, 'id': incoming}, target_id=target, firestore_client=world.client
            )
    assert _row(world, RID).get().to_dict() == row


def test_a_deletion_that_is_not_the_owners_keeps_the_original(world, archive, monkeypatch):  # noqa: F811
    from database import conversation_tombstones

    _spoken(world, RID, 'card', 'unit')
    blob = _original(world, archive)
    _upload(world, blob, [RID])
    conversation_tombstones.record_deletion(world.uid, 'card')
    conversation_tombstones.record_deletion(world.uid, RID)
    _run_batch_purges(monkeypatch, world)
    assert blob.exists()


def test_a_labelled_original_is_left_to_its_label(world, archive, delete, monkeypatch):  # noqa: F811
    _spoken(world, RID, 'card', 'unit')
    blob = _original(world, archive, conversation_id=OTHER, conversation_ids=json.dumps([OTHER]))
    _upload(world, blob, [RID])
    delete('card')
    _finish(world, monkeypatch)
    assert blob.exists()


def test_an_unreadable_label_keeps_the_original_and_the_deletion_open(
    world, archive, delete, monkeypatch  # noqa: F811
):
    _spoken(world, RID, 'card', 'unit')
    blob = _original(world, archive, conversation_ids='[')
    _upload(world, blob, [RID])
    delete('card')
    with pytest.raises(originals.OriginalLabelUnreadable):
        _finish(world, monkeypatch)
    intake = world.client.collection('batch_pipeline_prod_intakes').document('bp_unit').get()
    assert blob.exists() and intake.exists


def test_a_crash_while_erasing_keeps_the_link(world, archive, delete, monkeypatch):  # noqa: F811
    from utils.batch_pipeline import retention

    _spoken(world, RID, 'card', 'unit')
    blob = _original(world, archive)
    _upload(world, blob, [RID])
    delete('card')
    real = retention.delete_batch_object

    def broken(uid, uri, **kwargs):
        if 'raw-mobile-batch' in uri:
            raise RuntimeError('synthetic crash')
        return real(uid, uri, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(retention, 'delete_batch_object', broken)
        with pytest.raises(RuntimeError, match='synthetic crash'):
            _finish(world, monkeypatch)
    assert blob.exists()
    assert world.client.collection('batch_pipeline_prod_intakes').document('bp_unit').get().exists


def test_a_hold_placed_between_two_kept_originals_saves_the_second(world, archive, delete, monkeypatch):  # noqa: F811
    """Each file takes the account gate anew, and the gate reads the hold."""
    from database import legal_holds
    from utils.batch_pipeline import retention

    _spoken(world, RID, 'card', 'unit')
    _spoken(world, OTHER, 'unrelated', 'other-unit')
    first, second = _original(world, archive, 'first'), _original(world, archive, 'second')
    _upload(world, first, [RID], failed_segments=1)
    intake = world.client.collection('batch_pipeline_prod_intakes').document('bp_unit')
    intake.update({'raw_capture_paths': [first.name, second.name]})
    delete('card')
    _finish(world, monkeypatch)
    assert first.exists() and second.exists() and _settled(world) == 'files_kept'
    sync_content_document(world.client, world.uid, 'content-unit').update({'result.failed_segments': 0})
    delete('unrelated')
    legal_holds.place_legal_hold(world.uid, issuer='legal_hold_service', active=False)
    hold = world.client.collection(legal_holds.LEGAL_HOLDS_COLLECTION).document(world.uid)
    released, real = hold.get().to_dict(), retention.delete_batch_object

    def held_after_the_first(uid, uri, **kwargs):
        done = real(uid, uri, **kwargs)
        if 'raw-mobile-batch' in uri:
            hold.set({**released, 'active': True})
        return done

    with monkeypatch.context() as during:
        during.setattr(retention, 'delete_batch_object', held_after_the_first)
        with pytest.raises(legal_holds.LegalHoldActive):
            _finish(world, monkeypatch, OTHER)
    assert [first.exists(), second.exists()].count(True) == 1 and _settled(world) == 'files_kept'
    assert _row(world, OTHER).get().to_dict()['v3_audio_purge_pending'] is True
    hold.set(released)
    _finish(world, monkeypatch, OTHER)
    assert not first.exists() and not second.exists()
    assert _settled(world) == _settled(world, OTHER) == 'erased'

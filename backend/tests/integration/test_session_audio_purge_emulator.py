"""The audio-only erasures owed by deletes and playable-audio saves, on the Firestore emulator.

Real transactions, dispatch query, account gate and legal hold. The bucket is local storage. Run as
``test_conversation_batch_purge_emulator.py`` says.
"""

import asyncio
import itertools
import threading
import time
from datetime import timedelta, datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from google.api_core.exceptions import GoogleAPICallError, InvalidArgument
from google.cloud import firestore
import pytest

from database import recording_purge_proof as release_proof

from database import conversation_batch_purge_jobs, conversation_merge_jobs, conversation_tombstones, legal_holds
from database import merged_sources, review_overlay_merge
from database import session_audio_purge_jobs as jobs
from database.privacy_check_metrics import SESSION_AUDIO_PURGE_PASSES
from routers import users as users_router
from tests.integration.test_conversation_batch_purge_emulator import plane, route  # noqa: F401
from testing.firestore_read_budget import delta_reads, snapshot_reads
from tests.support.pre_coalescing_worker import load_worker
from tests.support.purge_dispatch import purge_tasks  # noqa: F401  (pytest fixture)
from utils import cloud_tasks
from utils.batch_pipeline import go_session_audio
from utils.conversations import deletion_batch_purge, merge_conversations
from utils.conversations.v3 import service
from utils.other import storage
from utils.other.local_storage import LocalStorageClient
from utils.sync.assignment import _donor_redirect_patch

pytestmark = pytest.mark.integration
CID, OTHER = 'conversation', 'other'


@pytest.fixture
def bucket(monkeypatch, tmp_path):
    local = LocalStorageClient(tmp_path / 'audio')
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', 'private')
    monkeypatch.setattr(storage, '_get_storage_client', lambda: local)
    return local.bucket('private')


@pytest.fixture
def sent(purge_tasks):  # noqa: F811  (pytest fixture)
    return purge_tasks


def _store(plane, bucket, cid):
    blob = bucket.blob(f'chunks/{plane.uid}/{cid}/1790000000.000.opus')
    blob.upload_from_string(b'synthetic audio')
    return blob


def _row(plane, cid):
    return plane.client.document(f'users/{plane.uid}/conversations/{cid}')


def _owed(plane, job):
    return plane.client.collection(conversation_batch_purge_jobs.SESSION_AUDIO_COLLECTION).document(job)


def _pass(sent):
    """One dispatcher pass, then the handler for each task it sent."""
    sent.clear()
    deletion_batch_purge.reconcile_conversation_batch_purges()
    outcomes = []
    for task in sent:
        if task.get('session_audio'):
            outcomes.append(_deliver(task))
    return outcomes


def _deliver(task):
    async def body():
        return {'job_id': task['job_id'], 'generation': task['generation'], 'kind': 'session_audio'}

    response = asyncio.run(users_router.run_conversation_batch_purge(SimpleNamespace(json=body), 0))
    return response.status_code, response.body.decode()


def _due(plane, job, age=timedelta(0)):
    """The row is due, and was written ``age`` ago."""
    now = jobs._now()
    _owed(plane, job).update({'due_at': now - timedelta(seconds=1), 'armed_at': now - age})


def test_only_the_audio_of_the_removed_conversation_is_erased(plane, bucket, sent):
    for cid in (CID, OTHER):
        _row(plane, cid).set({'id': cid, 'status': 'completed'})
    removed, kept = _store(plane, bucket, CID), _store(plane, bucket, OTHER)
    job = jobs.owe(plane.uid, CID, due_in_seconds=0)
    other = jobs.owe(plane.uid, OTHER, due_in_seconds=0)
    later = jobs.owe(plane.uid, CID, due_in_seconds=3600)
    memory = plane.client.document(f'users/{plane.uid}/memories/m1')
    task = plane.client.document(f'users/{plane.uid}/action_items/a1')
    for ref in (memory, task):
        ref.set({'conversation_id': CID})
    plane.client.document(f'users/{plane.uid}/deleted_conversations/{CID}').set({'conversation_id': CID})

    outcomes = _pass(sent)
    assert sorted(body.split('"outcome":"')[1][:4] for _status, body in outcomes) == ['eras', 'kept']
    assert not removed.exists() and kept.exists()
    assert memory.get().exists and task.get().exists and _row(plane, CID).get().exists
    row = _owed(plane, job).get().to_dict()
    assert row['last_outcome'] == 'erased' and row['due_at'] == row['armed_at'] + jobs.PASSES[0]
    assert _owed(plane, other).get().to_dict()['last_outcome'] == 'kept'
    assert _owed(plane, later).get().exists  # Not due, so not sent.
    jobs.retire(later)
    assert not _owed(plane, later).get().exists
    assert _pass(sent) == []
    landed = _store(plane, bucket, CID)
    _due(plane, job, age=jobs.PASSES[-1])
    assert '"erased"' in _pass(sent)[0][1]
    assert not landed.exists() and kept.exists() and not _owed(plane, job).get().exists


def test_a_legal_hold_and_a_running_account_wipe_both_stop_the_erasure(plane, bucket, sent):
    audio = _store(plane, bucket, CID)  # Its conversation has no row.
    job = jobs.owe(plane.uid, CID, due_in_seconds=0)
    legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service')
    assert '"held"' in _pass(sent)[0][1] and audio.exists()
    legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service', active=False)

    legal_holds.acquire_destructive_operation(plane.uid, kind='account_deletion', token='wipe')
    _due(plane, job)
    assert _pass(sent)[0][0] == 500 and audio.exists() and _owed(plane, job).get().exists
    legal_holds.finish_destructive_operation(plane.uid, kind='account_deletion', token='wipe', outcome='completed')

    legal_holds.acquire_destructive_operation(plane.uid, kind='audio_conversation_deletion', token='peer')
    _due(plane, job)
    assert '"busy"' in _pass(sent)[0][1] and audio.exists()
    legal_holds.finish_destructive_operation(
        plane.uid, kind='audio_conversation_deletion', token='peer', outcome='completed'
    )
    _due(plane, job)
    assert '"erased"' in _pass(sent)[0][1] and not audio.exists()
    _due(plane, job, age=jobs.PASSES[-1])
    assert '"erased"' in _pass(sent)[0][1] and not _owed(plane, job).get().exists


def test_an_obligation_outlives_the_account_wipe_and_erases_what_landed_after_it(plane, bucket, sent):
    from database._client import delete_collection_recursive

    _row(plane, CID).set({'id': CID, 'status': 'completed'})
    job = jobs.owe(plane.uid, CID, due_in_seconds=0)
    for collection in plane.client.document(f'users/{plane.uid}').collections():
        delete_collection_recursive(collection, client=plane.client)
    plane.client.document(f'account_deletions/{plane.uid}').set({'wipe_status': 'completed'})
    late = _store(plane, bucket, CID)
    assert '"erased"' in _pass(sent)[0][1] and not late.exists()
    later = _store(plane, bucket, CID)
    _due(plane, job, age=jobs.PASSES[-1])
    assert '"erased"' in _pass(sent)[0][1]
    assert not later.exists() and not _owed(plane, job).get().exists


def _purge_world(plane, monkeypatch):
    """What a survivor's purge reaches outside Firestore and the bucket. Returns the sessions Go Batch closed."""
    closed = []
    monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
    monkeypatch.setattr(service.batch_go_privacy, 'close_conversation', lambda _uid, cid: closed.append(cid) or True)
    monkeypatch.setattr(
        service.conversations_db, 'update_conversation', lambda _uid, cid, row, **_kw: _row(plane, cid).update(row)
    )
    return closed


@pytest.mark.parametrize('survivor_deleted', [True, False])
def test_a_merged_recording_loses_its_saved_audio_only_with_its_survivor(
    plane, bucket, sent, monkeypatch, survivor_deleted
):
    """The survivor's real purge and claim transaction, then a late upload under the source."""
    _purge_world(plane, monkeypatch)
    source = {'id': CID, 'status': 'completed', 'recording': True, 'sync_batch_session_id': 'go'}
    _row(plane, CID).set({**source, **_donor_redirect_patch(source, 'survivor')})
    claims = [] if survivor_deleted else [{'conversation_id': 'card'}]
    survivor = {'id': 'survivor', 'status': 'completed', 'recording': True, 'sync_merged_from': [CID]}
    _row(plane, 'survivor').set({**survivor, 'claims': claims, 'v3_audio_purge_pending': not claims})
    saved = _store(plane, bucket, CID)
    job = jobs.owe(plane.uid, CID, due_in_seconds=0)
    service.purge_audio(plane.uid, 'survivor')
    assert saved.exists() != survivor_deleted
    late = _store(plane, bucket, CID)
    assert ('"erased"' if survivor_deleted else '"kept"') in _pass(sent)[0][1]
    assert late.exists() != survivor_deleted and _owed(plane, job).get().exists


@pytest.mark.parametrize('repointed', [False, True])
@pytest.mark.parametrize('survivor_deleted', [True, False])
def test_audio_saved_under_a_recording_that_was_merged_later_goes_with_the_last_survivor(
    plane, bucket, sent, monkeypatch, survivor_deleted, repointed
):
    """A Go session merges into ``middle``, its audio is saved there, then ``middle`` merges into ``survivor``."""
    closed = _purge_world(plane, monkeypatch)
    recording = {'status': 'completed', 'recording': True}
    source, middle = {**recording, 'id': CID, 'sync_batch_session_id': 'go'}, {**recording, 'id': 'middle'}
    _row(plane, CID).set({**source, **_donor_redirect_patch(source, 'middle')})
    _row(plane, 'middle').set({**middle, 'sync_merged_from': [CID]})
    state, target, _ = go_session_audio._target(plane.client, plane.uid, 'go', CID)
    assert (state, target) == ('live', 'middle')
    saved = _store(plane, bucket, target)
    job = jobs.owe(plane.uid, target, due_in_seconds=0)

    _row(plane, 'middle').update(_donor_redirect_patch(middle, 'survivor'))
    if repointed:  # Some merges move every earlier redirect to the new survivor.
        _row(plane, CID).update({'sync_merged_into': 'survivor'})
    claims = [] if survivor_deleted else [{'conversation_id': 'card'}]
    survivor = {**recording, 'id': 'survivor', 'sync_merged_from': [CID, 'middle'], 'claims': claims}
    _row(plane, 'survivor').set({**survivor, 'v3_audio_purge_pending': not claims})
    memory = plane.client.document(f'users/{plane.uid}/memories/m1')
    memory.set({'conversation_id': 'middle'})
    service.purge_audio(plane.uid, 'survivor')
    assert saved.exists() != survivor_deleted
    assert closed == ([CID] if survivor_deleted else [])  # ``middle`` is no Go session.
    late = _store(plane, bucket, target)
    assert ('"erased"' if survivor_deleted else '"kept"') in _pass(sent)[0][1]
    assert late.exists() != survivor_deleted and _owed(plane, job).get().exists
    assert memory.get().exists and _row(plane, 'middle').get().exists


def _deleted_recording(plane, monkeypatch):
    """``CID`` (Go) merged into ``middle``, ``middle`` into ``survivor``, whose last card is deleted."""
    _purge_world(plane, monkeypatch)
    monkeypatch.setattr(cloud_tasks, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
    recording = {'status': 'completed', 'recording': True}
    source, middle = {**recording, 'id': CID, 'sync_batch_session_id': 'go'}, {**recording, 'id': 'middle'}
    _row(plane, CID).set({**source, **_donor_redirect_patch(source, 'middle')})
    _row(plane, 'middle').set({**middle, 'sync_merged_from': [CID], **_donor_redirect_patch(middle, 'survivor')})
    survivor = {**recording, 'id': 'survivor', 'sync_merged_from': [CID, 'middle'], 'claims': []}
    _row(plane, 'survivor').set({**survivor, 'v3_audio_purge_pending': True})


def _the_owed_row(plane):
    stream = plane.client.collection(conversation_batch_purge_jobs.SESSION_AUDIO_COLLECTION).stream()
    (snapshot,) = (row for row in stream if not row.to_dict().get('originals'))
    return snapshot.id, snapshot.to_dict()


@pytest.mark.parametrize(
    'lands, under',
    [
        ('during the first erase', 'survivor'),
        *itertools.product(['before the first pass', 'before the last pass'], [CID, 'middle', 'survivor']),
    ],
)
def test_audio_that_lands_after_the_last_card_is_gone_is_erased(plane, bucket, sent, monkeypatch, lands, under):
    _deleted_recording(plane, monkeypatch)
    for cid in (CID, 'middle', 'survivor'):
        _store(plane, bucket, cid)
    unrelated = _store(plane, bucket, OTHER)
    original = bucket.blob(f'raw-sync/{plane.uid}/original.bin')
    original.upload_from_string(b'original')
    held = lambda: {blob.name.split('/')[2] for blob in bucket.list_blobs(prefix=f'chunks/{plane.uid}/')} - {OTHER}
    if lands == 'during the first erase':
        erase = storage.delete_conversation_chunks

        def landing(uid, cid):  # A copy that began before the delete ends once its source has been read.
            if cid == 'middle':
                _store(plane, bucket, 'survivor')
            erase(uid, cid)

        monkeypatch.setattr(storage, 'delete_conversation_chunks', landing)
    service.purge_audio(plane.uid, 'survivor')
    assert held() == set() and not _row(plane, 'survivor').get().to_dict()['v3_audio_purge_pending']
    job, row = _the_owed_row(plane)
    assert row['conversation_ids'] == [CID, 'middle', 'survivor']
    assert row['due_at'] == row['armed_at'] + jobs.PASSES[0] and _pass(sent) == []

    if lands == 'before the first pass':
        _store(plane, bucket, under)
    _due(plane, job, age=jobs.PASSES[0])
    ((status, body),) = _pass(sent)
    assert status == 200 and '"erased"' in body and held() == set()
    row = _owed(plane, job).get().to_dict()
    assert row['due_at'] == row['armed_at'] + jobs.PASSES[1]

    if lands == 'before the last pass':
        _store(plane, bucket, under)
    task = {'job_id': job, 'generation': row['generation'], 'session_audio': True}
    assert '"erased"' in _deliver(task)[1] and _owed(plane, job).get().exists  # The same task once more.
    if lands == 'before the last pass':
        _store(plane, bucket, under)
    _due(plane, job, age=jobs.PASSES[1])
    assert '"erased"' in _pass(sent)[0][1] and held() == set() and not _owed(plane, job).get().exists
    assert unrelated.exists() and original.exists()


@pytest.mark.parametrize('age', jobs.PASSES)
def test_a_legal_hold_placed_after_the_first_erase_stops_a_later_pass(plane, bucket, sent, monkeypatch, age):
    _deleted_recording(plane, monkeypatch)
    service.purge_audio(plane.uid, 'survivor')
    job, _ = _the_owed_row(plane)
    late = _store(plane, bucket, 'survivor')
    legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service')
    _due(plane, job, age=age)
    assert '"held"' in _pass(sent)[0][1] and late.exists()
    legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service', active=False)
    _due(plane, job, age=age)
    assert '"erased"' in _pass(sent)[0][1] and not late.exists()


@pytest.mark.parametrize('cascade', ['true', 'false'])
def test_the_delete_request_owes_the_later_erasures_of_a_conversation_and_its_sources(
    plane, route, bucket, sent, monkeypatch, cascade
):
    monkeypatch.setattr(
        route.routes, 'delete_conversation_and_frame_evidence', lambda _uid, cid: _row(plane, cid).delete()
    )
    _row(plane, 'source').set({'id': 'source', 'deleted': True, 'sync_merged_into': CID})
    _row(plane, CID).set({'id': CID, 'status': 'completed', 'sync_merged_from': ['source', 'lost']})
    with TestClient(route.app) as client:
        assert client.delete(f'/v1/conversations/{CID}?cascade={cascade}').status_code == 204
        job, row = _the_owed_row(plane)
        assert row['conversation_ids'] == ['source', CID]
        mark = plane.client.document(f'users/{plane.uid}/deleted_conversations/{CID}')
        assert mark.get().to_dict()[jobs.UNRESOLVED_SOURCES] == ['lost']
        assert client.delete(f'/v1/conversations/{CID}?cascade={cascade}').status_code == 204
    assert _the_owed_row(plane) == (job, row)
    # The delete of the merged source itself adds nothing: it is on the list above.
    with deletion_batch_purge.deferred_batch_purges(plane.uid):
        conversation_tombstones.record_deletion(plane.uid, 'source')
    _row(plane, 'source').delete()
    assert _the_owed_row(plane) == (job, row)
    late = [_store(plane, bucket, cid) for cid in ('source', CID)]
    _due(plane, job, age=jobs.PASSES[-1])
    assert '"erased"' in _pass(sent)[0][1] and not any(blob.exists() for blob in late)


def test_a_delete_of_a_full_row_hides_it_and_writes_down_the_source_it_cannot_place(plane, bucket, sent):
    _row(plane, 'source').set({'id': 'source', 'deleted': True, 'sync_merged_into': CID})
    row = {'id': CID, 'structured': {'title': 'synthetic'}, 'transcript_segments': [{'text': 'synthetic'}]}
    row.update({'sync_merged_from': ['source', 'lost'], 'right': 'x' * (500 << 10)})
    low, high = 500 << 10, 600 << 10
    while low + 1 < high:  # to the last byte, so that the row has no room for the flag
        middle = (low + high) // 2
        try:
            _row(plane, CID).set({**row, 'left': 'x' * middle})
            low = middle
        except InvalidArgument:
            high = middle
    _row(plane, CID).set({**row, 'left': 'x' * low})
    mark, marks = plane.client.document(f'users/{plane.uid}/deleted_conversations/{CID}'), []
    for _repeat in range(2):
        with deletion_batch_purge.deferred_batch_purges(plane.uid):
            conversation_tombstones.record_deletion(plane.uid, CID, expected_exists=True)
        marks.append(mark.get().to_dict())
        assert _the_owed_row(plane)[1]['conversation_ids'] == ['source', CID]
    hidden = _row(plane, CID).get().to_dict()
    assert hidden['deleted'] is True and not {'structured', 'transcript_segments'} & hidden.keys()
    assert marks[0] == marks[1] and marks[0][jobs.UNRESOLVED_SOURCES] == ['lost'] and marks[0]['deleted_at']


def _listing(field, cid):
    row = [cid]
    for key in reversed(field.split('.')):
        row = {key: row}
    return row


@pytest.fixture
def lost_source(plane, monkeypatch):
    """A deleted conversation that lists a source with no row and no mark."""
    monkeypatch.setattr('database._client.db', plane.client)
    monkeypatch.setattr(cloud_tasks, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
    _row(plane, CID).set({'id': CID, 'deleted': True, 'sync_merged_from': ['lost']})
    return lambda: merged_sources.claim(plane.uid, CID, ['lost'])


@pytest.mark.parametrize('field', merged_sources.LISTS)
def test_a_source_that_a_living_conversation_lists_stays_and_later_passes_ask_again(
    plane, bucket, sent, lost_source, field
):
    _row(plane, OTHER).set({'id': OTHER, 'deleted': False, **_listing(field, 'lost')})
    mark = plane.client.document(f'users/{plane.uid}/deleted_conversations/lost')
    assert lost_source() == [] and not mark.get().exists
    _row(plane, OTHER).update({'deleted': True})
    assert lost_source() == ['lost'] == lost_source()
    assert mark.get().to_dict()[jobs.ERASED_WITH] == CID
    job, row = _the_owed_row(plane)
    assert row['conversation_ids'] == ['lost'] and row['due_at'] == row['armed_at'] + jobs.PASSES[0]
    late = _store(plane, bucket, 'lost')
    _row(plane, OTHER).update({'deleted': False})
    _due(plane, job, age=jobs.PASSES[0])
    assert '"kept"' in _pass(sent)[0][1] and late.exists()
    _row(plane, OTHER).delete()
    _due(plane, job, age=jobs.PASSES[1])
    assert '"erased"' in _pass(sent)[0][1] and not late.exists()


def test_a_source_is_decided_once_no_merge_can_move_it(plane, lost_source):
    merge_job = plane.client.collection(conversation_merge_jobs.COLLECTION).document(f'merge-{plane.uid}')
    merge_job.set(
        {
            'uid': plane.uid,
            'kind': conversation_merge_jobs.KIND,
            'status': 'leased',
            'conversation_ids': ['lost', OTHER],
        }
    )
    mark = plane.client.document(f'users/{plane.uid}/deleted_conversations/lost')
    with pytest.raises(conversation_tombstones.SourcesUndecided):
        lost_source()
    assert not mark.get().exists
    merge_job.update({'status': 'dead_letter'})
    assert lost_source() == ['lost'] and mark.get().exists
    merge_job.delete()


def test_a_list_written_while_the_source_is_decided_comes_wholly_before_or_after(plane, lost_source, monkeypatch):
    listed, row = merged_sources.listed_by_a_living, {'id': OTHER, 'sync_merged_from': ['lost']}

    def write():
        while not _row(plane, OTHER).get().exists:
            try:
                _row(plane, OTHER).set(row)
            except GoogleAPICallError:
                time.sleep(0.1)  # The emulator refuses a write that a transaction's read has locked.

    writer = threading.Thread(target=write, daemon=True)

    def while_another_conversation_starts_to_list_it(*args):
        answer = listed(*args)
        if writer.ident is None:
            writer.start()
            writer.join(3)
        return answer

    monkeypatch.setattr(merged_sources, 'listed_by_a_living', while_another_conversation_starts_to_list_it)
    claimed = lost_source()
    writer.join(60)
    mark = plane.client.document(f'users/{plane.uid}/deleted_conversations/lost').get()
    if mark.exists:  # No merge moves a source that has the mark.
        assert claimed == ['lost'] and _row(plane, OTHER).get().create_time > mark.create_time
    else:
        assert claimed == []


def test_a_v3_delete_owes_one_row_for_the_card_and_its_recording(plane, route, bucket, sent, monkeypatch):
    """The real delete request, claim release and purge, then both passes and what they read."""
    _purge_world(plane, monkeypatch)
    monkeypatch.setattr(cloud_tasks, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
    monkeypatch.setattr(
        route.routes, 'delete_conversation_and_frame_evidence', lambda _uid, cid: _row(plane, cid).delete()
    )
    start, claims = jobs._now(), []
    for minute, cid in enumerate(('first', 'last')):
        begin, end = start + timedelta(minutes=minute), start + timedelta(minutes=minute + 1)
        claims.append({'conversation_id': cid, 'start': begin, 'end': end})
        card = {'v3_derived': True, 'v3_recording_ids': ['recording'], 'started_at': begin, 'finished_at': end}
        _row(plane, cid).set({'id': cid, 'status': 'completed', **card})
    _row(plane, 'recording').set({'id': 'recording', 'status': 'completed', 'recording': True, 'claims': claims})
    rows = lambda: {
        tuple(row.to_dict()['conversation_ids'])
        for row in plane.client.collection(conversation_batch_purge_jobs.SESSION_AUDIO_COLLECTION).stream()
    }
    with TestClient(route.app) as client:
        assert client.delete('/v1/conversations/first?cascade=false').status_code == 204
        service.purge_audio(plane.uid, 'recording')
        assert rows() == {('first',)}  # Another card still shows the recording.
        assert client.delete('/v1/conversations/last?cascade=false').status_code == 204
        assert rows() == {('first',), ('last',)}
    service.purge_audio(plane.uid, 'recording')
    assert rows() == {('first', 'last', 'recording')}
    job, _ = _the_owed_row(plane)

    unrelated, reads = _store(plane, bucket, OTHER), []
    for age in jobs.PASSES:
        late = [_store(plane, bucket, cid) for cid in ('first', 'last', 'recording')]
        _due(plane, job, age=age)
        before = snapshot_reads()
        assert '"erased"' in _pass(sent)[0][1] and not any(blob.exists() for blob in late)
        by_caller = delta_reads(before).by_caller.items()
        reads.append(sum(n for caller, n in by_caller if '.session_audio_purge_jobs:' in caller or 'legal_h' in caller))
    assert rows() == set() and unrelated.exists()
    # The row twice, the two absent cards and the recording with their tombstones, the hold and the gate twice. The scan
    # and the dispatch claim add two, shared here with the batch purges.
    assert reads == [11, 11]


def test_the_later_erasures_cover_a_merged_card_and_only_the_recording_nobody_plays(plane, bucket, sent, monkeypatch):
    _purge_world(plane, monkeypatch)
    monkeypatch.setattr(cloud_tasks, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
    start, claims = jobs._now(), {}
    for minute, cid in enumerate((CID, OTHER)):
        begin, end = start + timedelta(minutes=minute), start + timedelta(minutes=minute + 1)
        claims[cid] = {'conversation_id': cid, 'start': begin, 'end': end}
        card = {'v3_derived': True, 'v3_recording_ids': ['own', 'shared'], 'started_at': begin, 'finished_at': end}
        _row(plane, cid).set({'id': cid, 'status': 'completed', **card})
    _row(plane, CID).update({'sync_merged_from': ['source']})
    _row(plane, 'source').set({'id': 'source', 'deleted': True, 'sync_merged_into': CID})
    for rid, held in (('own', [claims[CID]]), ('shared', list(claims.values()))):
        _row(plane, rid).set({'id': rid, 'status': 'completed', 'recording': True, 'claims': held})
    shared = _store(plane, bucket, 'shared')
    for _repeat in range(2):
        with deletion_batch_purge.deferred_batch_purges(plane.uid):
            conversation_tombstones.record_deletion(plane.uid, CID, expected_exists=True)
    for cid in (CID, 'source'):
        _row(plane, cid).delete()
    conversation_tombstones.record_deletion(plane.uid, 'source')
    for rid in ('own', 'shared'):
        service.purge_audio(plane.uid, rid)
    collection = plane.client.collection(conversation_batch_purge_jobs.SESSION_AUDIO_COLLECTION)
    owed = {row.id: row.to_dict()['conversation_ids'] for row in collection.stream()}
    assert sorted(owed.values()) == [['own'], ['source', CID]]
    for age in jobs.PASSES:
        late = [_store(plane, bucket, cid) for cid in ('own', 'source', CID)]
        for job in owed:
            _due(plane, job, age=age)
        outcomes = _pass(sent)
        assert len(outcomes) == 2 and all('"erased"' in body for _, body in outcomes)
        assert not any(blob.exists() for blob in late) and shared.exists()
    assert not list(collection.stream())


@pytest.fixture
def merge(monkeypatch, bucket):
    """The real cleanup of a manual merge. Only memory, vector, search and notification services are stubbed."""
    monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
    monkeypatch.setattr(merge_conversations, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
    monkeypatch.setattr(merge_conversations, 'private_cloud_sync_bucket', 'private')
    monkeypatch.setattr(merge_conversations, '_get_storage_client', lambda: storage._get_storage_client())
    monkeypatch.setattr(merge_conversations, 'retraction_can_be_skipped', lambda *a, **k: True)
    for name in ('MemoryService', 'delete_vector', 'delete_action_item_vectors_batch'):
        monkeypatch.setattr(merge_conversations, name, MagicMock())
    return merge_conversations


def _merging(plane, bucket, **source):
    """``CID`` is being merged into ``merged``, which holds its own copy."""
    _row(plane, CID).set({'id': CID, 'status': 'merging', 'merge_job_id': 'job', **source})
    _row(plane, 'merged').set({'id': 'merged', 'status': 'completed'})
    return _store(plane, bucket, CID), _store(plane, bucket, 'merged')


def _owed_rows(plane):
    rows = plane.client.collection(conversation_batch_purge_jobs.SESSION_AUDIO_COLLECTION).stream()
    return [row.to_dict() for row in rows if not row.to_dict().get('originals')]


def test_a_copy_into_a_merged_source_goes_with_the_first_later_pass(plane, bucket, sent, merge):
    first, merged = _merging(plane, bucket)
    merge.delete_merged_source(plane.uid, CID, 'merged')
    assert not first.exists() and merged.exists() and not _row(plane, CID).get().exists
    _store(plane, bucket, 'donor')
    merge.copy_sync_bridge_audio(plane.uid, 'donor', CID)
    assert first.exists()
    job, row = _the_owed_row(plane)
    assert row['conversation_ids'] == [CID] and _pass(sent) == []
    for age in jobs.PASSES:
        _due(plane, job, age=age)
        assert '"erased"' in _pass(sent)[0][1] and not first.exists() and merged.exists()
        _store(plane, bucket, CID)
    assert _owed_rows(plane) == []


@pytest.mark.parametrize('survivor_deleted', [False, True])
def test_a_source_kept_as_a_redirect_keeps_its_audio_only_as_long_as_the_merged_conversation(
    plane, bucket, sent, merge, survivor_deleted
):
    """The bridge can still carry audio from a redirect to the conversation it leads to."""
    first, merged = _merging(plane, bucket, sync_batch_session_id='go')
    merge.delete_merged_source(plane.uid, CID, 'merged')
    assert not first.exists() and _row(plane, CID).get().to_dict()['sync_merged_into'] == 'merged'
    job, row = _the_owed_row(plane)
    assert row['conversation_ids'] == [CID]
    _store(plane, bucket, CID)
    if survivor_deleted:
        with deletion_batch_purge.deferred_batch_purges(plane.uid):
            conversation_tombstones.record_deletion(plane.uid, 'merged')
        for cid in (CID, 'merged'):
            _row(plane, cid).delete()
    _due(plane, job, age=jobs.PASSES[0])
    assert ('"erased"' if survivor_deleted else '"kept"') in _pass(sent)[0][1]
    assert first.exists() != survivor_deleted and merged.exists()


@pytest.mark.parametrize('bound', [{}, {'sync_batch_session_id': 'go'}], ids=['removed', 'redirect'])
def test_a_merge_that_fails_and_is_retried_owes_one_obligation(plane, bucket, sent, monkeypatch, merge, bound):
    first, merged = _merging(plane, bucket, **bound)
    with monkeypatch.context() as failing:
        failing.setattr(merge, 'delete_conversation_audio_files', MagicMock(side_effect=RuntimeError('unavailable')))
        with pytest.raises(RuntimeError, match='unavailable'):
            merge.delete_merged_source(plane.uid, CID, 'merged')
    assert _owed_rows(plane) == [] and _pass(sent) == []
    assert first.exists() and _row(plane, CID).get().to_dict()['status'] == 'merging'

    merge.delete_merged_source(plane.uid, CID, 'merged')
    owed = _the_owed_row(plane)
    merge._delete_document(plane.uid, CID, 'merged')  # The retry of a commit whose answer was lost.
    assert _the_owed_row(plane) == owed and merged.exists()


def test_a_merged_source_that_exists_again_keeps_its_audio(plane, bucket, sent, merge):
    _merging(plane, bucket)
    merge.delete_merged_source(plane.uid, CID, 'merged')
    job, _ = _the_owed_row(plane)
    _row(plane, CID).set({'id': CID, 'status': 'completed'})
    audio = _store(plane, bucket, CID)
    _due(plane, job, age=jobs.PASSES[0])
    assert '"kept"' in _pass(sent)[0][1] and audio.exists()


def test_a_merge_keeps_the_sources_a_delete_of_the_same_conversation_already_listed(plane, bucket, sent, merge):
    """The owner deletes a source while it merges. Both write the same obligation."""
    _merging(plane, bucket, sync_merged_from=['donor'])
    _row(plane, 'donor').set({'id': 'donor', 'deleted': True, 'sync_merged_into': CID})
    with deletion_batch_purge.deferred_batch_purges(plane.uid):
        conversation_tombstones.record_deletion(plane.uid, CID)
    job, row = _the_owed_row(plane)
    assert row['conversation_ids'] == ['donor', CID]
    merge._delete_document(plane.uid, CID, 'merged')
    again, row = _the_owed_row(plane)
    assert again == job and row['conversation_ids'] == ['donor', CID]


def test_a_source_a_merge_cannot_place_ends_on_the_deletion_mark_of_the_merged_conversation(plane, bucket, sent, merge):
    _merging(plane, bucket, sync_merged_from=['lost'])
    lost = _store(plane, bucket, 'lost')
    assert review_overlay_merge.transfer(plane.uid, [CID], 'merged', firestore_client=plane.client)
    assert _row(plane, 'merged').get().to_dict()[jobs.UNRESOLVED_SOURCES] == ['lost']
    merge.delete_merged_source(plane.uid, CID, 'merged')
    assert _the_owed_row(plane)[1]['conversation_ids'] == [CID]
    with deletion_batch_purge.deferred_batch_purges(plane.uid):
        for _repeat in range(2):
            conversation_tombstones.record_deletion(plane.uid, 'merged')
    mark = plane.client.document(f'users/{plane.uid}/deleted_conversations/merged').get().to_dict()
    assert mark[jobs.UNRESOLVED_SOURCES] == ['lost'] and mark['deleted_at'] and lost.exists()


def test_a_copy_into_a_rolled_back_merge_target_goes_and_the_sources_keep_theirs(plane, bucket, sent, merge):
    source, target = _merging(plane, bucket)
    assert merge.cleanup_failed_merge_target(plane.uid, 'merged', [CID])
    assert source.exists() and not target.exists() and not _row(plane, 'merged').get().exists
    owed = _the_owed_row(plane)
    assert owed[1]['conversation_ids'] == ['merged']
    assert merge.cleanup_failed_merge_target(plane.uid, 'merged', [CID]) and _the_owed_row(plane) == owed
    merge.copy_sync_bridge_audio(plane.uid, CID, 'merged')
    assert target.exists()
    _due(plane, owed[0], age=jobs.PASSES[0])
    assert '"erased"' in _pass(sent)[0][1] and not target.exists() and source.exists()


def test_a_legal_hold_stops_the_later_erasure_of_a_merged_source(plane, bucket, sent, merge):
    first, _ = _merging(plane, bucket)
    merge.delete_merged_source(plane.uid, CID, 'merged')
    job, _ = _the_owed_row(plane)
    _store(plane, bucket, CID)
    legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service')
    _due(plane, job, age=jobs.PASSES[0])
    assert '"held"' in _pass(sent)[0][1] and first.exists()


def test_a_merge_owes_nothing_where_no_purge_task_is_dispatched(plane, bucket, monkeypatch, merge):
    monkeypatch.setattr(merge, 'is_conversation_batch_purge_dispatch_configured', lambda: False)
    _merging(plane, bucket)
    merge.delete_merged_source(plane.uid, CID, 'merged')
    assert not _row(plane, CID).get().exists and _owed_rows(plane) == []


def test_a_delete_retried_after_the_rows_are_gone_still_owes_every_source_at_the_first_clocks(plane, bucket, sent):
    _row(plane, CID).set({'id': CID, 'status': 'completed', 'sync_merged_from': ['b', 'z']})
    for source in ('b', 'z'):
        _row(plane, source).set({'id': source, 'deleted': True, 'sync_merged_into': CID})
    with deletion_batch_purge.deferred_batch_purges(plane.uid):
        conversation_tombstones.record_deletion(plane.uid, CID, expected_exists=True)
    job, _ = _the_owed_row(plane)
    _owed(plane, job).update({'generation': 4})
    owed = _the_owed_row(plane)
    assert owed[1]['conversation_ids'] == ['b', 'z', CID]
    for cid in ('b', 'z', CID):
        _row(plane, cid).delete()
    with deletion_batch_purge.deferred_batch_purges(plane.uid):
        conversation_tombstones.record_deletion(plane.uid, CID)
    assert _the_owed_row(plane) == owed
    for age in jobs.PASSES:
        late = [_store(plane, bucket, cid) for cid in ('b', 'z', CID)]
        _due(plane, job, age=age)
        assert '"erased"' in _pass(sent)[0][1] and not any(blob.exists() for blob in late)
    assert _owed_rows(plane) == []


def test_a_delete_with_and_without_cascade_never_touches_a_saves_obligation(plane, bucket):
    job = jobs.owe(plane.uid, CID, due_in_seconds=3600)
    before = _owed(plane, job).get().to_dict()
    revision = conversation_tombstones.owe_audio_purge(plane.uid, CID, source_ids=[], due_in_seconds=600)
    assert conversation_tombstones.settle_audio_purge(plane.uid, CID, revision=revision, source_ids=[])
    conversation_tombstones.accept_deletion(plane.uid, CID)
    assert _owed(plane, job).get().to_dict() == before


def test_an_older_dispatcher_and_consumer_leave_it_owed_for_a_newer_one(plane, bucket, sent):
    old = load_worker().jobs
    audio = _store(plane, bucket, CID)
    job = jobs.owe(plane.uid, CID, due_in_seconds=0)
    assert old.due_jobs(firestore_client=plane.client) == []
    assert old.due_jobs(firestore_client=plane.client, collection=old.ERASURE_COLLECTION) == []
    # The new dispatcher's task reaches the old runners: neither finds the id among its own rows.
    never = lambda *_args: pytest.fail('an older runner must not erase')
    assert old.run_job(job, 1, firestore_client=plane.client) == 'missing'
    assert old.run_erasure_job(job, 1, erase=never, firestore_client=plane.client) == 'missing'
    assert audio.exists() and _owed(plane, job).get().exists
    assert '"erased"' in _pass(sent)[0][1] and not audio.exists()


def test_a_pass_counts_an_overdue_erasure(plane, sent):
    count = lambda result: SESSION_AUDIO_PURGE_PASSES.labels(result)._value.get()
    clear, overdue = count('clear'), count('overdue')
    job = jobs.owe(plane.uid, CID, due_in_seconds=3600)
    deletion_batch_purge.reconcile_conversation_batch_purges()
    assert (count('clear'), count('overdue')) == (clear + 1, overdue)
    _owed(plane, job).update({'overdue_at': jobs._now() - timedelta(seconds=1)})
    deletion_batch_purge.reconcile_conversation_batch_purges()
    assert (count('clear'), count('overdue')) == (clear + 1, overdue + 1)


@pytest.mark.parametrize('end', ['completed', 'rolled_back'])
def test_a_delete_waits_for_a_held_merge_without_showing_the_conversation_again(plane, route, monkeypatch, end):
    from database.privacy_check_metrics import ERASURE_PASSES
    from tests.integration.test_conversation_batch_purge_emulator import _drain_erasures

    monkeypatch.setattr(merge_conversations, 'delete_vector', MagicMock())
    monkeypatch.setattr(merge_conversations, 'delete_conversation_audio_files', MagicMock())

    monkeypatch.setattr('database._client.db', plane.client)
    row = _row(plane, CID)
    row.set({'id': CID, 'status': 'completed', 'sync_merged_from': ['lost']})
    merge_job = plane.client.collection(conversation_merge_jobs.COLLECTION).document(f'merge-{plane.uid}')
    merge_job.set(
        {
            'uid': plane.uid,
            'kind': conversation_merge_jobs.KIND,
            'status': 'dead_letter',
            'phase': 'held',
            'conversation_ids': ['lost', OTHER],
        }
    )
    waiting = merged_sources.SOURCES.labels('waiting', 'held_merge')._value
    before = waiting.get()
    with TestClient(route.app) as client:
        assert client.delete(f'/v1/conversations/{CID}?cascade=true').status_code == 204
    owed = conversation_batch_purge_jobs.erasure_job_ref(plane.client, plane.uid, CID)
    accepted = owed.get().to_dict()['accepted_at']
    assert row.get().to_dict()['deleted'] and waiting.get() > before
    mark = plane.client.document(f'users/{plane.uid}/deleted_conversations/lost')
    overdue = ERASURE_PASSES.labels('overdue', 'held_merge')._value
    previous = overdue.get()
    monkeypatch.setattr(conversation_batch_purge_jobs, '_now', lambda: accepted + timedelta(days=3))
    for phase in ('held', 'recovering'):
        if phase == 'recovering':
            merge_job.update(
                {
                    'status': 'leased',
                    'phase': phase,
                    'card_deleted_by_owner': False,
                    'reconcile_after_at': conversation_batch_purge_jobs._now(),
                    'lease_epoch': 1,
                    'merge_target_id': CID,
                }
            )
        with pytest.raises(conversation_tombstones.SourcesUndecided):
            _drain_erasures(monkeypatch, route)
        pending = owed.get().to_dict()
        assert pending['accepted_at'] == accepted
        assert pending['last_outcome'] == ('held_merge' if phase == 'held' else 'failed')
        assert pending['due_at'] > conversation_batch_purge_jobs._now()
        assert not mark.get().exists and row.get().to_dict()['deleted']
    assert overdue.get() > previous
    if end == 'rolled_back':
        assert conversation_merge_jobs.finish_recovery(merge_job.id, 1, firestore_client=plane.client)
    else:
        merge_job.update({'status': 'completed', 'phase': end})
    assert _drain_erasures(monkeypatch, route) == ['erased']
    assert not row.get().exists and not owed.get().exists and mark.get().exists


@pytest.mark.parametrize('status,phase', [('leased', 'recovering'), ('dead_letter', 'held')])
def test_developer_delete_keeps_partial_job_while_merge_waits(plane, route, monkeypatch, status, phase):
    from routers import developer
    from database import _client

    monkeypatch.setattr(_client, 'db', plane.client)
    monkeypatch.setattr('database.legal_holds._default_firestore_client', lambda: plane.client, raising=False)
    monkeypatch.setattr('utils.other.storage.delete_owner_prompt_embedding_cache', MagicMock())
    monkeypatch.setattr('utils.other.storage.delete_privacy_conversation_audio', MagicMock())
    monkeypatch.setattr('utils.screen_frames.store.delete_conversation_screen_frames', MagicMock())
    monkeypatch.setattr(
        developer.conversations_db, 'get_conversation', lambda *a, **k: _row(plane, CID).get().to_dict()
    )
    monkeypatch.setattr(
        developer.conversations_db, 'get_conversation_raw_snapshot', lambda *a, **k: _row(plane, CID).get().to_dict()
    )
    from services import conversation_frame_evidence as evidence

    monkeypatch.setattr(evidence.conversations_db, 'get_conversation_photos', lambda *a, **k: [])
    monkeypatch.setattr(evidence.frame_requests_db, 'list_all_frame_request_storage_ids', lambda *a, **k: [])
    monkeypatch.setattr(evidence.frame_requests_db, 'persist_conversation_frame_deletion_outbox', MagicMock())
    waiting = merged_sources.SOURCES.labels('waiting', 'held_merge' if phase == 'held' else 'no_row')._value
    before = waiting.get()
    route.app.include_router(developer.router)
    route.app.dependency_overrides[developer.get_auth_for_conversation_delete] = lambda: SimpleNamespace(uid=plane.uid)
    _row(plane, CID).set({'id': CID, 'status': 'completed', 'sync_merged_from': ['lost']})
    merge = plane.client.collection(conversation_merge_jobs.COLLECTION).document()
    merge.set(
        {
            'uid': plane.uid,
            'kind': conversation_merge_jobs.KIND,
            'conversation_ids': ['lost', OTHER],
            'status': status,
            'phase': phase,
        }
    )
    with TestClient(route.app) as client:
        response = client.delete(f'/v1/dev/user/conversations/{CID}')
        assert response.status_code == 503, response.text
        assert 'storage deletion is busy' in response.text
    assert waiting.get() > before
    assert _row(plane, CID).get().to_dict()['deleted']
    jobs = conversation_batch_purge_jobs
    job = jobs.erasure_job_ref(plane.client, plane.uid, CID, collection=jobs.PARTIAL_ERASURE_COLLECTION)
    owed = job.get().to_dict()
    assert owed['due_at'] and owed['accepted_at'] and 'lost' in owed['audio_source_ids']
    assert not jobs.erasure_job_ref(plane.client, plane.uid, CID).get().exists
    from database.privacy_check_metrics import ERASURE_OVERDUE, ERASURE_PASSES

    queue = jobs.PARTIAL_ERASURE_COLLECTION
    generation, _ = jobs.claim_dispatch(job.id, now=owed['due_at'], firestore_client=plane.client, collection=queue)
    with pytest.raises(conversation_tombstones.SourcesUndecided):
        jobs.run_erasure_job(
            job.id,
            generation,
            erase=route.routes.erase_interrupted_delete,
            firestore_client=plane.client,
            collection=queue,
        )
    pending = job.get().to_dict()
    assert pending['accepted_at'] == owed['accepted_at']
    assert pending['last_outcome'] == ('held_merge' if phase == 'held' else 'failed')
    if phase == 'held':
        overdue = ERASURE_PASSES.labels('overdue', 'held_merge')._value
        previous = overdue.get()
        jobs.due_jobs(
            firestore_client=plane.client,
            collection=jobs.PARTIAL_ERASURE_COLLECTION,
            now=owed['accepted_at'] + ERASURE_OVERDUE,
        )
        assert overdue.get() == previous + 1


def test_a_verified_shorter_redirect_allows_the_waiting_delete_to_finish(plane, route, monkeypatch):
    from database.go_conversation_purge import MAX_MERGE_HOPS
    from tests.integration.test_conversation_batch_purge_emulator import _drain_erasures

    monkeypatch.setattr('database._client.db', plane.client)
    row = _row(plane, CID)
    row.set({'id': CID, 'status': 'completed', 'sync_merged_from': ['d0']})
    chain = [f'd{i}' for i in range(MAX_MERGE_HOPS + 1)] + [OTHER]
    for source, dest in zip(chain, chain[1:]):
        _row(plane, source).set({'deleted': True, 'sync_merged_into': dest})
    _row(plane, OTHER).set({'sync_merged_from': ['d0']})
    with TestClient(route.app) as client:
        assert client.delete(f'/v1/conversations/{CID}?cascade=true').status_code == 204
    owed = conversation_batch_purge_jobs.erasure_job_ref(plane.client, plane.uid, CID)
    with pytest.raises(conversation_tombstones.MergeDepthExceeded):
        _drain_erasures(monkeypatch, route)
    assert owed.get().to_dict()['last_outcome'] == 'hop_limit'

    @firestore.transactional
    def shorten(tx):
        for source, dest in zip(chain, chain[1:]):
            source_row = _row(plane, source).get(transaction=tx).to_dict()
            assert source_row['deleted'] and source_row['sync_merged_into'] == dest
            assert not merged_sources._open_merge(plane.client, plane.uid, source, tx)
        owner = _row(plane, OTHER).get(transaction=tx).to_dict()
        assert not owner.get('deleted') and 'd0' in owner['sync_merged_from']
        tx.update(_row(plane, 'd0'), {'sync_merged_into': OTHER})

    shorten(plane.client.transaction())
    assert _drain_erasures(monkeypatch, route) == ['erased']
    assert not owed.get().exists and not row.get().exists and _row(plane, 'd0').get().exists


def test_controlled_selection_refuses_existing_delayed_authority(plane, monkeypatch):
    monkeypatch.delenv('GO_BATCH_WORKERD_URL', raising=False)
    now = datetime.now(timezone.utc)
    _row(plane, 'root').set(
        dict(
            recording=True,
            status='completed',
            v3_audio_purge_pending=True,
            claims=[],
            deleted_spans=[dict(conversation_id='card', start=now - timedelta(minutes=1), end=now)],
        )
    )
    ref = _owed(plane, jobs.owe(plane.uid, 'root'))
    before = ref.get()
    with pytest.raises(release_proof.Refused, match='delayed'):
        release_proof.precheck(plane.client, plane.uid, 'root')
    assert ref.get().update_time == before.update_time

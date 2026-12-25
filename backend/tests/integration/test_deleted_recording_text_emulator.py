"""The words, batch files and sound of a recording whose last conversation is deleted, on the Firestore emulator.

The real delete request, claim release, purge, batch purge runner, account gates and legal hold. The buckets are
local storage. Run as ``test_conversation_batch_purge_emulator.py`` says.
"""

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from google.cloud import firestore
import pytest

from database import conversation_batch_purge_jobs as purge_jobs
from database import conversation_tombstones, conversations, legal_holds, transcript_multipart
from database import conversations_v3 as store, conversations_v3_leases as leases
from database import conversations_v3_text_erasure as text_erasure
from database.batch_kept_files import KEPT_FIELD, STATE_FIELD
from tests.integration.test_conversation_batch_purge_emulator import _quick, _reconcile, plane, route  # noqa: F401
from tests.integration.test_session_audio_purge_emulator import _purge_world, _row, _store, bucket  # noqa: F401
from utils import cloud_tasks
from utils.conversations.v3 import policy, recording_text, service
from utils.other import local_storage, storage
from utils.sync.assignment import _donor_redirect_patch
from utils.sync.assignment_errors import SyncAssignmentSuperseded

pytestmark = pytest.mark.integration
AT = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)
RID, OTHER = 'recording', 'other-recording'
_update_conversation = conversations.update_conversation  # The purge world stubs it.
MINUTE = timedelta(minutes=1)
SECRET = 'synthetic secret'


def _line(cid, start, end=None):
    return {'id': f'{cid}-{start}', 'start': start, 'end': end or start + 20, 'text': f'{SECRET} {start}'}


def _encoded(uid, row):
    payload = {'status': 'completed', 'data_protection_level': 'enhanced', 'started_at': AT, **row}
    return conversations.encode_conversation_for_write(uid, payload, 'enhanced', allow_offload=False)


def _claim(cid, first, last):
    return {'conversation_id': cid, 'start': AT + first * MINUTE, 'end': AT + last * MINUTE}


def _recording(plane, claims, lines, rid=RID, **fields):
    """What the capture and batch writers leave on a completed recording, and one field nobody has classified."""
    words = {
        'structured': {'title': SECRET, 'overview': SECRET},
        'external_data': {'recording_session_id': 'session', 'note': SECRET},
        'transcript_match_scores': [{'text': SECRET}],
        'a_field_added_later': {'words': SECRET},
        'has_photos': True,
        'apps_results': [{'app_id': 'app', 'content': SECRET}],
        'plugins_results': [{'plugin_id': 'app', 'content': SECRET}],
    }
    row = {'id': rid, 'recording': True, 'source': 'omi', 'finished_at': AT + 9 * MINUTE, 'claims': claims, **words}
    _row(plane, rid).set(_encoded(plane.uid, {**row, 'transcript_segments': lines, **fields}))
    _row(plane, rid).collection('photos').document('p').set({'id': 'p', 'description': SECRET, 'created_at': AT})
    _row(plane, rid).collection('record_custody_recoveries').document('r').set({'revision': 1})


def _card(plane, cid, first, last, recordings=(RID,), **fields):
    times = {'started_at': AT + first * MINUTE, 'finished_at': AT + last * MINUTE}
    row = {'id': cid, 'v3_derived': True, 'v3_recording_ids': list(recordings), **times, **fields}
    _row(plane, cid).set({'status': 'completed', 'structured': {'title': cid}, **row})


def _batch(plane, files, cid, segment):
    """A finished batch unit of ``cid``: its job, result, intake, artifact and the object the artifact names.

    As for an ordinary upload, job and result start under an id made from the capture time. No conversation ever has
    it: ``conversation_ids`` says where the speech went, and the artifact, written before, names only the first id.
    """
    path = f'batch-pipeline/batch_pipeline_prod/owners/{plane.key}/result/{segment}'
    files.blob(path).upload_from_string(SECRET.encode())
    uri = f'gs://{files.name}/{path}'
    owner = {'owner_key': plane.key, 'owner_id': plane.uid}
    captured = f'captured-{segment}'
    ids = {'conversation_id': captured, 'conversation_ids': [cid]}
    rows = {
        'owners': (plane.key, {'owner_key': plane.key, 'projection_watermark': 'none'}),
        'jobs': (
            segment,
            {**owner, 'segment_id': segment, **ids, 'state': 'completed', 'priority': 2},
        ),
        'results': (segment, {**owner, 'segment_id': segment, **ids, 'result_uri': uri}),
        'artifacts': (
            f'{segment}-result',
            {**owner, 'segment_id': segment, 'conversation_ids': [captured], 'uri': uri, 'kind': 'result'},
        ),
        'intakes': (f'bp_{segment}', {**owner, 'conversation_id': cid, 'segment_ids': [segment]}),
    }
    for table, (key, row) in rows.items():
        plane.client.collection(f'batch_pipeline_prod_{table}').document(key).set(row)


def _batch_left(plane, files, segment):
    """The rows and files of a unit that still name its words. The purge keeps a text-free marker of the unit."""
    left = {f'file:{blob.name.rsplit("/", 1)[1]}' for blob in files.list_blobs(prefix='batch-pipeline/')}
    left = {name for name in left if name == f'file:{segment}'}
    for table, key in (('jobs', segment), ('artifacts', f'{segment}-result'), ('intakes', f'bp_{segment}')):
        if plane.client.collection(f'batch_pipeline_prod_{table}').document(key).get().exists:
            left.add(table)
    result = plane.client.collection('batch_pipeline_prod_results').document(segment).get().to_dict() or {}
    return left | ({'results'} if 'result_uri' in result else set())


ALL = lambda segment: {f'file:{segment}', 'jobs', 'artifacts', 'intakes', 'results'}


@pytest.fixture
def world(plane, route, bucket, monkeypatch):  # noqa: F811  (pytest fixtures)
    monkeypatch.setenv(purge_jobs.TEXT_ERASURE_ENV, 'true')
    _purge_world(plane, monkeypatch)
    monkeypatch.setattr(cloud_tasks, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', 'synthetic-batch')
    monkeypatch.setattr(
        route.routes, 'delete_conversation_and_frame_evidence', lambda _uid, cid: _row(plane, cid).delete()
    )
    plane.files = local_storage.create_storage_client().bucket('synthetic-batch')
    return plane


@pytest.fixture
def delete(world, route):  # noqa: F811
    def request(cid):
        with TestClient(route.app) as client:
            assert client.delete(f'/v1/conversations/{cid}?cascade=false').status_code == 204

    return request


def _purge(plane, rid=RID):
    service.purge_audio(plane.uid, rid)


def _run_batch_purges(monkeypatch, plane):
    """One dispatcher pass and the real runner for each task of this owner."""
    outcomes = []
    for job, generation in _reconcile(monkeypatch):
        outcomes.append(_quick(job, generation))
    return outcomes


def _job(plane, cid, delayed=False):
    return purge_jobs.recording_job_refs(plane.client, plane.uid, cid)[delayed].get()


def _due(plane, monkeypatch, delayed=False):
    """Run what is owed now: the first purges, or the delayed ones as if their window had passed."""
    past = datetime.now(timezone.utc) - timedelta(seconds=1)
    for snapshot in plane.client.collection(purge_jobs.COLLECTION).where('uid', '==', plane.uid).stream():
        job = snapshot.to_dict()
        if bool(job.get('post_window')) is delayed:
            started = {'post_window_started_at': past - timedelta(days=2)} if delayed else {}
            snapshot.reference.update({**purge_jobs._schedule(job, past), **started})
    return _run_batch_purges(monkeypatch, plane)


def _said(plane, cid=RID):
    """Everything stored under a conversation, decoded far enough to find words."""
    ref = _row(plane, cid)
    row = ref.get().to_dict() or {}
    lines = conversations.decode_transcript_segments_verified(
        plane.uid, row.get('transcript_segments') or [], bool(row.get('transcript_segments_compressed'))
    )
    children = {child.id: [doc.to_dict() for doc in child.stream()] for child in ref.collections()}
    return ' '.join(map(str, [{k: v for k, v in row.items() if k != 'transcript_segments'}, lines, children]))


def _pending(plane, rid=RID):
    return _row(plane, rid).get().to_dict().get('v3_audio_purge_pending')


def _counted(outcome):
    return recording_text.OUTCOMES.labels(outcome)._value.get()


def test_the_owner_deletes_the_only_card_and_everything_said_goes(world, delete, bucket, monkeypatch):  # noqa: F811
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0), _line(RID, 250)], sync_content_revision=4)
    _card(world, 'card', 0, 5)
    sound = _store(world, bucket, RID)
    _batch(world, world.files, RID, 'unit')
    erased, waiting = _counted('erased'), _counted('waiting_files')
    before = _row(world, RID).get().to_dict()

    delete('card')
    assert SECRET in _said(world) and _pending(world) is True
    with pytest.raises(recording_text.RecordingFilesPending):
        _purge(world)
    # Sound and words are gone at once; the deletion is not finished while the batch files wait for their purge.
    assert SECRET not in _said(world) and not sound.exists()
    assert _pending(world) is True and _batch_left(world, world.files, 'unit') == ALL('unit')
    assert _counted('waiting_files') == waiting + 1 and _counted('erased') == erased
    assert _job(world, RID).exists and _job(world, RID, delayed=True).exists

    assert set(_run_batch_purges(monkeypatch, world)) == {'purged'}
    assert _batch_left(world, world.files, 'unit') == set() and _pending(world) is True
    _purge(world)
    # A worker may still write a file of this recording, so nothing calls it erased before the delayed purge.
    row = _row(world, RID).get().to_dict()
    assert row['v3_audio_purge_pending'] is False and row[text_erasure.STATE_FIELD] == 'files_owed'
    assert _counted('erased') == erased
    assert set(_due(world, monkeypatch, delayed=True)) == {'purged'} and not _job(world, RID, delayed=True).exists
    row = _row(world, RID).get().to_dict()
    assert row['v3_audio_purge_pending'] is False and row[text_erasure.STATE_FIELD] == 'erased'
    assert _counted('erased') == erased + 1

    # What makes the deletion stick is unchanged.
    for field in ('id', 'recording', 'source', 'status', 'started_at', 'finished_at', 'sync_content_revision'):
        assert row[field] == before[field]
    assert row['deleted'] and row['v3_audio_erased'] and row['claims'] == [] and row['audio_files'] == []
    assert [span['conversation_id'] for span in row['deleted_spans']] == ['card']
    assert row['external_data'] == {'recording_session_id': 'session'} and 'has_photos' not in row
    assert [child.id for child in _row(world, RID).collections()] == ['record_custody_recoveries']

    _purge(world)  # Once more: nothing is due.
    assert _row(world, RID).get().to_dict() == row and _counted('erased') == erased + 1


def test_one_of_two_cards_leaves_the_recording_and_its_files_whole(world, delete, bucket):  # noqa: F811
    _recording(world, [_claim('first', 0, 4), _claim('second', 4, 8)], [_line(RID, 0), _line(RID, 300)])
    _card(world, 'first', 0, 4)
    _card(world, 'second', 4, 8)
    sound = _store(world, bucket, RID)
    _batch(world, world.files, RID, 'unit')
    before, second = _said(world), _row(world, 'second').get().to_dict()
    delete('first')
    _purge(world)
    assert _said(world).split("'transcript_segments'")[0].count(SECRET) and f'{SECRET} 300' in _said(world)
    assert f'{SECRET} 0' in before and _row(world, 'second').get().to_dict() == second
    assert sound.exists() and _batch_left(world, world.files, 'unit') == ALL('unit')
    assert not _job(world, RID).exists and not _row(world, RID).get().to_dict().get('deleted')

    delete('second')
    with pytest.raises(recording_text.RecordingFilesPending):
        _purge(world)
    assert SECRET not in _said(world) and not sound.exists()


def _reads(plane, *ids):
    rows = {}
    for cid in ids:
        snapshot = _row(plane, cid).get()
        rows[cid] = store.recording_input(plane.uid, snapshot) if cid == RID else snapshot.to_dict()
        rows[cid] = {**rows[cid], 'id': cid, '_v3_revision': snapshot.update_time}
    return rows


def _kept(plane, outcome, before):
    """The recording lost its sound, as before this change, and kept its words and batch files under a reason."""
    assert _counted(outcome) == before + 1
    row = _row(plane, RID).get().to_dict()
    assert SECRET in _said(plane) and row['v3_audio_purge_pending'] is False and row['deleted']
    assert text_erasure.STATE_FIELD not in row and not _job(plane, RID).exists
    assert _batch_left(plane, plane.files, 'unit') == ALL('unit')


def test_words_that_no_deleted_card_showed_stay(world, delete, bucket):  # noqa: F811
    """``commit_projection`` removes a backfilled card and its claim. That is no deletion by the owner."""
    _recording(world, [_claim('ours', 0, 4), _claim('theirs', 4, 8)], [_line(RID, 0), _line(RID, 300)])
    _card(world, 'ours', 0, 4, backfilled=True)
    _card(world, 'theirs', 4, 8)
    sound = _store(world, bucket, RID)
    _batch(world, world.files, RID, 'unit')
    token = leases.acquire(world.uid, store.BACKFILL_LEASE, firestore_client=world.client)
    rows = _reads(world, RID, 'ours')
    store.commit_projection(
        world.uid,
        token,
        {RID: rows[RID]},
        {'ours': rows['ours']},
        [],
        [],
        remove=['ours'],
        key=store.BACKFILL_LEASE,
        firestore_client=world.client,
    )
    assert [claim['conversation_id'] for claim in _row(world, RID).get().to_dict()['claims']] == ['theirs']
    before = _counted('kept_other_words')
    delete('theirs')
    _purge(world)
    _kept(world, 'kept_other_words', before)
    assert not sound.exists()


def test_a_merge_is_no_owner_deletion(world, bucket):  # noqa: F811
    """The cleanup of a merge writes the same tombstone and releases the same claims as a delete request."""
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0)])
    _card(world, 'card', 0, 5)
    sound = _store(world, bucket, RID)
    _batch(world, world.files, RID, 'unit')
    before = _counted('kept_no_owner_evidence')
    conversation_tombstones.record_deletion(world.uid, 'card')
    store.release_claims(world.uid, _row(world, 'card').get().to_dict(), firestore_client=world.client)
    _purge(world)
    _kept(world, 'kept_no_owner_evidence', before)
    assert not sound.exists()


def test_a_card_absorbed_by_ours_and_then_deleted_by_the_owner_takes_its_words(world, delete):
    """An automatic merge moves the claim to the survivor. It deletes nothing, and the owner's delete covers it."""
    _recording(world, [_claim('older', 0, 4), _claim('later', 4, 8)], [_line(RID, 0), _line(RID, 300)])
    _card(world, 'older', 0, 4)
    _card(world, 'later', 4, 8)
    token = leases.acquire(world.uid, 'builder', firestore_client=world.client)
    rows = _reads(world, RID, 'older', 'later')
    spans = [{key: _claim('', *edges)[key] for key in ('start', 'end')} for edges in ((0, 4), (4, 8))]
    survivor = {**rows['older'], 'finished_at': AT + 8 * MINUTE, '_v3_absorbed': ['later'], '_v3_claims': {RID: spans}}
    cards = {cid: rows[cid] for cid in ('older', 'later')}
    store.commit_projection(world.uid, token, {RID: rows[RID]}, cards, [survivor], [], firestore_client=world.client)
    assert {claim['conversation_id'] for claim in _row(world, RID).get().to_dict()['claims']} == {'older'}
    assert SECRET in _said(world) and not _pending(world)
    _purge(world)
    assert SECRET in _said(world)
    delete('older')
    with pytest.raises(recording_text.RecordingFilesPending):
        _purge(world)
    assert SECRET not in _said(world)


def test_speech_that_landed_after_the_delete_is_kept(world, delete):
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0)])
    _card(world, 'card', 0, 5)
    _batch(world, world.files, RID, 'unit')
    delete('card')
    _row(world, RID).update({text_erasure.SPEECH_LANDED_FIELD: datetime.now(timezone.utc) + timedelta(seconds=5)})
    before = _counted('kept_landed_after_delete')
    _purge(world)
    _kept(world, 'kept_landed_after_delete', before)


def test_switched_off_the_words_stay_and_the_sound_goes(world, delete, bucket, monkeypatch):  # noqa: F811
    monkeypatch.setenv('DELETED_RECORDING_TEXT_ERASURE_ENABLED', 'false')
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0)])
    _card(world, 'card', 0, 5)
    sound = _store(world, bucket, RID)
    _batch(world, world.files, RID, 'unit')
    before = _counted('kept_switched_off')
    delete('card')
    _purge(world)
    _kept(world, 'kept_switched_off', before)
    assert not sound.exists()


def _hold(plane, active=True):
    legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service', active=active)


@pytest.mark.parametrize('placed', ['before the purge', 'after the claim', 'before the batch purge'])
def test_a_legal_hold_keeps_what_is_still_there(world, delete, bucket, monkeypatch, placed):  # noqa: F811
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0)])
    _card(world, 'card', 0, 5)
    sound = _store(world, bucket, RID)
    _batch(world, world.files, RID, 'unit')
    delete('card')
    held = _counted('held')
    claim = store.claim_audio_purge
    if placed == 'before the batch purge':
        with pytest.raises(recording_text.RecordingFilesPending):
            _purge(world)
        _hold(world)
        assert _run_batch_purges(monkeypatch, world) and _job(world, RID).exists
    elif placed == 'before the purge':
        _hold(world)
    with monkeypatch.context() as during:
        if placed == 'after the claim':
            during.setattr(store, 'claim_audio_purge', lambda *a, **k: (claim(*a, **k), _hold(world))[0])
        with pytest.raises(legal_holds.LegalHoldActive):
            _purge(world)
    assert _counted('held') == held + 1 and _pending(world) is True
    assert _batch_left(world, world.files, 'unit') == ALL('unit')
    if placed != 'before the batch purge':
        assert SECRET in _said(world) and sound.exists()

    _hold(world, active=False)
    _finish(world, monkeypatch)
    assert SECRET not in _said(world) and not sound.exists()
    assert _batch_left(world, world.files, 'unit') == set()


def _first_pass(plane, monkeypatch, rid=RID):
    """The sweep until nothing holds the deletion open but the delayed purge."""
    for _ in range(3):
        try:
            _purge(plane, rid)
            break
        except recording_text.RecordingFilesPending:
            _due(plane, monkeypatch)
    assert _pending(plane, rid) is False


def _finish(plane, monkeypatch, rid=RID):
    _first_pass(plane, monkeypatch, rid)
    _due(plane, monkeypatch, delayed=True)
    assert _pending(plane, rid) is False


def test_a_hold_that_cannot_be_read_keeps_everything(world, delete, bucket, monkeypatch):  # noqa: F811
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0)])
    _card(world, 'card', 0, 5)
    sound = _store(world, bucket, RID)
    delete('card')

    def unreadable(*_args, **_kwargs):
        raise ConnectionError('synthetic')

    monkeypatch.setattr(text_erasure.legal_holds, 'assert_account_deletion_permitted', unreadable)
    with pytest.raises(ConnectionError):
        _purge(world)
    assert SECRET in _said(world) and sound.exists() and _pending(world) is True


@pytest.mark.parametrize('fails', ['marking', 'emptying', 'children'])
def test_a_failure_after_the_sound_is_retried_until_the_words_are_gone(
    world, delete, bucket, monkeypatch, fails  # noqa: F811
):
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0)])
    _card(world, 'card', 0, 5)
    sound = _store(world, bucket, RID)
    _batch(world, world.files, RID, 'unit')
    delete('card')
    name = {'marking': 'plan', 'emptying': 'empty_row', 'children': 'delete_collection_recursive'}[fails]
    failed = _counted('failed')
    with monkeypatch.context() as broken:

        def boom(*_args, **_kwargs):
            raise RuntimeError('synthetic crash')

        broken.setattr(text_erasure, name, boom)
        with pytest.raises(RuntimeError, match='synthetic crash'):
            _purge(world)
    assert not sound.exists() and _pending(world) is True and SECRET in _said(world)
    assert _counted('failed') == failed + 1
    _finish(world, monkeypatch)
    assert SECRET not in _said(world) and _batch_left(world, world.files, 'unit') == set()


def test_a_multipart_transcript_loses_its_parts(world, delete, monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITE_COHORT', 'all')
    lines = [{**_line(RID, start, start + 1), 'text': f'{SECRET} {start} ' + 'word ' * 60} for start in range(250)]
    _recording(world, [_claim('card', 0, 5)], [])
    stored = {'id': RID, 'data_protection_level': 'enhanced', 'transcript_segments': lines}
    parts = transcript_multipart.prepare_write(world.uid, stored, {}, {}, prepared=True)
    for key, blob in parts['writes'].items():
        _row(world, RID).collection(transcript_multipart.COLLECTION).document(key).set({'blob': blob})
    _row(world, RID).update({'transcript_segments': parts['manifest'], 'transcript_parts_present': True})
    _card(world, 'card', 0, 5)
    delete('card')
    with pytest.raises(recording_text.RecordingFilesPending):
        _purge(world)
    row = _row(world, RID).get().to_dict()
    assert row['transcript_segments'] == [] and 'transcript_parts_present' not in row
    assert [child.id for child in _row(world, RID).collections()] == ['record_custody_recoveries']


def test_a_late_upload_neither_revives_nor_refills_the_recording(world, delete, monkeypatch):
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0)])
    _card(world, 'card', 0, 5)
    delete('card')
    _finish(world, monkeypatch)
    row = _row(world, RID).get().to_dict()
    known = {snapshot.id for snapshot in _row(world, RID).parent.stream()}
    late = {
        'recording': True,
        'source': 'omi',
        'status': 'completed',
        'data_protection_level': 'enhanced',
        'started_at': AT,
        'finished_at': AT + 5 * MINUTE,
        'transcript_segments': [_line('late', 0)],
    }
    # The same upload again, and one that names the recording as its target.
    for incoming, target in ((RID, None), ('late', RID)):
        with pytest.raises(SyncAssignmentSuperseded):
            conversations.assign_sync_conversation(
                world.uid, {**late, 'id': incoming}, target_id=target, firestore_client=world.client
            )
    assert _row(world, RID).get().to_dict() == row
    assert {snapshot.id for snapshot in _row(world, RID).parent.stream()} == known
    # The builder neither owes this row a pass nor accepts it as speech.
    loaded = store.recording_input(world.uid, _row(world, RID).get())
    assert not row.get('v3_pending') and not policy.builder_eligible(loaded)


def test_another_recordings_part_of_a_shared_upload_survives(world, delete, monkeypatch):
    """One upload carried speech of two recordings. Only the deleted one's unit leaves the shared intake."""
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0)])
    _card(world, 'card', 0, 5)
    _recording(world, [_claim('living', 0, 5)], [_line(OTHER, 0)], rid=OTHER)
    _card(world, 'living', 0, 5, recordings=(OTHER,))
    _batch(world, world.files, RID, 'unit')
    _batch(world, world.files, OTHER, 'living-unit')
    intakes = world.client.collection('batch_pipeline_prod_intakes')
    for name in ('bp_unit', 'bp_living-unit'):
        intakes.document(name).delete()
    shared = intakes.document('bp_shared')
    owner = {'owner_key': world.key, 'owner_id': world.uid}
    shared.set({**owner, 'conversation_id': None, 'segment_ids': ['unit', 'living-unit'], 'content_id': 'upload'})
    delete('card')
    _finish(world, monkeypatch)
    assert SECRET not in _said(world) and SECRET in _said(world, OTHER)
    assert _batch_left(world, world.files, 'living-unit') == ALL('living-unit') - {'intakes'}
    assert shared.get().to_dict()['segment_ids'] == ['living-unit']


@pytest.mark.parametrize('dispatched', [True, False])
def test_a_unit_that_also_holds_a_living_recordings_speech_stays_until_that_one_is_deleted(
    world, delete, monkeypatch, dispatched
):
    """Two parts of one unit went to two recordings: its job, result and artifact list both."""
    monkeypatch.setattr(cloud_tasks, 'is_conversation_batch_purge_dispatch_configured', lambda: dispatched)
    for rid, cid in ((RID, 'card'), (OTHER, 'living')):
        _recording(world, [_claim(cid, 0, 5)], [_line(rid, 0)], rid=rid)
        _card(world, cid, 0, 5, recordings=(rid,))
    _batch(world, world.files, RID, 'unit')
    parts = {'0': {'conversation_id': RID}, '1': {'conversation_id': OTHER}}
    tables = {name: world.client.collection(f'batch_pipeline_prod_{name}') for name in ('jobs', 'results', 'artifacts')}
    tables['jobs'].document('unit').update({'conversation_ids': [RID, OTHER]})
    tables['results'].document('unit').update({'conversation_ids': [RID, OTHER], 'projection_parts': parts})
    tables['artifacts'].document('unit-result').update({'conversation_ids': [RID, OTHER]})
    delete('card')
    purge = lambda rid: _finish(world, monkeypatch, rid)
    purge(RID)
    assert SECRET not in _said(world) and SECRET in _said(world, OTHER)
    assert _batch_left(world, world.files, 'unit') == ALL('unit')
    # Its words are also in the unit that stays, so the deletion is not finished until that one goes.
    row = _row(world, RID).get().to_dict()
    assert row[STATE_FIELD] == 'files_kept' and [kept['unit'] for kept in row[KEPT_FIELD]] == ['unit']
    delete('living')
    purge(OTHER)
    assert _batch_left(world, world.files, 'unit') == set()
    for rid in (RID, OTHER):
        row = _row(world, rid).get().to_dict()
        assert row[STATE_FIELD] == 'erased' and KEPT_FIELD not in row


def test_a_link_that_cannot_be_read_keeps_the_files_and_the_deletion_open(world, delete, monkeypatch):
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0)])
    _card(world, 'card', 0, 5)
    _batch(world, world.files, RID, 'unit')
    world.client.collection('batch_pipeline_prod_jobs').document('unit').update({'conversation_ids': [RID, 'loop']})
    _row(world, 'loop').set({'id': 'loop', 'recording': True, 'deleted': True, 'sync_merged_into': 'loop'})
    delete('card')
    with pytest.raises(recording_text.RecordingFilesPending):
        _purge(world)
    with pytest.raises(ValueError, match='redirects do not end'):
        _run_batch_purges(monkeypatch, world)
    with pytest.raises(recording_text.RecordingFilesPending):
        _purge(world)
    assert _batch_left(world, world.files, 'unit') == ALL('unit') and _pending(world) is True


def test_words_that_cannot_be_read_stay_and_keep_the_deletion_open(world, delete):
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0)])
    _card(world, 'card', 0, 5)
    delete('card')
    _row(world, RID).update({'transcript_segments': {'object': 'stored elsewhere'}})
    before = _counted('kept_unreadable')
    with pytest.raises(text_erasure.WordsUnreadable):
        _purge(world)
    assert _row(world, RID).get().to_dict()['transcript_segments'] and _pending(world) is True
    assert _counted('kept_unreadable') == before + 1 and not _job(world, RID).exists


def test_a_recording_merged_into_a_living_one_keeps_its_words(world):
    """``deleted`` alone permits nothing: every merged row carries it."""
    _recording(world, [_claim('living', 0, 5)], [_line(OTHER, 0)], rid=OTHER, sync_merged_from=[RID])
    _recording(world, [], [_line(RID, 0)], deleted_spans=[_claim('card', 0, 5)])
    _row(world, RID).update({'deleted': True, 'sync_merged_into': OTHER, 'v3_audio_purge_pending': True})
    conversation_tombstones.record_deletion(world.uid, 'card', by_owner=True)
    before = _counted('kept_merged')
    _purge(world)
    assert SECRET in _said(world) and SECRET in _said(world, OTHER) and _counted('kept_merged') == before + 1


def _merged(plane, lines, rid='donor'):
    """A recording our sync merge folded into ``RID``. The merge leaves the words on the donor's own row."""
    donor = {'id': rid, 'recording': True, 'sync_content_revision': 1}
    _recording(plane, [], lines, rid=rid)
    patch = _donor_redirect_patch({**donor, 'started_at': AT, 'finished_at': AT + 5 * MINUTE}, RID)
    _row(plane, rid).update(patch)


def test_the_copies_left_on_merged_rows_go_too(world, delete, monkeypatch):
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0), _line(RID, 200)], sync_merged_from=['donor', 'wider'])
    _merged(world, [_line('donor', 200)])
    _merged(world, [_line('wider', 0), _line('wider', 500)], rid='wider')
    _batch(world, world.files, 'donor', 'unit')
    _batch(world, world.files, 'wider', 'wider-unit')
    _card(world, 'card', 0, 5)
    before = _counted('kept_other_words')
    delete('card')
    _finish(world, monkeypatch)
    assert SECRET not in _said(world) and SECRET not in _said(world, 'donor')
    assert _batch_left(world, world.files, 'unit') == set()
    donor = _row(world, 'donor').get().to_dict()
    assert donor['sync_merged_into'] == RID and donor[text_erasure.STATE_FIELD] == 'erased'
    # This one holds words that no deleted conversation showed.
    assert f'{SECRET} 500' in _said(world, 'wider') and _counted('kept_other_words') == before + 1
    assert _batch_left(world, world.files, 'wider-unit') == ALL('wider-unit')


def test_without_a_dispatcher_the_purge_itself_erases_the_batch_files(world, delete, monkeypatch):
    monkeypatch.setattr(cloud_tasks, 'is_conversation_batch_purge_dispatch_configured', lambda: False)
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0)])
    _card(world, 'card', 0, 5)
    _batch(world, world.files, RID, 'unit')
    delete('card')
    _purge(world)
    assert SECRET not in _said(world) and _pending(world) is False
    assert _batch_left(world, world.files, 'unit') == set()


def _photo(plane, name, taken, rid=RID, child='photos'):
    time = {'created_at' if child == 'photos' else 'captured_at': taken} if taken else {}
    _row(plane, rid).collection(child).document(name).set({'id': name, 'description': SECRET, **time})


@pytest.mark.parametrize('child', ['photos', 'screen_frames'])
@pytest.mark.parametrize('taken', [AT + 9 * MINUTE, AT - MINUTE, None], ids=['later', 'earlier', 'no time'])
def test_a_picture_outside_what_the_owner_deleted_keeps_the_recording(
    world, delete, bucket, taken, child  # noqa: F811
):
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0)])
    _photo(world, 'outside', taken, child=child)
    _card(world, 'card', 0, 5)
    sound = _store(world, bucket, RID)
    _batch(world, world.files, RID, 'unit')
    before = _counted('kept_other_pictures')
    delete('card')
    _purge(world)
    _kept(world, 'kept_other_pictures', before)
    assert not sound.exists()
    assert {photo.id for photo in _row(world, RID).collection(child).stream()} >= {'outside'}


def _interrupted(plane, monkeypatch, step='empty_row'):
    """The purge marks the recording and stops before ``step``."""

    def crash(*_args, **_kwargs):
        raise RuntimeError('synthetic crash')

    with monkeypatch.context() as during:
        during.setattr(text_erasure, step, crash)
        with pytest.raises(RuntimeError, match='synthetic crash'):
            _purge(plane)
    assert _row(plane, RID).get().to_dict()[STATE_FIELD] == 'owed'


def _marked(world, delete, monkeypatch):
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0)])
    _card(world, 'card', 0, 5)
    _batch(world, world.files, RID, 'unit')
    delete('card')
    _interrupted(world, monkeypatch)


@pytest.mark.parametrize('settled', [False, True])
def test_a_marked_recording_refuses_new_words(world, delete, monkeypatch, settled):
    """The live writer and the plain update, between two attempts and after the last one."""
    _marked(world, delete, monkeypatch)
    if settled:
        _finish(world, monkeypatch)
    row = lambda: {k: v for k, v in _row(world, RID).get().to_dict().items() if not k.startswith('home_')}
    before = row()
    late = [_line('late', 400)]
    client = {'firestore_client': world.client}
    assert conversations.update_conversation_segments(world.uid, RID, late, **client) is False
    assert conversations.update_conversation_segments(world.uid, RID, late, live_segments=late, **client) is False
    monkeypatch.setattr(conversations, 'db', world.client)
    for words in ({'transcript_segments': late}, {'structured': {'title': SECRET}}, {'a_later_field': [SECRET]}):
        _update_conversation(world.uid, RID, words)
        assert row() == before
    _update_conversation(world.uid, RID, {'v3_audio_purge_attempts': 3})  # What holds no words is still written.
    assert row() == {**before, 'v3_audio_purge_attempts': 3}
    if not settled:
        _finish(world, monkeypatch)
    assert SECRET not in _said(world)


def test_words_that_landed_between_two_attempts_stay_and_keep_the_deletion_open(world, delete, monkeypatch):
    """A writer that knows nothing of the mark. The retry looks again before it erases anything."""
    _marked(world, delete, monkeypatch)
    encoded = _encoded(world.uid, {'id': RID, 'transcript_segments': [_line(RID, 0), _line('late', 400)]})
    _row(world, RID).update({'transcript_segments': encoded['transcript_segments']})
    before = _counted('kept_landed_after_delete')
    with pytest.raises(text_erasure.WordsLanded):
        _purge(world)
    assert f'{SECRET} 400' in _said(world) and _pending(world) is True
    assert _counted('kept_landed_after_delete') == before + 1
    assert [photo.id for photo in _row(world, RID).collection('photos').stream()] == ['p']


def test_a_recording_that_got_words_again_never_counts_as_finished(world, delete, monkeypatch):
    _marked(world, delete, monkeypatch)
    with pytest.raises(recording_text.RecordingFilesPending):
        _purge(world)
    _run_batch_purges(monkeypatch, world)
    settle = text_erasure.settle

    def landed_first(*args, **kwargs):
        encoded = _encoded(world.uid, {'id': RID, 'transcript_segments': [_line('late', 400)]})
        _row(world, RID).update({'transcript_segments': encoded['transcript_segments']})
        return settle(*args, **kwargs)

    monkeypatch.setattr(text_erasure, 'settle', landed_first)
    with pytest.raises(store.Conflict):
        _purge(world)
    assert _pending(world) is True and _row(world, RID).get().to_dict()[STATE_FIELD] == 'files_owed'


@pytest.mark.parametrize('fails', ['active', 'unreadable'])
def test_the_hold_is_read_in_the_transaction_that_empties_the_row(world, delete, monkeypatch, fails):
    """``place_legal_hold`` waits for the gate; this hold is written past it, right before the transaction."""
    _marked(world, delete, monkeypatch)
    hold = world.client.collection(legal_holds.LEGAL_HOLDS_COLLECTION).document(world.uid)
    _hold(world, active=False)
    valid, empty = hold.get().to_dict(), text_erasure._assert_gate

    def gate_checked(uid):
        empty(uid)
        hold.set({**valid, 'active': True} if fails == 'active' else {'active': 'perhaps'})

    monkeypatch.setattr(text_erasure, '_assert_gate', gate_checked)
    with pytest.raises((legal_holds.LegalHoldActive, legal_holds.LegalHoldAuthorityUnavailable)):
        _purge(world)
    assert SECRET in _said(world) and _pending(world) is True


@pytest.mark.parametrize('dispatched', [True, False])
@pytest.mark.parametrize('recorded', [True, False], ids=['the owner deleted it', 'nothing says why it is gone'])
def test_a_unit_that_names_a_missing_conversation(world, delete, monkeypatch, recorded, dispatched):
    """A merge removes its sources too, so a missing row alone does not prove that nobody needs the unit."""
    monkeypatch.setattr(cloud_tasks, 'is_conversation_batch_purge_dispatch_configured', lambda: dispatched)
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0)])
    _card(world, 'card', 0, 5)
    _batch(world, world.files, RID, 'unit')
    for table in ('jobs', 'results'):
        ref = world.client.collection(f'batch_pipeline_prod_{table}').document('unit')
        ref.update({'conversation_ids': [RID, 'missing']})
    if recorded:
        intent = conversation_tombstones._tombstone_payload('missing', {}, by_owner=True)
        _row(world, RID).parent.parent.collection('deleted_conversations').document('missing').set(intent)
    before = _counted('unit_kept_unproven')
    delete('card')
    _finish(world, monkeypatch)
    row = _row(world, RID).get().to_dict()
    assert SECRET not in _said(world)
    if recorded:
        assert _batch_left(world, world.files, 'unit') == set() and row[STATE_FIELD] == 'erased'
        assert _counted('unit_kept_unproven') == before
        return
    assert _batch_left(world, world.files, 'unit') == ALL('unit') and row[STATE_FIELD] == 'files_kept'
    assert [(kept['unit'], kept['reason']) for kept in row[KEPT_FIELD]] == [('unit', 'kept_unproven')]
    assert _counted('unit_kept_unproven') == before + 1


def _later(monkeypatch, plane):
    """The delayed pass, two days on."""
    now = datetime.now(timezone.utc) + timedelta(days=2)
    monkeypatch.setattr(purge_jobs, '_now', lambda: now)
    outcomes = _run_batch_purges(monkeypatch, plane)
    assert list(plane.client.collection(purge_jobs.COLLECTION).where('uid', '==', plane.uid).stream()) == []
    return outcomes


@pytest.mark.parametrize('custody', [False, True], ids=['by the owner', 'custody, no owner mark'])
def test_the_delayed_pass_erases_what_a_worker_wrote_after_the_first(
    world, delete, bucket, monkeypatch, custody
):  # noqa: F811
    fields = {'record_wal_retained_donors': []} if custody else {}
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0)], **fields)
    if custody:
        monkeypatch.setattr(store, 'has_retained_custody', lambda row: bool(row.get('recording')))
    _card(world, 'card', 0, 5)
    _batch(world, world.files, RID, 'unit')
    if custody:
        conversation_tombstones.record_deletion(world.uid, 'card')
        store.release_claims(world.uid, _row(world, 'card').get().to_dict(), firestore_client=world.client)
        with pytest.raises(service.AudioPurgeIntakesPending):
            _purge(world)
        assert set(_run_batch_purges(monkeypatch, world)) == {'purged'}
        _purge(world)
    else:
        delete('card')
        _first_pass(world, monkeypatch)
    assert _batch_left(world, world.files, 'unit') == set()
    _batch(world, world.files, RID, 'late-unit')
    assert _later(monkeypatch, world) and _batch_left(world, world.files, 'late-unit') == set()


def test_an_upload_still_running_keeps_the_deletion_open_until_its_file_is_gone(world, delete, monkeypatch):
    """The worker registers a file before it writes it. The receipt outlives the first purge and leads to the file."""
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0)])
    _card(world, 'card', 0, 5)
    _batch(world, world.files, RID, 'unit')
    receipt = world.client.collection('batch_pipeline_prod_artifacts').document('unit-result')
    until = datetime.now(timezone.utc) + timedelta(hours=1)
    receipt.update({'write_pending_until': until})
    delete('card')
    with pytest.raises(recording_text.RecordingFilesPending):
        _purge(world)
    assert 'artifact_pending' in _run_batch_purges(monkeypatch, world)
    row = receipt.get().to_dict()
    assert row['erasure_requested'] is True and row['cleanup_after'] == until and 'expires_at' not in row
    written = world.files.blob(row['uri'].split('/', 3)[3])
    written.upload_from_string(SECRET.encode())
    with pytest.raises(recording_text.RecordingFilesPending):
        _purge(world)
    receipt.update({'write_pending_until': datetime.now(timezone.utc) - MINUTE})
    _finish(world, monkeypatch)
    assert not receipt.get().exists and not written.exists()


def test_an_upload_into_the_recording_that_never_landed_goes_with_it(world, delete, monkeypatch):
    """It has no ``conversation_ids`` and no clean-up date yet, but it was sent to this very recording."""
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0)])
    _card(world, 'card', 0, 5)
    _batch(world, world.files, RID, 'unit')
    target = {'conversation_id': RID, 'conversation_ids': firestore.DELETE_FIELD, 'state': 'committed'}
    target['projection_binding'] = {'target_conversation_id': RID, 'owner_id': world.uid}
    world.client.collection('batch_pipeline_prod_jobs').document('unit').update(target)
    landed = {'conversation_id': RID, 'conversation_ids': firestore.DELETE_FIELD, 'projection_state': 'ready'}
    world.client.collection('batch_pipeline_prod_results').document('unit').update(landed)
    world.client.collection('batch_pipeline_prod_artifacts').document('unit-result').update({'conversation_ids': [RID]})
    delete('card')
    _finish(world, monkeypatch)
    assert SECRET not in _said(world) and not _batch_left(world, world.files, 'unit')
    assert _row(world, RID).get().to_dict()[STATE_FIELD] == 'erased'


@pytest.mark.parametrize('dispatched', [True, False])
@pytest.mark.parametrize(
    'also',
    [
        {'projection_binding': {'target_conversation_id': OTHER}},
        {'capture_source_conversation_id': OTHER},
        {'source_conversation_ids': [RID, OTHER]},
    ],
    ids=['its target', 'its capture source', 'a source of its text'],
)
def test_an_upload_into_the_recording_stays_while_a_living_recording_needs_its_file(
    world, delete, monkeypatch, also, dispatched
):
    """Like the upload above, it was sent to the deleted recording and has no ``conversation_ids``."""
    monkeypatch.setattr(cloud_tasks, 'is_conversation_batch_purge_dispatch_configured', lambda: dispatched)
    for rid, cid in ((RID, 'card'), (OTHER, 'living')):
        _recording(world, [_claim(cid, 0, 5)], [_line(rid, 0)], rid=rid)
        _card(world, cid, 0, 5, recordings=(rid,))
    _batch(world, world.files, RID, 'unit')
    tables = {name: world.client.collection(f'batch_pipeline_prod_{name}') for name in ('jobs', 'results', 'artifacts')}
    sent = {'conversation_id': RID, 'conversation_ids': firestore.DELETE_FIELD}
    binding = {'projection_binding': {'target_conversation_id': RID}}
    tables['jobs'].document('unit').update({**sent, 'state': 'committed', **binding, **also})
    tables['results'].document('unit').update({**sent, 'projection_state': 'ready'})
    tables['artifacts'].document('unit-result').update({'conversation_ids': [RID]})
    delete('card')
    _finish(world, monkeypatch)
    assert SECRET not in _said(world) and SECRET in _said(world, OTHER)
    assert _batch_left(world, world.files, 'unit') == ALL('unit')
    row = _row(world, RID).get().to_dict()
    assert row[STATE_FIELD] == 'files_kept'
    assert [(kept['unit'], kept['reason']) for kept in row[KEPT_FIELD]] == [('unit', 'kept_other_conversation')]


@pytest.mark.parametrize(
    'names, reason',
    [
        ([RID, 'merged'], 'kept_other_conversation'),  # Its speech is in a recording that was merged into a living one.
        ([RID, 'ours'], 'kept_other_conversation'),  # A deletion that is not the owner's.
        (None, 'kept_unproven'),  # Nothing says where the speech went.
    ],
    ids=['merged into a living one', 'deleted by us', 'no destination'],
)
def test_a_unit_stays_unless_it_names_only_what_the_owner_deleted(world, delete, monkeypatch, names, reason):
    _recording(world, [_claim('card', 0, 5)], [_line(RID, 0)])
    _card(world, 'card', 0, 5)
    _recording(world, [_claim('living', 0, 5)], [_line(OTHER, 0)], rid=OTHER, sync_merged_from=['merged'])
    _row(world, 'merged').set({'recording': True, 'deleted': True, 'sync_merged_into': OTHER})
    _row(world, 'ours').set({'recording': True, 'deleted': True})
    intent = conversation_tombstones._tombstone_payload('ours', {}, by_owner=False)
    _row(world, RID).parent.parent.collection('deleted_conversations').document('ours').set(intent)
    _batch(world, world.files, RID, 'unit')
    ids = {'conversation_ids': names or firestore.DELETE_FIELD}
    if names is None:
        ids['projection_binding'] = {'target_conversation_id': RID, 'owner_id': world.uid}
    for table in ('jobs', 'results'):
        world.client.collection(f'batch_pipeline_prod_{table}').document('unit').update(ids)
    delete('card')
    _finish(world, monkeypatch)
    assert SECRET not in _said(world) and _batch_left(world, world.files, 'unit') == ALL('unit')
    row = _row(world, RID).get().to_dict()
    assert row[STATE_FIELD] == 'files_kept' and [kept['reason'] for kept in row[KEPT_FIELD]] == [reason]


def _owner_marks(plane, *ids):
    records = _row(plane, RID).parent.parent.collection('deleted_conversations')
    found = {cid: records.document(cid).get().to_dict() for cid in ids}
    return {cid: None if row is None else bool(row.get('deleted_by_owner')) for cid, row in found.items()}


@pytest.mark.parametrize('by_owner', [True, False], ids=['the owner', 'a merge or a clean-up'])
def test_only_an_owners_delete_marks_a_conversation_and_the_rows_merged_into_it(plane, monkeypatch, by_owner):
    from utils.conversations import merge_conversations as merge

    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', lambda *args, **kwargs: None)
    survivor = {'id': 'survivor', 'sync_merged_from': ['donor', 'elsewhere', 'gone']}
    _row(plane, 'survivor').set(survivor)
    _row(plane, 'donor').set({'id': 'donor', 'deleted': True, 'sync_merged_into': 'survivor'})
    _row(plane, 'elsewhere').set({'id': 'elsewhere', 'deleted': True, 'sync_merged_into': 'another'})
    conversation_tombstones.record_deletion(plane.uid, 'survivor', by_owner=by_owner)
    merge.delete_conversation_with_sync_sources(plane.uid, 'survivor', conversation_row=survivor, by_owner=by_owner)
    marks = _owner_marks(plane, 'survivor', 'donor', 'elsewhere', 'gone')
    # The words of ``elsewhere`` are in a conversation that the owner did not delete. ``gone`` proves nothing.
    assert marks == {'survivor': by_owner, 'donor': by_owner, 'elsewhere': False, 'gone': False}


@pytest.mark.parametrize('deferred', [True, False])
def test_an_owners_delete_marks_a_record_that_a_clean_up_left(plane, deferred):
    _row(plane, 'card').set({'id': 'card', 'status': 'completed'})
    conversation_tombstones.record_deletion(plane.uid, 'card')
    assert _owner_marks(plane, 'card') == {'card': False}
    if deferred:
        with conversation_tombstones.defer_batch_purges(plane.uid):
            conversation_tombstones.record_deletion(plane.uid, 'card', by_owner=True)
    else:
        conversation_tombstones.record_deletion(plane.uid, 'card', by_owner=True)
    assert _owner_marks(plane, 'card') == {'card': True}
    conversation_tombstones.record_deletion(plane.uid, 'card')
    assert _owner_marks(plane, 'card') == {'card': True}

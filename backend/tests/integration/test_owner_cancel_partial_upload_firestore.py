"""The owner deletes a partly published upload: real store, projector and eraser on the loopback emulator."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from time import time
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from google.api_core.exceptions import NotFound, ServiceUnavailable
from google.cloud import firestore

from database import archive_links
from database.batch_pipeline_projection_protocol import ProjectionBlocked
from database.batch_pipeline_purge import purge_batch_owner
from database.conversation_tombstones import ERASES_VOICE_SAMPLES
from database.sync_ledger import batch_ledger_owes_held_units, claim_sync_content
from tests.integration.test_batch_pipeline_projection_firestore import active_rows, lane
from utils.batch_pipeline import archive_followup
from utils.batch_pipeline import intake as batch_intake
from utils.batch_pipeline import owner_cancel, projection
from utils.batch_pipeline.owner_cancel import Outcome
from utils.batch_pipeline.owner_cancel_erase import FirestoreEraser
from utils.batch_pipeline.quarantine_recovery import QuarantineRecovery
from utils.batch_pipeline.scheduler import owner_key
from utils.other import storage

pytestmark = pytest.mark.integration


@pytest.fixture
def upload(lane):
    """``seed`` as the lane does, plus the intake receipt and handle a phone would hold."""
    objects = SimpleNamespace(deleted=[], archives=[], fail=0)

    def delete_uri(uid, uri):
        if objects.fail:
            objects.fail -= 1
            raise ServiceUnavailable('synthetic storage outage')
        objects.deleted.append(uri)

    def delete_archives(uid, raw_id, paths, keep=(), skip=None):
        objects.archives.append((tuple(paths), tuple(keep)))
        return 0

    eraser = FirestoreEraser(
        lane.store.namespace, client=lane.client, delete_uri=delete_uri, delete_archives=delete_archives
    )

    projections = lane.projector.store

    def paths_of(batch):
        name = 'audio_omimobilebatch_opus_16000_1_fs320_'
        return [f'raw-mobile-batch/{lane.uid}/{name}{int(item.capture_at)}.bin/digest.bin' for item in batch.items]

    def seed(names, *, files=1, reuse_keys=False, **kwargs):
        batch = lane.seed(names, **kwargs)
        handle = f'bp_{uuid4().hex}'
        for sid in batch.ids:
            job = projections.ref('jobs', sid)
            fields = {'projection_binding.job_id': handle}
            if reuse_keys:
                fields['source_reuse_key'] = uuid4().hex * 2
            job.update(fields)
        batch.binding = replace(batch.binding, job_id=handle)
        batch.ledger.update({'job_id': handle})
        projections.ref('intakes', handle).set(
            {
                'owner_id': lane.uid,
                'owner_key': owner_key(lane.uid),
                'content_id': batch.binding.content_id,
                'segment_ids': list(batch.ids),
                'total_files': files,
                'raw_capture_paths': paths_of(batch) if files > 1 else [],
                'lane': 'fresh',
            }
        )
        return batch

    def cancel(batch, **kwargs):
        return owner_cancel.cancel_owner_upload(
            lane.uid, batch.binding.job_id, store=lane.store, eraser=eraser, now=lane.clock(), **kwargs
        )

    def row(table, sid):
        return projections.ref(table, sid).get().to_dict()

    def poll(batch):
        return batch_intake.durable_status(lane.store, lane.uid, batch.binding.job_id)

    def date_source_row(batch, index=0):
        """The clock of the lane stands in 1970; the row that recognises a file ends 45 days after its text."""
        if key := row('jobs', batch.ids[index]).get('source_reuse_key'):
            source = projections.ref('projections', f'source-{key}')
            assert source.get().to_dict()['segment_id'] == batch.ids[index]
            source.update({'expires_at': datetime.now(timezone.utc) + timedelta(days=45)})

    def left_alone(batch, **kwargs):
        """409: nothing of the upload was stopped, erased or recorded."""

        def rows():
            stored = [projections.ref(table, sid) for table in ('jobs', 'results') for sid in batch.ids]
            stored += [projections.ref('intakes', batch.binding.job_id), batch.ledger]
            return [ref.get().to_dict() for ref in stored]

        before, erased = rows(), (list(objects.deleted), list(objects.archives))
        assert cancel(batch, **kwargs).outcome is Outcome.IN_PROGRESS
        return rows() == before and (objects.deleted, objects.archives) == erased

    def requeue(batch, index):
        """Put a leased unit back in the owner's queue: it is waiting, not running."""
        sid = batch.ids[index]
        assert lane.queue.defer(sid, batch.leases[sid].token, 1, retry_after=1, held_reason='retry')

    def lease_again(batch, *indexes):
        """Waiting units go back to the queue, and a machine takes them. One pull need not hand out all of them."""
        waiting = {batch.ids[index] for index in indexes}
        assert lane.queue.recover(100) == len(waiting)
        for _ in range(240):
            taken = {lease.item.segment_id: lease for lease in lane.queue.pull(100, 32)}
            batch.leases.update(taken)
            waiting -= taken.keys()
            if not waiting:
                return
        raise AssertionError(f'{len(waiting)} units were not handed out')

    return SimpleNamespace(**locals())


def text_of(lane):
    return [segment['text'] for row in active_rows(lane) for segment in row['transcript_segments']]


def test_published_text_stays_waiting_audio_goes_and_the_upload_closes(lane, upload):
    batch = upload.seed(('said', 'waits'))
    lane.finish(batch, 0)
    lane.projector.project(batch.ids[0])
    upload.requeue(batch, 1)
    before = active_rows(lane)
    assert len(before) == 1

    result = upload.cancel(batch)

    assert result.outcome is Outcome.ALREADY_PROCESSED
    assert result.conversation_ids == (before[0]['id'],)
    assert upload.row('jobs', batch.ids[1]) is None
    assert batch.items[1].audio_uri in upload.objects.deleted
    assert batch.items[0].audio_uri not in upload.objects.deleted
    assert upload.row('results', batch.ids[1])['projection_state'] == 'erased'
    # The published unit's own follow-up closes the upload, naming only the published conversation.
    assert batch.ids[0] in lane.store.projection_pending()
    lane.projector.project(batch.ids[0])
    ledger = batch.ledger.get().to_dict()
    assert ledger['status'] == 'completed'
    assert ledger['result']['new_memories'] == [before[0]['id']]
    assert [row['id'] for row in active_rows(lane)] == [before[0]['id']]
    assert active_rows(lane)[0]['transcript_segments'] == before[0]['transcript_segments']
    assert lane.queue.pull(20000, 5) == []


def test_settling_a_stopped_piece_again_preserves_its_existing_marker(lane, upload):
    batch = upload.seed(('said', 'waits'))
    sid = batch.ids[1]
    lane.finish(batch)
    lane.projector.project(batch.ids[0])
    upload.requeue(batch, 1)
    assert upload.cancel(batch).outcome is Outcome.ALREADY_PROCESSED
    marker = upload.projections.ref('results', sid)
    before = marker.get()
    assert before.to_dict()['projection_state'] == 'erased' and upload.row('jobs', sid) is None

    upload.eraser.settle_siblings(lane.uid, (sid,), ())
    assert marker.get().update_time == before.update_time


def test_a_published_piece_is_asked_again_to_close_the_upload(lane, upload):
    batch = upload.seed(('said', 'waits'))
    sid = batch.ids[0]
    lane.finish(batch)
    lane.projector.project(sid)
    upload.requeue(batch, 1)
    # Its previous follow-up ended before the other piece was stopped.
    upload.projections.ref('results', sid).update({'projection_followup_due_at': firestore.DELETE_FIELD})
    assert lane.store.projection_page(followup_due_before=time())[0] == []
    assert batch.ledger.get().to_dict()['status'] == 'processing'

    result = upload.cancel(batch)
    assert result.outcome is Outcome.ALREADY_PROCESSED
    due, _ = lane.store.projection_page(followup_due_before=time())
    assert due == [sid]
    lane.projector.project(due[0])
    ledger = batch.ledger.get().to_dict()
    assert ledger['status'] == 'completed' and ledger['result']['new_memories'] == list(result.conversation_ids)


def test_another_owner_cannot_reschedule_a_published_piece(lane, upload):
    batch = upload.seed(('said', 'waits'))
    sid = batch.ids[0]
    lane.finish(batch)
    lane.projector.project(sid)
    before = upload.row('results', sid)
    assert before['projection_state'] == 'ready' and before['projection']['conversation_id']

    upload.eraser.settle_siblings('other', (), (sid,))
    assert upload.row('results', sid) == before


def test_quarantine_after_the_request_keeps_the_source_and_closes_without_text(lane, upload):
    batch = upload.seed(('held',))
    sid = batch.ids[0]
    lane.finish(batch)
    assert upload.cancel(batch, erase=False).outcome is Outcome.CANCELLED
    assert batch.ledger.get().to_dict()['owner_cancel_requested_at'] == lane.clock()
    session = upload.projections.session(sid, batch.binding, lane.clock())
    before = upload.row('jobs', sid)

    session.persist_empty(quarantined=True)
    row = upload.row('results', sid)
    assert row['projection_state'] == 'ready' and row['projection']['disposition'] == 'superseded'
    assert upload.row('jobs', sid) == before and not upload.objects.deleted
    assert active_rows(lane) == []


def test_a_refused_silent_record_assignment_closes_without_replacing_live_text(lane, upload):
    batch = upload.seed(('silent',))
    sid, item = batch.ids[0], batch.items[0]
    target = lane.user.collection('conversations').document(item.conversation_id)
    live = projection.build_incoming(item, batch.binding, lane.payload)
    live.update(id=target.id, record_lane_owner='batch_sync_v1', status='completed')
    target.set(lane.conversations.encode_conversation_for_write(lane.uid, live, 'standard'))
    upload.projections.ref('jobs', sid).update(
        {'projection_binding.record_origin': True, 'projection_binding.target_conversation_id': target.id}
    )
    lane.finish(batch, outcome='silence')
    before = text_of(lane)
    assert before and upload.cancel(batch).outcome is Outcome.CANCELLED

    lane.projector.project(sid)
    receipt = upload.row('results', sid)['projection']
    assert receipt['disposition'] == 'superseded' and not receipt['conversation_id']
    assert text_of(lane) == before and batch.ledger.get().to_dict()['status'] == 'completed'


def test_a_running_unit_that_finishes_after_the_request_adds_no_text(lane, upload):
    batch = upload.seed(('said', 'runs'))
    later = upload.seed(('later',), capture_at=9000)
    lane.finish(batch, 0)
    lane.projector.project(batch.ids[0])
    before = text_of(lane)

    assert upload.cancel(batch).outcome is Outcome.IN_PROGRESS
    lane.finish(batch, 1)
    assert upload.cancel(batch).outcome is Outcome.IN_PROGRESS  # its transcript is on its way to a conversation
    lane.finish(later)
    lane.projector.project_owner(lane.uid, limit=16, budget_seconds=60)

    receipt = upload.row('results', batch.ids[1])['projection']
    assert receipt['disposition'] == 'superseded' and not receipt.get('conversation_id')
    # The next recording of the same owner is not held up.
    assert later.ledger.get().to_dict()['status'] == 'completed'
    assert len(text_of(lane)) == 2 * len(before)

    result = upload.cancel(batch)
    assert result.outcome is Outcome.ALREADY_PROCESSED and len(result.conversation_ids) == 1
    assert upload.row('jobs', batch.ids[1]) is None
    assert batch.items[1].audio_uri in upload.objects.deleted
    assert len(text_of(lane)) == 2 * len(before)


def test_a_request_that_lands_during_assignment_wins_over_the_planned_text(lane, upload, monkeypatch):
    """The request commits after the projector planned the words and before it writes them."""
    batch = upload.seed(('races',))
    lane.finish(batch)
    original, answers = projection.build_incoming, []

    def request_first(*args, **kwargs):
        planned = original(*args, **kwargs)
        if not answers:
            answers.append(upload.cancel(batch))
        return planned

    monkeypatch.setattr(projection, 'build_incoming', request_first)
    lane.projector.project(batch.ids[0])
    assert [(answer.outcome, answer.erasure) for answer in answers] == [(Outcome.CANCELLED, 'pending')]
    assert active_rows(lane) == []
    assert upload.row('results', batch.ids[0])['projection']['disposition'] == 'superseded'
    result = upload.cancel(batch)
    assert (result.outcome, result.erasure) == (Outcome.CANCELLED, 'complete')
    assert upload.poll(batch)['status'] == 'failed'


def test_storage_that_fails_half_way_keeps_the_request_open(lane, upload):
    batch = upload.seed(('said', 'one', 'two'))
    lane.finish(batch, 0)
    lane.projector.project(batch.ids[0])
    upload.requeue(batch, 1)
    upload.requeue(batch, 2)
    upload.objects.fail = 1
    assert upload.cancel(batch).outcome is Outcome.IN_PROGRESS
    assert upload.row('jobs', batch.ids[1])['state'] == 'privacy_blocked'
    assert lane.queue.recover(20000) == 0 and lane.queue.pull(20000, 5) == []
    result = upload.cancel(batch)
    assert result.outcome is Outcome.ALREADY_PROCESSED
    assert {item.audio_uri for item in batch.items[1:]} <= set(upload.objects.deleted)
    assert upload.cancel(batch) == result


def test_recovery_cannot_publish_after_the_request(lane, upload, monkeypatch):
    """One held piece is already being recovered when the owner deletes; the other is only offered later."""
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_MODE', 'on')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_ALL_ADMITTED', 'true')
    recovery = QuarantineRecovery(lane.store, Mock(), clock=lambda: 100)
    batch = upload.seed(('said', 'recovering', 'held'))
    lane.finish(batch, 0)
    lane.projector.project(batch.ids[0])
    _, recovering, held = batch.ids
    for sid in (recovering, held):
        assert lane.queue.fail(sid, batch.leases[sid].token, 1, quarantine=True)
    token = recovery.protocol.prepare(recovering, lane.uid, 100)['recovery']['token']
    assert recovery.protocol.start(recovering, token, 100)
    before = text_of(lane)

    assert upload.cancel(batch).outcome is Outcome.IN_PROGRESS
    assert upload.row('jobs', held) is None
    with pytest.raises(ProjectionBlocked):  # nothing is left to recover
        recovery.protocol.prepare(held, lane.uid, 101)
    assert lane.queue.pull(20000, 5) == []

    assert recovery.protocol.settle(recovering, token, 101, f'gs://synthetic/{recovering}')
    lane.merge.commit_next(lane.uid, 103)
    lane.projector.project_owner(lane.uid, limit=16, budget_seconds=60)
    assert text_of(lane) == before
    assert upload.cancel(batch).outcome is Outcome.ALREADY_PROCESSED
    assert upload.row('jobs', recovering) is None
    assert text_of(lane) == before


def test_the_same_bytes_sent_again_are_not_admitted(lane, upload):
    batch = upload.seed(('said', 'waits'))
    lane.finish(batch, 0)
    lane.projector.project(batch.ids[0])
    upload.requeue(batch, 1)
    upload.cancel(batch)
    lane.projector.project(batch.ids[0])
    ledger = batch.ledger.get().to_dict()
    assert ledger['status'] == 'completed' and ledger['owner_cancel_requested_at'] == lane.clock()
    assert not batch_ledger_owes_held_units(ledger)
    claim = claim_sync_content(lane.uid, batch.binding.content_id, 'another-job', 'fresh', firestore_client=lane.client)
    assert claim['outcome'] == 'owner_cancelled'


@pytest.mark.parametrize('reuse_keys', [True, False])
def test_a_sibling_file_goes_back_to_the_phone_only_when_its_text_is_recognised(lane, upload, reuse_keys):
    batch = upload.seed(('sibling', 'deleted'), files=2, reuse_keys=reuse_keys)
    lane.finish(batch, 0)
    lane.projector.project(batch.ids[0])
    upload.date_source_row(batch)
    assert upload.left_alone(batch)  # the other piece is still being transcribed
    upload.requeue(batch, 1)
    if not reuse_keys:
        assert upload.left_alone(batch)
        return
    # A silent piece owns its source file too; the erased one must give it up.
    erased_key = upload.row('jobs', batch.ids[1])['source_reuse_key']
    upload.projections.ref('projections', f'source-{erased_key}').set({'segment_id': batch.ids[1]})
    assert upload.cancel(batch).outcome is Outcome.ALREADY_PROCESSED
    answer = upload.poll(batch)
    assert upload.row('projections', f'source-{erased_key}') is None
    assert (answer['status'], answer['reason_code']) == ('failed', 'owner_cancelled')
    key = upload.row('jobs', batch.ids[0])['source_reuse_key']
    assert upload.row('projections', f'source-{key}')['segment_id'] == batch.ids[0]


def test_the_source_file_row_of_another_piece_stays(lane, upload):
    """An erased piece gives up its own claim on a file, never the claim of the piece that has the text."""
    batch = upload.seed(('said', 'waits'), files=2, reuse_keys=True)
    key = upload.row('jobs', batch.ids[1])['source_reuse_key']
    upload.projections.ref('projections', f'source-{key}').set({'segment_id': 'another-piece'})
    lane.finish(batch, 0)
    lane.projector.project(batch.ids[0])
    upload.date_source_row(batch)
    upload.requeue(batch, 1)
    assert upload.cancel(batch).outcome is Outcome.ALREADY_PROCESSED
    assert upload.row('jobs', batch.ids[1]) is None
    assert upload.row('projections', f'source-{key}')['segment_id'] == 'another-piece'


def stop_between_two_parts(lane, batch, monkeypatch):
    """One unit has three parts; the projector stops after the first one is in a conversation."""
    lane.payload.update(
        audio_seconds=310,
        speech_seconds=3.0,
        speech_spans=[{'start': i * 150, 'end': i * 150 + 1} for i in range(3)],
        words=[{'word': f'Group {i}.', 'timestamp': [i * 150, i * 150 + 1]} for i in range(3)],
        diarization={'turns': [{'start': 0, 'end': 310, 'speaker': 'SPEAKER_00'}]},
    )
    lane.finish(batch)
    original, calls = projection.build_incoming, []

    def crash(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError('synthetic between groups')
        return original(*args, **kwargs)

    monkeypatch.setattr(projection, 'build_incoming', crash)
    with pytest.raises(RuntimeError, match='between groups'):
        lane.projector.project(batch.ids[0])
    monkeypatch.setattr(projection, 'build_incoming', original)
    assert len(active_rows(lane)) == 1


def test_a_unit_with_some_parts_in_conversations_reports_them_and_adds_no_more(lane, upload, monkeypatch):
    batch = upload.seed(('long',), duration_seconds=310)
    stop_between_two_parts(lane, batch, monkeypatch)

    assert upload.cancel(batch).outcome is Outcome.IN_PROGRESS
    lane.projector.project_owner(lane.uid, limit=16, budget_seconds=60)
    rows = active_rows(lane)
    assert len(rows) == 1
    result = upload.cancel(batch)
    assert result.outcome is Outcome.ALREADY_PROCESSED and result.conversation_ids == (rows[0]['id'],)


def delete_conversation(lane, *, purge=True, **marker):
    """The only conversation goes, and the real purge removes its units. By default its owner deleted it."""
    (row,) = active_rows(lane)
    lane.user.collection('conversations').document(row['id']).set({'deleted': True}, merge=True)
    lane.user.collection('deleted_conversations').document(row['id']).set(marker or {ERASES_VOICE_SAMPLES: False})
    if purge:
        purge_conversation(lane, row['id'])
    assert text_of(lane) == []
    return row['id']


def purge_conversation(lane, conversation_id):
    options = dict(firestore_client=lane.client, namespaces=[lane.store.namespace], conversation_id=conversation_id)
    purge_batch_owner(lane.uid, delete_uri=lambda uid, uri: None, **options)


@pytest.mark.parametrize('when', ['request open', 'request settled'])
def test_the_speech_of_a_deleted_conversation_is_not_sent_again(lane, upload, when):
    batch = upload.seed(('sibling', 'deleted'), files=2, reuse_keys=True)
    lane.finish(batch, 0)
    lane.projector.project(batch.ids[0])
    upload.date_source_row(batch)
    upload.requeue(batch, 1)
    if when == 'request settled':
        assert upload.cancel(batch).outcome is Outcome.ALREADY_PROCESSED
        assert upload.poll(batch)['status'] == 'failed'
    else:
        upload.objects.fail = 1
        assert upload.cancel(batch).outcome is Outcome.IN_PROGRESS
        assert upload.poll(batch)['status'] == 'processing'
    delete_conversation(lane)
    last = upload.cancel(batch)
    assert (last.outcome, last.conversation_ids) == (Outcome.ALREADY_PROCESSED, ())
    assert upload.poll(batch)['status'] == 'processing' and text_of(lane) == []


@pytest.mark.parametrize('merged', [False, True])
def test_a_request_outlives_the_last_unit_of_its_upload(lane, upload, monkeypatch, merged):
    """The request then erases the original of the deleted text. A merge keeps the text, so its original stays."""
    batch = upload.seed(('long',), duration_seconds=310)
    handle, original = batch.binding.job_id, f'raw-mobile-batch/{lane.uid}/omi_opus_16000_1_1000.bin/digest.bin'
    upload.projections.ref('intakes', handle).update({'raw_capture_paths': [original]})
    stop_between_two_parts(lane, batch, monkeypatch)
    assert upload.cancel(batch).outcome is Outcome.IN_PROGRESS and not upload.objects.archives
    delete_conversation(lane, **({'kept_by_merge': True} if merged else {}))
    assert upload.row('intakes', handle)['segment_ids'] == [] and upload.row('jobs', batch.ids[0]) is None

    last = upload.cancel(batch)
    assert (last.outcome, last.conversation_ids) == (Outcome.ALREADY_PROCESSED, ())
    assert upload.objects.archives == [((original,), (original,) if merged else ())]
    assert upload.poll(batch)['status'] == 'processing'


@pytest.mark.parametrize('hold', [False, True])
def test_a_stored_transcript_that_waits_its_turn_is_never_published(lane, upload, hold):
    """An earlier recording is still being transcribed, so this one has its text and no conversation yet."""
    earlier = upload.seed(('earlier',))
    batch, later = upload.seed(('deleted',), capture_at=2000.0), upload.seed(('later',), capture_at=9000.0)
    lane.finish(batch)
    lane.finish(later)
    assert upload.row('jobs', batch.ids[0])['state'] == 'result_ready'
    result = upload.cancel(batch, erase=not hold)
    assert (result.outcome, result.erasure) == (Outcome.CANCELLED, 'pending' if hold else 'complete')
    lane.finish(earlier)
    lane.merge.commit_next(lane.uid, 3)
    lane.projector.project_owner(lane.uid, limit=16, budget_seconds=60)
    assert len(text_of(lane)) == 2  # the recordings before and after it
    row = upload.row('jobs', batch.ids[0])
    assert row['state'] == 'privacy_blocked' and row['result'] if hold else row is None
    assert (batch.items[0].audio_uri in upload.objects.deleted) is not hold
    if hold:
        assert upload.cancel(batch).erasure == 'complete' and upload.row('jobs', batch.ids[0]) is None


@pytest.mark.parametrize('again', ['legal hold', 'storage fails'])
def test_an_open_request_keeps_no_end_date_that_completion_set_after_it(lane, upload, again):
    batch = upload.seed(('runs',))
    handle, sid = batch.binding.job_id, batch.ids[0]
    upload.cancel(batch, erase=again != 'legal hold')
    lane.finish(batch, 0)
    lane.projector.project_owner(lane.uid, limit=16, budget_seconds=60)
    lane.projector.project(sid)
    assert upload.row('jobs', sid)['expires_at'] and 'expires_at' not in upload.row('intakes', handle)

    upload.projections.ref('intakes', handle).update({'expires_at': 'by an older release'})
    upload.objects.fail = 0 if again == 'legal hold' else 1
    assert upload.cancel(batch, erase=again != 'legal hold').erasure != 'complete'
    assert 'expires_at' not in upload.row('intakes', handle) and 'expires_at' not in batch.ledger.get().to_dict()
    if again == 'storage fails':
        assert upload.row('jobs', sid)['state'] == 'privacy_blocked'
        assert not any('expires_at' in upload.row(table, sid) for table in ('jobs', 'results'))
    last = upload.cancel(batch)
    assert (last.outcome, last.erasure) == (Outcome.CANCELLED, 'complete')
    assert upload.row('intakes', handle)['expires_at']


class _Original:
    """One stored original, as far as the follow-up and the erasure use it."""

    def __init__(self, bucket, name, job):
        self.bucket, self.name, self.generation, self.metageneration = bucket, name, 1, 1
        self.metadata, self.time_created = {'sync_job_id': job}, datetime(2026, 12, 27, tzinfo=timezone.utc)

    def reload(self, **_):
        if self.name not in self.bucket:
            raise NotFound('gone')

    def patch(self, **_):
        self.reload()
        self.metageneration += 1

    def delete(self, **_):
        self.reload()
        del self.bucket[self.name]


@pytest.fixture
def originals(lane, upload, monkeypatch):
    """The real erasure and the real follow-up of originals, over a bucket in memory."""
    blobs = {}
    objects = SimpleNamespace(fail=0)

    def list_blobs(prefix='', versions=False):
        if objects.fail:
            objects.fail -= 1
            raise ServiceUnavailable('synthetic storage outage')
        return [blob for name, blob in sorted(blobs.items()) if name.startswith(prefix)]

    bucket = SimpleNamespace(
        list_blobs=list_blobs, blob=lambda name, generation=None: blobs.get(name) or _Original(blobs, name, 'none')
    )
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda _: bucket))
    upload.eraser.delete_archives = storage.delete_unlinked_upload_archives

    def add(batch):
        handle, content = batch.binding.job_id, batch.binding.content_id
        paths = upload.paths_of(batch)
        for path in paths:
            blobs[path] = _Original(blobs, path, handle.removeprefix('bp_'))
            archive_links.register(lane.uid, content, path, None, firestore_client=lane.client)
        upload.projections.ref('intakes', handle).update({'raw_capture_paths': paths})
        return paths

    def follow_up(batch):
        """The periodic job files every original of the upload under every conversation with text of it."""
        row = archive_links.pending(lane.client, lane.uid, batch.binding.content_id)
        for _ in range(12):
            if (snapshot := row.get()).exists:
                archive_followup.deliver(lane.client, bucket, snapshot)

    return SimpleNamespace(blobs=blobs, objects=objects, add=add, follow_up=follow_up)


def file_under(lane, originals, batch, conversations):
    row = archive_links.pending(lane.client, lane.uid, batch.binding.content_id)
    row.update({'ids': conversations, 'state': 'ready', 'partial': True, 'offset': 0})
    originals.follow_up(batch)
    assert all(archive_links.FINAL in blob.metadata for blob in originals.blobs.values())


def drain(lane, batch):
    lane.projector.project_owner(lane.uid, limit=16, budget_seconds=60)
    lane.projector.project(batch.ids[0])


@pytest.mark.parametrize('follow_up', [True, False])
@pytest.mark.parametrize('why', ['storage failed', 'the upload was filed before'])
def test_the_original_of_the_deleted_recording_goes_although_the_whole_upload_is_filed(
    lane, upload, originals, why, follow_up
):
    batch = upload.seed(('kept', 'deleted'), files=2, reuse_keys=True)
    kept, deleted = originals.add(batch)
    lane.finish(batch, 0)
    lane.projector.project(batch.ids[0])
    upload.date_source_row(batch)
    upload.requeue(batch, 1)
    if why == 'storage failed':
        originals.objects.fail = 1
        assert upload.cancel(batch).outcome is Outcome.IN_PROGRESS
        drain(lane, batch)
    if follow_up:
        originals.follow_up(batch)
        filed = [archive_links.FINAL in originals.blobs[path].metadata for path in (kept, deleted)]
        assert filed == [True, True] or why == 'the upload was filed before'
    assert upload.cancel(batch).outcome is Outcome.ALREADY_PROCESSED
    assert list(originals.blobs) == [kept]
    assert upload.row('intakes', batch.binding.job_id)['raw_capture_paths'] == [kept]


def send_again(lane, upload, key):
    """The phone sends the other recording again: the same moment, length and source file as the first copy."""
    again = upload.seed(('again',))
    upload.projections.ref('jobs', again.ids[0]).update({'source_reuse_key': key})
    lane.finish(again)
    for _ in range(3):
        lane.merge.commit_next(lane.uid, 3)
    lane.projector.project_owner(lane.uid, limit=16, budget_seconds=60)


class _Hours(float):
    """The recordings of an upload this far apart get a conversation each."""

    def __add__(self, other):
        return float(self) + other * 480


@pytest.mark.parametrize('waits', [True, False])
def test_words_deleted_before_the_request_do_not_come_back(lane, upload, originals, waits):
    """The recording had joined an earlier conversation, so nothing but the upload itself says that its text is gone.

    The owner deleted that conversation, then one of the upload's other two recordings on the phone.
    """
    earlier = upload.seed(('earlier',), capture_at=950.0)
    lane.finish(earlier)
    lane.projector.project(earlier.ids[0])
    batch = upload.seed(('gone', 'second', 'third'), files=3, reuse_keys=True, capture_at=_Hours(1000.0))
    paths = originals.add(batch)
    lane.finish(batch, 0)
    lane.projector.project(batch.ids[0])
    assert len(active_rows(lane)) == 1 and len(text_of(lane)) == 2
    upload.date_source_row(batch)
    if waits:
        upload.requeue(batch, 1)
        upload.requeue(batch, 2)
    delete_conversation(lane)
    assert upload.row('intakes', batch.binding.job_id)['segment_ids'] == list(batch.ids[1:])
    for _ in range(2):
        assert upload.left_alone(batch)
        assert upload.poll(batch)['status'] != 'failed'  # that would send the deleted words again
    assert sorted(originals.blobs) == sorted(paths)

    # The phone sends its upload again: it is still the same one, and the deleted recording is not read again.
    content = batch.binding.content_id
    claim = claim_sync_content(lane.uid, content, 'another-job', 'fresh', firestore_client=lane.client)
    assert claim['outcome'] != 'claimed' and upload.row('jobs', batch.ids[0]) is None
    if waits:
        upload.lease_again(batch, 1, 2)
    lane.finish(batch, 1)
    lane.finish(batch, 2)
    for _ in range(3):
        lane.merge.commit_next(lane.uid, 3)
    lane.projector.project_owner(lane.uid, limit=16, budget_seconds=60)
    left = sorted(row['id'] for row in active_rows(lane))
    assert len(left) == len(text_of(lane)) == 2
    last = upload.cancel(batch)
    assert last.outcome is Outcome.ALREADY_PROCESSED and sorted(last.conversation_ids) == left


@pytest.mark.parametrize('filed', [True, False])
@pytest.mark.parametrize('purge', [True, False])
def test_a_conversation_deleted_while_the_request_waits_takes_its_original_and_no_other(
    lane, upload, originals, purge, filed
):
    batch = upload.seed(('gone', 'kept', 'waiting'), files=3, reuse_keys=True, capture_at=_Hours(1000.0))
    _, kept, _ = originals.add(batch)
    lane.finish(batch, 0)
    lane.projector.project(batch.ids[0])
    conversation = active_rows(lane)[0]['id']
    lane.finish(batch, 1)
    lane.projector.project(batch.ids[1])
    both = sorted(row['id'] for row in active_rows(lane))
    assert len(both) == 2
    if filed:
        file_under(lane, originals, batch, both)
    upload.date_source_row(batch, 0)
    upload.date_source_row(batch, 1)
    upload.requeue(batch, 2)
    originals.objects.fail = 1
    assert upload.cancel(batch).outcome is Outcome.IN_PROGRESS and len(originals.blobs) == 3
    lane.user.collection('conversations').document(conversation).set({'deleted': True}, merge=True)
    marker = lane.user.collection('deleted_conversations').document(conversation)
    marker.set({ERASES_VOICE_SAMPLES: False})
    if purge:
        purge_conversation(lane, conversation)
    assert upload.cancel(batch).outcome is Outcome.ALREADY_PROCESSED
    assert set(originals.blobs) == {kept}


def say_with_a_pause(lane, batch, index):
    """One recording: a sentence, two and a half minutes of silence, a second sentence."""
    lane.client.collection(f'{lane.store.namespace}_jobs').document(batch.ids[index]).update(
        {'duration_seconds': 160.0}
    )
    usual = dict(lane.payload)
    lane.payload.update(
        audio_seconds=160,
        speech_seconds=2.0,
        speech_spans=[{'start': at, 'end': at + 1} for at in (0, 150)],
        words=[{'word': f'Sentence {i}.', 'timestamp': [i * 150, i * 150 + 1]} for i in range(2)],
        diarization={'turns': [{'start': 0, 'end': 160, 'speaker': 'SPEAKER_00'}]},
    )
    lane.finish(batch, index)
    lane.projector.project(batch.ids[index])
    lane.payload.clear()
    lane.payload.update(usual)


class _At(float):
    """The recordings of an upload start at these moments."""

    def __new__(cls, *starts):
        made = super().__new__(cls, starts[0])
        made.starts = starts
        return made

    def __add__(self, other):
        return self.starts[int(other / 30)]


@pytest.mark.parametrize('deleted, left', [(0, 'Sentence 1.'), (1, 'Sentence 0.')])
def test_the_original_of_a_recording_stays_while_half_of_its_words_do(lane, upload, originals, deleted, left):
    """Its words are in two conversations, and another recording of the upload has text in the one that stays."""
    starts = (1000.0, 1170.0, 20000.0) if deleted == 0 else (1040.0, 1000.0, 20000.0)
    batch = upload.seed(('pause', 'beside', 'waiting'), files=3, reuse_keys=True, capture_at=_At(*starts))
    pause, beside, _ = originals.add(batch)
    if deleted:
        lane.finish(batch, 1)
        lane.projector.project(batch.ids[1])
    say_with_a_pause(lane, batch, 0)
    if not deleted:
        lane.finish(batch, 1)
        lane.projector.project(batch.ids[1])
    both = [row['id'] for row in sorted(active_rows(lane), key=lambda row: row['started_at'])]
    assert len(both) == 2
    file_under(lane, originals, batch, both)
    upload.date_source_row(batch, 0)
    upload.date_source_row(batch, 1)
    upload.requeue(batch, 2)
    originals.objects.fail = 1
    assert upload.cancel(batch).outcome is Outcome.IN_PROGRESS
    lane.user.collection('conversations').document(both[deleted]).set({'deleted': True}, merge=True)
    lane.user.collection('deleted_conversations').document(both[deleted]).set({ERASES_VOICE_SAMPLES: False})
    purge_conversation(lane, both[deleted])
    for _ in range(2):
        assert upload.cancel(batch).outcome is Outcome.ALREADY_PROCESSED
    assert any(left in text for text in text_of(lane))
    assert set(originals.blobs) == {pause, beside}


def test_a_piece_with_a_held_part_counts_as_deleted_before_the_purge(lane, upload, originals):
    """The second part of its text was held back, the owner deleted the first, and a follow-up met that deletion."""
    earlier = upload.seed(('earlier',), capture_at=950.0)  # so the piece's own conversation id is not the deleted one
    lane.finish(earlier)
    lane.projector.project(earlier.ids[0])
    batch = upload.seed(('kept', 'deleted'), files=2, reuse_keys=True, capture_at=_At(1000.0, 20000.0))
    originals.add(batch)
    say_with_a_pause(lane, batch, 0)
    upload.requeue(batch, 1)
    kept = batch.ids[0]
    first, second = (upload.row('results', kept)['projection_parts'][part] for part in '01')
    lane.user.collection('conversations').document(second['conversation_id']).delete()
    held = {'conversation_id': None, 'state': 'quarantined', 'disposition': 'ambiguous_generation'}
    upload.projections.ref('results', kept).update(
        {
            'projection_state': 'persisted',
            'projection_parts.0.state': 'persisted',
            'projection_parts.1': {**second, **held, 'enrichment_required': False},
            'projection.conversation_id': None,
        }
    )
    conversation = delete_conversation(lane, purge=False)
    assert conversation == first['conversation_id']
    receipt = dict(upload.row('results', kept)['projection_parts']['0'])
    lane.projector.store.settle_deleted_output(kept, batch.binding, lane.clock(), receipt, part_index=0)
    assert upload.row('results', kept)['projection_state'] == 'quarantine_held'
    for purged in (False, True):
        if purged:
            purge_conversation(lane, conversation)
        assert upload.left_alone(batch)
        assert upload.poll(batch)['status'] != 'failed'  # that would send the deleted words again
    assert text_of(lane) == [] and len(originals.blobs) == 2


@pytest.mark.parametrize('moment', ['nothing yet', 'a follow-up', 'half of the purge', 'after the answer'])
def test_a_deletion_counts_before_the_purge_of_the_conversation_is_done(lane, upload, moment):
    """What has run between the deletion and the request. Then the phone does what it is told, and the purge ends."""
    earlier = upload.seed(('earlier',), capture_at=950.0)
    lane.finish(earlier)
    lane.projector.project(earlier.ids[0])
    batch = upload.seed(('kept', 'deleted'), files=2, reuse_keys=True, capture_at=1000.0)
    lane.finish(batch, 0)
    lane.projector.project(batch.ids[0])
    upload.date_source_row(batch)
    upload.requeue(batch, 1)
    kept, handle = batch.ids[0], batch.binding.job_id
    if moment == 'after the answer':
        assert upload.cancel(batch).outcome is Outcome.ALREADY_PROCESSED
        assert upload.poll(batch)['status'] == 'failed'
    intake = upload.row('intakes', handle)
    conversation = delete_conversation(lane, purge=moment == 'half of the purge')
    if moment == 'half of the purge':  # it takes the intake last
        upload.projections.ref('intakes', handle).set(intake)
    elif moment == 'a follow-up':
        _, entry, binding = lane.projector.store.read(kept)
        lane.projector.store.settle_deleted_output(kept, binding, lane.clock(), dict(entry['projection']))
        assert upload.row('results', kept)['projection']['disposition'] == 'output_deleted'
    for _ in range(2):
        if moment == 'after the answer':
            last = upload.cancel(batch)
            assert (last.outcome, last.conversation_ids) == (Outcome.ALREADY_PROCESSED, ())
        else:
            assert upload.left_alone(batch)
        assert upload.poll(batch)['status'] != 'failed'  # that would send the deleted words again
    purge_conversation(lane, conversation)
    lane.projector.project_owner(lane.uid, limit=16, budget_seconds=60)
    assert upload.poll(batch)['status'] != 'failed' and text_of(lane) == []


@pytest.mark.parametrize('ended', ['before the request', 'after the answer', None])
def test_a_recording_goes_back_only_while_its_source_row_stands(lane, upload, ended):
    batch = upload.seed(('kept', 'deleted'), files=2, reuse_keys=True)
    lane.finish(batch, 0)
    lane.projector.project(batch.ids[0])
    upload.requeue(batch, 1)
    key = upload.row('jobs', batch.ids[0])['source_reuse_key']
    source = upload.projections.ref('projections', f'source-{key}')
    upload.date_source_row(batch)
    if ended == 'before the request':
        source.delete()  # its end date: 45 days after the text was written
        assert upload.left_alone(batch) and upload.poll(batch)['status'] != 'failed'
        return
    assert upload.cancel(batch).outcome is Outcome.ALREADY_PROCESSED
    if ended == 'after the answer':
        source.delete()
    assert upload.poll(batch)['status'] == ('processing' if ended else 'failed')
    if not ended:
        send_again(lane, upload, key)
    assert len(text_of(lane)) == 1


@pytest.mark.parametrize('target_deleted', [True, False])
def test_text_that_was_merged_is_gone_only_when_its_last_conversation_is(lane, upload, target_deleted):
    markers = lane.user.collection('deleted_conversations')
    markers.document('source').set({ERASES_VOICE_SAMPLES: False, 'kept_by_merge': True})
    merge = {'uid': lane.uid, 'kind': 'conversation_merge', 'phase': 'source_cleanup', 'merge_target_id': 'target'}
    lane.client.collection('conversation_finalization_jobs').document(f'merge-{lane.uid}').set(
        {**merge, 'conversation_ids': ['source', 'target']}
    )
    if target_deleted:
        markers.document('target').set({ERASES_VOICE_SAMPLES: False})
    assert upload.eraser.text_deleted(lane.uid, ['source']) is target_deleted

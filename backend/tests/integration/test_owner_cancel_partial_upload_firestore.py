"""The owner deletes a partly published upload: real store, projector and eraser on the loopback emulator."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from google.api_core.exceptions import ServiceUnavailable

from database.batch_pipeline_projection_protocol import ProjectionBlocked
from database.sync_ledger import batch_ledger_owes_held_units, claim_sync_content
from tests.integration.test_batch_pipeline_projection_firestore import active_rows, lane
from utils.batch_pipeline import intake as batch_intake
from utils.batch_pipeline import owner_cancel, projection
from utils.batch_pipeline.owner_cancel import Outcome
from utils.batch_pipeline.owner_cancel_erase import FirestoreEraser
from utils.batch_pipeline.quarantine_recovery import QuarantineRecovery
from utils.batch_pipeline.scheduler import owner_key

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

    def delete_archives(uid, raw_id, paths, keep=()):
        objects.archives.append((tuple(paths), tuple(keep)))
        return 0

    eraser = FirestoreEraser(
        lane.store.namespace, client=lane.client, delete_uri=delete_uri, delete_archives=delete_archives
    )

    projections = lane.projector.store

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
                'lane': 'fresh',
            }
        )
        return batch

    def cancel(batch):
        return owner_cancel.cancel_owner_upload(
            lane.uid, batch.binding.job_id, store=lane.store, eraser=eraser, now=lane.clock()
        )

    def row(table, sid):
        return projections.ref(table, sid).get().to_dict()

    def poll(batch):
        return batch_intake.durable_status(lane.store, lane.uid, batch.binding.job_id)

    def requeue(batch, index):
        """Put a leased unit back in the owner's queue: it is waiting, not running."""
        sid = batch.ids[index]
        assert lane.queue.defer(sid, batch.leases[sid].token, 1, retry_after=1, held_reason='retry')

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


def test_a_running_unit_that_finishes_after_the_request_adds_no_text(lane, upload):
    batch = upload.seed(('said', 'runs'))
    later = upload.seed(('later',), capture_at=9000)
    lane.finish(batch, 0)
    lane.projector.project(batch.ids[0])
    before = text_of(lane)

    assert upload.cancel(batch).outcome is Outcome.IN_PROGRESS
    lane.finish(batch, 1)
    assert upload.cancel(batch).outcome is Outcome.IN_PROGRESS  # its transcript is ready, not yet assigned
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
            answers.append(upload.cancel(batch).outcome)
        return planned

    monkeypatch.setattr(projection, 'build_incoming', request_first)
    lane.projector.project(batch.ids[0])
    assert answers == [Outcome.IN_PROGRESS]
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
    assert upload.cancel(batch).outcome is Outcome.IN_PROGRESS  # the other piece is still being transcribed
    assert upload.poll(batch)['reason_code'] == 'batch_unit_held'
    lane.finish(batch, 1)
    lane.projector.project_owner(lane.uid, limit=16, budget_seconds=60)
    if reuse_keys:  # A silent piece owns its source file too; the erased one must give it up.
        erased_key = upload.row('jobs', batch.ids[1])['source_reuse_key']
        upload.projections.ref('projections', f'source-{erased_key}').set({'segment_id': batch.ids[1]})
    assert upload.cancel(batch).outcome is Outcome.ALREADY_PROCESSED
    answer = upload.poll(batch)
    if reuse_keys:
        assert upload.row('projections', f'source-{erased_key}') is None
        assert (answer['status'], answer['reason_code']) == ('failed', 'owner_cancelled')
        key = upload.row('jobs', batch.ids[0])['source_reuse_key']
        assert upload.row('projections', f'source-{key}')['segment_id'] == batch.ids[0]
    else:
        assert (answer['status'], answer['reason_code']) == ('processing', 'batch_unit_held')
        # The upload closes, but its handle never expires into a 404 while the phone holds the file.
        lane.projector.project(batch.ids[0])
        assert batch.ledger.get().to_dict()['status'] == 'completed'
        assert 'expires_at' not in upload.row('intakes', batch.binding.job_id)


def test_the_source_file_row_of_another_piece_stays(lane, upload):
    """An erased piece gives up its own claim on a file, never the claim of the piece that has the text."""
    batch = upload.seed(('said', 'waits'), files=2, reuse_keys=True)
    key = upload.row('jobs', batch.ids[1])['source_reuse_key']
    upload.projections.ref('projections', f'source-{key}').set({'segment_id': 'another-piece'})
    lane.finish(batch, 0)
    lane.projector.project(batch.ids[0])
    upload.requeue(batch, 1)
    assert upload.cancel(batch).outcome is Outcome.ALREADY_PROCESSED
    assert upload.row('jobs', batch.ids[1]) is None
    assert upload.row('projections', f'source-{key}')['segment_id'] == 'another-piece'


def test_a_unit_with_some_parts_in_conversations_reports_them_and_adds_no_more(lane, upload, monkeypatch):
    batch = upload.seed(('long',), duration_seconds=310)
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

    assert upload.cancel(batch).outcome is Outcome.IN_PROGRESS
    lane.projector.project_owner(lane.uid, limit=16, budget_seconds=60)
    rows = active_rows(lane)
    assert len(rows) == 1
    result = upload.cancel(batch)
    assert result.outcome is Outcome.ALREADY_PROCESSED and result.conversation_ids == (rows[0]['id'],)

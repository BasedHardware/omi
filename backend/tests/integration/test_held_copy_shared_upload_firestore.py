"""An upload that lost its deleted part, with the real purge and projector: when its held copy goes, and when not."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from google.cloud import firestore

from config.conversation_purge_switches import HELD_COPIES_SINCE
from database import held_copy_deletions
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_purge import purge_batch_owner
from tests.integration.test_batch_pipeline_projection_firestore import active_rows, lane  # noqa: F401
from utils.batch_pipeline.cap_hold_admission import handoff_projected
from utils.batch_pipeline.projection import StepDeadline
from utils.sync import cap_hold_recovery

pytestmark = pytest.mark.integration


def held_upload(lane, names, **seed):  # noqa: F811
    batch = lane.seed(names, **seed)
    intake = lane.client.collection(f'{lane.store.namespace}_intakes').document(batch.binding.job_id)
    intake.set(
        {
            'owner_id': lane.uid,
            'owner_key': privacy_owner_key(lane.uid),
            'content_id': batch.binding.content_id,
            'segment_ids': list(batch.ids),
        }
    )
    hold = lane.user.collection('stt_cap_holds').document('h')
    hold.set({'state': 'batch_admitted', 'batch_job_id': batch.binding.job_id})
    return batch, intake, hold


def tombstone(lane, conversation):  # noqa: F811
    row = {'deleted_at': datetime.now(timezone.utc), 'merged_into': None}
    lane.user.collection('deleted_conversations').document(conversation).set(row)


def purge(lane, intake, part, conversation):  # noqa: F811
    held_copy_deletions.release_transcribed(
        lane.client,
        lane.store.namespace,
        lane.uid,
        intake,
        {part},
        {conversation},
        fence=lambda _tx: None,
        in_transaction=lambda body: firestore.transactional(body)(lane.client.transaction()),
    )
    purge_batch_owner(
        lane.uid,
        firestore_client=lane.client,
        conversation_id=conversation,
        namespaces=[lane.store.namespace],
        delete_uri=lambda *_: None,
    )


def project(lane):  # noqa: F811
    lane.projector.project_owner(lane.uid, limit=16, budget_seconds=60)


# Parts are published in order, so the second one alone is never published.
@pytest.mark.parametrize(
    'stage,deleted',
    [('waiting', 0), ('waiting', 1), ('transcribed', 0), ('transcribed', 1), ('published', 0)],
)
def test_the_copy_goes_once_the_living_part_is_published(lane, monkeypatch, deleted, stage):  # noqa: F811
    monkeypatch.setenv(HELD_COPIES_SINCE, 'all')
    batch, intake, hold = held_upload(lane, ('first', 'second'))
    namespace, job = lane.store.namespace, batch.binding.job_id
    gone, living = batch.ids[deleted], batch.ids[1 - deleted]
    if stage != 'waiting':
        lane.finish(batch, deleted)
    if stage == 'published':
        project(lane)
        words = lane.projector.store.ref('results', gone).get().to_dict() or {}
        assert (words.get('projection') or {}).get('state') == 'ready'

    conversation = batch.items[deleted].conversation_id
    tombstone(lane, conversation)
    purge(lane, intake, gone, conversation)
    # Before its words are sorted, the deleted part could also hold speech of a recording that it does not name.
    assert (hold.get().to_dict() or {})['held_copy_kept'] == ('shared' if stage == 'published' else 'unknown')

    monkeypatch.setattr(cap_hold_recovery.cap_hold, 'get_firestore_client', lambda: lane.client)
    monkeypatch.setattr(cap_hold_recovery, '_namespace', lambda: namespace)

    def slow_rotation():
        snapshot = hold.get()
        return cap_hold_recovery._release_deleted(lane.uid, SimpleNamespace(id='h', reference=hold), snapshot.to_dict())

    assert slow_rotation()['state'] == 'batch_admitted'
    lane.finish(batch, 1 - deleted)
    project(lane)
    assert (lane.projector.store.ref('results', living).get().to_dict() or {})['projection']['state'] == 'ready'
    # The upload completes only if the deleted part came first and had a result. Otherwise it stays open for good,
    # and that must not decide about the copy.
    assert handoff_projected(lane.uid, job, store=lane.store) is (stage != 'waiting' and deleted == 0)
    assert slow_rotation()['state'] == ('completed' if stage == 'published' else 'batch_admitted')


def two_talks(lane, *second):  # noqa: F811
    """One unit with two talks five minutes apart."""
    word = lambda text, at: {'word': text, 'timestamp': [at, at + 1.0]}
    lane.payload.update(
        words=[word('We', 0.0), word('discussed', 1.0), *(word(text, 300.0 + at) for at, text in enumerate(second))],
        diarization={'turns': [{'start': 0.0, 'end': 400.0, 'speaker': 'SPEAKER_00'}]},
        audio_seconds=400,
        speech_seconds=float(2 + len(second)),
        speech_spans=[{'start': 0, 'end': 2}, {'start': 300, 'end': 300 + len(second)}],
    )


@pytest.mark.parametrize('stage', ['halfway', 'resumed', 'dropped', 'sorted'])
def test_a_unit_of_two_recordings_keeps_the_copy_until_all_of_it_is_sorted(lane, monkeypatch, stage):  # noqa: F811
    """One unit, two talks five minutes apart. The deletion takes the first one, and the whole upload with it."""
    monkeypatch.setenv(HELD_COPIES_SINCE, 'all')
    two_talks(lane, 'Another', 'talk.')
    batch, intake, hold = held_upload(lane, ('one',), duration_seconds=400.0)
    part = batch.ids[0]
    lane.finish(batch)
    stops = stage in ('halfway', 'resumed')
    if stops:
        session = lane.projector.store.session

        def out_of_time(*args, **kwargs):
            if stops and kwargs.get('part_index') == 1:
                raise StepDeadline()
            return session(*args, **kwargs)

        monkeypatch.setattr(lane.projector.store, 'session', out_of_time)
        # In this mode, as in production, projection goes on to the rest of a unit after the deletion of its first talk.
        monkeypatch.setenv('BATCH_PIPELINE_ASYNC_PROJECTION_ENABLED', 'true')
    if stage == 'dropped':
        conversation = batch.items[0].conversation_id
        tombstone(lane, conversation)
        project(lane)
        assert lane.projector.store.ref('results', part).get().to_dict()['projection']['privacy_reason']
    else:
        project(lane)
        named = lane.projector.store.ref('jobs', part).get().to_dict()['conversation_ids']
        assert len(named) == (1 if stops else 2)
        conversation = named[0]
        tombstone(lane, conversation)
    if stage == 'resumed':
        stops = False
        project(lane)
        projection = lane.projector.store.ref('results', part).get().to_dict()['projection']
        assert projection['state'] in ('persisted', 'ready') and projection['privacy_reason']
        assert lane.projector.store.ref('jobs', part).get().to_dict()['conversation_ids'] == named
    if stage == 'dropped':
        assert handoff_projected(lane.uid, batch.binding.job_id, store=lane.store)
    held_copy_deletions.erase_intake(
        lane.client,
        lane.store.namespace,
        lane.uid,
        intake,
        {conversation},
        fence=lambda _tx: None,
        in_transaction=lambda body: firestore.transactional(body)(lane.client.transaction()),
    )
    assert not intake.get().exists
    row = hold.get().to_dict() or {}
    if stage == 'sorted':
        assert (row['state'], row.get('held_copy_kept')) == ('completed', None)
    else:
        assert (row['state'], row.get('held_copy_kept')) == ('batch_admitted', 'unknown')


@pytest.mark.parametrize('projection', ['true', 'false'])
@pytest.mark.parametrize('edit', [{'starred': True}, {'user_title': True}, None])
def test_new_words_for_an_edited_conversation_keep_the_copy(lane, monkeypatch, edit, projection):  # noqa: F811
    """The recording comes again with more of its second talk. Its owner has edited that conversation, so projection
    does not add the words to it. Only the stretch says so."""
    monkeypatch.setenv(HELD_COPIES_SINCE, 'all')
    monkeypatch.setenv('BATCH_PIPELINE_ASYNC_PROJECTION_ENABLED', projection)
    two_talks(lane, 'Another', 'talk.')
    lane.finish(lane.seed(('one',), duration_seconds=400.0))
    project(lane)
    first, second = (row['id'] for row in sorted(active_rows(lane), key=lambda row: row['started_at']))
    if edit:
        lane.user.collection('conversations').document(second).update(edit)
    two_talks(lane, 'Another', 'talk.', 'With', 'new', 'words.')
    batch, intake, hold = held_upload(lane, ('two',), duration_seconds=400.0)
    lane.finish(batch)
    project(lane)
    tombstone(lane, first)
    held_copy_deletions.erase_intake(
        lane.client,
        lane.store.namespace,
        lane.uid,
        intake,
        {first},
        fence=lambda _tx: None,
        in_transaction=lambda body: firestore.transactional(body)(lane.client.transaction()),
    )
    row = hold.get().to_dict() or {}
    # Without an edit the words did arrive. In the first mode a later step still publishes them.
    arrived = ('batch_admitted', 'shared') if projection == 'true' else ('completed', None)
    assert (row['state'], row.get('held_copy_kept')) == (('batch_admitted', 'unknown') if edit else arrived)

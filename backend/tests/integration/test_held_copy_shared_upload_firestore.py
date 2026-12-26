"""An upload that lost its deleted part, with the real purge and projector: when its held copy goes, and when not."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from google.cloud import firestore

from config.conversation_purge_switches import HELD_COPIES_SINCE
from database import held_copy_deletions
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_purge import purge_batch_owner
from tests.integration.test_batch_pipeline_projection_firestore import lane  # noqa: F401
from utils.batch_pipeline.cap_hold_admission import handoff_projected
from utils.sync import cap_hold_recovery

pytestmark = pytest.mark.integration


# Parts are published in order, so the second one alone is never published.
@pytest.mark.parametrize(
    'stage,deleted',
    [('waiting', 0), ('waiting', 1), ('transcribed', 0), ('transcribed', 1), ('published', 0)],
)
def test_the_copy_goes_once_the_living_part_is_published(lane, monkeypatch, deleted, stage):  # noqa: F811
    monkeypatch.setenv(HELD_COPIES_SINCE, 'all')
    batch = lane.seed(('first', 'second'))
    namespace, job = lane.store.namespace, batch.binding.job_id
    gone, living = batch.ids[deleted], batch.ids[1 - deleted]
    intake = lane.client.collection(f'{namespace}_intakes').document(job)
    intake.set(
        {
            'owner_id': lane.uid,
            'owner_key': privacy_owner_key(lane.uid),
            'content_id': batch.binding.content_id,
            'segment_ids': list(batch.ids),
        }
    )
    hold = lane.user.collection('stt_cap_holds').document('h')
    hold.set({'state': 'batch_admitted', 'batch_job_id': job})
    if stage != 'waiting':
        lane.finish(batch, deleted)
    if stage == 'published':
        lane.projector.project_owner(lane.uid, limit=16, budget_seconds=60)
        words = lane.projector.store.ref('results', gone).get().to_dict() or {}
        assert (words.get('projection') or {}).get('state') == 'ready'

    conversation = batch.items[deleted].conversation_id
    tombstone = {'deleted_at': datetime.now(timezone.utc), 'merged_into': None}
    lane.user.collection('deleted_conversations').document(conversation).set(tombstone)
    held_copy_deletions.release_transcribed(
        lane.client,
        namespace,
        lane.uid,
        intake,
        {gone},
        {conversation},
        fence=lambda _tx: None,
        in_transaction=lambda body: firestore.transactional(body)(lane.client.transaction()),
    )
    purge_batch_owner(
        lane.uid,
        firestore_client=lane.client,
        conversation_id=conversation,
        namespaces=[namespace],
        delete_uri=lambda *_: None,
    )
    # Before its words are sorted, the deleted part could also hold speech of a recording that it does not name.
    assert (hold.get().to_dict() or {})['held_copy_kept'] == ('shared' if stage == 'published' else 'unknown')

    monkeypatch.setattr(cap_hold_recovery.cap_hold, 'get_firestore_client', lambda: lane.client)
    monkeypatch.setattr(cap_hold_recovery, '_namespace', lambda: namespace)

    def slow_rotation():
        snapshot = hold.get()
        return cap_hold_recovery._release_deleted(lane.uid, SimpleNamespace(id='h', reference=hold), snapshot.to_dict())

    assert slow_rotation()['state'] == 'batch_admitted'
    lane.finish(batch, 1 - deleted)
    lane.projector.project_owner(lane.uid, limit=16, budget_seconds=60)
    assert (lane.projector.store.ref('results', living).get().to_dict() or {})['projection']['state'] == 'ready'
    # The upload completes only if the deleted part came first and had a result. Otherwise it stays open for good,
    # and that must not decide about the copy.
    assert handoff_projected(lane.uid, job, store=lane.store) is (stage != 'waiting' and deleted == 0)
    assert slow_rotation()['state'] == ('completed' if stage == 'published' else 'batch_admitted')

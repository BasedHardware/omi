"""A held silent unit of a partial record settles once, beside a full conversation. Loopback Firestore only."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import datetime, timezone
import threading

import pytest

from database.batch_pipeline_intake import admit
from database.batch_pipeline_projection_protocol import ProjectionReplay
from database.batch_pipeline_projection_release import ProjectionReleaseStore
from database.sync_ledger import sync_content_ledger_ref
from tests.integration.test_batch_pipeline_projection_firestore import lane  # noqa: F401 (fixture)
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem, WorkResult
from utils.sync import assignment
from utils.sync.assignment_errors import SyncAssignmentConflict

pytestmark = pytest.mark.integration
START = 1000.0


@pytest.fixture
def page(lane, monkeypatch):  # noqa: F811
    """One delivered unit and one held silent unit, ending in the real partial receipt."""
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_HOLD_RECOVERY_ENABLED', 'true')
    lane.payload['speech_spans'] = [{'start': 0.0, 'end': 4.0}]
    target = lane.user.collection('conversations').document('target')
    live = {'id': 'live', 'text': 'Synthetic live text.', 'start': 31.0, 'end': 33.0, 'speaker_id': 0, 'is_user': False}
    target.set(
        {
            'id': 'target',
            'record_lane_owner': 'batch_sync_v1',
            'status': 'completed',
            'source': 'desktop',
            'started_at': datetime.fromtimestamp(START, timezone.utc),
            'finished_at': datetime.fromtimestamp(START + 60, timezone.utc),
            'transcript_segments': [live],
            'record_projection_revision': 1,
            'data_protection_level': 'standard',
        }
    )
    ids = ('spoken', 'silent')
    binding = ProjectionBinding(
        lane.uid,
        'bp_content',
        'content',
        ids,
        source='desktop',
        target_conversation_id='target',
        privacy_generation=0,
        data_protection_level='standard',
    )
    items = [
        WorkItem(
            sid,
            lane.uid,
            START + 30 * i,
            f'gs://synthetic/{sid}#1',
            30,
            Priority.DEEP,
            conversation_id='target',
            privacy_generation=0,
        )
        for i, sid in enumerate(ids)
    ]
    assert admit(lane.store, items, binding, 0, namespace=lane.store.namespace)['outcome'] == 'batch'
    # Upload sealing has its own tests; from here on the rows are those of a partial record.
    binding = replace(binding, record_origin=True, native_record=True, partial_record=True)
    for sid in ids:
        lane.projector.store.ref('jobs', sid).update({'projection_binding': asdict(binding)})
    lane.projector.store.ref('intakes', binding.job_id).set({'server_batch_only': True}, merge=True)
    leases = {}
    for _ in range(240):
        leases.update({lease.item.segment_id: lease for lease in lane.queue.pull(0, 2)})
        if len(leases) == 2:
            break
    for sid, outcome in zip(ids, ('success', 'silence')):
        done = WorkResult(sid, f'gs://synthetic/results/{sid}#1', outcome)
        assert lane.queue.complete(done, leases[sid].token, 1)
        assert lane.merge.commit_next(lane.uid, 2)
    settle = lane.projector.assign_record_silence

    def conflict(*_, **__):
        raise SyncAssignmentConflict('synthetic', subtype='lineage_ownership_ambiguous')

    lane.projector.assign_record_silence = conflict
    for sid in ids:
        lane.projector.project(sid)
    lane.projector.assign_record_silence = settle
    assert lane.projector.complete_held(binding)['outcome'] == 'partial'
    lane.ledger = sync_content_ledger_ref(lane.client, lane.uid, 'content')
    lane.target = target
    return lane


def charged(page):
    return [doc.to_dict()['transcription_seconds'] for doc in page.user.collection('hourly_usage').stream()]


@pytest.mark.parametrize('receipt', ['original', 'rebuilt'])
@pytest.mark.parametrize('full', [False, True])
def test_two_workers_settle_a_released_silent_unit_once(page, monkeypatch, receipt, full):
    if receipt == 'rebuilt':
        # What the unit rows can still prove; optional billing detail is gone.
        row = page.ledger.get().to_dict()
        optional = {
            'allowance_billed_seconds',
            'allowance_billing_started_at',
            'usage_committed_nonidle_periods',
            'usage_committed_on_time_segments',
        }
        row = {key: value for key, value in row.items() if key not in optional}
        row['usage_step_times'] = [None] * len(row['usage_step_times'])
        page.ledger.delete()
        page.ledger.create(row)
    before, usage = page.target.get().to_dict(), charged(page)
    assert usage == [4] and page.ledger.get().to_dict()['status'] == 'partial'
    if full:
        monkeypatch.setattr(assignment, 'SYNC_CONVERSATION_BYTE_BUDGET', 0)
    assert ProjectionReleaseStore(page.projector.store).release('silent', 10000.0)
    start = threading.Barrier(2)

    def work(_):
        start.wait(timeout=20)
        try:
            page.projector.project('silent')
        except ProjectionReplay:
            pass  # The other worker's receipt won; its own pass completes the page.

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(work, range(2)))

    unit = page.projector.store.ref('results', 'silent').get().to_dict()['projection']
    assert unit['state'] == 'ready' and unit['speech_seconds'] == 0
    done = page.ledger.get().to_dict()
    assert done['status'] == 'completed' and done['usage_committed_seconds'] == 4
    assert charged(page) == usage
    after = page.target.get().to_dict()
    assert after['transcript_segments'] == before['transcript_segments']
    if full:
        assert after == before
    assert [doc.id for doc in page.user.collection('conversations').stream()] == ['target']

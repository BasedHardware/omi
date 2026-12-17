"""Arm attribution from sync intake to a settled distinct-unit readback."""

from unittest.mock import AsyncMock

from fastapi.responses import JSONResponse
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1 import DocumentSnapshot, Query
import pytest

from config.policy import BatchUnitPolicy
from database.batch_pipeline_intake import admit
from routers import sync as router
from scripts.rollout import silence_loss
from tests.unit.test_batch_pipeline_intake import NAMESPACE, cohort, proposal  # noqa: F401
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from tests.unit.test_sync_capture_time_skew import _default_skew, _filename, client  # noqa: F401
from utils.batch_pipeline.scheduler import owner_key
from utils.sync import legacy_dark

HEADER = 'X-Omi-Batch-Silence-Arm'
DONE = {'projection_state': 'completed'}
LOST = {'state': 'quarantined', 'recovery_state': 'failed_held'}


@pytest.mark.parametrize(
    'values,expected',
    [
        (['control'], 'control'),
        (['treatment'], 'treatment'),
        ([], 'unknown'),
        (['invalid'], 'unknown'),
        (['control', 'treatment'], 'unknown'),
    ],
)
def test_intake_stamps_first_admission_only(client, monkeypatch, cohort, values, expected):
    monkeypatch.setattr(router, 'resolve_batch_policy', lambda _: BatchUnitPolicy(batch_enabled=True))
    monkeypatch.setattr(router, 'registered_record_response', AsyncMock(return_value=router.RecordUploadRoute.BATCH))
    monkeypatch.setattr(legacy_dark, 'current_mode', lambda _: legacy_dark.LegacySyncMode.ON)
    monkeypatch.setattr(router.upload_entitlement, 'classify', lambda _: 'free')
    accept = AsyncMock(return_value=JSONResponse(status_code=202, content={'job_id': 'synthetic'}))
    monkeypatch.setattr(router, 'accept_batch_upload', accept)
    response = client.post(
        '/v2/sync-local-files',
        headers=[(HEADER, v) for v in values],
        files=[
            (
                'files',
                (
                    _filename(-60).replace('audio_omi_', 'audio_omimobilebatch001_', 1),
                    bytes(32),
                    'application/octet-stream',
                ),
            )
        ],
    )
    assert response.status_code == 202, response.text
    context = accept.await_args.kwargs['intake_context']
    assert context['silence_arm'] == expected
    store = MemoryStore()
    works, binding = proposal()
    intake = dict(
        owner_id=binding.owner_id,
        owner_key=owner_key(binding.owner_id),
        content_id=binding.content_id,
        segment_ids=list(binding.segment_ids),
        total_files=1,
        lane='fresh',
        silence_arm=context['silence_arm'],
    )
    admit(store, works, binding, 100, namespace=NAMESPACE, intake=intake)
    admit(store, works, binding, 200, namespace=NAMESPACE, intake={**intake, 'silence_arm': 'control'})
    job = store.rows['jobs', 'segment']
    assert (job['silence_arm'], job['silence_admitted_at']) == (expected, 100)


def test_unsettled_and_missing_cannot_pass():
    control = ('a', dict(state='committed', silence_arm='control'), DONE)
    treatment = ('b', dict(state='committed', silence_arm='treatment'), DONE)
    for rows in [
        [],
        [control],
        [control, treatment, ('missing', dict(state='committed'), DONE)],
        [control, treatment, ('retry', dict(state='retry', silence_arm='control'), {})],
        [control, ('b', treatment[1], {})],
    ]:
        assert silence_loss.summarize(rows)['decision'] == 'HOLD'


def test_distinct_losses_boundary_and_redrive():
    rows = [(str(i), dict(state='committed', silence_arm='control'), DONE) for i in range(499)]
    loss = ('failed', dict(LOST, silence_arm='control'), {})
    recovered = ('failed', dict(state='committed', recovery_state='recovered', silence_arm='control'), DONE)
    treated = ('other', dict(state='committed', silence_arm='treatment'), DONE)
    report = silence_loss.summarize([*rows, treated, loss, loss])
    assert report['decision'] == 'CLEAN'
    assert report['arms']['control'] == dict(admitted=500, terminal_unrecovered=1, pending=0, fraction=0.002)
    assert silence_loss.summarize([treated, loss])['decision'] == 'TRIP'
    report = silence_loss.summarize([treated, loss, recovered])
    assert report['decision'] == 'CLEAN'
    assert report['arms']['control']['terminal_unrecovered'] == 0
    assert report['arms']['control']['admitted'] == 1


def test_read_only_query_joins_results_by_segment(monkeypatch):
    db = firestore.Client(project='synthetic', credentials=AnonymousCredentials())
    monkeypatch.setattr(firestore, 'transactional', lambda f: f)

    def snapshot(collection, key, data):
        return DocumentSnapshot(db.collection(collection).document(key), data, True, None, None, None)

    def stream(query, *, transaction):
        assert transaction._read_only
        assert query._parent.id == 'trial_jobs'
        assert [(f.field.field_path, f.value.integer_value) for f in query._field_filters] == [
            ('silence_admitted_at', 100),
            ('silence_admitted_at', 200),
        ]
        return [
            snapshot('trial_jobs', 'a', dict(LOST, silence_arm='treatment', silence_admitted_at=100)),
            snapshot('trial_jobs', 'b', dict(state='committed', silence_arm='control', silence_admitted_at=150)),
        ]

    def get_all(refs, *, transaction, field_paths):
        assert [r.path for r in refs] == ['trial_results/b']
        return [snapshot('trial_results', 'b', DONE)]

    monkeypatch.setattr(Query, 'stream', stream)
    monkeypatch.setattr(db, 'get_all', get_all)
    report = silence_loss.summarize(silence_loss.cohort(db, 'trial', 100, 200))
    assert report['arms']['treatment']['terminal_unrecovered'] == 1
    assert report['arms']['control']['fraction'] == 0
    assert report['decision'] == 'TRIP'

    monkeypatch.setattr(silence_loss, 'PAGE_SIZE', 2)
    monkeypatch.setattr(silence_loss, 'MAX_PAGES', 1)
    with pytest.raises(RuntimeError, match='HOLD'):
        silence_loss.summarize(silence_loss.cohort(db, 'trial', 100, 200))

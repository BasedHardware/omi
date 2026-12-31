"""Arm attribution from sync intake to a settled distinct-unit readback."""

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1 import DocumentSnapshot, Query
import pytest

from scripts.rollout import silence_loss
from tests.unit.test_batch_pipeline_intake import NAMESPACE, cohort, proposal  # noqa: F401

DONE = {'projection_state': 'completed'}
LOST = {'state': 'quarantined', 'recovery_state': 'failed_held'}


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

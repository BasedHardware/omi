import pytest

from database.pendant_journal_intake import IntakeDenied
from utils.batch_pipeline import pendant_journal_service as service
from utils.batch_pipeline.pendant_journal_wire import Source


def test_go_batch_owner_cannot_register_a_journal_epoch(monkeypatch):
    monkeypatch.setattr(service, 'elected', lambda uid: True)
    monkeypatch.setattr(service, 'session_cohort_contains', lambda uid: True)
    monkeypatch.setattr(service, 'repository', lambda *a, **kw: pytest.fail('read Firestore for a refused owner'))
    with pytest.raises(IntakeDenied, match='go batch owner'):
        service.capability('synthetic-owner', Source('d' * 64, 'e' * 32))


def test_enrollment_follows_the_percent_and_the_code_lock_closes_it(monkeypatch):
    import config.batch_pipeline_pendant_journal as journal_config

    monkeypatch.setenv('PENDANT_JOURNAL_ENROLL_PERCENT', '0')
    assert journal_config.elected('synthetic-owner') is False
    monkeypatch.setenv('PENDANT_JOURNAL_ENROLL_PERCENT', '100')
    assert journal_config.elected('synthetic-owner') is True
    monkeypatch.setattr(journal_config, 'ENROLLMENT_UNLOCKED', False)
    assert journal_config.elected('synthetic-owner') is False

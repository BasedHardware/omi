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


def test_enrollment_stays_closed_until_custody_gaps_are_fixed(monkeypatch):
    import config.batch_pipeline_pendant_journal as journal_config

    monkeypatch.setenv('PENDANT_JOURNAL_ENROLL_PERCENT', '100')
    assert journal_config.elected('synthetic-owner') is False
    monkeypatch.setattr(journal_config, 'ENROLLMENT_UNLOCKED', True)
    assert journal_config.elected('synthetic-owner') is True


@pytest.mark.parametrize(
    ('enrolled', 'go_owner', 'reason'),
    [(False, False, 'enrollment disabled'), (True, True, 'go batch owner')],
    ids=['enrollment-disabled', 'go-batch-owner'],
)
def test_existing_enrollment_is_held_when_its_owner_is_no_longer_served(monkeypatch, enrolled, go_owner, reason):
    # An epoch registered earlier stays in Firestore; dispatch must still refuse it.
    from utils.batch_pipeline import pendant_journal_transport

    monkeypatch.setattr(service, 'elected', lambda uid: enrolled)
    monkeypatch.setattr(service, 'session_cohort_contains', lambda uid: go_owner)
    monkeypatch.setattr(service, 'repository', lambda *a, **kw: pytest.fail('read Firestore for a refused owner'))
    monkeypatch.setattr(pendant_journal_transport, 'handle', lambda *a, **kw: pytest.fail('served a refused owner'))
    with pytest.raises(IntakeDenied, match=reason):
        service.dispatch('synthetic-owner', b'{}', 'upload')

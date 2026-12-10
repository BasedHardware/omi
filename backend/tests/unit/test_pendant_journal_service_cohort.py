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

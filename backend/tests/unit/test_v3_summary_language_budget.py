"""Count actual provider requests across language repair and redelivered summaries."""

import pytest

from database import conversations_v3_leases as leases, conversations_v3_processing as writers, summary_attempts
from tests.unit.test_conversations_v3_transactions import opened, strict  # noqa: F401
from tests.unit.test_notes_language_repair import transport  # noqa: F401


@pytest.mark.parametrize('spent', [0, 1])
def test_language_rewrite_consumes_only_a_remaining_attempt_under_the_same_lease(opened, strict, monkeypatch, spent):
    from tests.unit.test_notes_language_repair import CHINESE, ENGLISH, Model, notes, write
    from utils.conversations.v3 import models

    path = ('users', 'synthetic', 'conversations', 'c')
    if spent:
        row = strict.rows[path]
        row.update(summary_attempts.charge(summary_attempts.fingerprint(row), 0))
    model = Model(notes(CHINESE), notes(ENGLISH))
    monkeypatch.setattr(models, 'notes_client', lambda **kwargs: model)
    for index in range(10):
        row = strict.rows[path]
        token = leases.acquire('synthetic', 'summary-c', firestore_client=strict)
        try:
            if writers.begin_processing('synthetic', row, token, opening=repr(row), firestore_client=strict) is True:
                with models.charged_summary('synthetic', row, token), models.notes_mode('synthetic', foreground=True):
                    assert (CHINESE if spent else ENGLISH) in write(monkeypatch, model).overview
                # The generated note never reaches storage. A redelivery must still see both charges.
                assert index == 0
        finally:
            leases.release('synthetic', 'summary-c', token, firestore_client=strict)
    assert len(model.asked) == 2 - spent and strict.rows[path]['v3_process_attempts'] == 2

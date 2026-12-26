from datetime import timedelta

import pytest

from scripts import batch_privacy_stock_review as audit


@pytest.fixture
def proof():
    stamp = (audit.EPOCH - timedelta(hours=1)).isoformat()
    refs = {
        'source_intent_exists': True,
        'source_commit_time': stamp,
        'proof_versions': [stamp],
        'proof_basis': 'commit_scope_allows',
    }
    ledger = {
        'intent_id': 'example',
        'row_version': stamp,
        'expected_cause': 'scope_history_ambiguous',
        'cohort': 'within_7d',
        'explicit_history_required': False,
        'proof_action': 'terminal_review',
        'proof_basis': refs['proof_basis'],
        'source_proof_refs': refs,
        'dead_letter_error': 'terminal_closed',
        'obligations': [],
    }
    ledger['evidence_digest'] = audit.compute_evidence_digest(dict(ledger, expected_update_time=stamp), refs)
    return {'dead_letter_error': 'terminal_closed', 'custody_disposition_at': audit.EPOCH}, ledger


def test_missing_ledger_stays_open(proof):
    intent, _ = proof
    assert audit.classify('example', intent, None) == 'unverified_hold'
    assert audit.classify('example', {}, None) == 'unresolved'


def test_terminal_evidence_and_obligations(monkeypatch, proof):
    # Isolate checks beyond the migration verifier's ledger shape contract.
    monkeypatch.setattr(audit, 'verify_ledger_record', lambda *a, **kw: (True, ''))
    intent, ledger = proof
    assert audit.classify('example', intent, ledger) == 'verified_terminal'
    for field in ('due_at', 'execute_at', 'custody_disposition_at'):
        assert audit.classify('example', {**intent, field: None}, ledger) == 'unverified_hold'
    assert audit.classify('example', intent, dict(ledger, evidence_digest='0' * 64)) == 'unverified_hold'
    ledger['obligations'] = ['archive_decision']
    assert audit.classify('example', intent, ledger) == 'verified_terminal_with_obligations'
    refs = ledger['source_proof_refs']
    del refs['source_commit_time']
    ledger['evidence_digest'] = audit.compute_evidence_digest(
        dict(ledger, expected_update_time=ledger['row_version']), refs
    )
    assert audit.classify('example', intent, ledger) == 'unverified_hold'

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


def test_job_lane_requires_job_version_even_with_matching_digest(proof):
    _, ledger = proof
    stamp = ledger['row_version']
    ledger['proof_basis'] = 'source_job_lane'
    refs = ledger['source_proof_refs'] = {
        'proof_basis': 'source_job_lane',
        'source_receipt_exists': True,
        'target_receipt_exists': True,
        'target_receipt_update_time': stamp,
        'source_receipt_create_time': stamp,
        'source_receipt_update_time': stamp,
        'proof_versions': [stamp] * 4,
    }
    spec = dict(ledger, expected_update_time=stamp)
    ledger['evidence_digest'] = audit.compute_evidence_digest(spec, refs)
    assert audit.evidence_matches(ledger)
    refs['proof_versions'].pop()
    ledger['evidence_digest'] = audit.compute_evidence_digest(spec, refs)
    assert not audit.evidence_matches(ledger)


@pytest.mark.parametrize('basis', ['source_job_lane', 'receipt_cleanup_proven', 'receipt_deleted_after_cleanup'])
@pytest.mark.parametrize('late_index', [None, 0, 1, 2])
def test_frozen_source_cutoff_with_live_target_and_matching_digest(proof, basis, late_index):
    _, ledger = proof
    live = (audit.EPOCH + timedelta(seconds=1)).isoformat()
    sources = [audit.EPOCH.isoformat()] * 3
    if late_index is not None:
        sources[late_index] = live if late_index != 2 else audit.EPOCH.strftime('%Y-%m-%dT%H:%M:%S.000000001Z')
    has_target = basis != 'receipt_deleted_after_cleanup'
    ledger['proof_basis'] = basis
    refs = ledger['source_proof_refs'] = {
        'proof_basis': basis,
        'source_receipt_exists': True,
        'target_receipt_exists': has_target,
        'target_receipt_update_time': live if has_target else None,
        'source_receipt_create_time': sources[0],
        'source_receipt_update_time': sources[1],
        'proof_versions': ([live] if has_target else []) + sources,
    }
    ledger['evidence_digest'] = audit.compute_evidence_digest(
        dict(ledger, expected_update_time=ledger['row_version']), refs
    )
    assert audit.evidence_matches(ledger) is (late_index is None)


def test_archive_followup_is_separate_from_unresolved_erasure(monkeypatch, proof):
    monkeypatch.setattr(audit, 'verify_ledger_record', lambda *a, **kw: (True, ''))
    intent, ledger = proof
    counts = audit.Counter()
    for obligations in ([], ['archive_decision'], ['archive_decision', 'delete_receipt'], ['unknown']):
        ledger['obligations'] = obligations
        counts[audit.classify('example', intent, ledger)] += 1
    counts['verified_transfer_pending_review'] += 1
    summary = audit.summarize(counts)
    assert summary['stock'] == 5
    assert summary['residual_audit_rows'] == 1
    assert summary['open_review'] == 3

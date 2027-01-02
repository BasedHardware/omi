"""A historical no-call plan needs recorded vendor evidence and cannot apply."""

import pytest

from utils.batch_pipeline import redrive_scope as scope
from utils.batch_pipeline.refused_attestation import checked_proof


def proof_for(spec):
    return dict(
        version=1,
        vendor='soniox',
        source='vendor_usage_export',
        files_created=0,
        complete=True,
        window_start='2026-11-02T02:21:00Z',
        window_end='2026-11-02T02:38:00Z',
        recorded_at='2026-11-02T04:00:00Z',
        usage_evidence_sha256='a' * 64,
        apply_log_sha256='b' * 64,
        scope_sha256=scope.digest(spec),
    )


@pytest.mark.parametrize(
    'change', ['nonzero', 'boolean_zero', 'incomplete', 'source', 'scope', 'window', 'no_evidence']
)
def test_proof_refuses_missing_or_contradictory_evidence(change):
    proof = proof_for({})
    if change == 'nonzero':
        proof['files_created'] = 1
    if change == 'boolean_zero':
        proof['files_created'] = False
    if change == 'incomplete':
        proof['complete'] = False
    if change == 'source':
        proof['source'] = 'operator_guess'
    if change == 'scope':
        proof['scope_sha256'] = 'c' * 64
    if change == 'window':
        proof['recorded_at'] = '2026-11-02T02:00:00Z'
    if change == 'no_evidence':
        proof['usage_evidence_sha256'] = ''
    with pytest.raises(scope.ScopeRefused):
        checked_proof(proof, {})

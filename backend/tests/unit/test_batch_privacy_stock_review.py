from scripts import batch_privacy_stock_review as audit


def test_transfer_needs_matching_ledger_and_stays_open(monkeypatch):
    intent = {'dead_letter_error': 'custody_transferred'}
    assert audit.classify('example', intent, None) == 'unverified_hold'
    monkeypatch.setattr(audit, 'verify_ledger_record', lambda *a, **kw: (True, ''))
    assert audit.classify('example', intent, {'obligations': []}) == 'verified_transfer_pending_review'
    intent['dead_letter_error'] = 'terminal_closed'
    assert audit.classify('example', intent, {'obligations': ['pending']}) == 'unverified_hold'
    assert audit.classify('example', intent, {'obligations': []}) == 'verified_terminal'
    assert audit.classify('example', {}, None) == 'unresolved'

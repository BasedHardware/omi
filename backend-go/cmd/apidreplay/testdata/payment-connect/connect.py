"""Record Stripe Connect deliveries using the SDK and the parity loopback sandbox."""

import hmac
import json
from pathlib import Path

from parity.port_goldens.__main__ import _record_one
from parity.port_goldens.snapshot import loopback_emulator_host

SECRET = 'test-only-connect'
OWNER = 'uid-test-connect'
NOW = 1800000000


def deliveries():
    account = {'id': 'acct_test', 'charges_enabled': True, 'details_submitted': True, 'metadata': {'uid': OWNER}}
    event = {'id': 'evt_test', 'object': 'event', 'type': 'account.updated', 'data': {'object': account}}
    body = json.dumps(event)
    yield 'valid', body, NOW
    yield 'duplicate', body, NOW
    yield 'unknown', json.dumps(event | {'type': 'other'}), NOW
    yield 'no-uid', json.dumps(event | {'data': {'object': account | {'metadata': {}}}}), NOW
    yield 'late-disabled', json.dumps(event | {'id': 'evt_older', 'created': NOW - 900,
                                              'data': {'object': account | {'charges_enabled': False}}}), NOW
    yield 'existing', body, NOW
    yield 'invalid', body, NOW
    yield 'missing', body, NOW
    yield 'expired', body, NOW - 301
    yield 'boundary', body, NOW - 300
    yield 'future', body, NOW + 600
    yield 'malformed', '{', NOW
    yield 'rotation', body, NOW


def main():
    host = loopback_emulator_host()
    path = 'users/' + OWNER
    base = {path: {'fields': {'stripe_account_id': {'stringValue': 'acct_test'}}}}
    rows = []
    for i, (name, body, stamp) in enumerate(deliveries()):
        signature = hmac.digest(SECRET.encode(), f'{stamp}.{body}'.encode(), 'sha256').hex()
        header = f't={stamp},v1={signature}'
        if name == 'invalid':
            header += 'x'
        if name == 'rotation':
            header = 'v1=bad,' + header
        docs = json.loads(json.dumps(base))
        if name in ('duplicate', 'late-disabled'):
            docs = settled
        if name == 'existing':
            docs[path]['fields']['default_payment_method'] = {'stringValue': 'paypal'}
        headers = [] if name == 'missing' else [['stripe-signature', header]]
        case = {
            'unit': 'payments',
            'given': {'clock': '2027-01-15T08:00:00Z', 'env': {'STRIPE_CONNECT_WEBHOOK_SECRET': SECRET}, 'firestore': docs},
            'when': {'path': '/v1/stripe/connect/webhook', 'method': 'POST', 'text': body, 'headers': headers},
        }
        result = _record_one(case, i, host)
        assert not result['errors'], result['errors']
        then = result['then']
        assert not (then['effects'] or then.get('redis_changed'))
        after = docs | then['firestore_after']
        if name == 'valid':
            settled = after
        def fields(snapshot):
            assert set(snapshot) == {path}
            return {k: v['stringValue'] for k, v in snapshot[path]['fields'].items()}
        rows.append({'name': name, 'payload': body, 'signature': header if headers else '',
                     'before': fields(docs), 'after': fields(after), 'status': then['status'],
                     'headers': then['headers'], 'body': then['body']})
    Path(__file__).with_suffix('.json').write_text(json.dumps(rows, indent=2, sort_keys=True) + '\n')


if __name__ == '__main__':
    main()

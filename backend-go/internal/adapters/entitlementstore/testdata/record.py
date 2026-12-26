"""Compare the two consumers of the effective subscription against one frozen account snapshot."""

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from parity.port_goldens import app
from parity.port_goldens.snapshot import loopback_emulator_host

NOW = 1800000000


def cases():
    yield 'empty', {}
    yield 'malformed', {'subscription': 'bad'}
    yield 'legacy', {'subscription': {'plan': 'free'}}
    yield 'inactive', {'subscription': {'status': 'inactive'}}
    yield 'basic', {'subscription': {'plan': 'basic'}}
    yield 'referral', {'referral_campaign_grant': {
        'campaign_id': 'omi_pocket_match_v1', 'status': 'active', 'starts_at': NOW, 'ends_at': NOW + 20,
    }}
    promo = {'plan': 'plus', 'expires_at': NOW + 60}
    for name, fields in {
        'backer': {},
        'granted-now': {'granted_at': NOW, 'status': 'active'},
        'timestamp': {'granted_at': instant(-10), 'expires_at': instant(100)},
        'string-instant': {'expires_at': instant(10).isoformat()},
        'null-start': {'granted_at': None},
        'boolean-end': {'expires_at': True},
        'missing-end': {'expires_at': None},
        'future': {'granted_at': NOW + 1},
        'expired': {'expires_at': NOW - 1},
        'boundary': {'expires_at': NOW},
        'fraction': {'expires_at': NOW + 0.9},
        'invalid-start': {'granted_at': False},
        'invalid-end': {'expires_at': str(NOW + 10)},
        'revoked': {'status': 'revoked'},
        'unknown': {'plan': 'pro'},
        'free': {'plan': 'basic'},
        'null-status': {'status': None},
        'operator': {'plan': 'operator'},
        'architect': {'plan': 'architect'},
        'neo': {'plan': 'unlimited'},
        'unlimited': {'plan': 'unlimited_v2'},
    }.items():
        yield name, {'subscription_promo': promo | fields}
    for name, fields in {
        'prepaid': {'prepaid': True, 'current_period_end': NOW + 100},
        'prepaid-last': {'prepaid': True, 'current_period_end': NOW},
        'prepaid-ended': {'prepaid': True, 'current_period_end': NOW - 1},
        'cancelled': {'cancel_at_period_end': True, 'current_period_end': NOW + 10},
        'inactive-paid': {'status': 'inactive', 'current_period_end': NOW + 10},
        'open': {},
        'bad-end': {'current_period_end': 'invalid'},
        'play': {'provider': 'play', 'current_period_end': NOW + 10},
    }.items():
        user = {'subscription': {'plan': 'unlimited_v2', **fields}}
        yield name, user
        yield name + '-promo', user | {'subscription_promo': promo}


def instant(offset):
    return datetime.fromtimestamp(NOW + offset, timezone.utc)


def main():
    loopback_emulator_host()
    project = 'demo-plans-' + uuid.uuid4().hex[:10]
    app.freeze_clock(instant(0))
    blocked, stub = app._Blocked(), app.ProviderStub([])
    try:
        app._hermetic_app(project, stub, blocked, 'payments')
        from database import users
        from database.phone_call_config import is_paid_phone_call_plan
        from database.read_boundary import MalformedDocError

        rows = []
        for name, user in cases():
            uid = 'uid-test-' + name
            doc = users.db.collection('users').document(uid)
            doc.set(user)
            before = doc.get()
            try:
                sub = users.get_user_valid_subscription(uid, provision=False)
            except MalformedDocError:
                result = {'error': True}
            else:
                plan = sub.plan if sub else None
                result = {
                    'id': plan.value if plan else 'basic',
                    'until': sub.current_period_end or 0 if sub and plan.value != 'basic' else 0,
                    'paid': is_paid_phone_call_plan(plan),
                }
            assert doc.get().update_time == before.update_time
            rows.append({'name': name, 'user': user, **result})
        assert not (stub.calls or stub.unmatched or blocked.attempts)
        Path(__file__).with_name('plans.jsonl').write_text(
            ''.join(json.dumps(row, default=lambda ts: {"$timestamp": ts.isoformat()}, sort_keys=True) + '\n' for row in rows)
        )
    finally:
        stub.close()


if __name__ == '__main__':
    main()

"""Record Python's answers for GET /v1/users/me/usage-quota (SCA-9263 usage-quota lane).

Calls the router's own handler, routers/users.py get_user_chat_usage_quota, with the
customer Firestore client replaced by an in-memory one holding the case's documents, and
counts the reads it bills. Writes the replies the Go adapter tests replay.
Usage, from backend-go:
  ENCRYPTION_SECRET=<any 32+ chars> ADMIN_KEY=<any> FIRESTORE_EMULATOR_HOST=127.0.0.1:1 \
  GOOGLE_CLOUD_PROJECT=demo-oracle ../backend/.venv/bin/python scripts/parity/usage_quota_oracle.py
The recording time is stored as "now"; document ids and timestamps are relative to it.
Requests carrying X-BYOK-* headers stay on Python, so no case sets one.
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'backend'))

from fastapi.encoders import jsonable_encoder  # noqa: E402

OWNER = 'uid-usage-quota'
OUT = Path(__file__).resolve().parents[2] / 'internal/adapters/usagequotastore/testdata'


class Client:
    """users/{uid} and its llm_usage subcollection, counting billed reads."""

    def __init__(self, user, usage):
        self.user, self.usage, self.reads = user, usage, 0

    def collection(self, name):
        assert name == 'users'
        return SimpleNamespace(document=lambda uid: User(self, uid))


class User:
    def __init__(self, client, uid):
        self.client, self.uid = client, uid

    def get(self, field_paths=None, **_):
        self.client.reads += 1
        user = self.client.user
        data = None if user is None else (dict(user) if field_paths is None else {k: user[k] for k in field_paths if k in user})
        return SimpleNamespace(exists=user is not None, to_dict=lambda: data, id=self.uid,
                               reference=SimpleNamespace(path=f'users/{self.uid}'))

    def collection(self, name):
        assert name == 'llm_usage'
        return Usage(self.client, [])


class Usage:
    def __init__(self, client, filters):
        self.client, self.filters = client, filters

    def document(self, doc_id):
        return SimpleNamespace(id=doc_id)

    def where(self, filter):
        return Usage(self.client, self.filters + [(filter.op_string, filter.value.id)])

    def stream(self):
        rows = []
        for doc_id in sorted(self.client.usage):
            if all((op == '>=' and doc_id >= v) or (op == '<' and doc_id < v) for op, v in self.filters):
                data = self.client.usage[doc_id]
                rows.append(SimpleNamespace(id=doc_id, to_dict=lambda data=data: dict(data)))
        self.client.reads += max(1, len(rows))
        return iter(rows)


def stored(value):
    """Turn {"$time": ...} placeholders into the datetimes Firestore returns."""
    if isinstance(value, dict):
        if set(value) == {'$time'}:
            return datetime.fromisoformat(value['$time'].replace('Z', '+00:00'))
        return {k: stored(v) for k, v in value.items()}
    return value


def answer(user, usage):
    import routers.users as router

    client = Client(stored(user), {k: stored(v) for k, v in usage.items()})
    router.get_customer_firestore_client = lambda: client
    try:
        body = jsonable_encoder(router.get_user_chat_usage_quota(uid=OWNER, x_app_platform='macos'))
        return 200, body, client.reads
    except Exception:  # no handler: Starlette answers 500 "Internal Server Error"
        return 500, None, client.reads


def cases(now):
    day = lambda d: f'{now.year}-{now.month:02d}-{d:02d}'  # noqa: E731
    prev = (now.replace(day=1) - timedelta(days=1)).strftime('%Y-%m-%d')
    later = int((now + timedelta(days=30)).timestamp())
    earlier = int((now - timedelta(days=30)).timestamp())
    paid = lambda plan, end=later, **extra: {'subscription': {'plan': plan, 'status': 'active', 'current_period_end': end, **extra}}  # noqa: E731
    mixed = {
        'desktop_chat': {'quota_questions': 3, 'cost_usd': 0.125, 'call_count': 9},
        'desktop_chat_realtime': {'call_count': 4},
        'backend_chat.quota_questions': 2,
        'chat.gpt-4o.call_count': 7,
        'desktop_chat_agent.cost_usd': 0.0101,
        'plan_usage': {'basic': {'desktop_chat': {'quota_questions': 3}, '_metadata': {'cost_status_counts': {'complete': 1}}}},
    }
    return [
        ('no user document', None, {}),
        ('basic, no usage', {'subscription': {'plan': 'basic', 'status': 'active'}}, {}),
        ('basic, mixed usage', {}, {day(1): mixed, prev: {'desktop_chat': {'quota_questions': 50}}}),
        ('realtime breakdown present', {}, {day(1): {'desktop_chat_realtime': {'call_count': 4, 'quota_questions': 1}, 'desktop_chat.quota_questions': 1}}),
        ('legacy chat with backend counter', {}, {day(1): {'chat.x.call_count': 5, 'backend_chat': {'quota_questions': 1}}}),
        ('string and float counters', {}, {day(1): {'desktop_chat': {'quota_questions': '4', 'cost_usd': '0.5'}, 'backend_chat.quota_questions': 2.9}}),
        ('bool counter', {}, {day(1): {'desktop_chat.quota_questions': True}}),
        ('at the free cap', {}, {day(1): {'desktop_chat': {'quota_questions': 30}}}),
        ('over the free cap', {}, {day(1): {'desktop_chat': {'quota_questions': 45}}}),
        ('neo', paid('unlimited'), {day(1): {'desktop_chat': {'quota_questions': 7}}}),
        ('architect cost', paid('architect'), {day(1): {'desktop_chat': {'cost_usd': 12.34567}, 'desktop_chat_x.cost_usd': 0.00004}}),
        ('pro alias', paid('pro'), {}),
        ('operator', paid('operator'), {day(1): {'desktop_chat': {'quota_questions': 499}}}),
        ('plus', paid('plus'), {}),
        ('omi pro', paid('unlimited_v2'), {day(1): {'desktop_chat': {'quota_questions': 1}}}),
        ('paid expired', paid('operator', earlier), {}),
        ('paid inactive in period', {'subscription': {'plan': 'operator', 'status': 'inactive', 'current_period_end': later}}, {}),
        ('paid without end', {'subscription': {'plan': 'operator', 'status': 'active'}}, {}),
        ('free alias', {'subscription': {'plan': 'free'}}, {}),
        ('basic inactive', {'subscription': {'plan': 'basic', 'status': 'inactive'}}, {}),
        ('promo on basic', {'subscription_promo': {'plan': 'plus', 'expires_at': later, 'granted_at': earlier}}, {}),
        ('promo datetime', {'subscription_promo': {'plan': 'operator', 'expires_at': {'$time': (now + timedelta(days=3)).strftime('%Y-%m-%dT%H:%M:%SZ')}}}, {}),
        ('promo expired', {'subscription_promo': {'plan': 'plus', 'expires_at': earlier}}, {}),
        ('promo under live paid', {**paid('architect'), 'subscription_promo': {'plan': 'plus', 'expires_at': later}}, {}),
        ('promo after lapse', {**paid('architect', earlier), 'subscription_promo': {'plan': 'operator', 'expires_at': later}}, {}),
        ('promo beside paid without end', {'subscription': {'plan': 'architect', 'status': 'active'}, 'subscription_promo': {'plan': 'operator', 'expires_at': later}}, {}),
        ('promo not active', {'subscription_promo': {'plan': 'plus', 'expires_at': later, 'status': 'revoked'}}, {}),
        ('promo future grant', {'subscription_promo': {'plan': 'plus', 'expires_at': later, 'granted_at': later - 60}}, {}),
        ('promo bad grant', {'subscription_promo': {'plan': 'plus', 'expires_at': later, 'granted_at': 'x'}}, {}),
        ('promo basic plan', {'subscription_promo': {'plan': 'basic', 'expires_at': later}}, {}),
        ('renewal cancels', {**paid('operator', stripe_subscription_id='sub_1'), 'stripe_renewal_state': {'subscription_id': 'sub_1', 'cancel_at_period_end': True}}, {}),
        ('malformed: subscription not a map', {'subscription': 'basic'}, {}),
        ('malformed: canceled status', {'subscription': {'plan': 'operator', 'status': 'canceled'}}, {}),
        ('malformed: unknown plan', {'subscription': {'plan': 'gold'}}, {}),
        ('malformed: renewal without flag', {**paid('operator', stripe_subscription_id='sub_1'), 'stripe_renewal_state': {'subscription_id': 'sub_1'}}, {}),
        ('malformed: text counter', {}, {day(1): {'desktop_chat': {'quota_questions': 'many'}}}),
        ('malformed: float text counter', {}, {day(1): {'desktop_chat': {'quota_questions': '4.0'}}}),
        ('malformed: plan_usage count', {}, {day(1): {'plan_usage': {'basic': {'desktop_chat': {'input_tokens': 'x'}}}}}),
        ('malformed: metadata count', {}, {day(1): {'plan_usage': {'basic': {'_metadata': {'cost_exclusions': {'x': [1]}}}}}}),
        ('ignored: non-numeric root value', {}, {day(1): {'desktop_chat.quota_questions': 'many', 'desktop_chat': {'quota_questions': 1}}}),
        ('ignored: plan_usage not a map', {}, {day(1): {'plan_usage': ['x'], 'desktop_chat': {'quota_questions': 2}}}),
    ]


def main():
    now = datetime.now(timezone.utc)
    rows = []
    for name, user, usage in cases(now):
        status, body, reads = answer(user, usage)
        rows.append(dict(name=name, user=user, usage=usage, status=status, body=body, python_reads=reads))
    OUT.mkdir(parents=True, exist_ok=True)
    record = {'now': now.strftime('%Y-%m-%dT%H:%M:%S.%fZ'), 'cases': rows}
    (OUT / 'quota.json').write_text(json.dumps(record, indent=1, sort_keys=True) + '\n')


if __name__ == '__main__':
    main()

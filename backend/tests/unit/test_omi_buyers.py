"""Omi buyers and the onboarding paywall with no close: the ``buyers`` switch of the hard/soft test's rule
payload, the ``buyer`` group, the release of a stored hard arm, and the hashed copy of the shop's paid
orders behind them (webhooks, lookup, backfill, account deletion)."""

import base64
import hashlib
import hmac
import json
import os
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from config import shopify_prepaid_grant as grant_config  # noqa: E402
from database import auth as auth_db  # noqa: E402
from database import shopify_omi_orders as orders_db  # noqa: E402
from routers import paywall_tests as router  # noqa: E402
from scripts import backfill_omi_buyers as backfill  # noqa: E402
from utils import new_owner_offer, omi_buyers, omi_flags, shopify_prepaid_grants  # noqa: E402
from utils import onboarding_paywall_tests as tests  # noqa: E402

NOW = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
LATER = NOW + timedelta(hours=1)
FREE = new_owner_offer.Reader(plan_is_free=True, stripe_customer=False, play_history=False, trial_eligible=True)
ARMS = '"arms": {"soft_start": 10, "hard_start": 90, "soft_end": 0, "hard_end": 0}'
OFF = '{%s}' % ARMS
OPEN = '{%s, "buyers": "open"}' % ARMS
NOT_OPEN = ['"on"', '"OPEN"', 'true', '1', 'null', '["open"]', '{"open": true}', '""']
OMI_ID, BUNDLE_ID = 9958811042084, 15360500465956


# --- an in-memory collection: batch reads and single-field ``in`` queries, as the module uses them ----------


class _Snapshot:
    def __init__(self, reference, data):
        self.reference, self.id, self.exists, self._data = reference, reference.id, data is not None, data

    def to_dict(self):
        return dict(self._data) if self.exists else None


class _Reference:
    def __init__(self, rows, name):
        self.rows, self.id = rows, name

    def get(self, transaction=None):
        return _Snapshot(self, self.rows.get(self.id))


class _Transaction:
    def set(self, reference, data):
        reference.rows[reference.id] = dict(data)

    def update(self, reference, patch):
        reference.rows[reference.id].update(patch)


class _Query:
    def __init__(self, rows, names):
        self.rows, self.names, self.count = rows, names, None

    def limit(self, count):
        self.count = count
        return self

    def stream(self, timeout=None):
        found = [name for name in sorted(self.rows) if self.rows[name]['buyer'] in self.names]
        return iter([_Snapshot(_Reference(self.rows, name), self.rows[name]) for name in found[: self.count]])


class OrderStore:
    def __init__(self):
        self.rows = {}

    def collection(self, name):
        assert name == orders_db.COLLECTION
        return self

    def document(self, name):
        return _Reference(self.rows, name)

    def where(self, *, filter):
        assert (filter.field_path, filter.op_string) == ('buyer', 'in')
        return _Query(self.rows, filter.value)

    def get_all(self, references, transaction=None):
        return [reference.get() for reference in reversed(references)]

    def batch(self):
        doomed = []
        return SimpleNamespace(
            delete=doomed.append, commit=lambda: [self.rows.pop(reference.id) for reference in doomed]
        )


@pytest.fixture
def store(monkeypatch):
    fake = OrderStore()
    monkeypatch.setattr(orders_db, 'get_firestore_client', lambda: fake)
    monkeypatch.setattr(orders_db, 'transactional', lambda function: function)
    monkeypatch.setattr(orders_db, 'run_transactional', lambda client, function: function(_Transaction()))
    return fake


def _rule(payload, **doc):
    key = tests.HARD_POSITION_FLAG_KEY
    return omi_flags.FlagRule.from_doc(key, {'active': True, 'rollout_percentage': 100, 'payload': payload, **doc})


@pytest.fixture
def switch(monkeypatch):
    def flip(payload):
        rules = {} if payload is None else {tests.HARD_POSITION_FLAG_KEY: _rule(payload)}
        monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(version=1, rules=rules))

    flip(OPEN)
    return flip


@pytest.fixture
def fallbacks(monkeypatch):
    seen = []
    monkeypatch.setattr(omi_buyers, 'record_fallback', lambda **fields: seen.append(fields))
    return seen


# --- the switch -----------------------------------------------------------------------------------------


@pytest.mark.parametrize('value', NOT_OPEN)
def test_any_other_value_is_off_and_leaves_the_payload_readable(value):
    payload = '{%s, "buyers": %s, "max_version": {"ios": "1.0.619"}}' % (ARMS, value)
    assert not tests.buyers_open(payload)
    assert tests.paywall_arms(payload) == tests.paywall_arms(OFF) != ()
    assert tests.within_max_version(payload, 'ios', '1.0.619') and not tests.within_max_version(
        payload, 'ios', '1.0.620'
    )


def test_open_is_read_from_the_payload_alone_and_changes_no_arm():
    assert tests.buyers_open(OPEN) and tests.paywall_arms(OPEN) == tests.paywall_arms(OFF)
    for payload in (None, '', 'open', '[]', '"open"', '{"buyers": "open"', OFF):
        assert not tests.buyers_open(payload)


# --- assignment -----------------------------------------------------------------------------------------


def _assign(uid, payload, *, buyer=None, stored=None, create=True, reader=FREE, now=NOW):
    """``buyer`` None fails the test when the lookup runs at all."""
    writes = []

    def looked_up():
        assert buyer is not None, 'no lookup expected'
        return buyer

    arms = tests.assign(
        uid,
        resolve=lambda key, uid: (
            omi_flags.Resolved(True, payload=payload) if key == tests.HARD_POSITION_FLAG_KEY else None
        ),
        platform='ios',
        play_client=False,
        reader=lambda: reader,
        stored=lambda: {'hard_position': dict(stored)} if stored else {},
        store=lambda field, record: writes.append((field, record)),
        create=create,
        buyer=looked_up,
        now=now,
    )
    return arms.hard_position, writes


def test_a_buyer_is_stored_in_a_group_of_their_own():
    arm, writes = _assign('uid_1', OPEN, buyer=True)
    assert (arm.name, arm.position, arm.dismissible) == ('buyer', 'start', True)
    assert writes == [('hard_position', {'arm': 'buyer', 'assigned_at': NOW})]
    assert 'buyer' not in {arm.name for arm in tests.paywall_arms(OPEN)}


def test_everyone_else_keeps_the_arm_they_get_today():
    """The same arm and the same stored record for every account, switch absent, unknown or open."""
    shares = Counter()
    for index in range(20_000):
        uid = f'made-up-{index}'
        today = _assign(uid, OFF)
        assert today == _assign(uid, OPEN, buyer=False)
        if index < 2_000:
            assert today == _assign(uid, '{%s, "buyers": "on"}' % ARMS)
        shares[today[0].name] += 1
    assert set(shares) == {'soft_start', 'hard_start'}
    assert 0.09 < shares['soft_start'] / 20_000 < 0.11


def test_arms_are_the_ones_assigned_before_the_switch_existed():
    """Pinned from the hash itself: sha1 over salt and uid, 10% soft first."""
    for index in range(2_000):
        uid = f'made-up-{index}'
        digest = hashlib.sha1(f'onboarding-paywall-hard-position-arm.{uid}'.encode()).hexdigest()[:15]
        expected = 'soft_start' if int(digest, 16) / float(0xFFFFFFFFFFFFFFF) * 100 < 10 else 'hard_start'
        assert _assign(uid, OPEN, buyer=False)[0].name == expected


def test_switched_off_nothing_is_looked_up_and_a_stored_buyer_gets_the_shipped_flow():
    for payload in [OFF, *('{%s, "buyers": %s}' % (ARMS, value) for value in NOT_OPEN)]:
        assert _assign('uid_1', payload)[0].name in ('soft_start', 'hard_start')
        assert _assign('uid_1', payload, stored={'arm': 'hard_start'})[0].dismissible is False
        assert _assign('uid_1', payload, stored={'arm': 'buyer'}) == (None, [])
        # Rollback puts a released account back in its arm as it was.
        released = {'arm': 'hard_start', 'buyer_released_at': NOW}
        assert _assign('uid_1', payload, stored=released)[0].dismissible is False


def test_only_a_reader_who_would_be_assigned_is_looked_up():
    paying = new_owner_offer.Reader(plan_is_free=False, stripe_customer=True, play_history=False, trial_eligible=False)
    assert _assign('uid_1', OPEN, reader=paying) == (None, [])
    assert _assign('uid_1', OPEN, create=False) == (None, [])


def test_a_stored_buyer_stays_one_without_another_lookup():
    for create in (True, False):
        assert _assign('uid_1', OPEN, stored={'arm': 'buyer'}, create=create) == (tests.BUYER_ARM, [])


@pytest.mark.parametrize('name, position', [('hard_start', 'start'), ('hard_end', 'end')])
def test_a_buyer_stored_in_a_hard_arm_is_released_once_and_stays_marked(name, position):
    stored = {'arm': name, 'assigned_at': NOW}
    arm, writes = _assign('uid_1', OPEN, buyer=True, stored=stored, create=False, now=LATER)
    assert (arm.name, arm.position, arm.dismissible) == (name, position, True)
    released = {'arm': name, 'assigned_at': NOW, 'buyer_released_at': LATER}
    assert writes == [('hard_position', released)]
    again, writes = _assign('uid_1', OPEN, stored=released, create=False)
    assert again == arm and writes == []


def test_a_hard_arm_that_is_no_buyer_stays_hard_and_soft_arms_are_never_looked_up():
    arm, writes = _assign('uid_1', OPEN, buyer=False, stored={'arm': 'hard_start'}, create=False)
    assert arm.dismissible is False and writes == []
    for name in ('soft_start', 'soft_end'):
        assert _assign('uid_1', OPEN, stored={'arm': name}, create=False)[1] == []


# --- the endpoint ---------------------------------------------------------------------------------------


def _ask(monkeypatch, *, bought, stored=None, assign=True, subscription=None):
    writes = []
    monkeypatch.setattr(router, 'should_hide_subscription_ui', lambda uid, platform, version: False)
    monkeypatch.setattr(router.play_billing_config, 'client_uses_play', lambda *args: False)
    monkeypatch.setattr(router.new_owner_offer, 'reader_for', lambda uid: FREE)
    monkeypatch.setattr(router.users_db, 'get_onboarding_paywall_test_arms', lambda uid: stored or {})
    monkeypatch.setattr(router.users_db, 'set_paywall_test_arm', lambda uid, test, record: writes.append(record))
    monkeypatch.setattr(router.users_db, 'get_user_valid_subscription', lambda uid: subscription)
    monkeypatch.setattr(router.omi_buyers, 'bought_omi', bought)
    response = router.onboarding_paywall_tests_endpoint(
        assign=assign,
        paywall_plan=True,
        uid='uid_1',
        x_app_platform='ios',
        x_app_build='1000',
        x_app_version='1.0.619',
    )
    return response.model_dump(exclude_none=True), writes


def test_endpoint_answers_a_new_buyer_with_a_plan_every_released_phone_reads(switch, monkeypatch):
    answer, writes = _ask(monkeypatch, bought=lambda uid: True)
    assert answer == {'hard_position': 'buyer', 'paywall_position': 'start', 'paywall_dismissible': True}
    assert [record['arm'] for record in writes] == ['buyer']


def test_endpoint_releases_a_held_buyer_on_the_next_read_under_the_old_arm_name(switch, monkeypatch):
    held = {'hard_position': {'arm': 'hard_start'}}
    switch(OFF)
    answer, _ = _ask(monkeypatch, bought=lambda uid: pytest.fail('no lookup'), stored=held, assign=False)
    assert answer == {'hard_position': 'hard_start', 'paywall_position': 'start', 'paywall_dismissible': False}
    switch(OPEN)
    answer, writes = _ask(monkeypatch, bought=lambda uid: True, stored=held, assign=False)
    assert answer == {'hard_position': 'hard_start', 'paywall_position': 'start', 'paywall_dismissible': True}
    assert len(writes) == 1 and writes[0]['arm'] == 'hard_start' and writes[0]['buyer_released_at']


def test_endpoint_never_marks_a_reader_a_plan_already_frees(switch, monkeypatch):
    held = {'hard_position': {'arm': 'hard_start'}}
    paid = SimpleNamespace(plan='unlimited')
    no_lookup = lambda uid: pytest.fail('no lookup')  # noqa: E731
    answer, writes = _ask(monkeypatch, bought=no_lookup, stored=held, assign=False, subscription=paid)
    assert answer['paywall_dismissible'] is True and writes == []


def test_an_account_on_the_rules_deny_list_stays_outside_the_test_when_the_switch_goes_on(monkeypatch):
    """Accounts let past by hand before the switch keep the shipped flow, with a close, and no lookup."""
    no_lookup = lambda uid: pytest.fail('no lookup')  # noqa: E731
    for payload in (OFF, OPEN):
        rule = _rule(payload, deny_uids=['uid_1'])
        monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(version=1, rules={rule.key: rule}))
        for stored in (None, {'hard_position': {'arm': 'hard_start'}}):
            for assign in (True, False):
                assert _ask(monkeypatch, bought=no_lookup, stored=stored, assign=assign) == ({}, [])


# --- the lookup -----------------------------------------------------------------------------------------


def _account(monkeypatch, *, email=None, verified=True, providers=()):
    user = SimpleNamespace(
        email=email,
        email_verified=verified,
        provider_data=[SimpleNamespace(provider_id=name, email=address) for name, address in providers],
    )
    monkeypatch.setattr(auth_db, '_firebase_get_user', lambda uid: user)


def _order(order_id=1, email='buyer@example.com', units=1, at=NOW):
    return orders_db.OmiOrder(omi_buyers.order_key(order_id), omi_buyers.buyer_key(email), units, at)


def test_verified_emails_are_the_accounts_own_and_each_google_or_apple_one(monkeypatch):
    _account(
        monkeypatch,
        email=' One@Example.com',
        providers=[('google.com', 'two@example.com'), ('apple.com', None), ('password', 'three@example.com')],
    )
    assert auth_db.get_verified_emails('uid_1') == ['one@example.com', 'two@example.com']
    _account(monkeypatch, email='one@example.com', verified=False, providers=[('password', 'one@example.com')])
    assert auth_db.get_verified_emails('uid_1') == []


def test_any_verified_email_matches_whatever_its_case(store, fallbacks, monkeypatch):
    orders_db.record([_order(email='Buyer@Example.com ')])
    _account(monkeypatch, email='else@example.com', providers=[('google.com', 'BUYER@example.com')])
    assert omi_buyers.bought_omi('uid_1') is True
    _account(monkeypatch, email='buyer@example.com', verified=False)
    assert omi_buyers.bought_omi('uid_1') is False
    assert fallbacks == []


def test_a_refunded_order_does_not_hide_a_kept_one(store, monkeypatch):
    _account(monkeypatch, email='buyer@example.com')
    orders_db.record([_order(1), _order(2)])
    orders_db.take_back(omi_buyers.order_key(1), 1, LATER)
    assert omi_buyers.bought_omi('uid_1') is True
    orders_db.take_back(omi_buyers.order_key(2), 1, LATER)
    assert omi_buyers.bought_omi('uid_1') is False


def test_a_failed_lookup_is_a_no_and_is_counted(store, fallbacks, monkeypatch, caplog):
    def down(uid):
        raise RuntimeError('buyer@example.com is unreachable')

    monkeypatch.setattr(auth_db, '_firebase_get_user', down)
    assert omi_buyers.bought_omi('uid_1') is False
    assert [(f['to_mode'], f['reason'], f['outcome']) for f in fallbacks] == [('not_a_buyer', 'other', 'degraded')]
    assert 'example.com' not in str(fallbacks) + caplog.text


def test_a_slow_lookup_is_a_no_within_the_cap(store, fallbacks, monkeypatch):
    monkeypatch.setattr(omi_buyers, 'LOOKUP_SECONDS', 0.05)
    monkeypatch.setattr(omi_buyers, 'get_verified_emails', lambda uid: time.sleep(0.5) or [])
    started = time.monotonic()
    assert omi_buyers.bought_omi('uid_1') is False
    assert time.monotonic() - started < 0.4
    assert [f['reason'] for f in fallbacks] == ['timeout']


# --- the webhooks ---------------------------------------------------------------------------------------


def _payload(order_id=1, lines=((OMI_ID, 'omi', 1),), **fields):
    return {
        'id': order_id,
        'email': 'Buyer@example.com',
        'financial_status': 'paid',
        'updated_at': NOW.isoformat(),
        'line_items': [
            {'id': index, 'product_id': product, 'sku': sku, 'title': 'any title', 'quantity': quantity}
            for index, (product, sku, quantity) in enumerate(lines)
        ],
        **fields,
    }


def _refund(order_id=1, units=1, at=LATER, product=OMI_ID, sku='omi'):
    line = {'product_id': product, 'sku': sku}
    return {
        'id': 77,
        'order_id': order_id,
        'created_at': at.isoformat(),
        'refund_line_items': [{'quantity': units, 'line_item_id': 0, 'line_item': line}],
    }


@pytest.fixture
def shop(store, switch, monkeypatch):
    """Both webhooks through their signature check, in the mode production runs."""
    monkeypatch.setenv(grant_config.ENV, 'pilot')
    monkeypatch.setenv(grant_config.SECRET_ENV, 'shpss_test_secret')
    monkeypatch.setattr(shopify_prepaid_grants.grants_db, 'grants_for_order', lambda order_id: [])

    def deliver(process, payload):
        body = json.dumps(payload).encode()
        signature = base64.b64encode(hmac.new(b'shpss_test_secret', body, hashlib.sha256).digest()).decode()
        return process(body, signature)

    return SimpleNamespace(
        store=store,
        paid=lambda payload: deliver(shopify_prepaid_grants.process_orders_paid, payload),
        refunded=lambda payload: deliver(shopify_prepaid_grants.process_orders_refunded, payload),
    )


def test_pilot_mode_records_an_order_it_ignores_for_prepaid_grants(shop):
    assert shop.paid(_payload()) == {'status': 'ignored'}
    assert shop.store.rows == {
        omi_buyers.order_key(1): {'buyer': omi_buyers.buyer_key('buyer@example.com'), 'units': 1, 'at': NOW}
    }


def test_a_row_holds_no_email_and_no_order_id(shop):
    shop.paid(_payload(order_id=5550001))
    text = repr(shop.store.rows).lower()
    assert 'example.com' not in text and '5550001' not in text and 'title' not in text
    # A bare hash of the address could be tested against a list of addresses; this one needs the secret.
    assert hashlib.sha256(b'buyer@example.com').hexdigest() not in text


def test_switched_off_the_webhooks_store_nothing(shop, switch):
    for payload in (None, OFF, '{%s, "buyers": "on"}' % ARMS):
        switch(payload)
        shop.paid(_payload())
        shop.refunded(_refund())
        assert shop.store.rows == {}


@pytest.mark.parametrize(
    'order, units',
    [
        (_payload(lines=((OMI_ID, 'omi', 2), (BUNDLE_ID, 'omi-gift-bundle', 1), (1, 'watchband', 4))), 3),
        (_payload(lines=((OMI_ID, None, 1),)), 1),
        (_payload(lines=((None, 'omi', 1),)), 1),
        (_payload(lines=((10182882820388, 'watchband', 1), (15359623594276, None, 1), (None, None, 1))), 0),
        (_payload(cancelled_at=NOW.isoformat()), 0),
        (_payload(test=True), 0),
        (_payload(financial_status='refunded'), 0),
        (_payload(financial_status='pending'), 0),
        (_payload(financial_status='partially_refunded'), 1),
        (_payload(line_items=[{'product_id': OMI_ID, 'quantity': 2, 'current_quantity': 0}]), 0),
        (_payload(line_items=None), 0),
    ],
)
def test_an_omi_order_is_told_by_product_or_sku_and_only_while_paid(order, units):
    assert omi_buyers.order_units(order) == units


def test_refunds_count_devices_and_a_redelivery_changes_nothing(shop):
    key = omi_buyers.order_key(1)
    shop.paid(_payload(lines=((OMI_ID, 'omi', 2),)))
    shop.refunded(_refund(product=10182882820388, sku='watchband'))
    assert shop.store.rows[key]['units'] == 2
    shop.refunded(_refund())
    shop.refunded(_refund())
    assert shop.store.rows[key]['units'] == 1
    shop.refunded(_refund(at=LATER + timedelta(hours=1)))
    assert shop.store.rows[key]['units'] == 0
    shop.paid(_payload(lines=((OMI_ID, 'omi', 2),)))  # the first webhook, delivered again
    assert shop.store.rows[key]['units'] == 0


def test_a_cancelled_order_payload_ends_a_stored_order_and_never_adds_one(shop):
    cancelled = {'cancelled_at': LATER.isoformat(), 'updated_at': LATER.isoformat()}
    shop.refunded(_payload(**cancelled))
    assert shop.store.rows == {}
    shop.paid(_payload())
    shop.refunded(_payload(**cancelled))
    assert shop.store.rows[omi_buyers.order_key(1)]['units'] == 0


def test_a_failed_write_never_fails_the_webhook(shop, fallbacks, monkeypatch):
    def down(*args, **kwargs):
        raise RuntimeError('firestore down')

    monkeypatch.setattr(orders_db, 'record', down)
    monkeypatch.setattr(orders_db, 'take_back', down)
    assert shop.paid(_payload()) == {'status': 'ignored'}
    assert shop.refunded(_refund())['status'] == 'ignored'
    assert [f['to_mode'] for f in fallbacks] == ['not_recorded', 'not_recorded']


# --- the backfill ---------------------------------------------------------------------------------------


def _node(order_id, email='buyer@example.com', units=1, status='PAID', customer=None, product=OMI_ID):
    line = {'sku': 'omi', 'currentQuantity': units, 'product': {'legacyResourceId': str(product)}}
    return {
        'legacyResourceId': str(order_id),
        'test': False,
        'createdAt': '2026-01-01T00:00:00Z',
        'cancelledAt': None,
        'displayFinancialStatus': status,
        'email': email,
        'customer': customer,
        'lineItems': {'nodes': [line]},
    }


class _Shopify:
    def __init__(self, *pages):
        self.pages, self.asked = list(pages), []

    def post(self, path, json):
        self.asked.append(json['variables'])
        nodes = self.pages[len(self.asked) - 1]
        info = {'hasNextPage': len(self.asked) < len(self.pages), 'endCursor': f'page-{len(self.asked)}'}
        body = {'data': {'orders': {'pageInfo': info, 'nodes': nodes}}}
        return SimpleNamespace(status_code=200, json=lambda: body)


def _pages():
    return (
        [_node(1), _node(2, units=0), _node(3, email=None, customer={'email': 'second@example.com'})],
        [_node(4, email=None), _node(5, status='REFUNDED'), _node(6, status='EXPIRED'), _node(1_000)],
    )


def test_backfill_counts_and_writes_what_the_webhook_would(store):
    shopify = _Shopify(*_pages())
    counts = backfill.backfill(shopify, NOW - timedelta(days=365), store)
    assert [asked['cursor'] for asked in shopify.asked] == [None, 'page-1']
    assert shopify.asked[0]['search'] == 'created_at:>=2025-12-25'
    assert counts['orders read'] == 7 and counts['Omi orders without an email'] == 1
    assert counts['orders with an Omi left'] == counts['rows changed'] == 3 and counts['buyers'] == 2
    assert set(store.rows) == {omi_buyers.order_key(order_id) for order_id in (1, 3, 1_000)}
    assert store.rows[omi_buyers.order_key(1)]['buyer'] == omi_buyers.buyer_key('buyer@example.com')
    # Again, with one order refunded since: only that row changes.
    pages = _pages()
    pages[0][0] = _node(1, units=0)
    assert backfill.backfill(_Shopify(*pages), NOW, store)['rows changed'] == 1
    assert store.rows[omi_buyers.order_key(1)]['units'] == 0


def test_backfill_dry_run_opens_no_firestore_and_prints_counts_only(monkeypatch, capsys):
    monkeypatch.setenv('WEB_ADMIN_SHOPIFY_STORE', 'https://shop.example/')
    monkeypatch.setenv('WEB_ADMIN_SHOPIFY_ACCESS_TOKEN', 'token')
    monkeypatch.setattr(backfill.firestore, 'Client', lambda **kwargs: pytest.fail('no Firestore in a dry run'))
    monkeypatch.setattr(orders_db, 'get_firestore_client', lambda: pytest.fail('no Firestore in a dry run'))
    shopify = _Shopify(*_pages())
    client = type('Client', (), {'__enter__': lambda self: shopify, '__exit__': lambda self, *exc: None})()
    asked = []
    monkeypatch.setattr(backfill.httpx, 'Client', lambda **kwargs: asked.append(kwargs['base_url']) or client)
    monkeypatch.setattr('sys.argv', ['backfill', '--project', 'demo', '--dry-run'])
    backfill.main()
    assert asked == ['https://shop.example/admin/api/2025-10']
    printed = capsys.readouterr().out
    assert 'orders read: 7' in printed and 'nothing written' in printed and 'rows changed' not in printed
    assert '@' not in printed and '1000' not in printed


def test_a_backfill_reading_older_than_a_webhook_never_overwrites_it(store):
    orders_db.record([_order(units=2, at=LATER)])
    assert orders_db.record([_order(units=5, at=NOW)]) == 0
    assert orders_db.has_omi([omi_buyers.buyer_key('buyer@example.com')]) is True


# --- account deletion -----------------------------------------------------------------------------------


def test_account_deletion_erases_the_rows_of_the_accounts_emails_only(store, monkeypatch):
    monkeypatch.setattr(orders_db, '_ERASE_PAGE', 2)
    orders_db.record([_order(1), _order(2), _order(3, units=4), _order(4, email='other@example.com')])
    _account(monkeypatch, email='buyer@example.com')
    assert omi_buyers.erase_account('uid_1') == 3
    assert set(store.rows) == {omi_buyers.order_key(4)}


def test_account_deletion_goes_on_when_the_sign_in_record_is_gone_and_stops_when_unreadable(store, monkeypatch):
    def gone(uid):
        raise omi_buyers.firebase_auth.UserNotFoundError('no user')

    def down(uid):
        raise RuntimeError('auth down')

    monkeypatch.setattr(auth_db, '_firebase_get_user', gone)
    assert omi_buyers.erase_account('uid_1') == 0
    monkeypatch.setattr(auth_db, '_firebase_get_user', down)
    with pytest.raises(RuntimeError):
        omi_buyers.erase_account('uid_1')

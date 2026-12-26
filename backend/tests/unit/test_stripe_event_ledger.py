"""Firestore ordering/lease receipts and real async wrapper failure boundaries."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from database import stripe_event_ledger as ledger
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import billing_flags, stripe_webhook_ledger as delivery
from routers import payment
from models.users import PlanType, Subscription
from tests.unit.test_subscription_ingestion_characterization import (
    NOW as STORED_NOW,
    event as lifecycle_event,
    lane,
    run as run_lifecycle,
    _checkout_event,
)

NOW = datetime(2026, 10, 13, tzinfo=timezone.utc)


def event(event_id='evt-one', created=100, kind='customer.subscription.updated'):
    return {
        'id': event_id,
        'created': created,
        'type': kind,
        'data': {'object': {'id': 'sub-one', 'subscription': 'sub-one'}},
    }


def receipt(db):
    return next(value for path, value in db.rows.items() if path[0] == ledger.EVENT_COLLECTION)


def test_claim_complete_duplicate_and_minimal_receipt_use_strict_transactions():
    db = StrictFirestore()
    payload = event()
    assert ledger.claim_event(payload, 'owner', now=NOW, client=db).outcome == 'claimed'
    assert ledger.claim_event(payload, 'other', now=NOW, client=db).outcome == 'busy'
    assert ledger.finish_event(payload, 'owner', succeeded=True, now=NOW, client=db) is False
    assert ledger.claim_event(payload, 'other', now=NOW, client=db).outcome == 'duplicate'
    stored = receipt(db)
    assert stored['outcome'] == 'acknowledged'
    assert stored['expires_at'] == NOW + timedelta(days=90)
    assert stored['event_type'] == payload['type']
    assert stored['event_created'] == 100
    assert stored['subscription_id'] == 'sub-one'
    assert not {'payload', 'uid', 'customer', 'signature', 'error'}.intersection(stored)
    assert sum(len(t.sets) + len(t.updates) for t in db.transactions) == 3


def test_failure_releases_lease_and_old_owner_cannot_complete_new_claim():
    db = StrictFirestore()
    payload = event()
    ledger.claim_event(payload, 'owner', now=NOW, client=db)
    ledger.finish_event(payload, 'owner', succeeded=False, now=NOW, client=db)
    assert ledger.claim_event(payload, 'retry', now=NOW, client=db).outcome == 'claimed'
    assert receipt(db)['attempt'] == 2
    with pytest.raises(RuntimeError, match='ownership lost'):
        ledger.finish_event(payload, 'owner', succeeded=True, now=NOW, client=db)
    assert receipt(db)['token'] == 'retry'


def test_crash_lease_expiry_and_retention_expiry_reallow_processing():
    db = StrictFirestore()
    payload = event()
    ledger.claim_event(payload, 'crashed', now=NOW, client=db)
    expired = NOW + timedelta(seconds=ledger.LEASE_SECONDS)
    assert ledger.claim_event(payload, 'retry', now=expired, client=db).outcome == 'claimed'
    ledger.finish_event(payload, 'retry', succeeded=True, now=expired, client=db)
    assert ledger.claim_event(payload, 'later', now=expired + timedelta(days=90), client=db).outcome == 'claimed'


def test_old_event_detected_on_claim_and_on_late_completion_without_suppression():
    db = StrictFirestore()
    old, new = event('evt-old', 100), event('evt-new', 200)
    assert ledger.claim_event(old, 'old', now=NOW, client=db).out_of_order is False
    ledger.claim_event(new, 'new', now=NOW, client=db)
    ledger.finish_event(new, 'new', succeeded=True, now=NOW, client=db)
    assert ledger.finish_event(old, 'old', succeeded=True, now=NOW, client=db) is True
    assert ledger.claim_event(event('evt-even-older', 50), 'older', now=NOW, client=db).out_of_order is True
    order = next(value for path, value in db.rows.items() if path[0] == ledger.ORDER_COLLECTION)
    assert order['latest_created'] == 200


@pytest.mark.parametrize(
    'bad', [{'id': ''}, {'id': 'evt-bad', 'created': 'not-time', 'type': 'fixture', 'data': {'object': {}}}]
)
def test_malformed_receipt_metadata_fails_before_writes(bad):
    db = StrictFirestore()
    with pytest.raises(ValueError):
        ledger.claim_event(bad, 'owner', now=NOW, client=db)
    assert db.rows == {}


@pytest.fixture
def dispatch(monkeypatch):
    state = SimpleNamespace(
        claim='claimed', claim_error=False, finish_error=False, handler_error=False, calls=[], outcomes=[]
    )
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'true')
    monkeypatch.setattr(delivery, 'record_outcome', state.outcomes.append)

    def claim(*args, **kwargs):
        state.calls.append('claim')
        if state.claim_error:
            raise RuntimeError('fixture receipt failure')
        return ledger.Claim(state.claim, 'token')

    def finish(*args, **kwargs):
        state.calls.append(('finish', kwargs['succeeded']))
        if state.finish_error:
            raise RuntimeError('fixture completion failure')
        return True

    monkeypatch.setattr(ledger, 'claim_event', claim)
    monkeypatch.setattr(ledger, 'finish_event', finish)
    monkeypatch.setattr(ledger, 'observe_event', lambda *args: state.calls.append('observe'))

    async def run_db(fn, *args, **kwargs):
        return fn(*args, **kwargs)

    async def handler():
        state.calls.append('handler')
        if state.handler_error:
            raise RuntimeError('fixture handler failure')
        return {'status': 'success'}

    state.run = lambda payload=None: asyncio.run(delivery.dispatch_with_ledger(payload or event(), handler, run_db))
    return state


@pytest.mark.parametrize('raw', ['', 'false', '0', 'garbage'])
def test_flag_is_off_by_default_and_for_invalid_values(dispatch, monkeypatch, raw):
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', raw)
    assert billing_flags.webhook_ledger_enabled() is False
    assert dispatch.run() == {'status': 'success'}
    assert dispatch.calls == ['handler']


@pytest.mark.parametrize('claim,status', [('duplicate', 200), ('busy', 503)])
def test_duplicate_is_noop_and_inflight_is_retryable(dispatch, claim, status):
    dispatch.claim = claim
    if status == 200:
        assert dispatch.run() == {'status': 'success'}
    else:
        with pytest.raises(HTTPException) as error:
            dispatch.run()
        assert error.value.status_code == 503
    assert dispatch.calls == ['claim']


def test_claim_error_prevents_any_handler_effect(dispatch):
    dispatch.claim_error = True
    with pytest.raises(HTTPException) as error:
        dispatch.run()
    assert error.value.status_code == 503
    assert dispatch.calls == ['claim']


def test_handler_failure_is_not_marked_success(dispatch):
    dispatch.handler_error = True
    with pytest.raises(RuntimeError, match='fixture handler failure'):
        dispatch.run()
    assert dispatch.calls == ['claim', 'handler', ('finish', False)]


def test_completion_failure_requires_retry_after_handler_effects(dispatch):
    dispatch.finish_error = True
    with pytest.raises(HTTPException) as error:
        dispatch.run()
    assert error.value.status_code == 503
    assert dispatch.calls == ['claim', 'handler', ('finish', True)]


def test_success_records_out_of_order_as_observation_not_policy(dispatch):
    assert dispatch.run() == {'status': 'success'}
    assert dispatch.outcomes == ['claimed', 'acknowledged', 'out_of_order']


def test_swallowed_error_handlers_are_observed_but_never_suppressed(dispatch):
    dispatch.run(event(kind='invoice.paid'))
    dispatch.run(event(kind='invoice.paid'))
    assert dispatch.calls == ['handler', 'observe', 'handler', 'observe']


def test_auxiliary_observation_failure_does_not_change_handler_response(dispatch, monkeypatch):
    def fail(*args):
        raise RuntimeError('fixture observation unavailable')

    monkeypatch.setattr(ledger, 'observe_event', fail)
    assert dispatch.run(event(kind='invoice.paid')) == {'status': 'success'}
    assert dispatch.outcomes == ['unprotected', 'observe_error']


def test_creator_app_checkout_keeps_its_separate_legacy_delivery_semantics(dispatch):
    payload = event(kind='checkout.session.completed')
    payload['data']['object']['metadata'] = {'app_id': 'fixture-creator-app'}
    assert dispatch.run(payload) == {'status': 'success'}
    assert dispatch.calls == ['handler', 'observe']


def test_actual_verified_webhook_enters_the_dispatch_boundary(monkeypatch):
    calls = []
    payload = event(kind='ignored.fixture')
    monkeypatch.setattr(payment.stripe_utils, 'parse_event', lambda *args: payload)

    async def dispatcher(event, handler, run_db):
        calls.append(event['id'])
        return await handler()

    monkeypatch.setattr(payment, 'dispatch_with_ledger', dispatcher)

    class Request:
        async def body(self):
            return b'fixture'

    assert asyncio.run(payment.stripe_webhook(Request(), 'fixture')) == {'status': 'success'}
    assert calls == ['evt-one']


def test_absent_flag_does_not_touch_ledger(dispatch, monkeypatch):
    monkeypatch.delenv('BILLING_WEBHOOK_LEDGER_ENABLED', raising=False)
    dispatch.run()
    assert dispatch.calls == ['handler']
    assert dispatch.outcomes == []


def test_slow_claim_returns_retryable_error_without_running_handler(monkeypatch):
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'true')
    monkeypatch.setattr(delivery, 'LEDGER_RPC_WAIT_SECONDS', 0.001)
    effects = []

    async def slow_db(*args, **kwargs):
        await asyncio.sleep(0.1)

    async def handler():
        effects.append('handler')
        return {'status': 'success'}

    with pytest.raises(HTTPException) as error:
        asyncio.run(delivery.dispatch_with_ledger(event(), handler, slow_db))
    assert error.value.status_code == 503
    assert effects == []


def test_ledger_metric_outcomes_are_closed_and_preinitialized():
    from utils.observability import billing_ledger as metrics

    for outcome in metrics.OUTCOMES:
        assert metrics.LEDGER.labels(outcome=outcome)._value.get() >= 0
    with pytest.raises(ValueError):
        metrics.record_outcome('evt-account-sensitive-value')


def test_real_webhook_duplicate_does_not_repeat_any_entitlement_effect(lane, monkeypatch):
    db = StrictFirestore()
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'true')
    monkeypatch.setattr(ledger, '_client', lambda client: db)
    lane.event = lifecycle_event('customer.subscription.updated', 'active')
    assert run_lifecycle(lane) == {'status': 'success'}
    first_effects = list(lane.calls)
    first_state = lane.current.model_dump_json()
    assert run_lifecycle(lane) == {'status': 'success'}
    assert lane.calls == first_effects
    assert lane.current.model_dump_json() == first_state
    assert receipt(db)['outcome'] == 'acknowledged'


def test_real_webhook_failed_write_remains_retryable(lane, monkeypatch):
    db = StrictFirestore()
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'true')
    monkeypatch.setattr(ledger, '_client', lambda client: db)
    lane.event = lifecycle_event('customer.subscription.updated', 'active')
    lane.error = RuntimeError('fixture write failure')
    with pytest.raises(RuntimeError, match='fixture write failure'):
        run_lifecycle(lane)
    assert receipt(db)['outcome'] == 'failed'
    lane.error = None
    assert run_lifecycle(lane) == {'status': 'success'}
    assert receipt(db)['outcome'] == 'acknowledged'
    assert receipt(db)['attempt'] == 2


@pytest.mark.parametrize(
    'kind',
    [
        'customer.subscription.created',
        'customer.subscription.updated',
        'customer.subscription.deleted',
        'checkout.session.completed',
    ],
)
def test_real_webhook_unknown_price_is_200_and_same_id_reenters(lane, monkeypatch, kind):
    db = StrictFirestore()
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'true')
    monkeypatch.setattr(ledger, '_client', lambda client: db)
    lane.event = lifecycle_event(kind, 'active')
    obj = lane.event['data']['object']
    obj['items']['data'][0]['price']['id'] = 'price_unknown'
    if kind == 'checkout.session.completed':
        import stripe

        lane.stripe_obj = obj
        lane.event['data']['object'] = stripe.checkout.Session.construct_from(
            {
                'id': 'cs-fixture',
                'client_reference_id': 'fixture-user',
                'customer': 'cus-fixture',
                'subscription': 'sub-current',
                'metadata': {},
            },
            'fixture',
        )
    builds = []
    build = payment._build_subscription_from_stripe_object

    def tracking(obj, **kwargs):
        builds.append(obj['id'])
        return build(obj, **kwargs)

    monkeypatch.setattr(payment, '_build_subscription_from_stripe_object', tracking)
    assert run_lifecycle(lane) == {'status': 'success'}
    assert not any(name == 'write' for name, _ in lane.calls)
    assert receipt(db)['outcome'] == 'failed'
    assert run_lifecycle(lane) == {'status': 'success'}
    assert len(builds) == 2
    assert receipt(db)['attempt'] == 2
    obj['items']['data'][0]['price']['id'] = 'price_plus'
    assert run_lifecycle(lane) == {'status': 'success'}
    assert receipt(db)['outcome'] == 'acknowledged'
    assert sum(name == 'write' for name, _ in lane.calls) == 1
    assert run_lifecycle(lane) == {'status': 'success'}
    assert len(builds) == 3


def test_real_webhook_uncommitted_finish_replays_after_lease(lane, monkeypatch):
    db = StrictFirestore()
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'true')
    now = [NOW]
    claim, finish = ledger.claim_event, ledger.finish_event
    monkeypatch.setattr(ledger, 'claim_event', lambda e, t: claim(e, t, now=now[0], client=db))

    def unavailable(*args, **kwargs):
        raise RuntimeError('fixture finish did not commit')

    monkeypatch.setattr(ledger, 'finish_event', unavailable)
    lane.event = lifecycle_event('customer.subscription.updated', 'active')
    with pytest.raises(HTTPException) as error:
        run_lifecycle(lane)
    assert error.value.status_code == 503
    assert receipt(db)['outcome'] == 'processing'
    assert sum(name == 'write' for name, _ in lane.calls) == 1
    with pytest.raises(HTTPException):
        run_lifecycle(lane)
    assert sum(name == 'write' for name, _ in lane.calls) == 1
    now[0] += timedelta(seconds=ledger.LEASE_SECONDS)
    monkeypatch.setattr(ledger, 'finish_event', lambda e, t, **kw: finish(e, t, now=now[0], client=db, **kw))
    assert run_lifecycle(lane) == {'status': 'success'}
    assert sum(name == 'write' for name, _ in lane.calls) == 2
    assert receipt(db)['outcome'] == 'acknowledged'
    assert run_lifecycle(lane) == {'status': 'success'}
    assert sum(name == 'write' for name, _ in lane.calls) == 2


def test_failed_newer_claim_does_not_advance_success_order():
    db = StrictFirestore()
    new = event('evt-new', 200)
    ledger.claim_event(new, 'new', now=NOW, client=db)
    ledger.finish_event(new, 'new', succeeded=False, now=NOW, client=db)
    assert ledger.claim_event(event('evt-old', 100), 'old', now=NOW, client=db).out_of_order is False


@pytest.mark.parametrize('enabled', [False, True])
def test_unresolved_checkout_keeps_cache_effects_without_writing_the_plan(lane, monkeypatch, enabled):
    import stripe

    db = StrictFirestore()
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'true' if enabled else 'false')
    monkeypatch.setattr(ledger, '_client', lambda client: db)
    lane.stripe_obj = lifecycle_event('customer.subscription.updated', 'active')['data']['object']
    lane.stripe_obj['items']['data'][0]['price']['id'] = 'price_unknown'
    lane.event = event(kind='checkout.session.completed')
    lane.event['data']['object'] = stripe.checkout.Session.construct_from(
        {
            'id': 'cs-fixture',
            'client_reference_id': 'fixture-user',
            'metadata': {},
            'customer': 'cus-fixture',
            'subscription': 'sub-current',
        },
        'fixture',
    )
    assert run_lifecycle(lane) == {'status': 'success'}
    assert lane.current is None
    # The customer and plan share one fenced write. An unresolved price commits neither.
    assert [name for name, _ in lane.calls] == ['credits']
    if enabled:
        assert receipt(db)['outcome'] == 'failed'
    else:
        assert db.rows == {}


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize(
    'period_end,unlocks',
    [
        (None, False),
        (0, False),
        (STORED_NOW - 1, False),
        (STORED_NOW, True),
        (STORED_NOW + 100, True),
    ],
)
def test_unresolved_checkout_unlocks_only_an_open_paid_period(lane, monkeypatch, enabled, period_end, unlocks):
    import stripe

    db = StrictFirestore()
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'true' if enabled else 'false')
    monkeypatch.setattr(ledger, '_client', lambda client: db)
    lane.current = Subscription(plan=PlanType.plus, current_period_end=period_end)
    before = lane.current.model_dump_json()
    lane.stripe_obj = lifecycle_event('customer.subscription.updated', 'active')['data']['object']
    lane.stripe_obj['items']['data'][0]['price']['id'] = 'price_unknown'
    lane.event = event(kind='checkout.session.completed')
    lane.event['data']['object'] = stripe.checkout.Session.construct_from(
        {
            'id': 'cs-fixture',
            'client_reference_id': 'fixture-user',
            'metadata': {},
            'customer': 'cus-fixture',
            'subscription': 'sub-current',
        },
        'fixture',
    )
    assert run_lifecycle(lane) == {'status': 'success'}
    assert lane.current.model_dump_json() == before
    expected = ['credits']
    if unlocks:
        expected += ['conversations', 'memories', 'actions', 'fair_use']
    assert [name for name, _ in lane.calls] == expected
    if enabled:
        assert receipt(db)['outcome'] == 'failed'
    else:
        assert db.rows == {}


def test_invalid_signature_real_sdk_parser_precedes_ledger(monkeypatch):
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'true')
    monkeypatch.setattr(payment.stripe_utils, 'endpoint_secret', 'whsec_offline_fixture')

    async def forbidden(*args):
        pytest.fail('invalid signature entered billing dispatch')

    monkeypatch.setattr(payment, 'dispatch_with_ledger', forbidden)

    class Request:
        async def body(self):
            return b'{}'

    with pytest.raises(HTTPException) as error:
        asyncio.run(payment.stripe_webhook(Request(), 't=100,v1=deadbeef'))
    assert error.value.status_code == 400


_HOSTED_ISSUANCE = {
    'attribution_schema': '1',
    'attribution_source': 'shopify_bundle_code',
    'shopify_shop': 'fixture-shop.myshopify.com',
    'shopify_order_id': 'gid://shopify/Order/12345',
    'bundle_order_line_item_id': 'gid://shopify/LineItem/67890',
    'bundle_redemption_role': 'gift',
}


def _arm_hosted_checkout(lane, monkeypatch, metadata=None, coupon=None, metadata_failures=0):
    import stripe

    db = StrictFirestore()
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'true')
    monkeypatch.setattr(ledger, '_client', lambda client: db)
    lane.current = None
    lane.stripe_obj = lifecycle_event('customer.subscription.updated', 'active')['data']['object']
    lane.event = _checkout_event()
    lane.event.update(id='evt-hosted-checkout', created=200)
    lane.event['data']['object']['total_details'] = {
        'breakdown': {
            'discounts': [{'discount': {'promotion_code': 'promo_hosted'}}],
        }
    }
    promotion = {'id': 'promo_hosted', 'object': 'promotion_code', 'max_redemptions': 1, 'metadata': metadata or {}}
    if coupon is not None:
        promotion['coupon'] = coupon
    monkeypatch.setattr(
        payment.stripe.PromotionCode,
        'retrieve',
        lambda promotion_id, **kwargs: stripe.PromotionCode.construct_from(promotion, 'fixture'),
    )
    writes = []
    failures = {'remaining': metadata_failures}

    def modify(subscription_id, **kwargs):
        if failures['remaining']:
            failures['remaining'] -= 1
            raise RuntimeError('synthetic Stripe metadata write failure')
        writes.append((subscription_id, kwargs))
        lane.calls.append(('stripe_metadata', (subscription_id,)))

    monkeypatch.setattr(payment.stripe.Subscription, 'modify', modify)
    return db, writes


@pytest.mark.parametrize('created_first', [False, True])
def test_hosted_checkout_resolves_applied_promotion_and_converges_before_ack(lane, monkeypatch, created_first):
    db, writes = _arm_hosted_checkout(lane, monkeypatch, metadata=_HOSTED_ISSUANCE)
    checkout = lane.event
    if created_first:
        created = lifecycle_event('customer.subscription.created', 'active')
        created.update(id='evt-created-first', created=199)
        lane.event = created
        assert run_lifecycle(lane) == {'status': 'success'}
        assert writes == []
    lane.event = checkout

    result = run_lifecycle(lane)
    assert result['status'] == 'success'
    assert run_lifecycle(lane) == {'status': 'success'}
    assert len(writes) == 1
    metadata = writes[0][1]['metadata']
    assert metadata == {
        'uid': 'fixture-user',
        'sub_type': 'plus',
        **_HOSTED_ISSUANCE,
        'bundle_promotion_code_id': 'promo_hosted',
        'redeemed_promotion_code_id': 'promo_hosted',
    }
    assert metadata['bundle_redemption_role'] == 'gift'
    assert lane.current.plan == PlanType.plus
    assert receipt(db)['outcome'] == 'acknowledged'


@pytest.mark.parametrize(
    'metadata,coupon',
    [
        ({}, None),
        (_HOSTED_ISSUANCE, {'metadata': {**_HOSTED_ISSUANCE, 'shopify_order_id': 'different'}}),
        ({**_HOSTED_ISSUANCE, 'shopify_order_id': 'malformed'}, None),
    ],
)
def test_missing_or_conflicting_hosted_provenance_does_not_block_entitlement(lane, monkeypatch, metadata, coupon):
    _, writes = _arm_hosted_checkout(lane, monkeypatch, metadata=metadata, coupon=coupon)
    assert run_lifecycle(lane) == {'status': 'success'}
    metadata = writes[0][1]['metadata']
    assert metadata['uid'] == 'fixture-user'
    assert metadata['sub_type'] == 'plus'
    assert 'shopify_order_id' not in metadata
    assert 'shopify_shop' not in metadata
    assert metadata['redeemed_promotion_code_id'] == 'promo_hosted'
    assert lane.current.plan == PlanType.plus


@pytest.mark.parametrize('discount_key', ['discounts', 'discount'])
def test_checkout_without_session_breakdown_uses_expanded_subscription_discount(lane, monkeypatch, discount_key):
    import stripe

    _, writes = _arm_hosted_checkout(lane, monkeypatch, metadata=_HOSTED_ISSUANCE)
    del lane.event['data']['object']['total_details']
    unexpanded = dict(lane.stripe_obj)
    unexpanded[discount_key] = ['di_fixture'] if discount_key == 'discounts' else 'di_fixture'
    expanded = dict(lane.stripe_obj)
    expanded['discounts'] = [{'id': 'di_fixture', 'promotion_code': 'promo_hosted'}]

    def retrieve(subscription_id, **kwargs):
        value = expanded if kwargs.get('expand') == ['discounts'] else unexpanded
        return stripe.Subscription.construct_from(value, 'fixture')

    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', retrieve)
    result = run_lifecycle(lane)
    assert result['status'] == 'success'
    assert writes[0][1]['metadata']['shopify_order_id'] == _HOSTED_ISSUANCE['shopify_order_id']


def test_hosted_checkout_preserves_conflicting_existing_order(lane, monkeypatch):
    _, writes = _arm_hosted_checkout(lane, monkeypatch, metadata=_HOSTED_ISSUANCE)
    original = {
        **_HOSTED_ISSUANCE,
        'shopify_order_id': 'gid://shopify/Order/99999',
        'bundle_promotion_code_id': 'promo_original',
    }
    lane.stripe_obj['metadata'] = {'uid': 'fixture-user', **original}
    assert run_lifecycle(lane) == {'status': 'success'}
    metadata = writes[0][1]['metadata']
    assert {key: metadata[key] for key in original} == original
    assert metadata['uid'] == 'fixture-user'
    assert metadata['redeemed_promotion_code_id'] == 'promo_hosted'


@pytest.mark.parametrize('line', [None, '67890', 'invalid'])
def test_hosted_checkout_optional_line_propagation(lane, monkeypatch, line):
    issuance = {k: v for k, v in _HOSTED_ISSUANCE.items() if k != 'bundle_order_line_item_id'}
    if line is not None:
        issuance['bundle_order_line_item_id'] = line
    db, writes = _arm_hosted_checkout(lane, monkeypatch, metadata=issuance)
    assert run_lifecycle(lane) == {'status': 'success'}
    metadata = writes[0][1]['metadata']
    expected = {} if line == 'invalid' else {**issuance, 'bundle_promotion_code_id': 'promo_hosted'}
    assert {
        k: v for k, v in metadata.items() if k in payment.stripe_utils.PROMOTION_ATTRIBUTION_METADATA_KEYS
    } == expected
    assert metadata['uid'] == 'fixture-user'
    assert receipt(db)['outcome'] == 'acknowledged'


@pytest.mark.parametrize('failure_source', [None, 'promotion_read', 'metadata_write'])
def test_code_bearing_duplicate_checkout_finishes_unlock_and_ack_despite_optional_failure(
    lane, monkeypatch, failure_source
):
    db, writes = _arm_hosted_checkout(
        lane,
        monkeypatch,
        metadata=_HOSTED_ISSUANCE,
        metadata_failures=1 if failure_source == 'metadata_write' else 0,
    )
    lane.event.update(id='evt-code-bearing-duplicate')
    lane.event['data']['object']['metadata']['uid'] = 'untrusted-session-metadata'
    lane.current = Subscription(
        plan=PlanType.plus,
        stripe_subscription_id='sub-current',
        current_period_end=STORED_NOW + 100,
    )
    original_state = lane.current.model_dump()
    original_provenance = {
        **_HOSTED_ISSUANCE,
        'shopify_order_id': 'gid://shopify/Order/99999',
        'bundle_promotion_code_id': 'promo_original',
    }
    lane.stripe_obj['metadata'] = {'uid': 'fixture-user', **original_provenance}
    promotion_reads = []
    retrieve = payment.stripe.PromotionCode.retrieve

    def retrieve_promotion(*args, **kwargs):
        promotion_reads.append((args, kwargs))
        if failure_source == 'promotion_read':
            raise RuntimeError('synthetic promotion read failure')
        return retrieve(*args, **kwargs)

    monkeypatch.setattr(payment.stripe.PromotionCode, 'retrieve', retrieve_promotion)
    result = run_lifecycle(lane)
    assert result == {'status': 'success', 'message': 'Subscription already processed.'}
    assert lane.current.model_dump() == original_state
    assert promotion_reads == [(('promo_hosted',), {'expand': ['coupon']})]
    effects = [name for name, _ in lane.calls]
    assert effects == ([] if failure_source else ['stripe_metadata']) + [
        'conversations',
        'memories',
        'actions',
        'fair_use',
    ]
    for name, args in lane.calls:
        if name != 'stripe_metadata':
            assert args == ('fixture-user',)
    if failure_source:
        assert writes == []
    else:
        metadata = writes[0][1]['metadata']
        assert {key: metadata[key] for key in original_provenance} == original_provenance
        assert metadata['uid'] == 'fixture-user'
        assert metadata['redeemed_promotion_code_id'] == 'promo_hosted'
    assert receipt(db)['outcome'] == 'acknowledged'
    completed_calls = list(lane.calls)
    assert run_lifecycle(lane) == {'status': 'success'}
    assert lane.calls == completed_calls
    assert len(promotion_reads) == 1


@pytest.mark.parametrize('failure_effect', ['conversations', 'fair_use'])
def test_code_bearing_duplicate_checkout_entitlement_failure_is_not_acknowledged(lane, monkeypatch, failure_effect):
    db, _ = _arm_hosted_checkout(lane, monkeypatch, metadata=_HOSTED_ISSUANCE)
    lane.current = Subscription(
        plan=PlanType.plus,
        stripe_subscription_id='sub-current',
        current_period_end=STORED_NOW + 100,
    )

    def fail(*args):
        raise RuntimeError('synthetic entitlement failure')

    if failure_effect == 'conversations':
        monkeypatch.setattr(payment.conversations_db, 'unlock_all_conversations', fail)
    else:
        monkeypatch.setattr(payment, 'clear_fair_use_on_upgrade', fail)
    with pytest.raises(RuntimeError, match='synthetic entitlement failure'):
        run_lifecycle(lane)
    assert receipt(db)['outcome'] == 'failed'


@pytest.mark.parametrize('created_first', [False, True])
@pytest.mark.parametrize('failure_source', ['promotion_read', 'metadata_write'])
def test_attribution_failures_never_block_legacy_entitlement_reconciliation(
    lane, monkeypatch, created_first, failure_source
):
    db, writes = _arm_hosted_checkout(
        lane,
        monkeypatch,
        metadata=_HOSTED_ISSUANCE,
        metadata_failures=1 if failure_source == 'metadata_write' else 0,
    )
    if failure_source == 'promotion_read':
        monkeypatch.setattr(
            payment.stripe.PromotionCode,
            'retrieve',
            lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError('synthetic promotion read failure')),
        )
    checkout = lane.event
    if created_first:
        created = lifecycle_event('customer.subscription.created', 'active')
        created.update(id='evt-created-before-attribution-failure', created=199)
        lane.event = created
        assert run_lifecycle(lane) == {'status': 'success'}
    lane.event = checkout

    result = run_lifecycle(lane)

    assert result['status'] == 'success'
    assert lane.current.plan == PlanType.plus
    assert writes == []
    call_names = [name for name, _ in lane.calls]
    for effect in ('write', 'credits', 'conversations', 'memories', 'actions', 'fair_use'):
        assert effect in call_names
    assert ('notification' in call_names) is (not created_first)
    assert receipt(db)['outcome'] == 'acknowledged'


def test_paid_checkout_observation_counts_confirmed_event_once_and_splits_free_trial(dispatch):
    checkout = event(kind='checkout.session.completed')
    session = checkout['data']['object']
    session.update(
        mode='subscription',
        subscription='sub_fixture',
        metadata={'omi_guard_lane': 'canary'},
        payment_status='paid',
        amount_total=2999,
    )
    counter = delivery.checkout_metrics.PAYMENTS
    paid = counter.labels('canary', 'paid', 'ledger')
    free = counter.labels('canary', 'no_charge', 'ledger')
    before = paid._value.get(), free._value.get()
    dispatch.run(checkout)
    dispatch.claim = 'duplicate'
    dispatch.run(checkout)
    dispatch.claim = 'claimed'
    session.update(payment_status='no_payment_required', amount_total=0)
    dispatch.run(checkout)
    assert (paid._value.get() - before[0], free._value.get() - before[1]) == (1, 1)

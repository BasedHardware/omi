"""Stripe past_due dunning grace (STRIPE_DUNNING_GRACE_ENABLED, SCA-8945): effect checks through the webhook."""

import asyncio

import pytest
import stripe

from models.users import PlanLimits, PlanType, Subscription, SubscriptionStatus
from routers import payment
from tests.unit.test_subscription_ingestion_characterization import EVENTS, NOW, event, lane, run  # noqa: F401
from config import prepaid_code_redeem
from config.refactor_modes import uid_digest
from utils import billing_flags, play_stripe_guard

FLAG = 'STRIPE_DUNNING_GRACE_ENABLED'


@pytest.fixture(autouse=True)
def clear_rollout(monkeypatch):
    for suffix in ('', '_SERVE_PERCENT', '_SERVE_UID_SHA256S'):
        monkeypatch.delenv(FLAG + suffix, raising=False)


@pytest.mark.parametrize('percent', [None, '0', 'bad', '-1', '101', 'nan', 'inf'])
def test_cohort_fails_closed(monkeypatch, percent):
    if percent is not None:
        monkeypatch.setenv(FLAG + '_SERVE_PERCENT', percent)
    assert not billing_flags.stripe_dunning_grace_enabled('13')


def test_cohort_sources_and_precedence(monkeypatch):
    monkeypatch.setenv(FLAG, 'false')
    monkeypatch.setenv(FLAG + '_SERVE_PERCENT', '5')
    # Fixed buckets for the stripe_dunning_grace salt.
    assert billing_flags.stripe_dunning_grace_enabled('13')
    assert not billing_flags.stripe_dunning_grace_enabled('14')
    monkeypatch.setenv(FLAG + '_SERVE_UID_SHA256S', f"{uid_digest('13')}, {uid_digest('14').upper()}")
    assert billing_flags.stripe_dunning_grace_source('14') == 'uid'
    monkeypatch.setenv(FLAG + '_SERVE_PERCENT', '100')
    assert billing_flags.stripe_dunning_grace_source('fixture-user') == 'percent'
    assert not billing_flags.stripe_dunning_grace_enabled('')
    monkeypatch.setenv(FLAG, 'true')
    assert billing_flags.stripe_dunning_grace_source('14') == 'all'


def _open_renewal(**overrides):
    invoice = {
        'id': 'in-renewal',
        'status': 'open',
        'attempted': True,
        'billing_reason': 'subscription_cycle',
        'amount_remaining': 4800,
    }
    invoice.update(overrides)
    return invoice


def _past_due(sub_id='sub-current', **overrides):
    """A payable past_due renewal: open, attempted, subscription_cycle, money left, no cancel, period running."""
    delivered = event(EVENTS[1], 'past_due', PlanType.unlimited_v2, sub_id=sub_id)
    obj = delivered['data']['object']
    obj['cancel_at_period_end'] = False
    obj['latest_invoice'] = _open_renewal()
    obj.update(overrides)
    return delivered


def _stored_paid(sub_id='sub-current', provider=None):
    return Subscription(
        plan=PlanType.unlimited_v2,
        status=SubscriptionStatus.active,
        stripe_subscription_id=sub_id,
        current_period_start=NOW - 100,
        current_period_end=NOW + 100,
        provider=provider,
        limits=PlanLimits(transcription_seconds=123),
    )


def _no_invoice_read(monkeypatch):
    monkeypatch.setattr(payment.stripe.Invoice, 'retrieve', lambda *_: pytest.fail('no invoice read expected'))


def _writes(lane):
    return [args[1] for name, args in lane.calls if name == 'write']


@pytest.fixture
def grace_on(monkeypatch, lane):
    """Flag on; Stripe's live subscription is lane.stripe_obj, or the event's own snapshot when unset."""
    monkeypatch.setenv(FLAG, 'true')
    monkeypatch.setattr(
        payment.stripe.Subscription,
        'retrieve',
        lambda *args: stripe.Subscription.construct_from(lane.stripe_obj or lane.event['data']['object'], 'fixture'),
    )


def test_payable_past_due_keeps_the_paid_plan(lane, grace_on):
    lane.event = _past_due()
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.unlimited_v2
    assert lane.current.status == SubscriptionStatus.active
    assert lane.current.stripe_subscription_id == 'sub-current'
    assert lane.current.cancel_at_period_end is False
    assert lane.current.current_period_end == NOW + 100
    assert lane.current.current_price_id is None
    assert lane.current.limits == PlanLimits(transcription_seconds=123)
    (payload,) = _writes(lane)
    assert payload['_first_week_payment_status'] == 'past_due'
    assert '_first_week_paid_since' not in payload
    assert [name for name, _ in lane.calls][:5] == ['customer', 'write', 'conversations', 'memories', 'actions']


@pytest.mark.parametrize('source', ['all', 'percent', 'uid'])
def test_grace_through_renewal(lane, grace_on, monkeypatch, caplog, source):
    if source != 'all':
        monkeypatch.delenv(FLAG)
    if source == 'percent':
        monkeypatch.setenv(FLAG + '_SERVE_PERCENT', '5')
    if source == 'uid':
        monkeypatch.setenv(FLAG + '_SERVE_UID_SHA256S', uid_digest('13'))
    lane.current = _stored_paid()
    for delivery in (_past_due(), event(EVENTS[1], 'active', PlanType.unlimited_v2)):
        delivery['data']['object']['metadata']['uid'] = '13'
        lane.event = delivery
        with caplog.at_level('INFO', logger=payment.logger.name):
            assert run(lane) == {'status': 'success'}
        assert lane.current.plan == PlanType.unlimited_v2
        assert lane.current.status == SubscriptionStatus.active
        assert lane.current.stripe_subscription_id == 'sub-current'
    assert any('Stripe dunning grace for user 13' in msg and f'cohort={source}' in msg for msg in caplog.messages)


def test_outside_canary_skips_live_read(lane, monkeypatch):
    monkeypatch.setenv(FLAG + '_SERVE_PERCENT', '5')
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', lambda *_: pytest.fail('unexpected live read'))
    _no_invoice_read(monkeypatch)
    lane.event = _past_due(metadata={'uid': '14'}, latest_invoice='in-renewal')
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.basic


def test_payable_invoice_id_is_read_from_stripe(lane, grace_on, monkeypatch):
    reads = []

    def retrieve(invoice_id):
        reads.append(invoice_id)
        return stripe.Invoice.construct_from(_open_renewal(id=invoice_id), 'fixture')

    monkeypatch.setattr(payment.stripe.Invoice, 'retrieve', retrieve)
    lane.event = _past_due(latest_invoice='in-renewal')
    run(lane)
    assert reads == ['in-renewal']
    assert lane.current.plan == PlanType.unlimited_v2


@pytest.mark.parametrize('value', [None, 'false', '1', 'yes', 'on'])
def test_flag_off_or_not_exactly_true_downgrades_without_an_invoice_read(lane, monkeypatch, value):
    if value is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, value)
    _no_invoice_read(monkeypatch)
    lane.event = _past_due(latest_invoice='in-renewal')
    run(lane)
    assert lane.current.plan == PlanType.basic
    assert lane.current.cancel_at_period_end is False


@pytest.mark.parametrize(
    'overrides',
    [
        {'status': 'unpaid'},
        {'status': 'incomplete'},
        {'status': 'incomplete_expired'},
        {'status': 'paused'},
        {'cancel_at_period_end': True},
        {'cancel_at': NOW + 50},
        {'collection_method': 'send_invoice'},
        {'trial_end': NOW - 100},  # first charge after a trial: period starts at trial end
        {'metadata': {'uid': 'fixture-user', prepaid_code_redeem.SUBSCRIPTION_MARKER: '1'}},
        {'current_period_end': NOW},
        {'current_period_end': None},
        {'latest_invoice': None},
        {'latest_invoice': _open_renewal(status='draft')},
        {'latest_invoice': _open_renewal(status='paid')},
        {'latest_invoice': _open_renewal(status='void')},
        {'latest_invoice': _open_renewal(status='uncollectible')},
        {'latest_invoice': _open_renewal(attempted=False)},
        {'latest_invoice': _open_renewal(billing_reason='subscription_create')},
        {'latest_invoice': _open_renewal(amount_remaining=0)},
    ],
)
def test_anything_not_provably_payable_downgrades(lane, grace_on, overrides):
    lane.event = _past_due(**overrides)
    run(lane)
    assert lane.current.plan == PlanType.basic


def test_missing_invoice_downgrades(lane, grace_on, monkeypatch):
    def retrieve(invoice_id):
        raise stripe.error.InvalidRequestError('fixture missing', 'id', code='resource_missing')

    monkeypatch.setattr(payment.stripe.Invoice, 'retrieve', retrieve)
    lane.event = _past_due(latest_invoice='in-gone')
    run(lane)
    assert lane.current.plan == PlanType.basic


def test_invoice_read_failure_retries_instead_of_guessing(lane, grace_on, monkeypatch):
    def retrieve(invoice_id):
        raise stripe.error.APIConnectionError('fixture outage')

    monkeypatch.setattr(payment.stripe.Invoice, 'retrieve', retrieve)
    lane.current = _stored_paid()
    lane.event = _past_due(latest_invoice='in-renewal')
    with pytest.raises(stripe.error.APIConnectionError):
        run(lane)
    assert lane.current == _stored_paid()
    assert lane.calls == []


def test_creator_app_subscription_gets_no_dunning_grace(lane, grace_on):
    lane.event = _past_due(metadata={'uid': 'fixture-user', 'app_id': 'creator-fixture'})
    run(lane)
    assert lane.current is None or lane.current.plan == PlanType.basic


def test_unknown_price_retries_instead_of_basic(lane, grace_on, monkeypatch):
    fallbacks = []
    monkeypatch.setattr(payment, 'record_fallback', lambda **kwargs: fallbacks.append(kwargs['from_mode']))
    lane.current = _stored_paid()
    lane.event = _past_due()
    lane.event['data']['object']['items']['data'][0]['price']['id'] = 'price_unknown'
    result = asyncio.run(payment._handle_stripe_event(lane.event))
    assert isinstance(result, payment.RetryableBillingSkip)
    assert lane.current == _stored_paid()
    assert lane.calls == []
    assert fallbacks == ['stripe_dunning_grace_price']


def test_unpaid_canceled_still_downgrades_with_flag_on(lane, grace_on):
    lane.current = _stored_paid()
    lane.event = event('customer.subscription.deleted', 'canceled', PlanType.unlimited_v2, created=NOW - 301)
    lane.event['data']['object']['latest_invoice'] = _open_renewal()
    run(lane)
    assert lane.current.plan == PlanType.basic


def test_paid_canceled_uses_cancel_grace_not_dunning_grace(lane, grace_on):
    lane.event = event('customer.subscription.deleted', 'canceled', PlanType.unlimited_v2)
    run(lane)
    assert lane.current.plan == PlanType.unlimited_v2
    assert lane.current.cancel_at_period_end is True


def test_different_subscription_does_not_replace_a_valid_stored_paid_row(lane, grace_on):
    lane.current = _stored_paid(sub_id='sub-new')
    before = lane.current.model_dump_json()
    lane.event = _past_due(sub_id='sub-old')
    assert run(lane) == {'status': 'success'}
    assert lane.current.model_dump_json() == before
    assert lane.calls == []


def test_live_play_row_is_never_written_canceled_or_refunded(lane, grace_on, monkeypatch):
    refunds = []
    monkeypatch.setattr(
        payment.stripe_utils, 'cancel_and_refund_checkout_subscription', lambda *args: refunds.append(args)
    )

    async def refuse(*args, **kwargs):
        refunds.append(args)

    monkeypatch.setattr(play_stripe_guard, 'refuse_stripe_for_play_subscriber', refuse)
    lane.current = _stored_paid(sub_id=None, provider='play')
    before = lane.current.model_dump_json()
    lane.event = _past_due()
    assert run(lane) == {'status': 'success'}
    assert lane.current.model_dump_json() == before
    assert 'write' not in [name for name, _ in lane.calls]
    assert refunds == []


@pytest.mark.parametrize('live_id', ['sub-current', 'sub-new'])
def test_an_active_paid_sub_stripe_lists_is_adopted_over_the_grace(lane, grace_on, live_id):
    """A late past_due of a sub Stripe now lists active, or a different active paid sub, wins over the grace."""
    live = _stored_paid(sub_id=live_id).model_copy(
        update={'current_price_id': 'price_live', 'current_period_end': NOW + 500}
    )
    lane.replacement = live
    lane.event = _past_due()
    run(lane)
    assert lane.current.model_dump_json() == live.model_dump_json()


def _invoice_event(kind, invoice_id='in-renewal'):
    return {'id': 'evt-invoice', 'type': kind, 'data': {'object': {'id': invoice_id, 'subscription': 'sub-current'}}}


@pytest.mark.parametrize('kind', ['invoice.voided', 'invoice.marked_uncollectible'])
def test_void_of_the_latest_invoice_ends_a_dunning_grace(lane, grace_on, kind):
    lane.current = _stored_paid()
    lane.stripe_obj = _past_due(latest_invoice='in-renewal')['data']['object']
    lane.event = _invoice_event(kind)
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.basic
    assert lane.current.stripe_subscription_id == 'sub-current'
    assert [name for name, _ in lane.calls] == ['write', 'credits']


def test_void_of_a_superseded_invoice_keeps_the_grace(lane, grace_on):
    lane.current = _stored_paid()
    lane.stripe_obj = _past_due(latest_invoice='in-newer')['data']['object']
    lane.event = _invoice_event('invoice.voided', invoice_id='in-renewal')
    run(lane)
    assert lane.current == _stored_paid()
    assert lane.calls == []


def test_void_on_a_basic_row_stays_basic(lane, grace_on):
    lane.current = _stored_paid().model_copy(update={'plan': PlanType.basic})
    before = lane.current
    lane.stripe_obj = _past_due(latest_invoice='in-renewal')['data']['object']
    lane.event = _invoice_event('invoice.voided')
    run(lane)
    assert lane.current == before
    assert lane.calls == []


def test_stale_past_due_after_a_cancel_does_not_restore_access(lane, grace_on):
    """F1: a late or re-delivered past_due event after customer.subscription.deleted wrote Basic grants no grace."""
    lane.current = _stored_paid()
    lane.event = event('customer.subscription.deleted', 'canceled', PlanType.unlimited_v2, created=NOW - 301)
    lane.event['data']['object']['latest_invoice'] = _open_renewal()
    canceled = lane.event['data']['object']
    run(lane)
    assert lane.current.plan == PlanType.basic
    lane.stripe_obj = canceled
    lane.event = _past_due()
    run(lane)
    assert lane.current.plan == PlanType.basic


@pytest.mark.parametrize(
    'live_overrides',
    [
        {'status': 'unpaid'},
        {'status': 'active'},
        {'cancel_at_period_end': True},
        {'latest_invoice': _open_renewal(id='in-next')},
        {'current_period_end': NOW + 5000},
        {'id': 'sub-other'},
    ],
)
def test_grace_needs_stripe_live_state_to_still_be_this_past_due_renewal(lane, grace_on, live_overrides):
    lane.event = _past_due()
    lane.stripe_obj = dict(_past_due()['data']['object'], **live_overrides)
    run(lane)
    assert lane.current.plan == PlanType.basic


def test_live_read_failure_retries_instead_of_storing_basic(lane, grace_on, monkeypatch):
    def unavailable(*args):
        raise stripe.error.APIConnectionError('fixture outage')

    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', unavailable)
    _no_invoice_read(monkeypatch)
    lane.current = _stored_paid()
    lane.event = _past_due()
    with pytest.raises(stripe.error.APIConnectionError):
        run(lane)
    assert lane.current == _stored_paid()
    assert lane.calls == []


def test_live_subscription_missing_grants_no_grace(lane, grace_on, monkeypatch):
    def missing(*args):
        raise stripe.error.InvalidRequestError('fixture missing', 'id', code='resource_missing')

    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', missing)
    _no_invoice_read(monkeypatch)
    lane.event = _past_due()
    run(lane)
    assert lane.current.plan == PlanType.basic

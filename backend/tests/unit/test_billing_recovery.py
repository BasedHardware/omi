"""A declined charge the user can still pay is reported; nothing else is.

The webhook projects past_due to Basic on purpose, so the Home row depends on
this read: only past_due/unpaid with an open, attempted invoice, never for a
user who chose to cancel. A trial whose first charge failed is its own kind,
shown only while the subscription is past_due and Stripe still retries.
"""

from datetime import datetime, timezone

import pytest

from models.users import PaymentIssue, PlanType, Subscription, SubscriptionStatus, UserSubscriptionResponse
from utils import billing_recovery, payment_recovery_push

NOW = int(datetime.now(timezone.utc).timestamp())
DAY = 86400
OMI_PRO_MONTHLY = 'price_1TuIa81F8wnoWYvw0iX0j5M8'


def _stripe_sub(**overrides):
    sub = {
        'id': 'sub_1',
        'status': 'past_due',
        'customer': 'cus_1',
        'cancel_at_period_end': False,
        'cancel_at': None,
        'collection_method': 'charge_automatically',
        'metadata': {'uid': 'uid-1'},
        'trial_end': None,
        'current_period_start': NOW - DAY,
        'current_period_end': NOW + 29 * DAY,
        'latest_invoice': 'in_1',
        'items': {'data': [{'price': {'id': OMI_PRO_MONTHLY}}]},
    }
    sub.update(overrides)
    return sub


def _invoice(**overrides):
    invoice = {
        'id': 'in_1',
        'status': 'open',
        'attempted': True,
        'amount_remaining': 2999,
        'billing_reason': 'subscription_cycle',
    }
    invoice.update(overrides)
    return invoice


def _stored(**overrides):
    fields = {
        'plan': PlanType.basic,
        'status': SubscriptionStatus.active,
        'stripe_subscription_id': 'sub_1',
        'current_period_end': NOW + 29 * DAY,
    }
    fields.update(overrides)
    return Subscription(**fields)


def test_past_due_with_open_invoice_is_a_payment_issue():
    issue = billing_recovery.payment_issue_from_stripe('uid-1', _stripe_sub(), _invoice())

    assert issue == PaymentIssue(status='past_due', plan=PlanType.unlimited_v2)


def test_unpaid_with_open_invoice_is_a_payment_issue():
    issue = billing_recovery.payment_issue_from_stripe('uid-1', _stripe_sub(status='unpaid'), _invoice())

    assert issue == PaymentIssue(status='unpaid', plan=PlanType.unlimited_v2)


@pytest.mark.parametrize('billing_reason', ['subscription_update', 'subscription_create', 'manual', None])
def test_failed_plan_changes_and_nonrenewal_invoices_are_not_payment_issues(billing_reason):
    assert (
        billing_recovery.payment_issue_from_stripe('uid-1', _stripe_sub(), _invoice(billing_reason=billing_reason))
        is None
    )


def test_declined_scheduled_switch_is_a_renewal_and_offers_no_monthly_plan():
    # Shape of a sandbox subscription whose card failed when its scheduled yearly plan started.
    subscription, invoice = _stripe_sub(schedule='sub_sched_1'), _invoice(billing_reason='subscription_update')

    issue = billing_recovery.payment_issue_from_stripe('uid-1', subscription, invoice)

    assert issue == PaymentIssue(status='past_due', plan=PlanType.unlimited_v2)
    assert billing_recovery.notification_copy(issue)[0] == 'Payment declined'
    assert billing_recovery.monthly_switch.refusal(subscription, invoice) == 'scheduled_change'


@pytest.mark.parametrize('billing_reason', ['subscription_create', 'manual', None])
def test_a_schedule_does_not_make_other_invoices_a_renewal(billing_reason):
    subscription, invoice = _stripe_sub(schedule='sub_sched_1'), _invoice(billing_reason=billing_reason)

    assert billing_recovery.payment_issue_from_stripe('uid-1', subscription, invoice) is None


@pytest.mark.parametrize('status', ['active', 'trialing', 'canceled', 'incomplete', 'incomplete_expired', 'paused'])
def test_other_statuses_are_not_payment_issues(status):
    assert billing_recovery.payment_issue_from_stripe('uid-1', _stripe_sub(status=status), _invoice()) is None


@pytest.mark.parametrize(
    'overrides',
    [
        {'cancel_at_period_end': True},
        {'cancel_at': NOW + 10 * DAY},
        {'collection_method': 'send_invoice'},
        {'metadata': {'uid': 'someone-else'}},
        {'items': {'data': [{'price': {'id': 'price_not_in_the_catalog'}}]}},
        {'items': {'data': []}},
    ],
)
def test_chosen_cancellations_and_foreign_subscriptions_are_not_payment_issues(overrides):
    assert billing_recovery.payment_issue_from_stripe('uid-1', _stripe_sub(**overrides), _invoice()) is None


def _trial_ended(**overrides):
    return _stripe_sub(
        **{
            'trial_end': NOW - DAY,
            'current_period_start': NOW - DAY,
            'trial_start': NOW - 8 * DAY,
            'start_date': NOW - 8 * DAY,
            **overrides,
        }
    )


def _retrying_invoice(**overrides):
    return _invoice(**{'next_payment_attempt': NOW + 3 * DAY, **overrides})


def test_trial_whose_first_charge_was_declined_is_its_own_kind():
    issue = billing_recovery.payment_issue_from_stripe('uid-1', _trial_ended(), _retrying_invoice())

    assert issue == PaymentIssue(status='past_due', plan=PlanType.unlimited_v2, kind='trial_charge_declined')


def test_scheduled_plan_that_starts_when_the_trial_ends_is_a_trial_charge():
    issue = billing_recovery.payment_issue_from_stripe(
        'uid-1', _trial_ended(schedule='sub_sched_1'), _retrying_invoice(billing_reason='subscription_update')
    )

    assert issue == PaymentIssue(status='past_due', plan=PlanType.unlimited_v2, kind='trial_charge_declined')


def test_renewal_kind_is_unchanged():
    issue = billing_recovery.payment_issue_from_stripe('uid-1', _stripe_sub(), _retrying_invoice())

    assert issue == PaymentIssue(status='past_due', plan=PlanType.unlimited_v2)
    assert issue.kind == 'renewal_declined'


def test_trial_that_began_with_the_subscription_is_a_trial_charge():
    issue = billing_recovery.payment_issue_from_stripe(
        'uid-1', _trial_ended(trial_start=NOW - 8 * DAY + 5, start_date=NOW - 8 * DAY), _retrying_invoice()
    )

    assert issue is not None and issue.kind == 'trial_charge_declined'


@pytest.mark.parametrize(
    'overrides',
    [
        # Free time added 60 days after the subscription started: it already paid, so no "did not start".
        {'trial_start': NOW - 8 * DAY, 'start_date': NOW - 68 * DAY},
        {'trial_start': None},
        {'start_date': None},
    ],
)
def test_trial_added_to_a_subscription_that_already_ran_shows_nothing(overrides):
    assert billing_recovery.payment_issue_from_stripe('uid-1', _trial_ended(**overrides), _retrying_invoice()) is None


@pytest.mark.parametrize(
    'zone, utc_hour, expected',
    [
        ('UTC', 12, 12),
        ('America/Los_Angeles', 12, 4),
        ('Asia/Tokyo', 12, 21),
        ('Not/AZone', 12, None),
        ('', 12, None),
        (None, 12, None),
    ],
)
def test_local_hour_reads_the_stored_zone(zone, utc_hour, expected):
    now = datetime(2026, 12, 8, utc_hour, 30, tzinfo=timezone.utc)

    assert payment_recovery_push.local_hour(zone, now) == expected


@pytest.mark.parametrize('zone', ['America', 'Europe/', 'x' * 5000, '../etc/passwd'])
def test_local_hour_treats_a_malformed_zone_as_unknown(zone):
    assert payment_recovery_push.local_hour(zone) is None


@pytest.mark.parametrize(
    'hour, quiet', [(21, False), (22, True), (23, True), (0, True), (7, True), (8, False), (None, True)]
)
def test_quiet_hours_are_22_to_08_and_an_unknown_zone_is_quiet(hour, quiet):
    assert payment_recovery_push.in_quiet_hours(hour) is quiet


def test_each_kind_has_its_own_switch_and_copy():
    trial = PaymentIssue(status='past_due', plan=PlanType.unlimited_v2, kind='trial_charge_declined')
    renewal = PaymentIssue(status='past_due', plan=PlanType.unlimited_v2)

    assert billing_recovery.push_switched_on(trial, renewal_enabled=True, trial_mode='off') is False
    assert billing_recovery.push_switched_on(trial, renewal_enabled=False, trial_mode='dry_run') is True
    assert billing_recovery.push_switched_on(renewal, renewal_enabled=False, trial_mode='on') is False
    assert billing_recovery.notification_copy(trial) == (
        'Your card was declined',
        'Your Omi plan did not start. Update your card to turn it on.',
    )
    assert billing_recovery.notification_copy(renewal)[0] == 'Payment declined'


@pytest.mark.parametrize('status', ['past_due', 'unpaid'])
@pytest.mark.parametrize('invoice', [_invoice(), _invoice(next_payment_attempt=None)])
def test_trial_decline_stays_payable_after_stripe_stops_retrying(status, invoice):
    issue = billing_recovery.payment_issue_from_stripe('uid-1', _trial_ended(status=status), invoice)

    assert issue is not None
    assert issue.status == status
    assert issue.kind == 'trial_charge_declined'
    assert issue.monthly_switch is None


@pytest.mark.parametrize(
    'overrides',
    [
        {'cancel_at_period_end': True},
        {'cancel_at': NOW + DAY},
        {'status': 'canceled'},
        {'status': 'incomplete_expired'},
        {'status': 'active'},
        {'collection_method': 'send_invoice'},
        {'metadata': {'uid': 'someone-else'}},
        # A prepaid no-card plan always ends on its own cancel_at.
        {'metadata': {'uid': 'uid-1', 'prepaid_code_redemption': '1'}, 'cancel_at': NOW + 300 * DAY},
    ],
)
def test_trial_decline_never_shows_after_cancel_give_up_or_payment(overrides):
    assert billing_recovery.payment_issue_from_stripe('uid-1', _trial_ended(**overrides), _retrying_invoice()) is None


@pytest.mark.parametrize(
    'invoice',
    [
        {'status': 'paid', 'amount_remaining': 0},
        {'status': 'void'},
        {'status': 'uncollectible'},
        # A 100% coupon leaves nothing to charge.
        {'amount_remaining': 0},
        {'billing_reason': 'subscription_create'},
    ],
)
def test_trial_decline_needs_an_open_invoice_with_money_due(invoice):
    assert billing_recovery.payment_issue_from_stripe('uid-1', _trial_ended(), _retrying_invoice(**invoice)) is None


def test_failed_renewal_after_a_converted_trial_is_a_renewal():
    renewed = _stripe_sub(trial_end=NOW - 40 * DAY, current_period_start=NOW - DAY)

    issue = billing_recovery.payment_issue_from_stripe('uid-1', renewed, _invoice())
    assert issue is not None and issue.kind == 'renewal_declined'


def test_subscription_without_a_trial_is_a_renewal():
    issue = billing_recovery.payment_issue_from_stripe('uid-1', _stripe_sub(trial_end=None), _retrying_invoice())

    assert issue is not None and issue.kind == 'renewal_declined'


def test_trial_check_reads_the_item_period_when_the_subscription_has_none():
    sub = _trial_ended(current_period_start=None)
    sub['items']['data'][0]['current_period_start'] = NOW - DAY

    issue = billing_recovery.payment_issue_from_stripe('uid-1', sub, _retrying_invoice())
    assert issue is not None and issue.kind == 'trial_charge_declined'


@pytest.mark.parametrize(
    'invoice',
    [
        None,
        {'status': 'paid', 'attempted': True, 'amount_remaining': 0},
        {'status': 'draft', 'attempted': False, 'amount_remaining': 2999},
        {'status': 'open', 'attempted': False, 'amount_remaining': 2999},
        {'status': 'open', 'attempted': True, 'amount_remaining': 0},
        {'status': 'void', 'attempted': True, 'amount_remaining': 2999},
        {'status': 'uncollectible', 'attempted': True, 'amount_remaining': 2999},
    ],
)
def test_without_an_open_attempted_invoice_there_is_nothing_to_pay(invoice):
    assert billing_recovery.payment_issue_from_stripe('uid-1', _stripe_sub(), invoice) is None


def _recovery_issue(subscription=None, previous=None, invoice=None, uid='uid-1'):
    invoice = _invoice() if invoice is None else invoice
    issue = billing_recovery.payment_recovery_issue(
        uid,
        subscription or _stripe_sub(),
        {'status': 'active'} if previous is None else previous,
        invoice,
    )
    return issue if issue and billing_recovery.can_notify(issue, invoice) else None


def _recovery_eligible(**kwargs):
    issue = _recovery_issue(**kwargs)
    return issue is not None and issue.kind == 'renewal_declined'


@pytest.mark.parametrize('status', ['past_due', 'unpaid'])
def test_first_transition_to_either_recoverable_status_is_notification_eligible(status):
    assert _recovery_eligible(subscription=_stripe_sub(status=status)) is True


@pytest.mark.parametrize('previous', [{}, {'status': 'past_due'}, {'status': 'unpaid'}])
def test_missing_or_already_recoverable_previous_status_fails_closed(previous):
    assert _recovery_eligible(previous=previous) is False


@pytest.mark.parametrize(
    'invoice',
    [
        {'status': 'paid'},
        {'attempted': False},
        {'amount_remaining': 0},
        {'billing_reason': 'subscription_update'},
        None,
    ],
)
def test_notification_requires_open_attempted_cycle_invoice_with_remaining_amount(invoice):
    candidate = _invoice() if invoice is not None else {}
    candidate.update(invoice or {})
    assert _recovery_eligible(invoice=candidate) is False


@pytest.mark.parametrize(
    'overrides',
    [
        {'cancel_at_period_end': True},
        {'cancel_at': NOW + DAY},
        {'collection_method': 'send_invoice'},
        {'metadata': {'uid': 'uid-1', 'app_id': 'creator-app'}},
    ],
)
def test_canceled_emailed_and_marketplace_subscriptions_do_not_notify(overrides):
    assert _recovery_eligible(subscription=_stripe_sub(**overrides)) is False


def test_first_trial_charge_is_its_own_notification_kind_and_missing_uid_does_not_notify():
    assert _recovery_eligible(subscription=_trial_ended(), invoice=_retrying_invoice()) is False
    issue = _recovery_issue(subscription=_trial_ended(), previous={'status': 'trialing'}, invoice=_retrying_invoice())
    assert issue is not None and issue.kind == 'trial_charge_declined'
    assert (
        _recovery_issue(subscription=_trial_ended(), previous={'status': 'past_due'}, invoice=_retrying_invoice())
        is None
    )
    assert _recovery_issue(uid='') is None


def test_trial_decline_push_sees_the_invoice_before_stripe_dates_the_retry():
    # Real order (Dec 9-10 2026 prod): customer.subscription.updated active->past_due arrives with
    # the invoice at attempt 1 and no retry date; invoice.updated sets next_payment_attempt 6-13 s later.
    subscription_updated = _trial_ended(latest_invoice='in_1')
    invoice_at_webhook = _invoice(attempt_count=1, collection_method='charge_automatically', next_payment_attempt=None)
    issue = _recovery_issue(subscription=subscription_updated, invoice=invoice_at_webhook)
    assert issue is not None and issue.kind == 'trial_charge_declined'

    invoice_updated = dict(invoice_at_webhook, next_payment_attempt=NOW + 3 * DAY)
    assert _recovery_issue(subscription=subscription_updated, invoice=invoice_updated) == issue


@pytest.mark.parametrize(
    'invoice',
    [
        {'attempt_count': 2, 'collection_method': 'charge_automatically', 'next_payment_attempt': None},
        {'attempt_count': 1, 'collection_method': 'send_invoice', 'next_payment_attempt': None},
        {'attempt_count': 1, 'collection_method': 'charge_automatically', 'status': 'paid'},
        {'next_payment_attempt': None},
    ],
)
def test_trial_decline_push_needs_a_retry_still_coming(invoice):
    assert _recovery_issue(subscription=_trial_ended(), invoice=_invoice(**invoice)) is None


class _Obj:
    def __init__(self, data):
        self._data = data

    def to_dict(self):
        return dict(self._data)


def _stripe(monkeypatch, sub=None, invoice=None, error=None):
    calls = []

    def retrieve_sub(sub_id):
        calls.append(('subscription', sub_id))
        if error:
            raise error
        return _Obj(sub)

    def retrieve_invoice(invoice_id):
        calls.append(('invoice', invoice_id))
        if error:
            raise error
        return _Obj(invoice)

    monkeypatch.setattr(billing_recovery.stripe.Subscription, 'retrieve', retrieve_sub)
    monkeypatch.setattr(billing_recovery.stripe.Invoice, 'retrieve', retrieve_invoice)
    return calls


def test_lookup_reuses_the_subscription_and_reads_only_its_latest_invoice(monkeypatch):
    calls = _stripe(monkeypatch, _stripe_sub(), _invoice())

    issue = billing_recovery.payment_issue_for('uid-1', _stored(), _stripe_sub())

    assert issue == PaymentIssue(status='past_due', plan=PlanType.unlimited_v2)
    assert calls == [('invoice', 'in_1')]


def test_trial_decline_lookup_reads_only_the_invoice_and_offers_no_monthly_switch(monkeypatch):
    calls = _stripe(monkeypatch, _trial_ended(), _retrying_invoice())
    offers = []
    monkeypatch.setattr(billing_recovery.monthly_switch, 'offer', lambda *args: offers.append(args))

    issue = billing_recovery.payment_issue_for('uid-1', _stored(), _trial_ended())

    assert issue == PaymentIssue(status='past_due', plan=PlanType.unlimited_v2, kind='trial_charge_declined')
    assert issue.monthly_switch is None
    assert calls == [('invoice', 'in_1')]
    assert offers == []


def test_active_subscription_never_reads_an_invoice(monkeypatch):
    calls = _stripe(monkeypatch, _stripe_sub(status='active'), _invoice())

    assert billing_recovery.payment_issue_for('uid-1', _stored(), _stripe_sub(status='active')) is None
    assert calls == []


@pytest.mark.parametrize(
    'stored',
    [
        None,
        _stored(plan=PlanType.unlimited_v2),
        _stored(stripe_subscription_id=None),
        _stored(stripe_subscription_id='pi_org_grant'),
    ],
)
def test_paid_free_and_org_grants_cost_no_stripe_call(monkeypatch, stored):
    calls = _stripe(monkeypatch, _stripe_sub(), _invoice())

    assert billing_recovery.payment_issue_for('uid-1', stored, _stripe_sub()) is None
    assert calls == []


def test_unknown_stored_period_still_reads_the_invoice(monkeypatch):
    calls = _stripe(monkeypatch, _stripe_sub(), _invoice())

    assert billing_recovery.payment_issue_for('uid-1', _stored(current_period_end=None), _stripe_sub()) is not None
    assert calls == [('invoice', 'in_1')]


@pytest.mark.parametrize('status', ['past_due', 'unpaid'])
def test_expired_stored_period_still_reports_an_open_failed_renewal(monkeypatch, status):
    calls = _stripe(monkeypatch, _stripe_sub(status=status), _invoice())

    issue = billing_recovery.payment_issue_for(
        'uid-1', _stored(current_period_end=NOW - DAY), _stripe_sub(status=status)
    )

    assert issue == PaymentIssue(status=status, plan=PlanType.unlimited_v2)
    assert calls == [('invoice', 'in_1')]


def test_expired_stored_period_does_not_report_a_chosen_cancellation(monkeypatch):
    calls = _stripe(monkeypatch, _stripe_sub(status='canceled'), _invoice())

    assert (
        billing_recovery.payment_issue_for(
            'uid-1', _stored(current_period_end=NOW - DAY), _stripe_sub(status='canceled')
        )
        is None
    )
    assert calls == []


@pytest.mark.parametrize('snapshot', [None, {}, _stripe_sub(id='sub_other')])
def test_missing_or_foreign_reconcile_snapshot_does_not_retry_stripe(monkeypatch, snapshot):
    calls = _stripe(monkeypatch, _stripe_sub(), _invoice())

    assert billing_recovery.payment_issue_for('uid-1', _stored(), snapshot) is None
    assert calls == []


def test_stripe_failure_answers_no_issue_and_records_the_fallback(monkeypatch):
    _stripe(monkeypatch, error=RuntimeError('stripe down'))
    recorded = []
    monkeypatch.setattr(billing_recovery, 'record_fallback', lambda **labels: recorded.append(labels))

    assert billing_recovery.payment_issue_for('uid-1', _stored(), _stripe_sub()) is None
    assert recorded == [
        {
            'component': 'other',
            'from_mode': 'stripe_payment_issue',
            'to_mode': 'none',
            'reason': 'unavailable',
            'outcome': 'degraded',
        }
    ]


def _response(**fields):
    return UserSubscriptionResponse(
        subscription=Subscription(),
        transcription_seconds_used=0,
        transcription_seconds_limit=0,
        words_transcribed_used=0,
        words_transcribed_limit=0,
        insights_gained_used=0,
        insights_gained_limit=0,
        **fields,
    )


def test_response_omits_payment_issue_when_there_is_none():
    assert 'payment_issue' not in _response().model_dump(mode='json')


def test_response_carries_status_and_plan_wire_ids():
    data = _response(payment_issue=PaymentIssue(status='past_due', plan=PlanType.unlimited_v2)).model_dump(mode='json')

    # A renewal body is exactly what released clients already decode.
    assert data['payment_issue'] == {'status': 'past_due', 'plan': 'unlimited_v2'}


def test_trial_decline_wire_keeps_every_field_a_released_client_requires():
    """Released decoders (1.0.605) require status and plan as strings and ignore unknown keys."""
    data = _response(
        payment_issue=PaymentIssue(status='past_due', plan=PlanType.unlimited_v2, kind='trial_charge_declined')
    ).model_dump(mode='json')

    assert data['payment_issue'] == {'status': 'past_due', 'plan': 'unlimited_v2', 'kind': 'trial_charge_declined'}
    assert 'monthly_switch' not in data['payment_issue']

"""The automatic move to monthly after a yearly charge keeps failing (utils/auto_monthly.py).

Who is in the test and in which arm, when the notice is due, and the one charge: paid, declined,
never after a hard decline, never past the attempt budget, never twice, and what happens when Stripe's
answer is unclear.
"""

from __future__ import annotations

import os

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import json  # noqa: E402

import pytest  # noqa: E402
import stripe  # noqa: E402

import database.auto_monthly as store  # noqa: E402
import database.omi_flags as flag_store  # noqa: E402
import utils.auto_monthly as am  # noqa: E402
import utils.billing_recovery as billing_recovery  # noqa: E402
import utils.monthly_switch as ms  # noqa: E402
from utils import offer_redemption, omi_flags, yearly_switch_price_test  # noqa: E402
from tests.unit.fixtures.auto_monthly_world import (  # noqa: E402
    CARD,
    DAY,
    HOUR,
    MONTHLY_AMOUNT,
    NOW,
    PRO_MONTHLY,
    UID,
    YEARLY_AMOUNT,
    World,
    invoice,
    subscription,
    trial_subscription,
)

SETTINGS = am.Settings(after_attempt=5)
TOKEN = 'lock-token'
NOTICE_AT = NOW - 3 * DAY


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


def _issue(sub, inv):
    return billing_recovery.payment_issue_from_stripe(UID, sub, inv)


def _decide(world, sub=None, inv=None):
    sub = sub or world.sub
    inv = inv or world.invoices['in_yearly']
    return am.decide(UID, sub, inv, _issue(sub, inv), NOW)


# --- the rule's payload -------------------------------------------------------------------------


@pytest.mark.parametrize('after', [2, 5, 11])
def test_payload_names_the_attempt(after):
    assert am.settings(json.dumps({'after_attempt': after})) == am.Settings(after)


def test_payload_may_name_an_earlier_attempt_for_the_notice():
    assert am.settings('{"after_attempt": 5}').notice_attempt == 4
    early = am.settings('{"after_attempt": 5, "notice_after_attempt": 3}')
    assert (early.after_attempt, early.notice_attempt) == (5, 3)


@pytest.mark.parametrize(
    'payload',
    [None, '', 'not json', '[]', '{}', '{"after_attempt": 1}', '{"after_attempt": 12}', '{"after_attempt": "5"}']
    + ['{"after_attempt": 5.0}', '{"after_attempt": true}', '{"after_attempt": null}']
    + ['{"after_attempt": 5, "notice_after_attempt": 5}', '{"after_attempt": 5, "notice_after_attempt": 0}']
    + ['{"after_attempt": 5, "notice_after_attempt": "3"}'],
)
def test_a_payload_without_a_usable_attempt_enrolls_nobody(payload):
    assert am.settings(payload) is None


# --- arm ----------------------------------------------------------------------------------------


def test_arms_split_in_half_and_never_move():
    arms = [am.arm_for(f'user-{n}') for n in range(4000)]
    share = arms.count(am.AUTO_MONTHLY) / len(arms)
    assert 0.47 < share < 0.53
    assert set(arms) == {am.CONTROL, am.AUTO_MONTHLY}
    assert arms == [am.arm_for(f'user-{n}') for n in range(4000)]


def test_no_rule_reads_nothing_and_stores_nothing(monkeypatch):
    world = World(monkeypatch, arm=None)
    world.rule = None
    assert _decide(world) == am.Decision()
    world.rule = omi_flags.Resolved(False)
    assert _decide(world) == am.Decision()
    assert world.paywall_reads == 0 and world.stored_arms == [] and world.redis.dbsize() == 0


def test_a_rule_without_the_attempt_enrolls_nobody(monkeypatch):
    world = World(monkeypatch, after_attempt='soon', arm=None)
    decision = _decide(world)
    assert (decision.arm, decision.reason) == (None, 'payload_invalid')
    assert world.stored_arms == []


def test_the_arm_is_stored_once_with_the_first_eligible_decline(monkeypatch):
    world = World(monkeypatch, arm=None)
    first = _decide(world)
    assert first.arm == am.arm_for(UID) and first.settings == SETTINGS
    assert [list(entry) for entry in world.stored_arms] == [[am.STORED_FIELD]]
    stored = world.stored_arms[0][am.STORED_FIELD]
    assert stored['arm'] == first.arm and stored['invoice'] == 'in_yearly'
    assert _decide(world).arm == first.arm
    assert len(world.stored_arms) == 1


@pytest.mark.parametrize('arm', [am.CONTROL, am.AUTO_MONTHLY])
def test_the_stored_arm_wins_over_the_hash(monkeypatch, arm):
    world = World(monkeypatch, arm=arm)
    assert _decide(world).arm == arm
    assert world.stored_arms == []


def test_a_declined_first_charge_after_a_trial_is_in_the_test(world):
    sub = trial_subscription()
    assert _issue(sub, invoice()).kind == 'trial_charge_declined'
    assert _decide(world, sub=sub).arm == am.AUTO_MONTHLY


@pytest.mark.parametrize(
    'sub_over, invoice_over, reason',
    [
        ({'status': 'unpaid'}, {}, 'status'),
        ({'status': 'active'}, {}, 'no_payment_issue'),
        ({'cancel_at_period_end': True}, {}, 'no_payment_issue'),
        ({'cancel_at': NOW + DAY}, {}, 'no_payment_issue'),
        ({'schedule': 'sub_sched_1'}, {}, 'scheduled_change'),
        ({'discount': {'coupon': {'id': 'c1'}}}, {}, 'discounted'),
        ({}, {'total_discount_amounts': [{'amount': 500}]}, 'discounted'),
        ({'collection_method': 'send_invoice'}, {}, 'no_payment_issue'),
        ({'currency': 'jpy'}, {}, 'currency'),
        ({}, {'status': 'paid'}, 'no_payment_issue'),
        ({}, {'attempted': False}, 'no_payment_issue'),
        ({}, {'billing_reason': 'subscription_update'}, 'no_payment_issue'),
        ({'latest_invoice': 'in_other'}, {}, 'not_latest_invoice'),
    ],
)
def test_everything_but_a_plain_declined_usd_yearly_charge_is_outside(monkeypatch, sub_over, invoice_over, reason):
    world = World(monkeypatch, arm=None)
    decision = _decide(world, sub=subscription(**sub_over), inv=invoice(**invoice_over))
    assert (decision.arm, decision.reason) == (None, reason)
    assert world.stored_arms == []  # eligibility comes before the arm: both arms hold the same accounts


def test_a_monthly_or_desktop_plan_is_outside(monkeypatch):
    world = World(monkeypatch, arm=None)
    sub = subscription()
    sub['items']['data'][0]['price']['id'] = PRO_MONTHLY
    assert _decide(world, sub=sub).reason == 'not_offered'


# --- one pricing test per account ---------------------------------------------------------------


@pytest.mark.parametrize(
    'paywall_tests, metadata, out',
    [
        ({'trial_terms': {'arm': 'yearly_only'}}, {}, True),
        ({'trial_terms': {'arm': 'control'}}, {}, False),
        ({}, {yearly_switch_price_test.ARM_METADATA_KEY: 'price_b'}, True),
        ({}, {yearly_switch_price_test.ARM_METADATA_KEY: yearly_switch_price_test.CONTROL}, False),
        ({}, {offer_redemption.CANCEL_APPLIED: '1'}, True),
        ({}, {}, False),
    ],
)
def test_an_account_that_took_part_in_another_pricing_test_is_outside(monkeypatch, paywall_tests, metadata, out):
    world = World(monkeypatch, arm=None)
    world.paywall_tests.update(paywall_tests)
    decision = _decide(world, sub=subscription(metadata={'uid': UID, **metadata}))
    assert (decision.reason == 'other_experiment') is out
    assert (decision.arm is None) is out
    if out:
        assert world.stored_arms == []


def test_another_tests_rollout_alone_shuts_nobody_out(monkeypatch):
    # cancel-flow-offer enrolls everyone; only an offer actually taken counts.
    world = World(monkeypatch, arm=None)
    assert _decide(world).arm is not None
    assert set(world.resolved_keys) == {am.KEY}


# --- declines -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    'code, decline_code, expected',
    [
        ('card_declined', 'insufficient_funds', am.FUNDS),
        ('card_declined', 'card_velocity_exceeded', am.LIMIT),
        ('card_declined', 'withdrawal_count_limit_exceeded', am.LIMIT),
        ('card_declined', 'do_not_honor', am.BANK),
        ('card_declined', 'generic_decline', am.BANK),
        ('card_declined', 'try_again_later', am.BANK),
        ('card_declined', 'lost_card', am.HARD),
        ('card_declined', 'stolen_card', am.HARD),
        ('card_declined', 'pickup_card', am.HARD),
        ('card_declined', 'expired_card', am.HARD),
        ('card_declined', 'incorrect_number', am.HARD),
        ('card_declined', 'incorrect_cvc', am.HARD),
        ('card_declined', 'invalid_account', am.HARD),
        ('card_declined', 'transaction_not_allowed', am.HARD),
        ('card_declined', 'previously_declined_do_not_retry', am.HARD),
        ('card_declined', 'fraudulent', am.HARD),
        ('card_declined', 'authentication_required', am.HARD),
        ('card_declined', None, am.HARD),
        ('card_declined', 'a_code_added_later', am.HARD),
        ('expired_card', None, am.HARD),
        ('incorrect_cvc', None, am.HARD),
        ('authentication_required', None, am.HARD),
        (None, None, am.HARD),
    ],
)
def test_only_money_limit_and_soft_bank_declines_are_soft(code, decline_code, expected):
    assert am.decline_class(code, decline_code) == expected
    assert (expected in am.SOFT) is (expected != am.HARD)


def test_the_latest_decline_is_read_from_the_invoices_payment(world):
    assert am.latest_decline(invoice()) == am.FUNDS
    assert am.latest_decline(invoice(error={'code': 'card_declined', 'decline_code': 'stolen_card'})) == am.HARD
    assert am.latest_decline(invoice(error=None)) is None
    assert am.latest_decline(invoice(payment_intent='pi_not_expanded')) is None


# --- the notice ---------------------------------------------------------------------------------


@pytest.mark.parametrize('attempts', [1, 2, 3])
def test_no_notice_before_the_attempt_before_the_move(world, attempts):
    assert am.plan_notice(UID, world.sub, invoice(attempts), SETTINGS, now=NOW) == (None, 'too_early')
    assert world.record() == {} and world.calls == []


def test_the_notice_records_what_it_promises(world):
    fields, why = am.plan_notice(UID, world.sub, invoice(4), SETTINGS, now=NOW)
    assert why == 'planned'
    assert fields == {
        'created': str(NOW),
        'price_id': PRO_MONTHLY,
        'monthly_amount': str(MONTHLY_AMOUNT),
        'yearly_amount': str(YEARLY_AMOUNT),
        'currency': 'usd',
        'plan': 'Omi Pro',
        'payment_method': CARD,
        'seen_attempts': '4',
    }
    assert world.record() == fields
    assert am.plan_notice(UID, world.sub, invoice(5), SETTINGS, now=NOW + DAY) == (None, 'already_planned')
    assert world.record() == fields


def test_the_notice_names_the_customers_card_when_the_subscription_has_none(world):
    world.customer['invoice_settings']['default_payment_method'] = 'pm_customer_default'
    fields, _ = am.plan_notice(UID, subscription(default_payment_method=None), invoice(4), SETTINGS, now=NOW)
    assert fields['payment_method'] == 'pm_customer_default'


@pytest.mark.parametrize(
    'error, why',
    [
        ({'code': 'card_declined', 'decline_code': 'lost_card'}, 'hard_decline'),
        ({'code': 'expired_card'}, 'hard_decline'),
        (None, 'decline_unknown'),
    ],
)
def test_no_notice_after_a_hard_or_unknown_decline(world, error, why):
    assert am.plan_notice(UID, world.sub, invoice(4, error=error), SETTINGS, now=NOW) == (None, why)
    assert world.record() == {}


def test_an_earlier_notice_attempt_from_the_rule_is_used(world):
    early = am.Settings(after_attempt=5, notice_after=3)
    assert am.plan_notice(UID, world.sub, invoice(2), early, now=NOW) == (None, 'too_early')
    assert am.plan_notice(UID, world.sub, invoice(3), early, now=NOW)[1] == 'planned'


def test_no_notice_once_stripe_plans_no_further_attempt(world):
    last = invoice(4, next_payment_attempt=None)
    assert am.plan_notice(UID, world.sub, last, SETTINGS, now=NOW) == (None, 'no_retry_scheduled')
    assert world.record() == {}


def test_no_notice_when_the_move_could_not_fit_the_attempt_budget(world):
    assert am.plan_notice(UID, world.sub, invoice(12), SETTINGS, now=NOW) == (None, 'attempt_budget')


def test_no_notice_without_a_plain_monthly_price(world):
    world.monthly_price['active'] = False
    assert am.plan_notice(UID, world.sub, invoice(4), SETTINGS, now=NOW) == (None, 'no_monthly_price')
    assert world.record() == {}


# --- when the charge may run --------------------------------------------------------------------


def _record(**over):
    record = {
        'price_id': PRO_MONTHLY,
        'monthly_amount': str(MONTHLY_AMOUNT),
        'yearly_amount': str(YEARLY_AMOUNT),
        'currency': 'usd',
        'payment_method': CARD,
        'notice_at': str(NOTICE_AT),
        'not_before': str(NOTICE_AT + 2 * DAY),
    }
    record.update(over)
    return {name: value for name, value in record.items() if value is not None}


@pytest.mark.parametrize(
    'record, inv, card, now, reason',
    [
        ({}, invoice(5), CARD, NOW, 'no_notice'),
        (_record(notice_at=None), invoice(5), CARD, NOW, 'no_notice'),
        (_record(not_before=None), invoice(5), CARD, NOW, 'no_notice'),
        (_record(cancelled='hard_decline'), invoice(5), CARD, NOW, 'cancelled'),
        (_record(started=str(NOW - HOUR)), invoice(5), CARD, NOW, 'already_attempted'),
        (_record(), invoice(5, metadata={am.ATTEMPT_KEY: '1'}), CARD, NOW, 'already_attempted'),
        (_record(), invoice(5), CARD, NOTICE_AT + 2 * DAY - 1, 'notice_too_recent'),
        (_record(not_before=str(NOTICE_AT + DAY)), invoice(5), CARD, NOTICE_AT + DAY + HOUR, 'notice_too_recent'),
        (_record(), invoice(4), CARD, NOW, 'too_early'),
        (_record(), invoice(12), CARD, NOW, 'attempt_budget'),
        (
            _record(),
            invoice(5, error={'code': 'card_declined', 'decline_code': 'stolen_card'}),
            CARD,
            NOW,
            'hard_decline',
        ),
        (_record(), invoice(5, error={'code': 'authentication_required'}), CARD, NOW, 'hard_decline'),
        (_record(), invoice(5, error=None), CARD, NOW, 'decline_unknown'),
        (_record(), invoice(5), 'pm_new_card', NOW, 'card_changed'),
        (_record(), invoice(5), None, NOW, 'card_changed'),
        (_record(), invoice(5, auto_advance=False), CARD, NOW, 'collection_paused'),
        (_record(), invoice(5, next_payment_attempt=None), CARD, NOW, 'retry_too_close'),
        (_record(), invoice(5, next_payment_attempt=NOW + 6 * HOUR - 1), CARD, NOW, 'retry_too_close'),
        (_record(), invoice(5, next_payment_attempt=NOW + 6 * HOUR), CARD, NOW, None),
        (_record(), invoice(5), CARD, NOW, None),
        (_record(), invoice(11), CARD, NOW, None),
    ],
)
def test_the_charge_waits_for_notice_attempt_soft_decline_and_the_same_card(record, inv, card, now, reason):
    assert am.move_refusal(inv, record, SETTINGS, card, now=now) == reason


# --- the charge ---------------------------------------------------------------------------------


def _ready(world, attempts=5):
    """A notice accepted three days ago; Stripe's attempt ``attempts`` just failed softly."""
    world.accepted_notice(NOTICE_AT)
    world.calls.clear()
    return world.fail_attempt(attempts)


def _move(world, inv=None):
    return am.move(
        UID, world.sub, inv or world.invoices['in_yearly'], world.record(), SETTINGS, lock_token=TOKEN, now=NOW
    )


def test_paid_charges_monthly_then_voids_the_yearly_invoice(world):
    inv = _ready(world)
    outcome = _move(world, inv)

    assert (outcome.status, outcome.amount) == (am.PAID, MONTHLY_AMOUNT)
    assert [call[0] for call in world.calls] == [
        'read_price',
        'preview',
        'pause',
        'charge_monthly',
        'read_invoice',  # the yearly invoice, read again before it is voided
        'void',
    ]
    pause, charge, void = world.calls[2], world.calls[3][1], world.calls[5]
    assert pause == ('pause', 'in_yearly', {am.ATTEMPT_KEY: str(NOW)})
    assert charge == {
        'items': [{'id': 'si_1', 'price': PRO_MONTHLY}],
        'proration_behavior': 'none',
        'billing_cycle_anchor': 'now',
        'payment_behavior': 'error_if_incomplete',
        'metadata': {
            'uid': UID,
            'sub_type': 'unlimited_v2',
            ms.SUPERSEDED_INVOICE_KEY: 'in_yearly',
            am.AUTO_KEY: '1',
        },
        'idempotency_key': 'omi-auto-monthly-sub_1-in_yearly',
    }
    assert void == ('void', 'in_yearly', 'omi-monthly-switch-void-in_yearly')
    assert world.invoices['in_yearly']['status'] == 'void'
    assert world.sub['status'] == 'active' and world.sub['items']['data'][0]['price']['id'] == PRO_MONTHLY

    record = world.record()
    assert record['started'] == str(NOW) and record['outcome'] == am.PAID
    assert store.unfinished_attempts(NOW + DAY) == []
    assert store.moved(UID) == {
        'amount': str(MONTHLY_AMOUNT),
        'currency': 'usd',
        'at': str(NOW),
        'invoice': 'in_yearly',
    }
    assert store.moved_charges(10) == ['in_monthly']


@pytest.mark.parametrize(
    'decline, klass', [('insufficient_funds', am.FUNDS), ('do_not_honor', am.BANK), ('lost_card', am.HARD)]
)
def test_a_declined_monthly_charge_restores_collection_and_changes_nothing_else(world, decline, klass):
    inv = _ready(world)
    before = dict(world.sub)
    world.decline = decline

    outcome = _move(world, inv)

    assert (outcome.status, outcome.reason) == (am.DECLINED, klass)
    assert world.writes() == ['pause', 'charge_monthly', 'resume']
    assert world.invoices['in_yearly']['auto_advance'] is True
    assert world.invoices['in_yearly']['status'] == 'open'
    assert world.sub == before
    assert store.moved(UID) == {} and store.moved_charges(10) == []
    assert world.record()['outcome'] == f'declined:{klass}'


def test_one_automatic_attempt_per_invoice(world):
    inv = _ready(world)
    world.decline = 'insufficient_funds'
    _move(world, inv)
    world.calls.clear()
    world.decline = None

    # Stripe's next failed attempt, and a lost Redis record: the invoice itself still says so.
    for record in (world.record(), {k: v for k, v in world.record().items() if k not in ('started', 'outcome')}):
        outcome = am.move(UID, world.sub, world.fail_attempt(6), record, SETTINGS, lock_token=TOKEN, now=NOW + 3 * DAY)
        assert (outcome.status, outcome.reason) == (am.SKIPPED, 'already_attempted')
    assert world.writes() == []


def test_two_runs_at_once_charge_once(world):
    inv = _ready(world)
    record = world.record()
    first = am.move(UID, world.sub, inv, record, SETTINGS, lock_token=TOKEN, now=NOW)
    # The second run read the same state before the first one finished.
    second = am.move(UID, subscription(), inv, record, SETTINGS, lock_token=TOKEN, now=NOW)
    assert first.status == am.PAID
    assert (second.status, second.reason) == (am.SKIPPED, 'already_attempted')
    assert world.writes().count('charge_monthly') == 1


@pytest.mark.parametrize(
    'error',
    [
        {'code': 'card_declined', 'decline_code': 'stolen_card'},
        {'code': 'expired_card'},
        {'code': 'authentication_required'},
    ],
)
def test_never_after_a_hard_decline(world, error):
    world.accepted_notice(NOTICE_AT)
    world.calls.clear()
    outcome = _move(world, world.fail_attempt(5, error=error))
    assert (outcome.status, outcome.reason) == (am.SKIPPED, 'hard_decline')
    assert world.writes() == [] and 'started' not in world.record()


def test_never_past_twelve_attempts_on_one_invoice(world):
    world.accepted_notice(NOTICE_AT)
    world.calls.clear()
    assert _move(world, world.fail_attempt(11)).status == am.PAID  # Stripe's 11 plus this one

    other = World(world.monkeypatch)
    other.accepted_notice(NOTICE_AT)
    other.calls.clear()
    outcome = _move(other, other.fail_attempt(12))
    assert (outcome.status, outcome.reason) == (am.SKIPPED, 'attempt_budget')
    assert other.writes() == []


def test_never_before_the_attempt_the_rule_names(world):
    world.accepted_notice(NOTICE_AT, attempts=3)
    world.calls.clear()
    outcome = am.move(UID, world.sub, world.fail_attempt(4), world.record(), SETTINGS, lock_token=TOKEN, now=NOW)
    assert (outcome.status, outcome.reason) == (am.SKIPPED, 'too_early')
    assert world.writes() == []


def test_never_without_an_accepted_notice(world):
    am.plan_notice(UID, world.sub, world.fail_attempt(4), SETTINGS, now=NOTICE_AT)  # planned, no device took it
    world.calls.clear()
    outcome = _move(world, world.fail_attempt(5))
    assert (outcome.status, outcome.reason) == (am.SKIPPED, 'no_notice')
    assert world.writes() == []


def test_never_when_the_card_changed_since_the_notice(world):
    inv = _ready(world)
    world.sub = subscription(default_payment_method='pm_new_card')
    outcome = _move(world, inv)
    assert (outcome.status, outcome.reason) == (am.SKIPPED, 'card_changed')
    assert world.writes() == []


def test_never_an_amount_the_notice_did_not_name(world):
    inv = _ready(world)
    world.monthly_price['unit_amount'] = 3499
    assert _move(world, inv).reason == 'price_changed'
    world.monthly_price['unit_amount'] = MONTHLY_AMOUNT
    world.preview_amount = 3499  # Stripe would charge something else (tax, a proration)
    assert _move(world, inv).reason == 'preview_changed'
    assert world.writes() == [] and 'started' not in world.record()


def test_an_invoice_paid_while_we_looked_is_left_alone(world):
    inv = _ready(world)
    world.pause_sees = {'status': 'paid'}
    outcome = _move(world, inv)
    assert (outcome.status, outcome.reason) == (am.SKIPPED, 'invoice_closed')
    assert world.writes() == ['pause']  # no charge, nothing to resume on a paid invoice


def test_a_failed_pause_charges_nothing_and_resumes(world):
    inv = _ready(world)
    world.pause_errors = [stripe.error.APIConnectionError('down')]
    outcome = _move(world, inv)
    assert (outcome.status, outcome.reason) == (am.SKIPPED, 'pause_failed')
    assert world.writes() == ['pause', 'resume']
    assert world.invoices['in_yearly']['auto_advance'] is True


def test_an_unclear_answer_that_landed_counts_as_paid(world):
    inv = _ready(world)
    world.modify_error, world.modify_lands = stripe.error.APIConnectionError('timeout'), True
    outcome = _move(world, inv)
    assert outcome.status == am.PAID
    assert world.writes() == ['pause', 'charge_monthly', 'void']
    assert world.invoices['in_yearly']['status'] == 'void'
    assert store.moved_charges(10) == ['in_monthly']


def test_an_answer_that_never_came_is_left_open_and_never_resumed_on_a_guess(world):
    inv = _ready(world)
    world.modify_error = stripe.error.APIConnectionError('timeout')
    outcome = _move(world, inv)
    assert (outcome.status, outcome.reason) == (am.UNCONFIRMED, 'unknown')
    # The request may still be running at Stripe: the yearly invoice stays paused, the attempt open.
    assert world.writes() == ['pause', 'charge_monthly']
    assert world.invoices['in_yearly']['auto_advance'] is False
    assert [a.invoice_id for a in store.unfinished_attempts(NOW + HOUR)] == ['in_yearly']

    world.modify_error = None
    world.calls.clear()
    again = am.move(
        UID, world.sub, world.fail_attempt(6), world.record(), SETTINGS, lock_token=TOKEN, now=NOW + 3 * DAY
    )
    assert (again.status, again.reason) == (am.SKIPPED, 'already_attempted')
    assert world.writes() == []


def test_an_unreadable_outcome_is_not_taken_for_not_landed(world):
    inv = _ready(world)
    # The charge landed at Stripe, its answer was lost, and the read that follows fails too.
    world.modify_error, world.modify_lands = stripe.error.APIConnectionError('timeout'), True
    world.read_error = stripe.error.APIConnectionError('down')
    outcome = _move(world, inv)
    assert (outcome.status, outcome.reason) == (am.UNCONFIRMED, 'unknown')
    assert 'resume' not in world.writes()  # a paid monthly plan with a collectible yearly invoice otherwise
    assert world.invoices['in_yearly']['auto_advance'] is False
    assert 'finished' not in world.record() and store.moved(UID) == {}
    (attempt,) = store.unfinished_attempts(NOW + HOUR)

    with pytest.raises(stripe.error.APIConnectionError):  # still unreadable: still open
        am.reconcile(attempt, NOW + HOUR)
    assert store.unfinished_attempts(NOW + HOUR) == [attempt]

    world.read_error = None
    outcome, updated = am.reconcile(attempt, NOW + HOUR)
    assert outcome == am.PAID and updated['status'] == 'active'
    assert world.invoices['in_yearly']['status'] == 'void'
    assert store.moved_charges(10) == ['in_monthly'] and store.unfinished_attempts(NOW + DAY) == []


def test_a_subscription_left_past_due_is_not_a_paid_move(world):
    inv = _ready(world)
    world.landed_status = 'past_due'  # Stripe answered without an error, but the plan is not active
    outcome = _move(world, inv)
    assert (outcome.status, outcome.reason) == (am.UNCONFIRMED, 'unknown')
    assert world.writes() == ['pause', 'charge_monthly']
    assert store.moved(UID) == {}


def test_a_decline_whose_resume_fails_keeps_the_attempt_open_until_collection_is_back(world):
    inv = _ready(world)
    world.decline = 'insufficient_funds'
    world.pause_errors = [None, stripe.error.APIConnectionError('down')]  # the pause works, the resume fails
    outcome = _move(world, inv)
    assert (outcome.status, outcome.reason) == (am.DECLINED, am.FUNDS)
    assert world.invoices['in_yearly']['auto_advance'] is False
    record = world.record()
    assert record['outcome'] == 'declined:funds' and record['restore_pending'] == '1' and 'finished' not in record
    (attempt,) = store.unfinished_attempts(NOW + HOUR)

    world.pause_errors = [stripe.error.APIConnectionError('down')]
    with pytest.raises(RuntimeError):  # the resume fails again: still open
        am.reconcile(attempt, NOW + HOUR)
    assert store.unfinished_attempts(NOW + HOUR) == [attempt]

    assert am.reconcile(attempt, NOW + 2 * HOUR) == ('declined:funds', None)
    assert world.invoices['in_yearly']['auto_advance'] is True
    assert store.unfinished_attempts(NOW + DAY) == [] and world.record()['outcome'] == 'declined:funds'


def test_a_failed_pause_whose_resume_fails_keeps_the_attempt_open(world):
    inv = _ready(world)
    world.pause_errors = [stripe.error.APIConnectionError('down'), stripe.error.APIConnectionError('down')]
    outcome = _move(world, inv)
    assert (outcome.status, outcome.reason) == (am.SKIPPED, 'pause_failed')
    assert world.writes() == ['pause', 'resume']
    assert [a.invoice_id for a in store.unfinished_attempts(NOW + HOUR)] == ['in_yearly']


def test_a_lock_that_passed_to_another_switch_before_the_charge_charges_nothing(world):
    inv = _ready(world)
    world.redis.set(ms.lock_key(UID), 'a-tap-that-took-over', ex=ms.LOCK_TTL_SECONDS)
    outcome = _move(world, inv)
    assert (outcome.status, outcome.reason) == (am.UNCONFIRMED, 'lock_lost')
    # No charge, and the invoice is left to the switch that owns the lock: reconciliation settles it later.
    assert world.writes() == ['pause']
    assert [a.invoice_id for a in store.unfinished_attempts(NOW + HOUR)] == ['in_yearly']
    assert world.redis.get(ms.lock_key(UID)) == b'a-tap-that-took-over'


def test_the_lock_is_renewed_right_before_the_charge(world):
    inv = _ready(world)
    world.redis.set(ms.lock_key(UID), TOKEN, ex=3)  # almost expired after slow reads
    assert _move(world, inv).status == am.PAID
    assert world.redis.ttl(ms.lock_key(UID)) > ms.LOCK_TTL_SECONDS - 5


def test_a_failed_void_still_counts_as_paid_and_is_left_to_the_webhook(world):
    inv = _ready(world)
    world.void_error = stripe.error.APIConnectionError('down')
    outcome = _move(world, inv)
    assert outcome.status == am.PAID
    assert world.invoices['in_yearly']['status'] == 'open'
    assert world.invoices['in_yearly']['auto_advance'] is False  # paused: Stripe cannot collect it meanwhile
    world.void_error = None
    assert ms.void_superseded(world.sub) is True  # what the invoice.paid webhook runs
    assert world.invoices['in_yearly']['status'] == 'void'


def test_never_while_collection_is_paused_or_stripes_next_attempt_is_near(world):
    world.accepted_notice(NOTICE_AT)
    world.calls.clear()
    inv = world.fail_attempt(5)
    # A one-tap switch in flight (or Stripe itself) holds the invoice paused.
    outcome = _move(world, dict(inv, auto_advance=False))
    assert (outcome.status, outcome.reason) == (am.SKIPPED, 'collection_paused')
    # A late event: Stripe's own next attempt is under six hours away.
    outcome = _move(world, dict(inv, next_payment_attempt=NOW + HOUR))
    assert (outcome.status, outcome.reason) == (am.SKIPPED, 'retry_too_close')
    assert world.writes() == [] and 'started' not in world.record()


# --- an attempt that never finished -------------------------------------------------------------


def _interrupted(world, landed):
    inv = _ready(world)
    assert store.start_attempt(UID, 'sub_1', 'in_yearly', NOW)
    world._modify_invoice('in_yearly', auto_advance=False, metadata={am.ATTEMPT_KEY: str(NOW)})
    if landed:
        marks = {ms.SUPERSEDED_INVOICE_KEY: 'in_yearly'}
        world._land({'metadata': marks if landed == 'tap' else {**marks, am.AUTO_KEY: '1'}})
    world.calls.clear()
    (attempt,) = store.unfinished_attempts(NOW + HOUR)
    return attempt


def test_an_interrupted_attempt_that_landed_is_voided_and_recorded(world):
    attempt = _interrupted(world, landed=True)
    outcome, updated = am.reconcile(attempt, NOW + HOUR)
    assert outcome == am.PAID and updated['items']['data'][0]['price']['id'] == PRO_MONTHLY
    assert world.writes() == ['void']
    assert store.moved(UID)['amount'] == str(MONTHLY_AMOUNT)
    assert store.moved_charges(10) == ['in_monthly']  # counted by the safety stop like any other move
    assert store.unfinished_attempts(NOW + DAY) == []


def test_an_interrupted_attempt_that_did_not_land_resumes_collection(world):
    attempt = _interrupted(world, landed=False)
    assert am.reconcile(attempt, NOW + HOUR) == (am.INTERRUPTED, None)
    assert world.writes() == ['resume']
    assert world.invoices['in_yearly']['auto_advance'] is True
    assert store.unfinished_attempts(NOW + DAY) == []
    assert store.moved(UID) == {}


def test_an_open_attempt_whose_subscription_a_tap_moved_is_closed_without_counting_it(world):
    attempt = _interrupted(world, landed='tap')
    assert am.reconcile(attempt, NOW + HOUR) == (am.TAPPED, None)
    assert world.writes() == []  # the one-tap switch owns the void
    assert store.moved(UID) == {} and store.moved_charges(10) == []
    assert store.unfinished_attempts(NOW + DAY) == []


# --- safety stop --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    'paid, incidents, tripped',
    [(0, 0, False), (1, 1, False), (30, 1, False), (2, 2, True), (66, 2, True), (67, 2, False), (100, 3, False)]
    + [(100, 4, True), (200, 6, False), (200, 7, True)],
)
def test_the_stop_needs_two_incidents_and_more_than_three_percent(paid, incidents, tripped):
    assert am.safety_tripped(paid, incidents) is tripped


def _paid_moves(world, total, refunded=0, disputed=0):
    for n in range(total):
        charge = {
            'id': f'ch_{n}',
            'refunded': n < refunded,
            'amount_refunded': 0,
            'disputed': refunded <= n < refunded + disputed,
        }
        world.invoices[f'in_m{n}'] = {'id': f'in_m{n}', 'status': 'paid', 'charge': charge}
        store.record_moved(f'user-{n}', f'sub_{n}', f'in_m{n}', NOW - n)


def test_the_test_goes_on_while_refunds_and_disputes_stay_rare(world):
    _paid_moves(world, 40, refunded=1)
    assert am.safety_refusal(NOW) is None
    assert store.stopped() is None


def test_too_many_refunds_and_disputes_stop_the_test_and_switch_the_rule_off(world, monkeypatch):
    _paid_moves(world, 40, refunded=1, disputed=1)
    written, fallbacks = [], []
    rule_doc = {
        'key': am.KEY,
        'active': True,
        'rollout_percentage': 100,
        'payload': '{"after_attempt": 5}',
        'version': 3,
    }
    monkeypatch.setattr(flag_store, 'flags_client', lambda: 'client')
    monkeypatch.setattr(flag_store, 'read_all', lambda client: (7, {am.KEY: rule_doc}))
    monkeypatch.setattr(
        flag_store, 'write_rule', lambda client, key, rule, **kwargs: written.append((key, rule, kwargs))
    )
    monkeypatch.setattr(am, 'record_fallback', lambda **kwargs: fallbacks.append(kwargs))

    assert am.safety_refusal(NOW) == 'stopped'

    assert store.stopped() == f'{NOW}|refunds_disputes 2/40'
    ((key, rule, kwargs),) = written
    assert key == am.KEY
    assert rule == {'active': False, 'rollout_percentage': 100, 'payload': '{"after_attempt": 5}'}
    assert kwargs['actor'] == 'auto-monthly-safety-stop' and kwargs['expected'] == rule_doc
    assert [f['failure_subtype'] for f in fallbacks] == ['safety_stop']
    # From here on nobody is enrolled, whatever the rule says.
    decision = _decide(world)
    assert (decision.arm, decision.reason) == (None, 'stopped')
    assert am.safety_refusal(NOW) == 'stopped'
    assert len(written) == 1


def test_a_count_that_passed_is_trusted_for_an_hour(world):
    _paid_moves(world, 40, refunded=1)
    assert am.safety_refusal(NOW) is None
    world.calls.clear()
    assert am.safety_refusal(NOW + 60) is None
    assert world.calls == []  # no second read of 40 invoices
    assert 0 < world.redis.ttl('auto_monthly:safety_ok') <= am.SAFETY_CACHE_SECONDS
    world.redis.delete('auto_monthly:safety_ok')  # the hour is over
    _paid_moves(world, 40, refunded=2)
    assert am.safety_refusal(NOW + 2 * HOUR) == 'stopped'


def test_the_safety_check_fails_closed_and_caches_nothing(world, monkeypatch):
    _paid_moves(world, 5)

    def down(*_a, **_k):
        raise stripe.error.APIConnectionError('down')

    monkeypatch.setattr(stripe.Invoice, 'retrieve', down)
    with pytest.raises(stripe.error.APIConnectionError):
        am.safety_refusal(NOW)
    assert store.safety_passed() is False and store.stopped() is None


def test_the_stop_holds_even_when_the_rule_cannot_be_written(world, monkeypatch):
    _paid_moves(world, 10, refunded=2)

    def unavailable():
        raise RuntimeError('store down')

    monkeypatch.setattr(flag_store, 'flags_client', unavailable)
    assert am.safety_refusal(NOW) == 'stopped'
    assert store.stopped() is not None


def test_a_refund_counted_by_amount_and_an_unexpanded_charge(world):
    world.invoices['in_a'] = {'id': 'in_a', 'charge': {'id': 'ch_a', 'refunded': False, 'amount_refunded': 500}}
    world.invoices['in_b'] = {'id': 'in_b', 'charge': 'ch_b'}
    world.invoices['in_c'] = {'id': 'in_c', 'charge': None}
    assert am.safety_counts(['in_a', 'in_b', 'in_c']) == (3, 1)


# --- the Home row -------------------------------------------------------------------------------


def _row(world, sub=None):
    sub = sub or world.sub
    inv = world.invoices['in_yearly']
    return am.row_state(UID, sub, inv, _issue(sub, inv))


def test_row_outside_the_test_carries_nothing(monkeypatch):
    world = World(monkeypatch, arm=None)
    world.rule = None
    assert _row(world) is None
    assert world.redis.dbsize() == 0


def test_row_in_control_names_the_arm_only(monkeypatch):
    world = World(monkeypatch, arm=am.CONTROL)
    assert _row(world).model_dump() == {'arm': 'control'}
    assert world.redis.dbsize() == 0


def test_row_announces_the_move_only_after_an_accepted_notice(world):
    assert _row(world).model_dump() == {'arm': 'auto_monthly'}
    am.plan_notice(UID, world.sub, world.fail_attempt(4), SETTINGS, now=NOTICE_AT)
    assert _row(world).model_dump() == {'arm': 'auto_monthly'}
    store.accept_notice(UID, 'in_yearly', NOTICE_AT, 1, NOTICE_AT + 2 * DAY)
    assert _row(world).model_dump() == {
        'arm': 'auto_monthly',
        'move_not_before': NOTICE_AT + 2 * DAY,
        'monthly_amount': MONTHLY_AMOUNT,
        'yearly_amount': YEARLY_AMOUNT,
        'currency': 'usd',
    }


@pytest.mark.parametrize('change', ['cancelled', 'started', 'card'])
def test_row_stops_announcing_a_move_that_will_not_happen(world, change):
    world.accepted_notice(NOTICE_AT)
    sub = world.sub
    if change == 'cancelled':
        store.note(UID, 'in_yearly', cancelled='hard_decline')
    elif change == 'started':
        store.start_attempt(UID, 'sub_1', 'in_yearly', NOW)
    else:
        sub = subscription(default_payment_method='pm_new_card')
    assert _row(world, sub).model_dump() == {'arm': 'auto_monthly'}


def test_row_never_raises(world, monkeypatch):
    world.accepted_notice(NOTICE_AT)

    def down(*_a, **_k):
        raise ConnectionError('redis down')

    monkeypatch.setattr(store, 'record', down)
    assert _row(world) is None


def test_the_confirmation_is_served_to_a_moved_account_whatever_the_rule_says_now(world):
    assert am.monthly_move(UID) is None
    _move(world, _ready(world))
    served = {'amount': MONTHLY_AMOUNT, 'currency': 'usd', 'moved_at': NOW}
    assert am.monthly_move(UID).model_dump() == served
    world.rule_active = False  # a kill switch, or the safety stop
    assert am.monthly_move(UID).model_dump() == served
    world.rule = omi_flags.Resolved(False)  # 0%: the rule enrolls nobody any more
    assert am.monthly_move(UID).model_dump() == served
    world.rule = None  # the rule document is gone: nothing is read at all
    world.monkeypatch.setattr(store, 'moved', lambda uid: pytest.fail('read without a rule'))
    assert am.monthly_move(UID) is None


def test_only_automatic_moves_are_in_the_safety_stops_base(world):
    assert not hasattr(am, 'record_tap_move')  # a one-tap switch is in neither number
    _move(world, _ready(world))
    assert store.moved_charges(10) == ['in_monthly']


def test_a_landed_move_is_recognised_on_a_service_without_the_plan_prices(world, monkeypatch):
    # Only the API service carries the plans' price ids. Anywhere else the attempt's own recorded
    # monthly price says whether the move landed: a landed charge is never closed as interrupted.
    from models.users import PlanType

    attempt = _interrupted(world, landed=True)
    monkeypatch.setattr(
        ms,
        '_plan_definitions',
        lambda: [{'plan_type': PlanType.unlimited_v2, 'monthly_price_id': None, 'annual_price_id': None}],
    )

    outcome, updated = am.reconcile(attempt, NOW + HOUR)

    assert outcome == am.PAID and updated is not None
    assert 'resume' not in world.writes()
    assert store.unfinished_attempts(NOW + DAY) == []


@pytest.mark.parametrize('arm', am.ARMS)
def test_server_assignment_is_distinct_from_a_home_impression(monkeypatch, arm):
    world = World(monkeypatch, arm=None)
    monkeypatch.setattr(am, 'arm_for', lambda uid: arm)
    assert _decide(world).arm == _decide(world).arm == arm
    assert len(world.events) == 1
    event = world.events[0]
    assert event == {
        'event': 'Subscription Auto Monthly Assigned',
        'experiment': am.KEY,
        'arm': arm,
        '$insert_id': event['$insert_id'],
    }
    assert UID not in event['$insert_id'] and 'in_yearly' not in event['$insert_id']
    # Concurrent webhook readers may both have observed the arm as absent.
    world.paywall_tests.clear()
    assert _decide(world).arm == arm
    assert world.events[1] == event


def test_no_assignment_before_the_arm_write_succeeds(monkeypatch):
    world = World(monkeypatch, arm=None)

    def fail(*args):
        raise RuntimeError('write failed')

    monkeypatch.setattr(am.users_db, 'set_paywall_test_arm', fail)
    with pytest.raises(RuntimeError, match='write failed'):
        _decide(world)
    assert world.events == []

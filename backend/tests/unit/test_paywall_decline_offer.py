"""The decline-moment experiment: who is in it, which arm, and what checkout gives each arm.

The server alone assigns the arm. The 30-day trial is never more than checkout already gives a first-time
Stripe buyer, and the US$199 coupon reaches only an arm-C reader through their own new-owner window, while
``NEW_OWNER_OFFER_ENABLED`` stays false for everyone else.
"""

import json
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

os.environ.setdefault("BASE_API_URL", "http://localhost:8080")

import routers.new_owner_offer as offer_router  # noqa: E402
import routers.payment as payment  # noqa: E402
from routers.payment import CreateCheckoutRequest  # noqa: E402
from tests.unit.fixtures.deletion_marks import DeletionMarks  # noqa: E402
from utils import new_owner_offer, omi_flags  # noqa: E402
from utils import paywall_decline_offer as decline  # noqa: E402

PRICE_YEAR = 'price_pro_year'
COUPON = 'coupon_new_owner'
NEW_OWNER = new_owner_offer.Reader(plan_is_free=True, stripe_customer=False, play_history=False, trial_eligible=True)
PAID = new_owner_offer.Reader(plan_is_free=False, stripe_customer=True, play_history=False, trial_eligible=False)
ON = omi_flags.Resolved(True)


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    # The global switch stays off: the experiment must not need it.
    monkeypatch.setenv(new_owner_offer.ENABLED_ENV, 'false')
    monkeypatch.setenv(new_owner_offer.COUPON_ENV, COUPON)
    monkeypatch.setenv(new_owner_offer.PRICE_ID_ENV, PRICE_YEAR)


def uid_in(arm: str) -> str:
    return next(f'uid_{i}' for i in range(1000) if decline.arm_for(f'uid_{i}') == arm)


def _decide(uid='uid_1', *, rules=None, play_client=False, reader=NEW_OWNER, record=None, currency='usd'):
    rules = {decline.DECLINE_FLAG_KEY: ON} if rules is None else rules
    return decline.decide(
        uid,
        resolve=lambda key, _uid: rules.get(key),
        superwall_layer=lambda _uid, _platform: bool(
            rules.get(omi_flags.SUPERWALL_PAYWALL_FLAG_KEY, omi_flags.Resolved(False)).enabled
        ),
        play_client=play_client,
        reader=lambda: reader,
        record=lambda: record,
        currency=lambda: currency,
    )


# ---- Assignment -----------------------------------------------------------------------------


def test_the_arms_are_equal_thirds_and_stable():
    counts = {arm: 0 for arm in decline.ARMS}
    for i in range(30000):
        counts[decline.arm_for(f'user-{i}')] += 1
    for arm, count in counts.items():
        assert abs(count / 30000 - 1 / 3) < 0.015, (arm, count)
    assert decline.arm_for('same-user') == decline.arm_for('same-user')


def test_the_arm_does_not_follow_the_rollout_bucket():
    """Readers admitted at a low rollout still split into thirds: raising the rollout never moves anyone."""
    admitted = [
        f'user-{i}' for i in range(30000) if omi_flags.rollout_hash(decline.DECLINE_FLAG_KEY, f'user-{i}') < 0.1
    ]
    counts = {arm: sum(decline.arm_for(uid) == arm for uid in admitted) for arm in decline.ARMS}
    for count in counts.values():
        assert abs(count / len(admitted) - 1 / 3) < 0.04, counts


def test_an_eligible_enrolled_reader_gets_their_arm():
    assert _decide('uid_7') == decline.Decision(arm=decline.arm_for('uid_7'))


@pytest.mark.parametrize('rule', [None, omi_flags.Resolved(False)])
def test_nobody_is_in_it_without_an_active_rule(rule):
    rules = {} if rule is None else {decline.DECLINE_FLAG_KEY: rule}

    def must_not_read():
        raise AssertionError('a reader outside the rule costs no billing reads')

    result = decline.decide(
        'uid_1',
        resolve=lambda key, _uid: rules.get(key),
        play_client=False,
        reader=must_not_read,
        record=must_not_read,
        currency=must_not_read,
    )
    assert result == decline.Decision(reason='not_enrolled')


@pytest.mark.parametrize(
    'kwargs, reason',
    [
        ({'reader': PAID}, 'paid'),
        (
            {
                'reader': new_owner_offer.Reader(
                    plan_is_free=True, stripe_customer=True, play_history=False, trial_eligible=False
                )
            },
            'billing_history',
        ),
        (
            {
                'reader': new_owner_offer.Reader(
                    plan_is_free=True, stripe_customer=False, play_history=True, trial_eligible=False
                )
            },
            'billing_history',
        ),
        (
            {
                'reader': new_owner_offer.Reader(
                    plan_is_free=True, stripe_customer=False, play_history=False, trial_eligible=False
                )
            },
            'not_new',
        ),
        ({'play_client': True}, 'play'),
        ({'currency': 'eur'}, 'currency'),
        ({'record': new_owner_offer.new_window()}, 'new_owner_window'),
    ],
)
def test_ineligible_readers_are_left_out_of_every_arm(kwargs, reason):
    assert _decide(**kwargs) == decline.Decision(reason=reason)


@pytest.mark.parametrize('setting', [new_owner_offer.COUPON_ENV, new_owner_offer.PRICE_ID_ENV])
@pytest.mark.parametrize('arm', decline.ARMS)
def test_only_first_year_requires_the_coupon_and_price(monkeypatch, arm, setting):
    monkeypatch.delenv(setting)
    expected = decline.Decision(reason='offer_unconfigured') if arm == decline.FIRST_YEAR else decline.Decision(arm=arm)
    assert _decide(uid_in(arm)) == expected


@pytest.mark.parametrize('other', [None, omi_flags.Resolved(False)])
def test_a_reader_the_superwall_test_enrolls_is_left_out_in_either_of_its_arms(other):
    """The Superwall rule enrolls by uid and splits on the phone: any enrolled uid is out of this test."""
    rules = {decline.DECLINE_FLAG_KEY: ON, omi_flags.SUPERWALL_PAYWALL_FLAG_KEY: ON}
    assert _decide(rules=rules) == decline.Decision(reason='other_experiment')
    # Absent or inactive (or a uid it leaves out) enrolls nobody there.
    rules = (
        {decline.DECLINE_FLAG_KEY: ON}
        if other is None
        else {decline.DECLINE_FLAG_KEY: ON, omi_flags.SUPERWALL_PAYWALL_FLAG_KEY: other}
    )
    assert _decide('uid_7', rules=rules).arm == decline.arm_for('uid_7')


def test_an_ios_only_superwall_rule_still_leaves_the_reader_out(monkeypatch):
    """The real Superwall rule is limited to iOS; a platform-less read of it enrolls nobody, the layer does."""
    rule = omi_flags.FlagRule.from_doc(
        omi_flags.SUPERWALL_PAYWALL_FLAG_KEY,
        {'active': True, 'rollout_percentage': 100, 'platforms': ['ios'], 'surfaces': ['mobile', 'backend']},
    )
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(version=1, rules={rule.key: rule}))
    assert not omi_flags.resolve(rule.key, 'uid_1').enabled, 'the platform-less read alone would miss it'
    decision = decline.decide(
        'uid_1',
        resolve=lambda key, _uid: ON if key == decline.DECLINE_FLAG_KEY else omi_flags.resolve(key, _uid),
        play_client=False,
        reader=lambda: NEW_OWNER,
        record=lambda: None,
        currency=lambda: 'usd',
    )
    assert decision == decline.Decision(reason='other_experiment')


def _with_superwall_rule(monkeypatch, doc):
    rule = omi_flags.FlagRule.from_doc(omi_flags.SUPERWALL_PAYWALL_FLAG_KEY, {'surfaces': ['mobile'], **doc})
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(version=1, rules={rule.key: rule}))


def _decide_on(platform):
    return decline.decide(
        'uid_1',
        resolve=lambda key, _uid: ON if key == decline.DECLINE_FLAG_KEY else None,
        play_client=False,
        reader=lambda: NEW_OWNER,
        record=lambda: None,
        currency=lambda: 'usd',
        platform=platform,
    )


@pytest.mark.parametrize('platform', ['android', 'Android'])
def test_an_ios_only_superwall_rule_at_100_percent_leaves_android_readers_in_the_test(monkeypatch, platform):
    """Superwall for all of iOS must not empty this test on Android."""
    _with_superwall_rule(monkeypatch, {'active': True, 'rollout_percentage': 100, 'platforms': ['ios']})
    assert _decide_on(platform).arm == decline.arm_for('uid_1')


@pytest.mark.parametrize('platform', ['ios', None, ''])
def test_an_ios_only_superwall_rule_keeps_ios_and_platformless_readers_out(monkeypatch, platform):
    _with_superwall_rule(monkeypatch, {'active': True, 'rollout_percentage': 100, 'platforms': ['ios']})
    assert _decide_on(platform) == decline.Decision(reason='other_experiment')


def test_a_superwall_rule_without_a_platform_limit_reserves_android_too(monkeypatch):
    _with_superwall_rule(monkeypatch, {'active': True, 'rollout_percentage': 100})
    assert _decide_on('android') == decline.Decision(reason='other_experiment')


def test_the_payload_can_name_another_experiment():
    payload = json.dumps({'exclusive_with': ['some-later-paywall-test']})
    rules = {decline.DECLINE_FLAG_KEY: omi_flags.Resolved(True, payload=payload), 'some-later-paywall-test': ON}
    assert _decide(rules=rules) == decline.Decision(reason='other_experiment')


@pytest.mark.parametrize('payload', ['not json', '{"exclusive_with": "superwall"}', '{"exclusive_with": [1]}'])
def test_an_unreadable_payload_enrolls_nobody(payload):
    rules = {decline.DECLINE_FLAG_KEY: omi_flags.Resolved(True, payload=payload)}
    assert _decide(rules=rules) == decline.Decision(reason='payload_invalid')


def test_an_arm_c_reader_keeps_their_own_window():
    uid = uid_in(decline.FIRST_YEAR)
    own = new_owner_offer.new_window(source=decline.WINDOW_SOURCE)
    assert _decide(uid, record=own).arm == decline.FIRST_YEAR


# ---- The endpoint and checkout ---------------------------------------------------------------


class Store:
    def __init__(self):
        self.records = {}
        self.creates = 0

    def read(self, uid):
        return self.records.get(uid)

    def create(self, uid, record):
        self.creates += 1
        return self.records.setdefault(uid, record)


def _ask(uid, store, *, reader=NEW_OWNER, rules=None, play_client=False, legacy=False, shown=False):
    rules = {decline.DECLINE_FLAG_KEY: ON} if rules is None else rules
    with (
        patch.object(offer_router.omi_flags, 'resolve', side_effect=lambda key, _uid: rules.get(key)),
        patch.object(offer_router.play_billing_config, 'client_uses_play', return_value=play_client),
        patch.object(new_owner_offer, 'reader_for', return_value=reader),
        patch.object(new_owner_offer, 'read_record', side_effect=store.read),
        patch.object(new_owner_offer, 'create_record', side_effect=store.create),
        patch.object(new_owner_offer, 'checkout_currency', return_value='usd'),
    ):
        args = dict(uid=uid, x_app_platform='ios', x_app_build='1000', x_storefront_region=None)
        if legacy:
            return offer_router.paywall_decline_offer_endpoint(**args)
        return offer_router.paywall_decline_offer_v2_endpoint(shown=shown, **args)


def _checkout(uid, store, *, promotion_code=None, trial_days=None, reader=NEW_OWNER, customer=None):
    captured = {}

    def create_session(uid, price_id, idempotency_key, **options):
        captured.update(options, price_id=price_id)
        return SimpleNamespace(url='https://checkout.stripe.com/c/pay/cs_test', id='cs_test')

    with (
        patch.object(payment, 'is_purchasable_price_id', return_value=True),
        patch.object(payment.subscription_utils, 'can_user_make_payment', return_value=(True, '')),
        patch.object(payment.subscription_utils, 'new_buyer_single_plan_violation', return_value=None),
        patch.object(payment, '_try_reactivate_subscription', return_value=None),
        patch.object(payment, '_new_buyer_checkout_currency', return_value=None),
        patch.object(payment.users_db, 'get_stripe_customer_id', return_value=customer),
        patch.object(payment.play_subscriptions_db, 'is_play_customer', return_value=False),
        patch.object(payment.stripe_utils, 'create_subscription_checkout_session', side_effect=create_session),
        patch.object(new_owner_offer, 'reader_for', return_value=reader),
        patch.object(new_owner_offer, 'read_record', side_effect=store.read),
    ):
        payment.create_checkout_session_endpoint(
            CreateCheckoutRequest(price_id=PRICE_YEAR, promotion_code=promotion_code, trial_days=trial_days),
            uid=uid,
        )
    return captured


def test_arm_b_is_told_thirty_days_and_nothing_else():
    response = _ask(uid_in(decline.LONG_TRIAL), Store())
    assert (response.arm, response.trial_days, response.new_owner_offer) == (decline.LONG_TRIAL, 30, None)


def test_control_gets_no_offer_payload():
    response = _ask(uid_in(decline.CONTROL), Store())
    assert (response.arm, response.trial_days, response.new_owner_offer) == (decline.CONTROL, None, None)


def test_arm_c_assignment_leaves_no_window_until_the_sheet_is_shown():
    uid, store = uid_in(decline.FIRST_YEAR), Store()
    preview = _ask(uid, store)
    assert preview.arm == decline.FIRST_YEAR
    assert preview.new_owner_offer.state == new_owner_offer.STATE_AVAILABLE
    assert preview.new_owner_offer.expires_at is not None
    assert (preview.new_owner_offer.offer_amount, preview.new_owner_offer.regular_amount) == (19900, 26991)
    assert store.records == {}

    confirmed = _ask(uid, store, shown=True)
    assert confirmed.new_owner_offer.state == new_owner_offer.STATE_OPEN
    assert store.records[uid]['source'] == decline.WINDOW_SOURCE
    assert _checkout(uid, store, promotion_code=new_owner_offer.CHECKOUT_TOKEN)['coupon_id'] == COUPON


def test_legacy_arm_c_assignment_uses_monthly_without_opening_a_window():
    uid, store = uid_in(decline.FIRST_YEAR), Store()
    response = _ask(uid, store, legacy=True)
    assert (response.arm, response.new_owner_offer) == (None, None)
    assert store.records == {}


def test_arm_c_confirmation_is_idempotent_and_does_not_reopen_expired_windows():
    uid, store = uid_in(decline.FIRST_YEAR), Store()
    first = _ask(uid, store, shown=True).new_owner_offer.expires_at
    assert _ask(uid, store, shown=True).new_owner_offer.expires_at == first
    assert _ask(uid, store).new_owner_offer.expires_at == first
    assert store.creates == 1
    store.records[uid]['expires_at'] = datetime.now(timezone.utc) - timedelta(seconds=1)
    assert _ask(uid, store, shown=True).new_owner_offer.state == new_owner_offer.STATE_EXPIRED
    assert store.creates == 1
    with pytest.raises(HTTPException) as refused:
        _checkout(uid, store, promotion_code=new_owner_offer.CHECKOUT_TOKEN)
    assert refused.value.detail == 'This offer has ended.'


def test_a_reader_outside_arm_c_cannot_get_the_coupon():
    for uid in (uid_in(decline.CONTROL), uid_in(decline.LONG_TRIAL), 'not-enrolled'):
        store = Store()
        _ask(uid, store, shown=True, rules={} if uid == 'not-enrolled' else None)
        assert store.records == {}
        with pytest.raises(HTTPException) as refused:
            _checkout(uid, store, promotion_code=new_owner_offer.CHECKOUT_TOKEN)
        assert refused.value.detail == 'This offer has ended.'


def test_the_old_start_route_still_opens_nothing_while_the_switch_is_off():
    store = Store()
    with (
        patch.object(new_owner_offer, 'reader_for', return_value=NEW_OWNER),
        patch.object(new_owner_offer, 'read_record', side_effect=store.read),
        patch.object(new_owner_offer, 'create_record', side_effect=store.create),
        patch.object(new_owner_offer, 'checkout_currency', return_value='usd'),
    ):
        response = offer_router.start_new_owner_offer_endpoint(
            uid=uid_in(decline.FIRST_YEAR), x_app_platform='ios', x_storefront_region=None
        )
    assert response.state == new_owner_offer.STATE_UNAVAILABLE
    assert store.records == {}


def test_arm_c_coupon_is_never_combined_with_a_trial():
    uid, store = uid_in(decline.FIRST_YEAR), Store()
    _ask(uid, store, shown=True)
    with pytest.raises(HTTPException) as refused:
        _checkout(uid, store, promotion_code=new_owner_offer.CHECKOUT_TOKEN, trial_days=30)
    assert refused.value.status_code == 400


def test_a_paid_reader_is_never_offered_an_arm_or_the_coupon():
    uid, store = uid_in(decline.FIRST_YEAR), Store()
    assert _ask(uid, store, reader=PAID).arm is None
    assert store.records == {}


def test_a_play_billed_reader_is_left_out():
    uid, store = uid_in(decline.FIRST_YEAR), Store()
    response = _ask(uid, store, play_client=True)
    assert (response.arm, response.new_owner_offer) == (None, None)
    assert store.records == {}


def test_the_thirty_day_trial_is_once_per_reader():
    """A reader who already has a Stripe customer (trialed or bought before) is refused, never charged at once."""
    with pytest.raises(HTTPException) as refused:
        _checkout(uid_in(decline.LONG_TRIAL), Store(), trial_days=30, customer='cus_1')
    assert refused.value.detail == 'trial_unavailable'


def test_no_trial_longer_than_thirty_days():
    with pytest.raises(Exception):
        CreateCheckoutRequest(price_id=PRICE_YEAR, trial_days=31)


def test_the_shipped_thirty_day_downsell_is_untouched():
    """Every first-time Stripe buyer can already start 30 days: the onboarding downsell (TrialUpsellSheet)
    sends it from released apps. Arm B adds no new grant, and this test keeps that contract visible."""
    captured = _checkout('not-enrolled', Store(), trial_days=30)
    assert captured['trial_period_days'] == 30


def test_the_endpoint_passes_the_phone_platform_to_the_superwall_check(monkeypatch):
    from routers import new_owner_offer as route

    seen = {}

    def fake_decide(uid, **kwargs):
        seen.update(kwargs)
        return decline.Decision(reason='not_enrolled')

    monkeypatch.setattr(route.decline_offer, 'decide', fake_decide)
    route.paywall_decline_offer_endpoint(
        uid='uid_1', x_app_platform='android', x_app_build='1700', x_storefront_region=None
    )
    assert seen['platform'] == 'android'


def test_the_last_call_sweep_leaves_out_accounts_that_asked_for_deletion(monkeypatch):
    closing = new_owner_offer.new_window(datetime.now(timezone.utc) - timedelta(days=6, hours=1))
    marks = DeletionMarks(monkeypatch)
    pushed = []
    monkeypatch.setattr(offer_router.new_owner_offer, 'due_records', lambda: [('a', closing), ('b', closing)])
    monkeypatch.setattr(offer_router.new_owner_offer, 'reader_for', lambda uid: NEW_OWNER)
    monkeypatch.setattr(offer_router.new_owner_offer, 'mark_last_call_sent', lambda uid: None)
    monkeypatch.setattr(offer_router, 'dispatch_notification', lambda intent: pushed.append(intent.user_id))
    marks.uids = {'a'}
    assert offer_router.new_owner_offer_last_call_sweep(0) == {'sent': 1, 'failed': 0} and pushed == ['b']
    marks.readable = False
    assert offer_router.new_owner_offer_last_call_sweep(0) == {'sent': 0, 'failed': 0} and marks.loads == 2

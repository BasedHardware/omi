"""Subscriptions end at the period already paid when their app is taken away."""

import copy
import json
import os
from datetime import timedelta
from types import SimpleNamespace

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402

import database.app_subscription_stops as stops_db  # noqa: E402
import database.apps as apps_db  # noqa: E402
import routers.apps as apps_routes  # noqa: E402
import utils.app_subscription_stops as stops  # noqa: E402
import utils.apps as apps_utils  # noqa: E402
from tests.unit._app_subscription_world import (
    PERIOD_END,
    approve,
    hide,
    later,
    lose_answer,
    paid,
    reject,
    show,
    world,
)  # noqa: E402,F401

# --- the app goes away ---


def test_a_rejected_app_stops_charging_at_the_paid_period(world):
    world.stripe.add('sub_1')
    world.stripe.add('sub_old_price', price='old')
    world.stripe.add('sub_other_app', app_id='other')
    reject(world)
    assert world.stripe.writes == []  # the reviewer never waits for Stripe
    asked_at = world.store.order()['requested_at']
    assert stops.run_due(asked_at + timedelta(minutes=1)) == {}  # a cancel request under way can finish first
    assert stops.run_due(later()) == {'recheck': 1}
    assert [sub_id for sub_id, _ in world.stripe.writes] == ['sub_1', 'sub_old_price']
    for _, change in world.stripe.writes:
        mark, _, request = change['metadata'].pop('ended_with_app').rpartition(':')
        assert change == {'cancel_at_period_end': True, 'metadata': {}}
        assert mark == f'{int(asked_at.timestamp())}:rejected' and len(request) == 32
    world.stripe.add('sub_open_checkout')  # opened before the first pass, paid for after it
    assert stops.run_due(later(hours=24)) == {}
    assert stops.run_due(later(hours=25)) == {'stopped': 1}
    assert world.stripe.ending() == {'sub_1', 'sub_old_price', 'sub_open_checkout'}
    assert 'next_try_at' not in world.store.order()
    assert stops.run_due(later(days=30)) == {}


def test_the_second_look_is_a_day_after_the_first_clean_pass(world):
    reject(world)
    assert stops.run_due(later(days=5)) == {'recheck': 1}  # Stripe could not be reached for five days
    assert stops.run_due(later(days=5, hours=24)) == {}
    assert stops.run_due(later(days=5, hours=26)) == {'stopped': 1}


def test_a_failed_payment_ends_at_once_without_a_final_bill(world):
    world.stripe.add('sub_past_due', status='past_due', invoice='open')
    world.stripe.add('sub_unpaid', status='unpaid', invoice='draft')
    reject(world)
    stops.run_due(later())
    comment = f"ended_with_app={int(world.store.order()['requested_at'].timestamp())}:rejected"
    ended = {'ended_now': True, 'invoice_now': False, 'prorate': False, 'cancellation_details': {'comment': comment}}
    assert world.stripe.writes == [('sub_past_due', ended), ('sub_unpaid', ended)]


@pytest.mark.parametrize('state', [{'status': 'active'}, {'status': 'past_due'}])
def test_a_month_paid_during_the_pass_is_kept(world, state):
    """Stripe's own retry collects the month after the list was read; the status may even lag behind the invoice."""
    world.stripe.add('sub_1', status='past_due', invoice='open')
    reject(world)
    world.stripe.before['retrieve'] = lambda: world.sub().update({**state, 'latest_invoice': paid()})
    stops.run_due(later())
    assert world.sub()['status'] != 'canceled' and world.sub()['cancel_at'] == PERIOD_END


@pytest.mark.parametrize('invoice', [{'status': 'draft'}, {'status': 'open', 'attempted': True}])
def test_a_renewal_that_is_not_paid_yet_is_not_collected(world, invoice):
    """Stripe moves the period on first and takes the money about an hour later."""
    world.stripe.add('sub_1')
    world.sub()['latest_invoice'].update(invoice, payment_intent=None)
    reject(world)
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.sub()['status'] == 'canceled' and world.store.order()['changes'] == {'ended_now': 1}
    assert world.stripe.writes[0][1]['invoice_now'] is False and world.stripe.writes[0][1]['prorate'] is False


@pytest.mark.parametrize('invoice', [{'status': 'open', 'attempted': False}, {'status': 'uncollectible'}])
def test_a_failed_payment_ends_at_once_whatever_its_invoice_says(world, invoice):
    world.stripe.add('sub_1', status='past_due')
    world.sub()['latest_invoice'].update(invoice, payment_intent=None)
    reject(world)
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.sub()['status'] == 'canceled'


@pytest.mark.parametrize('status', ['canceled', 'incomplete'])
def test_what_charges_nobody_is_not_read_again(world, status):
    world.stripe.add('sub_1', status=status)
    world.stripe.refuse = {'sub_1'}
    reject(world)
    assert stops.run_due(later()) == {'recheck': 1}


def test_a_renewal_that_is_just_being_collected_is_waited_for(world):
    world.stripe.add('sub_1')
    world.sub()['latest_invoice'].update(status='open', attempted=False, payment_intent=None)
    reject(world)
    assert stops.run_due(later()) == {'failed': 1}
    assert world.stripe.writes == []
    world.sub()['latest_invoice'] = paid()
    assert stops.run_due(later(minutes=6)) == {'recheck': 1}
    assert world.sub()['status'] == 'active' and world.sub()['cancel_at'] == PERIOD_END


def test_a_payment_the_bank_is_still_answering_is_waited_for(world):
    world.stripe.add('sub_1', status='past_due', invoice='open')
    world.sub()['latest_invoice']['payment_intent']['status'] = 'processing'
    reject(world)
    assert stops.run_due(later()) == {'failed': 1}
    assert world.stripe.writes == []


@pytest.mark.parametrize('answer_lost', [False, True])
@pytest.mark.parametrize('money', [{'status': 'paid'}, {'payment_intent': {'status': 'processing'}}])
def test_a_month_paid_in_the_very_moment_of_the_end_calls_a_person(world, caplog, monkeypatch, money, answer_lost):
    world.stripe.add('sub_1', status='past_due', invoice='open')
    reject(world)
    world.stripe.before['cancel'] = lambda: world.sub()['latest_invoice'].update(money)
    if answer_lost:
        lose_answer(world, monkeypatch, 'cancel')
    stops.run_due(later())
    assert world.store.order()['changes'] == {'ended_now_but_paid': 1}
    assert any(r.levelname == 'ERROR' and 'needs a person: sub_1' in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize('end', [PERIOD_END - 1000, PERIOD_END])
@pytest.mark.parametrize('status', ['active', 'past_due'])
def test_an_end_date_that_is_already_set_is_never_moved(world, end, status):
    world.stripe.add('sub_1', cancel_at=end, status=status, invoice='paid')
    reject(world)
    stops.run_due(later())
    stops.run_due(later(days=2))
    approve(world)
    stops.run_due(later())
    assert world.stripe.writes == [] and world.sub()['cancel_at'] == end


def test_an_end_date_set_during_the_pass_is_not_moved_either(world):
    world.stripe.add('sub_1')
    reject(world)
    world.stripe.before['retrieve'] = lambda: world.sub().update(cancel_at=PERIOD_END - 5)
    stops.run_due(later())
    assert world.stripe.writes == []


def test_a_subscription_that_ends_during_the_pass_is_done(world):
    world.stripe.add('sub_gone')
    world.stripe.add('sub_ended', uid='other payer')
    reject(world)
    world.stripe.before['retrieve'] = lambda: world.stripe.subs.pop('sub_gone')
    world.stripe.before['modify'] = lambda: world.sub('sub_ended').update(status='canceled')
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.stripe.writes == []


def test_a_product_stripe_does_not_know_still_stops_the_labelled_payers(world):
    world.stripe.add('sub_1')
    world.stripe.unknown_product = True
    reject(world)
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.stripe.ending() == {'sub_1'}


def test_the_price_list_finds_what_the_search_does_not_know_yet(world):
    world.stripe.add('sub_1')
    world.stripe.search_blind = True
    reject(world)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}


def test_the_label_finds_every_payer_of_a_product_the_app_no_longer_names(world):
    for number in range(3):
        world.stripe.add(f'sub_{number}', price='of another product')
    reject(world)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_0', 'sub_1', 'sub_2'}


def test_an_app_sold_by_its_link_alone_and_with_a_quote_in_its_id(world):
    world.store.docs[('plugins_data', "it's")] = {'status': 'approved', 'approved': True, 'payment_link_id': 'link'}
    world.stripe.add('sub_1', app_id="it's")
    apps_db.change_app_approval_status("it's", False)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}


def test_only_subscriptions_labelled_with_this_app_end_and_the_others_are_counted(world, caplog):
    # An owner can never end someone else's billing by naming their product.
    world.stripe.add('sub_unlabelled', app_id=None)
    world.stripe.add('sub_unlabelled_ending', app_id=None, cancel_at=PERIOD_END)
    world.stripe.add('sub_unlabelled_never_paid', app_id=None, status='incomplete')
    world.stripe.add('sub_other', app_id='other')
    reject(world)
    stops.run_due(later())
    stops.run_due(later(days=2))
    assert world.stripe.writes == []
    assert world.store.order()['unlabelled'] == 1 and world.store.order()['next_try_at']
    assert any('without a label go on app_id=app count=1' in r.getMessage() for r in caplog.records)


def test_what_was_ended_and_why_stays_on_record(world, caplog):
    caplog.set_level('INFO')
    world.stripe.add('sub_1')
    world.stripe.add('sub_2', status='past_due', invoice='open')
    reject(world)
    stops.run_due(later())
    stops.run_due(later(days=2))
    assert world.store.order()['changes'] == {'stopped': 1, 'ended_now': 1}
    assert ':rejected:' in world.sub()['metadata']['ended_with_app']
    logged = [r.getMessage() for r in caplog.records]
    assert 'app subscription stopped app_id=app reason=rejected: sub_1' in logged
    assert 'app subscription ended_now app_id=app reason=rejected: sub_2' in logged


def test_rejecting_again_changes_nothing(world):
    world.stripe.add('sub_1')
    reject(world)
    first = copy.deepcopy(world.store.order())
    reject(world)
    assert world.store.order() == first


def test_an_app_rejected_before_this_existed_is_left_alone(world):
    world.app().update(status='rejected', approved=False)
    world.stripe.add('sub_1')
    reject(world)
    stops_db.look_again('app')
    assert world.store.order() is None and stops.run_due(later()) == {}


def test_hiding_an_app_rejected_before_this_existed_stops_nobody(world):
    world.app().update(status='rejected', approved=False)
    world.stripe.add('sub_1')
    hide(world)
    assert world.store.order() is None


def test_a_rejected_app_sent_in_again_still_stops(world):
    world.stripe.add('sub_1')
    reject(world)
    world.app().update(status='under-review')
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.stripe.ending() == {'sub_1'}


def test_a_deleted_app_stops_and_a_free_app_writes_no_order(world):
    world.stripe.add('sub_1')
    world.store.docs[('marketplace_drafts', 'app')] = {'status': 'under-review'}
    apps_db.delete_app_from_db('app', dict(world.app()))
    assert ('marketplace_drafts', 'app') not in world.store.docs
    assert ('plugins_data', 'app') not in world.store.docs
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}
    world.store.docs[('plugins_data', 'free')] = {'uid': 'creator', 'status': 'approved', 'approved': True}
    stops_db.order_unpublished('free', world.store.docs[('plugins_data', 'free')])
    apps_db.change_app_approval_status('free', False)
    apps_db.delete_app_from_db('free', {'uid': 'creator'})
    assert world.store.order('free') is None


def test_a_record_kept_after_its_creators_account_is_gone_stops_too(world):
    """The kept record still says approved and public."""
    world.stripe.add('sub_1')
    stops_db.order_deleted('app', world.app(), firestore_client=world.store)
    stops_db.order_deleted('free', {'uid': 'creator'}, firestore_client=world.store)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'} and world.store.order('free') is None


# --- a removed app is not sold ---


def test_a_saved_payment_link_does_not_sell_a_removed_app(world):
    world.app()['payment_link_id'] = 'link_now'
    world.stripe.link('link_now')
    world.stripe.link('link_earlier_price')
    world.stripe.link('link_other_app', app_id='other')
    world.stripe.link('link_off_by_hand', active=False)
    reject(world)
    stops.run_due(later())
    assert world.stripe.on() == {'link_other_app'}
    approve(world)
    stops.run_due(later())
    assert world.stripe.on() == {'link_other_app', 'link_now'}
    world.stripe.links['link_now']['active'] = False  # by hand
    stops.run_due(later(days=2))
    assert world.stripe.on() == {'link_other_app'}


def test_links_go_off_before_the_payers_are_read(world):
    world.stripe.link('link_now')
    reject(world)
    world.stripe.before['prices'] = lambda: seen.append(world.stripe.on())
    seen = []
    stops.run_due(later())
    assert seen == [set()]


def test_a_price_edit_of_a_removed_app_does_not_put_it_on_sale(world, monkeypatch):
    reject(world)
    stops.run_due(later())
    stops.run_due(later(days=2))
    world.app().update(name='Sleep Coach', payment_link_id='link_new')
    monkeypatch.setattr(apps_utils, '_safe_build_app', lambda data: SimpleNamespace(**{'id': 'app', **data}))
    monkeypatch.setattr(apps_utils, 'get_stripe_connect_account_id', lambda uid: 'acct')
    monkeypatch.setattr(apps_utils, 'update_app_in_db', lambda fields: world.stripe.link('link_new'))
    made = SimpleNamespace(id='new', url='https://example.test')
    for name in ('create_app_monthly_recurring_price', 'create_app_payment_link'):
        monkeypatch.setattr(apps_utils.stripe, name, lambda *a: made)
    apps_utils.upsert_app_payment_link('app', True, 2, 'monthly_recurring', 'creator', previous_price=1)
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.stripe.on() == set()


def test_a_price_edit_does_not_bring_a_waiting_order_forward(world):
    hide(world)
    due = world.store.order()['next_try_at']
    stops_db.look_again('app')
    assert world.store.order()['next_try_at'] == due


# --- hidden by its owner ---


def test_a_hidden_app_stops_after_a_week_unless_it_is_back(world):
    world.stripe.add('sub_1')
    hide(world)
    assert stops.run_due(later(days=6, hours=23)) == {}
    world.app()['private'] = False
    assert stops.run_due(later(days=7)) == {'recheck': 1}
    assert stops.run_due(later(days=9)) == {'offered_again': 1}
    assert world.stripe.writes == []
    hide(world)
    assert stops.run_due(later(days=7)) == {'recheck': 1}
    assert world.stripe.ending() == {'sub_1'}


def test_an_app_shown_again_that_waits_for_review_loses_nobody(world):
    world.stripe.add('sub_1')
    world.stripe.add('sub_failed', uid='other payer', status='past_due', invoice='open')
    hide(world)
    show(world, approved=False, status='under-review')
    assert stops.run_due(later(days=7)) == {'in_review': 1}
    assert world.stripe.writes == [] and 'next_try_at' not in world.store.order()
    reject(world)  # the review can still say no
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1', 'sub_failed'}


def test_an_app_hidden_while_it_is_in_review_stops_after_a_week(world):
    world.stripe.add('sub_1')
    world.app().update(approved=False, status='under-review')
    hide(world)
    assert stops.run_due(later(days=7)) == {'recheck': 1}
    assert world.stripe.ending() == {'sub_1'}


def test_hiding_an_app_that_is_hidden_already_writes_no_order(world):
    world.app()['private'] = True
    stops_db.order_unpublished('app', world.app())
    assert world.store.order() is None


def test_hiding_does_not_put_off_a_rejection_that_is_still_open(world):
    reject(world)
    order = copy.deepcopy(world.store.order())
    stops_db.order_unpublished('app', world.app())
    assert world.store.order() == order
    world.app().update(status='under-review')  # sent in again by its owner, and then hidden
    stops_db.order_unpublished('app', world.app())
    assert world.store.order() == order


def test_rejected_approved_hidden_and_shown_keeps_completed_stops(world):
    world.stripe.add('sub_1')
    world.stripe.add('sub_2', uid='other payer')
    reject(world)
    world.stripe.refuse = {'sub_2'}
    assert stops.run_due(later()) == {'failed': 1}
    approve(world)
    hide(world)
    show(world)
    world.stripe.refuse = set()
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1', 'sub_2'} and world.sub()['metadata'].get('ended_with_app')


def test_readvertising_does_not_postpone_an_existing_order(world):
    world.stripe.add('sub_1')
    reject(world)
    approve(world)
    hide(world)
    stops.run_due(later(days=1))
    assert world.stripe.ending() == {'sub_1'}


def _quiet_routes(world, monkeypatch):
    monkeypatch.setattr(apps_routes, 'get_available_app_by_id', lambda app_id, uid: dict(world.app()))
    for name in ('invalidate_approved_apps_cache', 'invalidate_popular_apps_cache', 'delete_app_cache_by_id'):
        monkeypatch.setattr(apps_routes, name, lambda *a: None)

    def write(fields):
        world.app().update({k: v for k, v in fields.items() if k != 'updated_at'})

    monkeypatch.setattr(apps_routes, 'update_app_in_db', write)
    monkeypatch.setattr(apps_routes, 'update_app_visibility_in_db', lambda app_id, private: write({'private': private}))
    monkeypatch.setattr(apps_routes, 'upsert_app_payment_link', lambda *a, **k: None)


def _by_switch(private):
    apps_routes.change_app_visibility('app', private, 'creator')


def _by_edit(private):
    apps_routes.update_app('app', app_data=json.dumps({'private': private}), file=None, uid='creator')


@pytest.mark.parametrize('popular', [False, True])
@pytest.mark.parametrize('change', [_by_switch, _by_edit])
def test_both_ways_to_hide_an_app_order_the_stop_and_showing_keeps_it_stopped(world, monkeypatch, change, popular):
    _quiet_routes(world, monkeypatch)
    world.app().update(is_popular=popular, category='health', author='A', description='d', image='i', capabilities=[])
    world.stripe.add('sub_1')
    change(False)  # it is public already: nothing to order
    assert world.store.order() is None
    change(True)
    assert world.store.order()['reason'] == 'unpublished' and world.app()['private'] is True
    stops.run_due(later(days=7))
    assert world.stripe.ending() == {'sub_1'}
    change(False)
    assert world.store.order()['reoffered_at']
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}


def test_an_edit_that_says_nothing_about_visibility_orders_nothing(world, monkeypatch):
    _quiet_routes(world, monkeypatch)
    world.app().update(category='health', author='A', description='d', image='i', capabilities=[])
    apps_routes.update_app('app', app_data=json.dumps({'description': 'new'}), file=None, uid='creator')
    assert world.app()['description'] == 'new' and world.store.order() is None


def test_owner_rechecked_before_stopping(world):
    world.stripe.add('sub_1')
    reject(world)
    world.stripe.before['retrieve'] = lambda: world.sub()['metadata'].update(app_id='different')
    assert stops.run_due(later()) == {'recheck': 1}
    assert not world.stripe.writes


def test_unconfirmed_period_end_is_retried(world, monkeypatch):
    world.stripe.add('sub_1')
    reject(world)
    monkeypatch.setattr(stops.stripe.Subscription, 'modify', lambda *a, **k: world.sub())
    assert stops.run_due(later()) == {'failed': 1}


def test_legacy_purchase_uses_unique_receipt(world):
    world.stripe.add('legacy', app_id=None, uid=None)
    world.store.docs[('users', 'payer')]['paid_app_subscription_ids'] = {'app': ['legacy']}
    apps_db.delete_app_from_db('app', world.app())
    stops.run_due(later())
    stops.run_due(later(hours=26))
    assert world.stripe.ending() == {'legacy'}
    assert 'next_try_at' not in world.store.order()


def test_checkout_after_last_link_closes(world):
    reject(world)
    stops.run_due(later())
    world.stripe.link('new')
    stops_db.look_again('app')
    assert stops.run_due(later(hours=24)) == {'recheck': 1}
    assert not world.stripe.on()
    assert stops.run_due(later(hours=26)) == {}
    world.stripe.add('late')
    stops.run_due(later(days=3))
    assert world.stripe.ending() == {'late'}


def test_invoice_boundary_at_write(world):
    world.stripe.add('sub_1')
    reject(world)

    def rollover():
        world.sub().update(
            current_period_end=PERIOD_END + 30 * 86400, latest_invoice={'status': 'draft', 'attempted': False}
        )

    world.stripe.before['modify'] = rollover
    stops.run_due(later())
    assert world.sub()['status'] == 'canceled'


def test_open_invoice_requires_review(world, caplog):
    world.stripe.add('sub_1', invoice='open')
    world.sub()['latest_invoice'].update(attempted=False, payment_intent=None)
    reject(world)
    for n in range(3):
        assert stops.run_due(later(hours=n)) == {'failed': 1}
        assert world.store.order()['invoice_review']
        assert world.store.order()['last_error'] == 'InvoiceReview'
    assert 'invoice needs review' in caplog.text
    assert not world.stripe.writes


def price_change(world, monkeypatch):
    monkeypatch.setattr(apps_utils, 'get_app_by_id_db', lambda app_id: copy.deepcopy(world.app()))
    world.app().update(category='other', author='creator', description='fake', image='fake', capabilities=['memories'])
    monkeypatch.setattr(apps_utils, 'get_stripe_connect_account_id', lambda uid: 'acct_fake')
    monkeypatch.setattr(apps_utils, 'update_app_in_db', lambda fields: world.app().update(fields))
    monkeypatch.setattr(
        apps_utils.stripe, 'create_app_monthly_recurring_price', lambda *a: SimpleNamespace(id='new_price')
    )

    def make(*a):
        world.stripe.link('new_link')
        return SimpleNamespace(id='new_link', url='https://example.test')

    monkeypatch.setattr(apps_utils.stripe, 'create_app_payment_link', make)
    assert apps_utils.upsert_app_payment_link('app', True, 2, 'monthly_recurring', 'creator', previous_price=1)
    assert world.stripe.on() == {'new_link'}


def test_first_link_after_rejection(world, monkeypatch):
    # Product exists, with no previously saved link.
    reject(world)
    stops.run_due(later())
    stops.run_due(later(hours=26))
    price_change(world, monkeypatch)
    assert stops.run_due(later(days=5)) == {'recheck': 1}
    assert not world.stripe.on()


@pytest.mark.parametrize('duplicate', [False, True])
def test_unresolved_receipt_keeps_work_open(world, duplicate):
    world.stripe.add('legacy', app_id=None, uid='other payer')
    world.store.docs[('users', 'payer')]['paid_app_subscription_ids'] = {'app': ['legacy']}
    if duplicate:
        world.store.docs[('users', 'other payer')]['paid_app_subscription_ids'] = {'app': ['legacy']}
    reject(world)
    assert stops.run_due(later()) == {'failed': 1}
    approve(world)
    assert stops.run_due(later(days=2)) == {'failed': 1}
    assert world.store.order()['pending'] == ['legacy']
    assert not world.stripe.writes

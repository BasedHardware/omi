"""Synthetic coverage for mailbox proof and Stripe entitlement ownership transfer."""

import logging
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import billing_recovery_owners as records
from database import play_subscriptions
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import paid_plan_recovery as recovery

UID = 'original-account'
DEST = 'other-sign-in'
PURCHASE = 'sub_synthetic'
KEYS = records.RecoveryKeys('test-only', b'isolated unit test secret')
EMAIL = 'shared@example.test'
DIGEST = KEYS.email_digest(EMAIL)
PAID = {'plan': 'plus', 'stripe_subscription_id': PURCHASE, 'status': 'active'}
BASIC = {'plan': 'basic', 'status': 'active'}


@pytest.fixture
def store(monkeypatch):
    client = StrictFirestore({('users', UID): {'subscription': PAID}, ('users', DEST): {'subscription': BASIC}})
    monkeypatch.setattr(records, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(records, 'configured_keys', lambda: KEYS)
    return client


@pytest.fixture
def owner(store):
    return records.record_stripe_owner(KEYS, PURCHASE, UID)


def enroll(owner):
    code = records.start_email_proof(KEYS, owner, DIGEST)
    records.finish_email_proof(KEYS, code, UID, DIGEST)


def test_partial_recovery_key_configuration_disables_recovery_once(monkeypatch, caplog):
    monkeypatch.delenv('BILLING_RECOVERY_KEY', raising=False)
    monkeypatch.setenv('BILLING_RECOVERY_NAMESPACE', 'test-namespace')
    monkeypatch.setattr(records, '_configuration_warning_emitted', False)
    caplog.set_level(logging.WARNING, logger=records.__name__)

    assert records.configured_keys() is None
    assert records.configured_keys() is None

    warnings = [record.getMessage() for record in caplog.records if record.name == records.__name__]
    assert warnings == ['Billing recovery key configuration is incomplete or invalid; recovery is disabled']


def test_purge_account_records_deletes_all_owned_record_kinds(monkeypatch):
    client = Mock()
    collection_names = (records.OWNER_COLLECTION, records.CHECKOUT_COLLECTION, records.CHALLENGE_COLLECTION)
    collections = {name: Mock() for name in collection_names}
    client.collection.side_effect = lambda name: collections[name]
    snapshots = []
    expected_fields = {
        records.OWNER_COLLECTION: ['uid'],
        records.CHECKOUT_COLLECTION: ['uid'],
        records.CHALLENGE_COLLECTION: ['uid', 'source_uid', 'destination_uid'],
    }
    for name in collection_names:
        queries = []
        for field in expected_fields[name]:
            query = Mock()
            query.limit.return_value = query
            reference = object()
            query.stream.return_value = [SimpleNamespace(reference=reference)]
            queries.append((field, query, reference))
            snapshots.append(reference)
        collections[name].where.side_effect = [query for _, query, _ in queries]
        collections[name]._expected_queries = queries
    batch = Mock()
    client.batch.return_value = batch
    monkeypatch.setattr(records, 'get_data_plane_firestore_client', lambda: client)

    assert records.purge_account_records(UID) == len(snapshots)
    assert [mock_call.args[0] for mock_call in batch.delete.call_args_list] == snapshots
    assert batch.commit.call_count == len(snapshots)
    for name in collection_names:
        queries = collections[name]._expected_queries
        actual_fields = [
            mock_call.kwargs['filter'].field_path for mock_call in collections[name].where.call_args_list
        ]
        assert actual_fields == [field for field, _, _ in queries]


def test_mailbox_code_is_bound_to_original_login_and_can_only_be_used_once(owner):
    code = records.start_email_proof(KEYS, owner, DIGEST)
    with pytest.raises(records.RecoveryRefused):
        records.finish_email_proof(KEYS, code, DEST, DIGEST)
    with pytest.raises(records.RecoveryRefused):
        records.finish_email_proof(KEYS, code, UID, KEYS.email_digest('changed@example.test'))
    records.finish_email_proof(KEYS, code, UID, DIGEST)
    with pytest.raises(records.RecoveryRefused):
        records.finish_email_proof(KEYS, code, UID, DIGEST)


def test_fresh_mailbox_auth_does_not_count_as_independent_provider_proof(monkeypatch):
    monkeypatch.setattr(
        recovery.auth,
        'verify_id_token',
        lambda *a, **kw: {
            'uid': UID,
            'email': EMAIL,
            'email_verified': True,
            'auth_time': int(time.time()),
            'firebase': {'sign_in_provider': 'password'},
        },
    )
    monkeypatch.setattr(
        recovery.auth,
        'get_user',
        lambda uid: SimpleNamespace(
            disabled=False, email=EMAIL, email_verified=True, provider_data=[SimpleNamespace(provider_id='google.com')]
        ),
    )
    with pytest.raises(records.RecoveryRefused):
        recovery.verified_identity('synthetic', UID, independent_proof=True)


def test_transfer_moves_only_billing_and_replayed_owner_events_cannot_regrant_source(owner, store):
    enroll(owner)
    store.rows[('users', UID)]['unrelated'] = 'source data'
    records.transfer(KEYS, owner, DEST, DIGEST, PAID, BASIC)

    assert store.rows[('users', UID)]['subscription'] == BASIC
    assert store.rows[('users', UID)]['unrelated'] == 'source data'
    assert store.rows[('users', DEST)]['subscription'] == PAID
    assert records.record_stripe_owner(KEYS, PURCHASE, UID)['uid'] == DEST
    assert 'verified_email_digest' not in records.stripe_owner(KEYS, PURCHASE)
    with pytest.raises(records.RecoveryRefused):
        records.require_purchase_owner(store, None, UID, PAID)
    with pytest.raises(records.RecoveryRefused):
        records.transfer(KEYS, owner, DEST, DIGEST, PAID, BASIC)


def test_stripe_transfer_moves_the_matching_renewal_fence(owner, store):
    enroll(owner)
    fence = {'subscription_id': PURCHASE, 'cancel_at_period_end': True, 'revision': 'confirmed-revision'}
    store.rows[('users', UID)]['stripe_renewal_state'] = fence

    records.transfer(KEYS, owner, DEST, DIGEST, PAID, BASIC)

    assert store.rows[('users', UID)]['stripe_renewal_state'] == {}
    assert store.rows[('users', DEST)]['stripe_renewal_state'] == fence


def test_stripe_transfer_keeps_a_fence_for_another_subscription_on_source(owner, store):
    enroll(owner)
    unrelated_fence = {'subscription_id': 'sub_other', 'cancel_at_period_end': True, 'revision': 'other'}
    store.rows[('users', UID)]['stripe_renewal_state'] = unrelated_fence

    records.transfer(KEYS, owner, DEST, DIGEST, PAID, BASIC)

    assert store.rows[('users', UID)]['stripe_renewal_state'] == unrelated_fence
    assert 'stripe_renewal_state' not in store.rows[('users', DEST)]


def test_second_destination_loses_the_same_owner_revision(owner, store):
    enroll(owner)
    other = 'another-destination'
    store.rows[('users', other)] = {'subscription': BASIC}
    records.transfer(KEYS, owner, DEST, DIGEST, PAID, BASIC)
    with pytest.raises(records.RecoveryRefused):
        records.transfer(KEYS, owner, other, DIGEST, PAID, BASIC)
    assert store.rows[('users', other)]['subscription'] == BASIC


def test_disabling_new_links_keeps_existing_purchase_ownership(owner, store, monkeypatch):
    monkeypatch.setenv('BILLING_RECOVERY_ACCEPT_LINKS', 'true')
    enroll(owner)
    records.transfer(KEYS, owner, DEST, DIGEST, PAID, BASIC)
    monkeypatch.delenv('BILLING_RECOVERY_ACCEPT_LINKS')

    assert not records.accepting_links()
    assert records.stripe_owner_matches(DEST, PURCHASE)
    assert not records.stripe_owner_matches(UID, PURCHASE)


def test_play_restore_moves_the_bound_purchase_and_keeps_its_provider_anchor(store):
    key = 'synthetic-play-purchase'
    original_account = 'synthetic-google-obfuscated-account'
    paid = {'plan': 'unlimited_v2', 'provider': 'play', 'status': 'active'}
    store.rows[('users', UID)] = {'subscription': paid, play_subscriptions.USER_POINTER_FIELD: key}
    store.rows[(play_subscriptions.COLLECTION, key)] = {'uid': UID, 'obfuscated_account_id': original_account}
    store.rows[(records.CHALLENGE_COLLECTION, KEYS.digest('play_restore', DEST))] = {
        'purchase_key': key,
        'uid': UID,
        'expires_at': int(time.time()) + 60,
    }
    offer = records.play_restore_offer(KEYS, DEST)
    assert offer is not None
    records.transfer(KEYS, offer, DEST, None, paid, BASIC)

    assert store.rows[(play_subscriptions.COLLECTION, key)] == {
        'uid': DEST,
        'obfuscated_account_id': original_account,
        'original_account': original_account,
    }
    assert store.rows[('users', UID)]['subscription'] == BASIC
    assert store.rows[('users', DEST)]['subscription'] == paid
    assert records.play_restore_offer(KEYS, DEST) is None
    with pytest.raises(records.RecoveryRefused):
        records.require_purchase_owner(store, None, UID, paid, key)


def test_stripe_offer_is_scoped_to_both_accounts_and_owner_revision(owner):
    original = recovery.link_offer_key(KEYS, owner, DEST)
    assert recovery.link_offer_key(KEYS, owner, 'another-destination') != original
    assert recovery.link_offer_key(KEYS, {**owner, 'revision': owner['revision'] + 1}, DEST) != original


@pytest.mark.parametrize('deleting_uid', [UID, DEST])
def test_deletion_fence_prevents_transfer_without_partial_writes(owner, store, deleting_uid):
    enroll(owner)
    store.rows[('account_deletions', deleting_uid)] = {'wipe_status': 'pending_deletion'}
    with pytest.raises(records.RecoveryRefused):
        records.transfer(KEYS, owner, DEST, DIGEST, PAID, BASIC)
    assert store.rows[('users', UID)]['subscription'] == PAID
    assert store.rows[('users', DEST)]['subscription'] == BASIC
    assert records.stripe_owner(KEYS, PURCHASE)['uid'] == UID


def test_provider_refund_cannot_be_recovered(monkeypatch):
    monkeypatch.setattr(
        recovery.stripe.Subscription,
        'retrieve',
        lambda *a, **kw: {
            'status': 'active',
            'current_period_end': time.time() + 100,
            'latest_invoice': {'status': 'paid', 'amount_paid': 100, 'charge': {'amount_refunded': 100}},
        },
    )
    with pytest.raises(records.RecoveryRefused):
        recovery.live_subscription(PURCHASE)

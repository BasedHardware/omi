"""Exercise the Stripe invoice grace write against loopback Firestore and synthetic Stripe events."""

import os
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from fastapi import HTTPException
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import fsr_read_cache, users
from database.account_deletion_marker import account_deletion_blocks_user_work
from models.users import PlanType, Subscription
from routers import payment


@pytest.fixture
def owner(monkeypatch):
    host = os.getenv('FIRESTORE_EMULATOR_HOST')
    if not host:
        pytest.skip('requires a loopback Firestore emulator')
    assert urlsplit('http://' + host).hostname in {'127.0.0.1', 'localhost', '::1'}
    client = firestore.Client(project='demo-void-entitlement', credentials=AnonymousCredentials())
    uid = 'void-entitlement-' + uuid4().hex
    ref = client.collection('users').document(uid)
    marker = client.collection('account_deletions').document(uid)
    monkeypatch.setattr(users, 'db', client)
    monkeypatch.setattr(users, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(
        fsr_read_cache, '_redis', lambda: SimpleNamespace(eval=lambda *_: None, evalsha=lambda *_: None)
    )
    yield uid, ref, marker
    marker.delete()
    ref.delete()
    client.close()


@pytest.mark.parametrize('campaign_enabled', [False, True])
@pytest.mark.parametrize('first_week_enabled', [False, True])
@pytest.mark.parametrize('interleaving', ['description', 'replacement', 'same_id_new_term', 'deletion'])
@pytest.mark.parametrize('event_type', ['invoice.voided', 'invoice.marked_uncollectible'])
async def test_invoice_grace_end_checks_the_subscription_and_deletion_at_commit(
    owner, monkeypatch, campaign_enabled, first_week_enabled, interleaving, event_type
):
    uid, ref, marker = owner
    monkeypatch.setenv('OMI_REFERRAL_CAMPAIGN_ENABLED', str(campaign_enabled).lower())
    monkeypatch.setenv('FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED', str(first_week_enabled).lower())
    grace = Subscription(
        plan=PlanType.plus,
        stripe_subscription_id='sub-grace',
        current_period_start=1_900_000_000,
        current_period_end=1_902_592_000,
        cancel_at_period_end=True,
    )
    prepaid = grace.model_copy(
        update={'plan': PlanType.unlimited_v2, 'stripe_subscription_id': 'sub-prepaid', 'prepaid': True}
    )
    pending_start = {'period_start': 1_900_000_000, 'plan': 'plus', 'provider': None}
    ref.set(
        {
            'subscription': grace.model_dump(),
            'paid_since': 1_899_000_000,
            users.FIRST_WEEK_TRIALING_FIELD: True,
            users.FIRST_WEEK_PENDING_PAID_START_FIELD: pending_start,
        }
    )
    credits_updates = []
    used_gate = False
    readback = None

    async def run_blocking(_executor, fn, *args, **kwargs):
        nonlocal used_gate, readback
        if fn is users.update_user_subscription and not used_gate:
            used_gate = True
            if interleaving == 'description':
                ref.update({'subscription.current_price_id': 'price-display-only'})
            elif interleaving == 'replacement':
                assert users.update_user_subscription(uid, prepaid.model_dump()) is None
            elif interleaving == 'same_id_new_term':
                ref.update({'subscription.current_period_end': 1_905_184_000})
            else:
                marker.set({'wipe_status': 'pending_deletion'})
            readback = ref.get().to_dict()
        return fn(*args, **kwargs)

    monkeypatch.setattr(payment, 'run_blocking', run_blocking)
    monkeypatch.setattr(
        payment,
        'account_deletion_blocks_user_work',
        lambda user_id: account_deletion_blocks_user_work(user_id, firestore_client=users.db, fresh=True),
    )
    monkeypatch.setattr(payment, 'set_credits_invalidation_signal', credits_updates.append)
    monkeypatch.setattr(
        payment.stripe.Subscription,
        'retrieve',
        lambda subscription_id: {
            'id': subscription_id,
            'status': 'canceled',
            'latest_invoice': 'in-void',
            'metadata': {'uid': uid},
        },
    )
    monkeypatch.setattr(payment.stripe_utils, 'cancel_subscription_for_account_deletion', lambda _: None)
    event = {
        'type': event_type,
        'data': {'object': {'id': 'in-void', 'parent': {'subscription_details': {'subscription': 'sub-grace'}}}},
    }

    if interleaving == 'same_id_new_term':
        with pytest.raises(HTTPException) as exc:
            await payment._end_unpaid_cancel_grace(event)
        assert exc.value.status_code == 503
    else:
        response = await payment._end_unpaid_cancel_grace(event)
        assert response['status'] == 'success'
    assert used_gate and readback is not None
    stored = ref.get().to_dict()
    if interleaving == 'description':
        assert stored['subscription']['plan'] == PlanType.basic.value
        assert stored['paid_since'] == 1_899_000_000
        assert stored[users.FIRST_WEEK_TRIALING_FIELD] is True
        assert stored[users.FIRST_WEEK_PENDING_PAID_START_FIELD] == (None if first_week_enabled else pending_start)
        assert credits_updates == [uid]
    else:
        assert stored == readback
        assert credits_updates == []

    if interleaving != 'same_id_new_term':
        assert (await payment._end_unpaid_cancel_grace(event))['status'] == 'success'
        assert ref.get().to_dict() == stored
        assert credits_updates == ([uid] if interleaving == 'description' else [])

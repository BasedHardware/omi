"""Guards and retry contract for subscription_schedule.* webhook handling."""

import pytest
import stripe
from fastapi import HTTPException

from database import stripe_event_ledger as ledger
from database import users as users_db
from models.users import PlanLimits, PlanType, Subscription, SubscriptionStatus
from routers import payment
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_subscription_ingestion_characterization import EVENTS, NOW, _post_webhook, event, lane

UID = 'fixture-user'
SWITCH = ('ops_kill_switches', 'stripe_binding_guard')
_REAL_GET_EXISTING_USER_SUBSCRIPTION_AND_FIELDS = users_db.get_existing_user_subscription_and_fields


def _schedule_webhook(event_type: str, schedule_status: str, sub_id: str = 'sub-old') -> dict:
    return {
        'id': 'evt-sched-fixture',
        'type': event_type,
        'created': NOW,
        'data': {
            'object': {
                'id': 'sched-fixture',
                'metadata': {'uid': UID},
                'status': schedule_status,
                'subscription': sub_id,
            }
        },
    }


def _active_sub_snapshot(sub_id: str = 'sub-current', *, cancel_at_period_end: bool = False, status: str = 'active'):
    obj = event(EVENTS[1], status, PlanType.unlimited_v2, sub_id=sub_id)['data']['object']
    obj['cancel_at_period_end'] = cancel_at_period_end
    return obj


@pytest.mark.parametrize('guard_enabled', [False, True])
@pytest.mark.parametrize(
    'event_type,schedule_status',
    [
        ('subscription_schedule.completed', 'completed'),
        ('subscription_schedule.canceled', 'canceled'),
        ('subscription_schedule.updated', 'completed'),
        ('subscription_schedule.updated', 'canceled'),
    ],
)
@pytest.mark.parametrize('old_play_id', [None, 'sub-old'])
def test_live_play_row_refuses_paid_stripe_schedule_without_overwriting(
    lane, monkeypatch, guard_enabled, event_type, schedule_status, old_play_id
):
    if guard_enabled:
        lane.checkout_store.rows[SWITCH] = {'enabled': True, 'percent': 100}
    play_row = Subscription(
        provider='play',
        plan=PlanType.unlimited_v2,
        stripe_subscription_id=old_play_id,
        current_period_end=NOW + 300,
    )
    lane.current = play_row
    before = play_row.model_dump_json()
    lane.stripe_obj = _active_sub_snapshot('sub-old', status='active')
    lane.event = _schedule_webhook(event_type, schedule_status, sub_id='sub-old')

    refused = []

    async def refuse(uid, subscription_id, snapshot):
        refused.append((uid, subscription_id))

    monkeypatch.setattr(payment.play_stripe_guard, 'refuse_stripe_for_play_subscriber', refuse)
    response = _post_webhook()
    assert response.status_code == 200
    assert response.json() == {'status': 'success'}
    assert refused == [(UID, 'sub-old')]
    assert lane.current.model_dump_json() == before
    assert lane.calls == []


@pytest.mark.parametrize('guard_enabled', [False, True])
@pytest.mark.parametrize('schedule_status', ['completed', 'canceled'])
def test_live_play_row_ignores_canceled_stripe_schedule_without_refusal_or_overwrite(
    lane, monkeypatch, guard_enabled, schedule_status
):
    if guard_enabled:
        lane.checkout_store.rows[SWITCH] = {'enabled': True, 'percent': 100}
    play_row = Subscription(
        provider='play',
        plan=PlanType.unlimited_v2,
        stripe_subscription_id=None,
        current_period_end=NOW + 300,
    )
    lane.current = play_row
    before = play_row.model_dump_json()
    lane.stripe_obj = _active_sub_snapshot('sub-old', status='canceled', cancel_at_period_end=True)
    lane.event = _schedule_webhook(f'subscription_schedule.{schedule_status}', schedule_status, sub_id='sub-old')

    monkeypatch.setattr(
        payment.play_stripe_guard,
        'refuse_stripe_for_play_subscriber',
        lambda *args: pytest.fail('already-canceled Stripe sub should not trigger play refusal'),
    )
    response = _post_webhook()
    assert response.status_code == 200
    assert response.json() == {'status': 'success'}
    assert lane.current.model_dump_json() == before
    assert lane.calls == []


@pytest.mark.parametrize('guard_enabled', [False, True])
@pytest.mark.parametrize('schedule_status', ['completed', 'canceled'])
@pytest.mark.parametrize('stripe_status', ['active', 'trialing', 'canceled', 'past_due'])
def test_stale_different_stripe_subscription_never_overwrites_active_paid_row(
    lane, guard_enabled, schedule_status, stripe_status
):
    if guard_enabled:
        lane.checkout_store.rows[SWITCH] = {'enabled': True, 'percent': 100}
    current_paid = Subscription(
        plan=PlanType.operator,
        stripe_subscription_id='sub-new',
        current_period_end=NOW + 1000,
        limits=PlanLimits(transcription_seconds=123),
    )
    lane.current = current_paid
    before = current_paid.model_dump_json()
    lane.stripe_obj = _active_sub_snapshot('sub-old', status=stripe_status, cancel_at_period_end=False)
    lane.event = _schedule_webhook(f'subscription_schedule.{schedule_status}', schedule_status, sub_id='sub-old')

    response = _post_webhook()
    assert response.status_code == 200
    assert response.json() == {'status': 'success'}
    assert lane.current.model_dump_json() == before
    assert lane.calls == []


def test_binding_guard_cas_changed_returns_503_without_side_effects(lane, monkeypatch):
    lane.checkout_store.rows[SWITCH] = {'enabled': True, 'percent': 100}
    lane.current = Subscription(
        plan=PlanType.plus,
        stripe_subscription_id='sub-current',
        current_period_end=NOW + 1000,
    )
    lane.stripe_obj = _active_sub_snapshot('sub-current', status='active', cancel_at_period_end=False)
    lane.event = _schedule_webhook('subscription_schedule.completed', 'completed', sub_id='sub-current')

    def cas_changed(uid, payload, *, stripe_write=None, **kwargs):
        assert stripe_write is not None
        assert stripe_write.previous.stripe_subscription_id == 'sub-current'
        assert stripe_write.customer == 'cus-fixture'
        return 'changed'

    monkeypatch.setattr(payment.users_db, 'update_user_subscription', cas_changed)
    response = _post_webhook()
    assert response.status_code == 503
    assert lane.calls == []


def test_binding_guard_deleting_account_acknowledges_without_mutation(lane, monkeypatch):
    lane.checkout_store.rows[SWITCH] = {'enabled': True, 'percent': 100}
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-current', current_period_end=NOW + 1000)
    lane.stripe_obj = _active_sub_snapshot('sub-current', status='active')
    lane.event = _schedule_webhook('subscription_schedule.completed', 'completed', sub_id='sub-current')

    monkeypatch.setattr(payment.users_db, 'update_user_subscription', lambda *a, **kw: 'deleting')
    response = _post_webhook()
    assert response.status_code == 200
    assert response.json() == {'status': 'success'}
    assert lane.calls == []


@pytest.mark.parametrize('event_type', ['subscription_schedule.canceled', 'subscription_schedule.updated'])
@pytest.mark.parametrize('cancel_flag', [False, True])
def test_schedule_canceled_respects_stripe_cancel_at_period_end_flag(lane, event_type, cancel_flag):
    lane.current = Subscription(
        plan=PlanType.plus,
        stripe_subscription_id='sub-current',
        current_period_end=NOW + 1000,
        cancel_at_period_end=not cancel_flag,
    )
    lane.stripe_obj = _active_sub_snapshot('sub-current', status='active', cancel_at_period_end=cancel_flag)
    lane.event = _schedule_webhook(event_type, 'canceled', sub_id='sub-current')

    response = _post_webhook()
    assert response.status_code == 200
    assert lane.current.plan == PlanType.unlimited_v2
    assert lane.current.cancel_at_period_end is cancel_flag
    assert [name for name, _ in lane.calls] == ['write', 'credits']


def test_schedule_canceled_syncs_stale_stripe_renewal_state_when_guarded(lane, monkeypatch):
    lane.checkout_store.rows[SWITCH] = {'enabled': True, 'percent': 100}
    stored_with_stale_fence = Subscription(
        plan=PlanType.plus,
        stripe_subscription_id='sub-current',
        current_period_end=NOW + 1000,
        cancel_at_period_end=True,
    )
    lane.current = stored_with_stale_fence
    renewal_updates = []

    monkeypatch.setattr(
        users_db,
        'get_existing_user_subscription_and_fields',
        lambda uid, fields: (
            lane.current,
            {
                'stripe_customer_id': 'cus-fixture',
                users_db.STRIPE_RENEWAL_FIELD: {
                    'subscription_id': 'sub-current',
                    'cancel_at_period_end': True,
                    'revision': 'rev-1',
                },
            },
        ),
    )

    def set_renewal(uid, subscription_id, *, cancel_at_period_end, expected_revision):
        renewal_updates.append((uid, subscription_id, cancel_at_period_end, expected_revision))
        lane.current = lane.current.model_copy(update={'cancel_at_period_end': cancel_at_period_end})
        return True

    monkeypatch.setattr(users_db, 'set_stripe_renewal_state', set_renewal)
    lane.stripe_obj = _active_sub_snapshot('sub-current', status='active', cancel_at_period_end=False)
    lane.event = _schedule_webhook('subscription_schedule.canceled', 'canceled', sub_id='sub-current')

    response = _post_webhook()
    assert response.status_code == 200
    assert renewal_updates == [(UID, 'sub-current', False, 'rev-1')]
    assert lane.current.cancel_at_period_end is False
    assert [name for name, _ in lane.calls] == ['customer', 'write', 'credits']


def test_schedule_terminal_subscription_clears_stripe_renewal_state(lane, monkeypatch):
    cleared = []
    monkeypatch.setattr(
        users_db, 'clear_stripe_renewal_state', lambda uid, sub_id: cleared.append((uid, sub_id)) or True
    )
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-current', current_period_end=NOW + 1000)
    lane.stripe_obj = _active_sub_snapshot('sub-current', status='canceled', cancel_at_period_end=True)
    lane.event = _schedule_webhook('subscription_schedule.canceled', 'canceled', sub_id='sub-current')

    response = _post_webhook()
    assert response.status_code == 200
    assert cleared == [(UID, 'sub-current')]


def test_schedule_completed_calls_unlock_paid_content_and_retries_on_unlock_failure(lane, monkeypatch):
    lane.stripe_obj = _active_sub_snapshot('sub-current', status='active', cancel_at_period_end=False)
    lane.event = _schedule_webhook('subscription_schedule.completed', 'completed', sub_id='sub-current')

    response = _post_webhook()
    assert response.status_code == 200
    assert [name for name, _ in lane.calls] == ['write', 'credits', 'conversations', 'memories', 'actions', 'fair_use']

    lane.calls.clear()
    monkeypatch.setattr(
        payment, '_unlock_paid_content', lambda uid: (_ for _ in ()).throw(RuntimeError('unlock failed'))
    )
    monkeypatch.setattr(payment, 'webhook_ledger_enabled', lambda: False)
    assert _post_webhook().status_code == 503


@pytest.mark.parametrize('ledger_enabled', [False, True])
@pytest.mark.parametrize('schedule_status', ['completed', 'canceled'])
@pytest.mark.parametrize('failure_mode', ['stripe_transient', 'firestore_write', 'invalid_request_non_missing'])
def test_schedule_transient_errors_return_503_regardless_of_ledger_flag(
    lane, monkeypatch, ledger_enabled, schedule_status, failure_mode
):
    monkeypatch.setattr(payment, 'webhook_ledger_enabled', lambda: ledger_enabled)
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-current', current_period_end=NOW + 1000)
    before = lane.current.model_dump_json()
    lane.event = _schedule_webhook(f'subscription_schedule.{schedule_status}', schedule_status, sub_id='sub-current')

    if failure_mode == 'stripe_transient':
        monkeypatch.setattr(
            payment.stripe.Subscription,
            'retrieve',
            lambda *a, **kw: (_ for _ in ()).throw(stripe.error.APIConnectionError('stripe timeout')),
        )
    elif failure_mode == 'invalid_request_non_missing':
        monkeypatch.setattr(
            payment.stripe.Subscription,
            'retrieve',
            lambda *a, **kw: (_ for _ in ()).throw(
                stripe.error.InvalidRequestError('bad request', 'id', code='parameter_invalid_empty')
            ),
        )
    else:
        lane.stripe_obj = _active_sub_snapshot('sub-current', status='active')
        lane.error = RuntimeError('firestore unavailable')

    response = _post_webhook()
    assert response.status_code == 503
    assert lane.current.model_dump_json() == before
    assert lane.calls == []


@pytest.mark.parametrize('ledger_enabled', [False, True])
@pytest.mark.parametrize('schedule_status', ['completed', 'canceled'])
def test_schedule_resource_missing_returns_200_without_overwriting(lane, monkeypatch, ledger_enabled, schedule_status):
    monkeypatch.setattr(payment, 'webhook_ledger_enabled', lambda: ledger_enabled)
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-current', current_period_end=NOW + 1000)
    before = lane.current.model_dump_json()
    lane.event = _schedule_webhook(f'subscription_schedule.{schedule_status}', schedule_status, sub_id='sub-current')

    def missing(*args, **kwargs):
        raise stripe.error.InvalidRequestError('No such subscription', 'id', code='resource_missing')

    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', missing)
    response = _post_webhook()
    assert response.status_code == 200
    assert response.json() == {'status': 'success'}
    assert lane.current.model_dump_json() == before
    assert lane.calls == []


@pytest.mark.parametrize('ledger_enabled', [False, True])
def test_schedule_completed_unlock_child_not_found_returns_503_and_replays_without_duplicating_effects(
    lane, monkeypatch, caplog, ledger_enabled
):
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'true' if ledger_enabled else 'false')
    ledger_db = StrictFirestore()
    if ledger_enabled:
        monkeypatch.setattr(ledger, '_client', lambda client: ledger_db)

    lane.owner = True
    lane.current = Subscription(
        plan=PlanType.plus,
        stripe_subscription_id='sub-current',
        current_period_end=NOW + 1000,
    )
    lane.stripe_obj = _active_sub_snapshot('sub-current', status='active', cancel_at_period_end=False)
    lane.event = _schedule_webhook('subscription_schedule.completed', 'completed', sub_id='sub-current')

    missing_child = {'active': True}

    def unlock_memories(uid):
        if missing_child['active']:
            raise payment.FirestoreNotFound('No document to update: users/fixture-user/memories/mem-deleted')
        lane.calls.append(('memories', (uid,)))

    monkeypatch.setattr(payment.memories_db, 'unlock_all_memories', unlock_memories)

    with caplog.at_level('WARNING'):
        first = _post_webhook()
    assert first.status_code == 503
    assert not any('not found in Firestore' in r.message for r in caplog.records)
    assert lane.current.plan == PlanType.unlimited_v2
    assert [name for name, _ in lane.calls] == ['write', 'credits', 'conversations']
    if ledger_enabled:
        receipt = next(v for path, v in ledger_db.rows.items() if path[0] == ledger.EVENT_COLLECTION)
        assert receipt['outcome'] == 'failed'

    missing_child['active'] = False
    replay = _post_webhook()
    assert replay.status_code == 200
    assert replay.json() == {'status': 'success'}

    names = [name for name, _ in lane.calls]
    assert names.count('write') == 1
    assert names.count('credits') == 1
    assert names.count('fair_use') == 1
    assert 'memories' in names
    assert 'actions' in names
    assert names.index('fair_use') > names.index('actions')
    if ledger_enabled:
        receipt = next(v for path, v in ledger_db.rows.items() if path[0] == ledger.EVENT_COLLECTION)
        assert receipt['outcome'] == 'acknowledged'
        assert receipt['attempt'] == 2


@pytest.mark.parametrize('ledger_enabled', [False, True])
def test_schedule_completed_missing_user_returns_200_without_unlock(lane, monkeypatch, caplog, ledger_enabled):
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'true' if ledger_enabled else 'false')
    ledger_db = StrictFirestore()
    if ledger_enabled:
        monkeypatch.setattr(ledger, '_client', lambda client: ledger_db)

    lane.owner = False
    lane.current = None
    lane.error = payment.FirestoreNotFound('No document to update: users/fixture-user')
    lane.stripe_obj = _active_sub_snapshot('sub-current', status='active', cancel_at_period_end=False)
    lane.event = _schedule_webhook('subscription_schedule.completed', 'completed', sub_id='sub-current')

    with caplog.at_level('WARNING'):
        response = _post_webhook()
    assert response.status_code == 200
    assert response.json() == {'status': 'success'}
    assert any('not found in Firestore' in r.message for r in caplog.records)
    assert lane.calls == []
    if ledger_enabled:
        receipt = next(v for path, v in ledger_db.rows.items() if path[0] == ledger.EVENT_COLLECTION)
        assert receipt['outcome'] == 'acknowledged'


def _recording_user_firestore(recorded_masks: list[list[str]], *, cancel_at_period_end: bool = False):
    class _Snapshot:
        exists = True
        id = UID

        def to_dict(self):
            return {
                'subscription': Subscription(
                    plan=PlanType.plus,
                    stripe_subscription_id='sub-current',
                    current_period_end=NOW + 1000,
                    cancel_at_period_end=cancel_at_period_end,
                ).model_dump(),
                'stripe_customer_id': 'cus-fixture',
                users_db.STRIPE_RENEWAL_FIELD: {
                    'subscription_id': 'sub-current',
                    'cancel_at_period_end': cancel_at_period_end,
                    'revision': 'rev-1',
                },
            }

    class _Document:
        def get(self, field_paths, **kwargs):
            recorded_masks.append(list(field_paths))
            return _Snapshot()

    class _Client:
        def collection(self, name):
            assert name == 'users'
            return self

        def document(self, uid):
            assert uid == UID
            return _Document()

    return _Client()


@pytest.mark.parametrize(
    'requested_fields',
    [
        ('stripe_customer_id', users_db.STRIPE_RENEWAL_FIELD),
        ('subscription', users_db.STRIPE_RENEWAL_FIELD, 'stripe_customer_id', 'stripe_customer_id'),
    ],
)
def test_get_existing_user_subscription_and_fields_deduplicates_field_mask(requested_fields):
    recorded_masks = []
    subscription, extra = users_db.get_existing_user_subscription_and_fields(
        UID, requested_fields, firestore_client=_recording_user_firestore(recorded_masks)
    )
    assert subscription is not None
    assert subscription.plan == PlanType.plus
    assert recorded_masks == [['subscription', users_db.STRIPE_RENEWAL_FIELD, 'stripe_customer_id']]
    assert len(recorded_masks[0]) == len(set(recorded_masks[0]))
    assert extra['stripe_customer_id'] == 'cus-fixture'
    assert extra[users_db.STRIPE_RENEWAL_FIELD]['revision'] == 'rev-1'


def test_guarded_schedule_prepare_reads_deduplicated_field_mask(lane, monkeypatch):
    lane.checkout_store.rows[SWITCH] = {'enabled': True, 'percent': 100}
    lane.current = Subscription(
        plan=PlanType.plus,
        stripe_subscription_id='sub-current',
        current_period_end=NOW + 1000,
        cancel_at_period_end=True,
    )
    recorded_masks = []
    renewal_updates = []

    def set_renewal(uid, sub_id, *, cancel_at_period_end, expected_revision):
        renewal_updates.append((uid, sub_id, cancel_at_period_end, expected_revision))
        lane.current = lane.current.model_copy(update={'cancel_at_period_end': cancel_at_period_end})
        return True

    monkeypatch.setattr(users_db, 'db', _recording_user_firestore(recorded_masks, cancel_at_period_end=True))
    monkeypatch.setattr(
        payment.users_db,
        'get_existing_user_subscription_and_fields',
        _REAL_GET_EXISTING_USER_SUBSCRIPTION_AND_FIELDS,
    )
    monkeypatch.setattr(users_db, 'set_stripe_renewal_state', set_renewal)
    lane.stripe_obj = _active_sub_snapshot('sub-current', status='active', cancel_at_period_end=False)
    lane.event = _schedule_webhook('subscription_schedule.canceled', 'canceled', sub_id='sub-current')

    response = _post_webhook()
    assert response.status_code == 200
    assert recorded_masks == [['subscription', users_db.STRIPE_RENEWAL_FIELD, 'stripe_customer_id']]
    assert len(recorded_masks[0]) == len(set(recorded_masks[0]))
    assert renewal_updates == [(UID, 'sub-current', False, 'rev-1')]

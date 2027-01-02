"""Subscription cancellation endpoints must re-raise HTTPException rather than masking as 500.

In routers/payment.py, cancel_app_subscription and cancel_subscription_endpoint explicitly raise
HTTPException with specific status codes (e.g. 404 for missing app subscription or invalid data,
and 400 for missing customer ID). Because HTTPException inherits from Exception, a generic
`except Exception as e:` catch-all without a preceding `except HTTPException: raise` swalllows
these intended client errors and masks them as internal server errors (500), breaking the API
contract and polluting server logs with false-positive alerts.

These tests verify that:
1. Expected HTTPException client errors (404, 400) propagate cleanly to the caller.
2. The source structure in routers/payment.py includes explicit `except HTTPException: raise`
   guards before generic `except Exception` blocks in both cancellation endpoints, matching
   upgrade_subscription_endpoint.
"""

import os
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import routers.payment as payment  # noqa: E402

PAYMENT_SOURCE = Path(__file__).resolve().parents[2] / 'routers' / 'payment.py'


def _source() -> str:
    return PAYMENT_SOURCE.read_text(encoding='utf-8')


def test_cancel_app_subscription_reraises_404_when_subscription_not_found():
    with (
        patch('routers.payment.find_app_subscription', return_value=None),
        patch.object(payment.apps_db, 'get_paid_app_subscription_ids', return_value=[]),
    ):
        with pytest.raises(HTTPException) as exc_info:
            payment.cancel_app_subscription('test_app_id', 'test_uid')
        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == 'Active subscription not found for this app'


def test_cancel_app_subscription_reraises_404_when_subscription_data_invalid():
    with patch('routers.payment.find_app_subscription', return_value={'id': None}):
        with pytest.raises(HTTPException) as exc_info:
            payment.cancel_app_subscription('test_app_id', 'test_uid')
        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == 'Invalid subscription data'


def test_cancel_subscription_endpoint_reraises_400_when_customer_id_missing():
    mock_sub = MagicMock()
    mock_sub.stripe_subscription_id = 'sub_123'
    with (
        patch('routers.payment.users_db.get_user_subscription', return_value=mock_sub),
        patch('routers.payment.users_db.stripe_renewal_state', return_value={'revision': 'revision_fixture'}),
        patch('routers.payment.users_db.set_user_cancellation_feedback'),
        patch('routers.payment.stripe.Subscription.retrieve', return_value={'customer': None}),
    ):
        with pytest.raises(HTTPException) as exc_info:
            payment.cancel_subscription_endpoint(payment.CancelSubscriptionRequest(), uid='test_uid')
        assert exc_info.value.status_code == 400
        assert exc_info.value.detail == 'No customer ID found for subscription.'


@pytest.fixture
def cancellation(monkeypatch):
    app = FastAPI()
    app.include_router(payment.router)
    app.dependency_overrides[payment.auth.get_current_user_uid] = lambda: 'test_uid'
    mocks = SimpleNamespace(
        client=TestClient(app),
        read=Mock(return_value=payment.Subscription(stripe_subscription_id='sub_123')),
        retrieve=Mock(return_value={'status': 'active', 'customer': 'cus_123'}),
        schedule=Mock(return_value={'phases': [{'start_date': 1, 'discounts': [{'coupon': 'old'}]}]}),
        release=Mock(),
        modify=Mock(return_value={'status': 'active', 'cancel_at_period_end': True}),
        update=Mock(return_value=True),
        clear=Mock(return_value=True),
        renewal_state=Mock(return_value={'revision': 'revision_fixture'}),
        feedback=Mock(),
    )
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda uid: 'cus_123')
    monkeypatch.setattr(payment.stripe.Subscription, 'search', MagicMock())
    monkeypatch.setattr(payment.stripe.Subscription, 'list', MagicMock())
    monkeypatch.setattr(payment.users_db, 'get_user_subscription', mocks.read)
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', mocks.retrieve)
    monkeypatch.setattr(payment.stripe.SubscriptionSchedule, 'retrieve', mocks.schedule)
    monkeypatch.setattr(payment.stripe.SubscriptionSchedule, 'release', mocks.release)
    monkeypatch.setattr(payment.stripe.Subscription, 'modify', mocks.modify)
    monkeypatch.setattr(payment.users_db, 'stripe_renewal_state', mocks.renewal_state)
    monkeypatch.setattr(payment.users_db, 'set_stripe_renewal_state', mocks.update)
    monkeypatch.setattr(payment.users_db, 'clear_stripe_renewal_state', mocks.clear)
    monkeypatch.setattr(payment.users_db, 'set_user_cancellation_feedback', mocks.feedback)
    return mocks


@pytest.mark.parametrize('status', ['canceled', 'incomplete_expired'])
def test_terminal_subscription_reconciles_without_a_stripe_write(cancellation, caplog, status):
    cancellation.retrieve.return_value = {'status': status}
    with caplog.at_level('INFO', logger=payment.logger.name):
        response = cancellation.client.delete('/v1/payments/subscription')

    assert response.status_code == 200
    assert response.json() == {'status': 'ok', 'message': 'Subscription already canceled.'}
    cancellation.read.assert_called_once_with('test_uid', read_only=True)
    cancellation.retrieve.assert_called_once_with('sub_123')
    cancellation.release.assert_not_called()
    cancellation.modify.assert_not_called()
    cancellation.clear.assert_called_once_with('test_uid', 'sub_123')
    cancellation.update.assert_not_called()
    assert [record.getMessage() for record in caplog.records if record.name == payment.logger.name] == [
        f'Subscription cancellation recorded: stripe_status={status}'
    ]


@pytest.mark.parametrize('scheduled', [False, True])
@pytest.mark.parametrize('terminal_race', [False, True])
def test_active_subscription_cancels_on_either_path(monkeypatch, cancellation, scheduled, terminal_race):
    if scheduled:
        end = int(time.time()) + 86400
        cancellation.retrieve.return_value.update(schedule='sub_sched_123', current_period_end=end)
        cancellation.schedule.return_value['phases'][0]['end_date'] = end
    if terminal_race:
        active = cancellation.retrieve.return_value
        # A scheduled cancel does not reread the subscription before its write.
        cancellation.retrieve.side_effect = [active, *([] if scheduled else [active]), {'status': 'canceled'}]

    def modify(*args, **kwargs):
        if terminal_race:
            raise payment.stripe.InvalidRequestError(
                'A canceled subscription can only update its cancellation_details and metadata',
                param=None,
                http_status=400,
                headers={'request-id': 'req_123'},
            )
        if scheduled:
            return {**cancellation.schedule.return_value, 'end_behavior': 'cancel'}
        return cancellation.modify.return_value

    if scheduled:
        monkeypatch.setattr(payment.stripe.SubscriptionSchedule, 'modify', Mock(side_effect=modify))
    else:
        cancellation.modify.side_effect = modify

    response = cancellation.client.delete('/v1/payments/subscription')
    assert response.status_code == 200
    message = 'Subscription already canceled.' if terminal_race else 'Subscription scheduled for cancellation.'
    assert response.json() == {'status': 'ok', 'message': message}
    cancellation.release.assert_not_called()
    if scheduled:
        payment.stripe.SubscriptionSchedule.modify.assert_called_once_with('sub_sched_123', end_behavior='cancel')
        cancellation.modify.assert_not_called()
    else:
        cancellation.modify.assert_called_once_with('sub_123', cancel_at_period_end=True, proration_behavior='none')
    if terminal_race:
        cancellation.clear.assert_called_once_with('test_uid', 'sub_123')
        cancellation.update.assert_not_called()
    else:
        cancellation.update.assert_called_once_with(
            'test_uid', 'sub_123', cancel_at_period_end=True, expected_revision='revision_fixture'
        )


@pytest.mark.parametrize(
    ('operation', 'error', 'expected_status'),
    [
        ('retrieve', payment.stripe.APIConnectionError('Stripe offline'), 500),
        ('modify', payment.stripe.APIError('Stripe offline', http_status=500), 500),
        ('modify', payment.stripe.RateLimitError('Stripe rate limited', http_status=429), 500),
        ('modify', payment.stripe.InvalidRequestError('Unrelated rejection', param=None, http_status=400), 500),
        (
            'retrieve',
            payment.stripe.InvalidRequestError('No such subscription', param=None, code='resource_missing'),
            404,
        ),
    ],
)
def test_stripe_failure_leaves_local_subscription_and_feedback_untouched(
    cancellation, operation, error, expected_status
):
    getattr(cancellation, operation).side_effect = error

    response = cancellation.client.request('DELETE', '/v1/payments/subscription', json={'reason': 'too_expensive'})

    assert response.status_code == expected_status
    cancellation.update.assert_not_called()
    cancellation.feedback.assert_not_called()


def test_unconfirmed_stripe_result_cannot_be_reported_as_success(cancellation):
    cancellation.modify.return_value['cancel_at_period_end'] = False

    response = cancellation.client.delete('/v1/payments/subscription')

    assert response.status_code == 503
    cancellation.update.assert_not_called()


def test_retry_repairs_local_state_for_an_already_scheduled_subscription(cancellation):
    cancellation.retrieve.return_value['cancel_at_period_end'] = True

    assert cancellation.client.delete('/v1/payments/subscription').status_code == 200
    cancellation.modify.assert_not_called()
    cancellation.update.assert_called_once_with(
        'test_uid', 'sub_123', cancel_at_period_end=True, expected_revision='revision_fixture'
    )


def _utc(*date):
    return int(datetime(*date, 9, 30, tzinfo=timezone.utc).timestamp())


def _running(interval, start, own_end, status='active', anchor=None, **fields):
    """A subscription as Stripe reports it: a fixed end within the period is its current_period_end too."""
    end = fields.get('cancel_at') or own_end
    return {
        'status': status,
        'customer': 'cus_123',
        'current_period_start': start,
        'current_period_end': min(end, own_end),
        'billing_cycle_anchor': anchor or start,
        'trial_end': own_end if status == 'trialing' else None,
        'cancel_at_period_end': False,
        'items': {'data': [{'price': {'recurring': {'interval': interval, 'interval_count': 1}}}]},
        **fields,
    }


PERIODS = [
    ('year', _utc(2027, 1, 11), _utc(2028, 1, 11), None),
    ('year', _utc(2028, 2, 29), _utc(2029, 2, 28), None),
    ('month', _utc(2027, 12, 15), _utc(2028, 1, 15), None),
    ('month', _utc(2027, 1, 31), _utc(2027, 2, 28), None),
    ('month', _utc(2027, 2, 28), _utc(2027, 3, 31), _utc(2027, 1, 31)),
]


@pytest.mark.parametrize('status', ['active', 'trialing', 'past_due'])
@pytest.mark.parametrize('interval,start,own_end,anchor', PERIODS)
def test_cancel_keeps_an_end_date_already_set_within_the_paid_period(
    cancellation, status, interval, start, own_end, anchor
):
    """Stripe answers cancel_at_period_end by moving such an end to the period's end and billing the added time."""
    cancellation.retrieve.return_value = _running(interval, start, own_end, status, anchor, cancel_at=start + 5 * 86400)

    for _ in range(2):
        response = cancellation.client.delete('/v1/payments/subscription')
        assert response.status_code == 200
        assert response.json() == {'status': 'ok', 'message': 'Subscription scheduled for cancellation.'}

    cancellation.modify.assert_not_called()
    cancellation.update.assert_called_with(
        'test_uid', 'sub_123', cancel_at_period_end=True, expected_revision='revision_fixture'
    )


@pytest.mark.parametrize('status', ['active', 'trialing', 'past_due'])
@pytest.mark.parametrize('interval,start,own_end,anchor', PERIODS)
def test_cancel_records_an_end_at_the_periods_own_end_as_an_ordinary_cancel(
    cancellation, status, interval, start, own_end, anchor
):
    """Left as a fixed end, the reader could not undo the cancel they just made."""
    cancellation.retrieve.return_value = _running(interval, start, own_end, status, anchor, cancel_at=own_end)

    assert cancellation.client.delete('/v1/payments/subscription').status_code == 200
    cancellation.modify.assert_called_once_with('sub_123', cancel_at_period_end=True, proration_behavior='none')


def test_cancel_keeps_a_fixed_end_when_the_period_cannot_be_worked_out(cancellation):
    mixed = _running('year', _utc(2027, 1, 11), _utc(2028, 1, 11), cancel_at=_utc(2028, 1, 11))
    mixed['items']['data'].append({'price': {'recurring': {'interval': 'month', 'interval_count': 1}}})
    cancellation.retrieve.return_value = mixed

    assert cancellation.client.delete('/v1/payments/subscription').status_code == 200
    cancellation.modify.assert_not_called()


def test_cancel_brings_an_end_date_after_the_paid_period_forward_without_proration(cancellation):
    period_end = int(time.time()) + 20 * 86400
    cancellation.retrieve.return_value.update(cancel_at=period_end + 180 * 86400, current_period_end=period_end)

    assert cancellation.client.delete('/v1/payments/subscription').status_code == 200
    cancellation.modify.assert_called_once_with('sub_123', cancel_at_period_end=True, proration_behavior='none')


def test_cancel_rereads_stripe_and_keeps_an_end_set_since_the_first_read(cancellation):
    period_end = int(time.time()) + 360 * 86400
    before = {**cancellation.retrieve.return_value, 'current_period_end': period_end}
    refunded = {**before, 'cancel_at': period_end - 86400, 'current_period_end': period_end - 86400}
    cancellation.retrieve.side_effect = [before, refunded]

    assert cancellation.client.delete('/v1/payments/subscription').status_code == 200
    cancellation.modify.assert_not_called()


def test_replacement_during_stripe_confirmation_surfaces_conflict(cancellation):
    cancellation.update.return_value = False

    assert cancellation.client.delete('/v1/payments/subscription').status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize('live_cancelled', [True, False])
async def test_renewal_webhook_uses_live_stripe_state_and_local_revision(monkeypatch, live_cancelled):
    monkeypatch.setattr(payment, 'stripe_binding_guard_state', lambda uid: 'legacy')
    monkeypatch.setattr(payment.users_db, 'get_existing_user_subscription_and_fields', lambda uid, fields: (None, {}))
    monkeypatch.setattr(payment, 'record_subscription_event', Mock())
    monkeypatch.setattr(payment, '_deletion_webhook_blocks_entitlement', AsyncMock(return_value=False))
    monkeypatch.setattr(payment, '_cancel_grace_window_open', Mock(return_value=False))
    monkeypatch.setattr(payment, '_build_subscription_from_stripe_object', Mock(return_value=None))
    monkeypatch.setattr(
        payment.users_db,
        'stripe_renewal_state',
        Mock(return_value={'subscription_id': 'sub_fixture', 'revision': 'revision_fixture'}),
    )
    retrieve = Mock(return_value={'status': 'active', 'cancel_at_period_end': live_cancelled})
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', retrieve)
    write = Mock(return_value=True)
    monkeypatch.setattr(payment.users_db, 'set_stripe_renewal_state', write)
    event = {
        'type': 'customer.subscription.updated',
        'data': {
            'object': {
                'id': 'sub_fixture',
                'metadata': {'uid': 'fixture'},
                'status': 'active',
                'cancel_at_period_end': not live_cancelled,
            },
            'previous_attributes': {'cancel_at_period_end': live_cancelled},
        },
    }

    assert (await payment._handle_stripe_event(event))['status'] == 'success'
    retrieve.assert_called_once_with('sub_fixture')
    write.assert_called_once_with(
        'fixture', 'sub_fixture', cancel_at_period_end=live_cancelled, expected_revision='revision_fixture'
    )


def test_cancel_app_subscription_source_has_http_exception_reraise():
    source = _source()
    start = source.index('def cancel_app_subscription(')
    end = source.index('\n@router.', start + 1) if '\n@router.' in source[start + 1 :] else len(source)
    func_source = source[start:end]

    assert 'except HTTPException:\n        raise' in func_source
    http_pos = func_source.index('except HTTPException:')
    generic_pos = func_source.index('except Exception as e:')
    assert http_pos < generic_pos, 'except HTTPException must precede generic except Exception'


def test_cancel_subscription_endpoint_source_has_http_exception_reraise():
    source = _source()
    start = source.index('def cancel_subscription_endpoint(')
    end = source.index('\n@router.', start + 1) if '\n@router.' in source[start + 1 :] else len(source)
    func_source = source[start:end]

    assert 'except HTTPException:\n        raise' in func_source
    http_pos = func_source.index('except HTTPException:')
    generic_pos = func_source.index('except Exception as e:')
    assert http_pos < generic_pos, 'except HTTPException must precede generic except Exception'


def test_duplicate_plans_retry_only_unconfirmed_and_keep_marketplace_and_other_owners(cancellation):
    def sub(sid, customer='cus_123', **metadata):
        return {'id': sid, 'status': 'active', 'customer': customer, 'metadata': metadata}

    stored = sub('sub_123', uid='test_uid')
    legacy = sub('sub_legacy')
    separate = sub('sub_other', 'cus_other', uid='test_uid')
    app = sub('sub_app', uid='test_uid', app_id='app_fixture')
    foreign = sub('sub_foreign', uid='different')
    rows = {row['id']: row for row in (stored, legacy, separate, app, foreign)}
    payment.stripe.Subscription.search.return_value.auto_paging_iter.return_value = [stored, separate, app]
    payment.stripe.Subscription.list.return_value.auto_paging_iter.return_value = [stored, legacy, foreign, app]
    cancellation.retrieve.side_effect = rows.__getitem__
    writes = []

    def modify(sid, **kwargs):
        writes.append(sid)
        if sid != 'sub_other' or writes.count(sid) > 1:
            rows[sid].update(kwargs)
        return rows[sid]

    cancellation.modify.side_effect = modify
    assert cancellation.client.delete('/v1/payments/subscription').status_code == 503
    cancellation.update.assert_not_called()
    assert cancellation.client.delete('/v1/payments/subscription').status_code == 200
    assert writes == ['sub_legacy', 'sub_other', 'sub_other', 'sub_123']
    cancellation.update.assert_called_once()


@pytest.mark.parametrize('failed, working', [('search', 'list'), ('list', 'search')])
def test_discovery_failure_cancels_known_targets_before_retry(cancellation, failed, working):
    getattr(payment.stripe.Subscription, failed).side_effect = payment.stripe.APIConnectionError('offline')
    live = {'id': 'sub_extra', 'customer': 'cus_123', 'status': 'active', 'metadata': {'uid': 'test_uid'}}
    getattr(payment.stripe.Subscription, working).return_value.auto_paging_iter.return_value = [live]
    assert cancellation.client.delete('/v1/payments/subscription').status_code == 503
    assert [call.args[0] for call in cancellation.modify.call_args_list] == ['sub_extra', 'sub_123']
    cancellation.update.assert_called_once()


def test_missing_stripe_record_does_not_hide_confirmed_cancellation(cancellation):
    live = {'id': 'sub_extra', 'customer': 'cus_123', 'status': 'active'}
    missing = payment.stripe.InvalidRequestError('missing', 'id', code='resource_missing', http_status=404)
    cancellation.retrieve.side_effect = [missing, live, live]
    payment.stripe.Subscription.list.return_value.auto_paging_iter.return_value = [live]
    assert cancellation.client.delete('/v1/payments/subscription').status_code == 200
    cancellation.modify.assert_called_once_with('sub_extra', cancel_at_period_end=True, proration_behavior='none')
    cancellation.update.assert_not_called()


def test_missing_pointer_still_reaches_legacy_customer_subscription(cancellation):
    cancellation.read.return_value = payment.Subscription()
    live = {'id': 'sub_legacy', 'customer': 'cus_123', 'status': 'active'}
    payment.stripe.Subscription.list.return_value.auto_paging_iter.return_value = [live]
    cancellation.retrieve.return_value = live
    assert cancellation.client.delete('/v1/payments/subscription').status_code == 200
    cancellation.modify.assert_called_once_with('sub_legacy', cancel_at_period_end=True, proration_behavior='none')
    cancellation.update.assert_not_called()

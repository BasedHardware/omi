"""A refused prepaid code leaves its kind and a closed reason in the log, and nothing the person typed."""

import io
import json
import logging

import pytest
import stripe
from google.api_core.exceptions import ServiceUnavailable

import omi_logging
from database import auth as auth_db
from tests.unit.test_play_billing import UID, env  # noqa: F401
from tests.unit.test_play_prepaid_code_entry import ANDROID_PLAY, REDEEM, client, real_redeem  # noqa: F401
from tests.unit.test_prepaid_code_redemption import world  # noqa: F401
from utils import prepaid_code_redemption as redemption

PRIVATE = [
    'jane.doe@example.com',
    'pro199@example.com',
    'omi-jane@example.com',
    '+1 (415) 555-0132',
    'PRO +14155550132',
    'my card is 4242 4242 4242 4242',
    'OMI-ключ',
    'OMIYEAR199\nkind=PRO reason=code_used',
    'professor',
]


@pytest.fixture
def output():
    """Everything the process writes under the production logging setup."""
    names = ['', *omi_logging.LOGGER_LEVELS]
    saved = [(log, log.handlers[:], log.filters[:], log.level, log.propagate, log.disabled)
             for log in map(logging.getLogger, names)]  # fmt: skip
    out = io.StringIO()
    omi_logging.configure_logging('backend', default_format='text', access_policy='platform', stdout=out, stderr=out)
    yield out
    for log, handlers, filters, level, propagate, disabled in saved:
        log.handlers[:], log.filters[:] = handlers, filters
        log.setLevel(level)
        log.propagate, log.disabled = propagate, disabled


def _refuse(real_redeem, code):
    return real_redeem.client.http.post(REDEEM, json={'code': code}, headers=ANDROID_PLAY)


def _refusals(output):
    return [line.split('prepaid_code_refused ')[1] for line in output.getvalue().splitlines() if '_refused ' in line]


@pytest.mark.parametrize('text', PRIVATE)
def test_free_text_becomes_other_and_is_never_written(real_redeem, output, text):
    response = _refuse(real_redeem, text)
    assert (response.status_code, response.json()) == (400, {'detail': 'invalid_code'})
    assert _refusals(output) == ['kind=other reason=invalid_code']
    written = output.getvalue().lower()
    for part in (text, redemption.normalize_code(text), UID, *(p for p in text.split() if len(p) > 3)):
        assert part.lower() not in written or part == 'kind=PRO'


@pytest.mark.parametrize(
    'code,kind',
    [
        ('OMIYEAR199', 'OMIYEAR'),
        (' omiyear 199 ', 'OMIYEAR'),
        ('OMI-TRYBE-ZZZZ9999', 'OMI-'),
        ('LATESHIP-ZZZZ9999', 'LATESHIP'),
        ('PRO199JAN', 'PRO'),
        ('SUMMER', 'other'),
    ],
)
def test_the_kind_is_logged_without_the_code(real_redeem, output, code, kind):
    assert _refuse(real_redeem, code).status_code == 400
    assert _refusals(output) == [f'kind={kind} reason=invalid_code']
    assert code.strip() not in output.getvalue() and 'ZZZZ9999' not in output.getvalue()


@pytest.mark.parametrize(
    'error,reason,status',
    [
        (stripe.InvalidRequestError(f'Promotion code jane@example.com has expired {UID}', 'x'), 'code_expired', 400),
        (stripe.APIConnectionError(f'jane@example.com {UID}'), 'try_again', 503),
    ],
)
def test_stripe_text_and_reader_stay_out_of_the_error_log(real_redeem, output, error, reason, status):
    real_redeem.world.stripe.fail_create = error
    response = _refuse(real_redeem, 'OMI-TRYBE-ABCD1234')
    assert (response.status_code, response.json()) == (status, {'detail': reason})
    assert _refusals(output) == [f'kind=OMI- reason={reason}']
    assert type(error).__name__ in output.getvalue()
    for private in ('jane@example.com', UID, 'ABCD1234'):
        assert private not in output.getvalue()


def test_a_lookup_failure_is_counted_as_try_again(real_redeem, output, monkeypatch):
    def fail(**_):
        raise stripe.APIConnectionError(f'jane@example.com {UID}')

    monkeypatch.setattr(real_redeem.world.stripe.PromotionCode, 'list', fail)
    response = _refuse(real_redeem, 'jane@example.com')
    assert (response.status_code, response.json()) == (503, {'detail': 'try_again'})
    assert _refusals(output) == ['kind=other reason=try_again']
    assert 'jane@example.com' not in output.getvalue() and UID not in output.getvalue()


def test_a_failed_release_after_a_stripe_refusal_keeps_stripe_text_out(real_redeem, output, monkeypatch):
    real_redeem.world.stripe.fail_create = stripe.InvalidRequestError(f'No such code jane@example.com {UID}', 'x')

    def fail(_promotion_code_id):
        raise ServiceUnavailable(f'documents/users/{UID}')

    monkeypatch.setattr(redemption.redemptions_db, 'release', fail)
    response = _refuse(real_redeem, 'OMI-TRYBE-ABCD1234')
    assert (response.status_code, response.json()) == (400, {'detail': 'invalid_code'})
    assert _refusals(output) == ['kind=OMI- reason=invalid_code']
    assert 'claim release failed: ServiceUnavailable' in output.getvalue()
    assert 'jane@example.com' not in output.getvalue() and UID not in output.getvalue()


def test_a_storage_failure_asks_to_retry_without_naming_the_reader(real_redeem, output, monkeypatch):
    def fail(*_, **__):
        raise ServiceUnavailable(f'documents/users/{UID}')

    monkeypatch.setattr(redemption.users_db, 'get_existing_user_subscription_and_fields', fail)
    response = _refuse(real_redeem, 'OMI-TRYBE-ABCD1234')
    assert (response.status_code, response.json()) == (503, {'detail': 'try_again'})
    assert _refusals(output) == ['kind=OMI- reason=try_again']
    assert 'Storage error redeeming prepaid code: ServiceUnavailable' in output.getvalue()
    assert UID not in output.getvalue() and 'ABCD1234' not in output.getvalue()


def test_a_failed_firebase_read_does_not_name_the_reader(output, monkeypatch):
    def fail(uid):
        raise ValueError(f'No user record found for the provided user ID: {uid}.')

    monkeypatch.setattr(auth_db, '_firebase_get_user', fail)
    assert auth_db.get_user_from_uid(UID) is None
    assert 'Firebase user read failed: ValueError' in output.getvalue() and UID not in output.getvalue()


def test_a_redeemed_code_writes_no_refusal(real_redeem, output):
    assert _refuse(real_redeem, 'OMI-TRYBE-ABCD1234').status_code == 200
    assert _refusals(output) == []


def test_the_success_and_recovery_lines_name_the_account_only_by_its_id(real_redeem, output, monkeypatch):
    """Both keep the account id on purpose: a person repairs the plan by it."""
    assert _refuse(real_redeem, 'OMI-TRYBE-ABCD1234').status_code == 200

    def fail(_subscription_id):
        raise stripe.APIConnectionError('OMI-TRYBE-ABCD1234 jane@example.com +14155550132')

    monkeypatch.setattr(real_redeem.world.stripe.Subscription, 'retrieve', fail, raising=False)
    redemption._protect_code(UID, 'promo_1', 'sub_1', {'customer': 'cus_1'}, 1)
    written = output.getvalue()
    assert 'Redeemed prepaid code promo' in written and f'for {UID} (' in written
    assert f'prepaid_trial_recovery uid={UID} receipt=promo_1 error=APIConnectionError' in written
    for private in ('ABCD1234', 'jane', '4155550132', '@'):
        assert private not in written


def test_an_unlisted_reason_is_not_written(output):
    redemption.log_refusal('PRO199JAN', 'jane@example.com')
    assert _refusals(output) == ['kind=PRO reason=other']


def test_the_real_stripe_client_does_not_write_the_typed_code(output, monkeypatch):
    urls = []

    class Http(stripe.HTTPClient):
        name = 'fake'

        def request(self, method, url, headers, post_data=None):
            urls.append(url)
            return json.dumps({'object': 'list', 'data': [], 'has_more': False}), 200, {}

    monkeypatch.setattr(stripe, 'api_key', 'sk_test_fixture')
    monkeypatch.setattr(stripe, 'default_http_client', Http())
    with pytest.raises(redemption.PrepaidCodeError):
        redemption._promotion('jane.doe@example.com')
    assert len(urls) == 1 and 'jane.doe' in urls[0]
    assert 'jane.doe' not in output.getvalue()

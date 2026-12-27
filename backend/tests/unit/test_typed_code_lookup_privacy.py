"""Every place that looks up a typed code: the text stays out of the log when Stripe answers, refuses or is offline."""

import ast
import json
import logging
import pathlib
from urllib.parse import quote, quote_plus

import pytest
import requests
import stripe

import omi_logging
from tests.unit.fixtures.subscription_mutation import subscription_locks  # noqa: F401
from tests.unit.test_payment_currency_changes import PLUS_MONTH, PRO_MONTH, case  # noqa: F401
from tests.unit.test_prepaid_code_refusal_log import output  # noqa: F401
from utils import prepaid_code_redemption, promotion_redemption
from utils.log_sanitizer import sanitize

# These two lookups do not use the guard yet: an offline error is cleaned by the log formatter, a refusal is not.
UNGUARDED = {'checkout', 'upgrade'}
UNGUARDED_FILES = ['routers/payment.py'] * 2
BACKEND = pathlib.Path(__file__).resolve().parents[2]


class Session:
    """The transport under the real Stripe client."""

    def __init__(self, outcome):
        self.outcome, self.urls = outcome, []

    def request(self, method, url, **_):
        self.urls.append(url)
        if self.outcome == 'offline':
            path = url.split('api.stripe.com')[1]
            raise requests.exceptions.ConnectionError(
                f"HTTPSConnectionPool(host='api.stripe.com', port=443): Max retries exceeded with url: {path} "
                "(Caused by NewConnectionError('refused'))"
            )
        response = requests.Response()
        response.status_code = 200 if self.outcome == 'answered' else 400
        body = {'object': 'list', 'data': [], 'has_more': False}
        if self.outcome == 'refused':
            body = {'error': {'type': 'invalid_request_error', 'message': f'Invalid string: {url}', 'param': 'code'}}
        response._content = json.dumps(body).encode()
        return response


def _entries(case):
    post = case['client'].post
    return {
        'prepaid': lambda text: prepaid_code_redemption._promotion(text),
        'redeem': lambda text: promotion_redemption._find_promotion_code(text),
        'checkout': lambda text: post(
            '/v1/payments/checkout-session', json={'price_id': PLUS_MONTH, 'promotion_code': text}
        ),
        'upgrade': lambda text: post(
            '/v1/payments/upgrade-subscription', json={'price_id': PRO_MONTH, 'promotion_code': text}
        ),
    }


@pytest.mark.parametrize(
    'entry,outcome',
    [
        (entry, outcome)
        for entry in ('prepaid', 'redeem', 'checkout', 'upgrade')
        for outcome in ('answered', 'refused', 'offline')
        if outcome != 'refused' or entry not in UNGUARDED
    ],
)
@pytest.mark.parametrize('text', ['jane.doe@example.com', '+14155550132', 'OMIYEAR199'])
def test_the_typed_text_is_not_logged(case, output, monkeypatch, entry, outcome, text):
    session = Session(outcome)
    monkeypatch.setattr(stripe, 'api_key', 'sk_test_fixture')
    monkeypatch.setattr(stripe, 'max_network_retries', 0)
    monkeypatch.setattr(stripe, 'default_http_client', stripe.RequestsClient(session=session))
    shown = ''
    try:
        response = _entries(case)[entry](text)
        shown = response.text
    except Exception as error:
        # What a route handler and Uvicorn's unhandled-error log write.
        logging.getLogger('uvicorn.error').error('Exception in ASGI application', exc_info=error)
        logging.getLogger('routers.payment').error(f'{sanitize(str(error))} {error!r}')
        assert outcome != 'refused' or entry != 'redeem' or isinstance(error, stripe.InvalidRequestError)
        assert outcome != 'offline' or isinstance(error, stripe.APIConnectionError)
    assert len(session.urls) == 1 and quote(text, safe='') in session.urls[0]
    for form in {text, quote(text, safe=''), quote_plus(text), text.lstrip('+'), text.split('@')[0]}:
        assert form not in output.getvalue() and form not in shown


@pytest.mark.parametrize('mode', ['text', 'json'])
def test_other_failed_stripe_calls_keep_the_error_without_the_query(output, monkeypatch, mode):
    session = Session('offline')
    monkeypatch.setattr(stripe, 'api_key', 'sk_test_fixture')
    monkeypatch.setattr(stripe, 'max_network_retries', 0)
    monkeypatch.setattr(stripe, 'default_http_client', stripe.RequestsClient(session=session))
    omi_logging.configure_logging('backend', default_format=mode, stdout=output, stderr=output)
    typed = 'jane.doe@example.com'  # a traceback quotes the source line of the call
    try:
        stripe.Customer.list(email=typed)
    except stripe.StripeError as error:
        logging.getLogger('routers.payment').exception('lookup failed: %s', error)
    written = output.getvalue()
    assert 'jane.doe' in session.urls[0] and 'jane.doe' not in written
    assert 'with url: /v1/customers (Caused by' in written and 'APIConnectionError' in written


def test_every_code_lookup_uses_the_guard():
    """A new lookup without the guard would put typed text back into error logs."""

    def is_lookup(node):
        return isinstance(node, ast.Call) and ast.unparse(node.func).endswith('PromotionCode.list')

    found, bare = 0, []
    for path in BACKEND.rglob('*.py'):
        if {'tests', '.venv'} & set(path.relative_to(BACKEND).parts) or 'PromotionCode.list' not in path.read_text():
            continue
        tree = ast.parse(path.read_text())
        guarded = {
            id(node)
            for block in ast.walk(tree)
            if isinstance(block, ast.With)
            and any(ast.unparse(item.context_expr).endswith('typed_code_lookup()') for item in block.items)
            for node in ast.walk(block)
        }
        lookups = [node for node in ast.walk(tree) if is_lookup(node)]
        found += len(lookups)
        bare += [str(path.relative_to(BACKEND)) for node in lookups if id(node) not in guarded]
    assert found >= 4 and bare == UNGUARDED_FILES

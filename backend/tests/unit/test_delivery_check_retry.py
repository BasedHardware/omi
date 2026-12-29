import asyncio
import threading
from unittest.mock import Mock, call

import pytest
from prometheus_client import REGISTRY

from utils import webhook_delivery
from utils.webhook_delivery import DeliveryBlocked, DeliveryCheckUnavailable, check_delivery


@pytest.fixture
def lookup(monkeypatch):
    monkeypatch.setattr(webhook_delivery, 'CHECK_AGAIN_SECONDS', 0)
    read = Mock()
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', read)
    return read


def _counts():
    return {
        result: REGISTRY.get_sample_value(
            'omi_webhook_delivery_checks_total', {'event_type': 'app_conversation', 'result': result}
        )
        for result in ('allowed', 'blocked', 'unavailable')
    }


def _check(again=True):
    before = _counts()
    try:
        asyncio.run(check_delivery('uid', event_type='app_conversation', again=again))
        outcome = 'allowed'
    except DeliveryBlocked:
        outcome = 'blocked'
    except DeliveryCheckUnavailable:
        outcome = 'unavailable'
    # One send counts once, whatever the number of reads.
    assert {k: v - before[k] for k, v in _counts().items() if v != before[k]} == {outcome: 1}
    return outcome


@pytest.mark.parametrize(
    ('answers', 'outcome'),
    [
        ([False], 'allowed'),
        ([RuntimeError(), False], 'allowed'),
        ([RuntimeError(), True], 'blocked'),
        ([RuntimeError(), RuntimeError()], 'unavailable'),
    ],
)
def test_a_failed_check_is_read_once_more(lookup, answers, outcome):
    lookup.side_effect = answers
    assert _check() == outcome
    assert lookup.call_args_list == [call('uid', fresh=True)] * len(answers)


def test_a_blocked_account_is_not_read_again(lookup):
    lookup.return_value = True
    assert _check() == 'blocked'
    assert lookup.call_count == 1


def test_other_senders_read_once(lookup):
    lookup.side_effect = [RuntimeError(), False]
    assert _check(again=False) == 'unavailable'
    assert lookup.call_count == 1


def test_a_slow_first_read_is_followed_by_a_second(lookup, monkeypatch):
    release = threading.Event()
    real = asyncio.timeout
    monkeypatch.setattr(webhook_delivery.asyncio, 'timeout', lambda _seconds: real(0.05))
    answers = iter([lambda: release.wait(5), lambda: False])
    lookup.side_effect = lambda uid, fresh: next(answers)()
    try:
        assert _check() == 'allowed'
    finally:
        release.set()
    assert lookup.call_count == 2

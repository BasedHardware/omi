"""Where the automatic move to monthly is attached: Stripe's ``invoice.payment_failed`` event in the
webhook, and the notifications job's push pass. Real webhook handler and job function; the runner and
the pass themselves are covered in tests/unit/test_auto_monthly_runner.py."""

import os

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)
os.environ.setdefault("OPENAI_API_KEY", "test-openai-key-not-real")

import asyncio

import pytest
from fastapi import BackgroundTasks

import routers.payment as payment
import utils.other.notifications as notifications
from utils import auto_monthly_runner

INVOICE = {'id': 'in_yearly', 'subscription': 'sub_1', 'billing_reason': 'subscription_cycle', 'attempt_count': 5}


class _Request:
    @staticmethod
    async def body():
        return b'{}'


@pytest.fixture
def handled(monkeypatch):
    calls = []
    event = {'id': 'evt_1', 'type': 'invoice.payment_failed', 'data': {'object': dict(INVOICE)}}
    monkeypatch.setattr(payment.stripe_utils, 'parse_event', lambda payload, sig: event)
    monkeypatch.setattr(auto_monthly_runner, 'handle_payment_failed', lambda invoice: calls.append(invoice) or 'paid')
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', lambda *a, **k: pytest.fail('no Stripe read here'))
    monkeypatch.setattr(payment.stripe.Invoice, 'retrieve', lambda *a, **k: pytest.fail('no Stripe read here'))
    return calls


def test_without_an_active_rule_a_failed_payment_event_does_nothing(handled, monkeypatch):
    monkeypatch.setattr(auto_monthly_runner, 'rule_active', lambda: False)
    assert asyncio.run(payment.stripe_webhook(_Request(), 'sig')) == {"status": "success"}
    assert handled == []


def test_no_flag_store_means_no_rule(handled):
    # Nothing is patched: this process has no flag store, as a deployment without the rule.
    assert auto_monthly_runner.rule_active() is False
    assert asyncio.run(payment.stripe_webhook(_Request(), 'sig')) == {"status": "success"}
    assert handled == []


def test_with_an_active_rule_the_event_reaches_the_runner_after_the_answer(handled, monkeypatch):
    monkeypatch.setattr(auto_monthly_runner, 'rule_active', lambda: True)
    tasks = BackgroundTasks()
    assert asyncio.run(payment.stripe_webhook(_Request(), 'sig', tasks)) == {"status": "success"}
    assert handled == []  # Stripe is answered first
    asyncio.run(tasks())
    assert handled == [INVOICE]


def test_without_background_tasks_the_runner_runs_inline(handled, monkeypatch):
    monkeypatch.setattr(auto_monthly_runner, 'rule_active', lambda: True)
    assert asyncio.run(payment.stripe_webhook(_Request(), 'sig')) == {"status": "success"}
    assert handled == [INVOICE]


# --- the notifications job ----------------------------------------------------------------------


def test_the_job_runs_the_push_pass_and_survives_its_failure(monkeypatch):
    ran = []

    async def run_pass():
        ran.append('pass')
        raise RuntimeError('redis down')

    monkeypatch.setattr(notifications, 'run_auto_monthly_pushes', run_pass)
    asyncio.run(notifications._run_auto_monthly_pushes(silent_timed_out=False))
    assert ran == ['pass']
    asyncio.run(notifications._run_auto_monthly_pushes(silent_timed_out=True))
    assert ran == ['pass']  # skipped for a tick, like the trial pass


def test_the_push_pass_is_part_of_the_jobs_push_passes(monkeypatch):
    order = []

    async def trial(silent_timed_out):
        order.append('trial')

    async def auto(silent_timed_out):
        order.append('auto_monthly')

    async def summary(run_locked):
        order.append('summary')

    monkeypatch.setattr(notifications, 'silent_device_push_mode', lambda: notifications.SILENT_DEVICE_MODE_OFF)
    monkeypatch.setattr(notifications, '_run_trial_decline_deferred_push', trial)
    monkeypatch.setattr(notifications, '_run_auto_monthly_pushes', auto)
    monkeypatch.setattr(notifications, 'run_summary_ready_pass', summary)
    asyncio.run(notifications._run_push_passes(True))
    assert order == ['trial', 'auto_monthly', 'summary']
    order.clear()
    asyncio.run(notifications._run_push_passes(False))
    assert order == []  # no pass without the job's run lock

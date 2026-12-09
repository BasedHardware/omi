"""Operator drill harness for the Go queue-erase barrier (scripts/erase_barrier_drill.py).

Injected barrier modules and clocks only: no Firestore, no network, no worker.
The drill's live path is exercised by the SCA-3883 runbook, not by this test.
"""

from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest

from scripts import erase_barrier_drill as drill

NOW = datetime(2026, 12, 9, 1, 0, tzinfo=timezone.utc)
PIN = 'bc63e993453db16f561636213492641441614cc3334787ceca1c2d2bad530cda'


@pytest.fixture
def unarmed(monkeypatch):
    monkeypatch.setattr(drill.barrier, 'go_queue_erase_required', lambda: False)


class FakeBarrier:
    class EraseUnavailable(RuntimeError):
        pass

    def __init__(self):
        self.calls = []

    def _erase_at_worker(self, uid, job_id, claim):
        self.calls.append((uid, job_id, claim))


def test_approved_tenant_requires_prefix_and_approval(monkeypatch, unarmed):
    monkeypatch.setenv(drill.APPROVAL_ENV, '1')
    assert drill.approved_tenant('erase-drill-20261209-a') == 'erase-drill-20261209-a'
    with pytest.raises(drill.DrillRefused):
        drill.approved_tenant('someone-else')
    monkeypatch.delenv(drill.APPROVAL_ENV)
    with pytest.raises(drill.DrillRefused):
        drill.approved_tenant('erase-drill-20261209-a')


def test_approved_tenant_refuses_an_armed_executor(monkeypatch):
    monkeypatch.setenv(drill.APPROVAL_ENV, '1')
    monkeypatch.setattr(drill.barrier, 'go_queue_erase_required', lambda: True)
    with pytest.raises(drill.DrillRefused, match='GO_QUEUE_ERASE_REQUIRED'):
        drill.approved_tenant('erase-drill-20261209-a')


def test_worker_unavailable_fault_fails_before_any_call():
    fake = FakeBarrier()
    drill.install_fault('fenced', fake)
    with pytest.raises(FakeBarrier.EraseUnavailable):
        fake._erase_at_worker('tenant', 'job', 'claim')
    assert fake.calls == []


def test_ack_loss_fault_calls_the_worker_then_fails():
    fake = FakeBarrier()
    drill.install_fault('recovery', fake)
    with pytest.raises(FakeBarrier.EraseUnavailable, match='after commit'):
        fake._erase_at_worker('tenant', 'job', 'claim')
    assert fake.calls == [('tenant', 'job', 'claim')]


def test_fenced_failures_accepts_armed_without_receipt():
    marker = {
        drill.go_erase_db.ARMED_AT: NOW,
        drill.go_erase_db.RECEIPT_AT: None,
        drill.go_erase_db.WIPE_AT: None,
        'wipe_status': 'running',
    }
    assert drill.fenced_failures(marker) == []


@pytest.mark.parametrize('field', [drill.go_erase_db.RECEIPT_AT, drill.go_erase_db.WIPE_AT])
def test_fenced_failures_rejects_a_receipt_or_wipe(field):
    marker = {
        drill.go_erase_db.ARMED_AT: NOW,
        drill.go_erase_db.RECEIPT_AT: None,
        drill.go_erase_db.WIPE_AT: None,
        'wipe_status': 'running',
        field: NOW,
    }
    assert drill.fenced_failures(marker)


def test_fenced_failures_requires_the_arm_and_running_status():
    assert drill.fenced_failures({}) == ['marker missing']
    marker = {'wipe_status': 'completed'}
    problems = drill.fenced_failures(marker)
    assert 'go_queue_erase_armed_at missing' in problems
    assert any('wipe_status' in problem for problem in problems)


def test_completed_failures_requires_receipt_before_wipe():
    marker = {
        drill.go_erase_db.RECEIPT_AT: NOW + timedelta(seconds=5),
        drill.go_erase_db.WIPE_AT: NOW,
        drill.go_erase_db.PATH: 'workerd',
    }
    problems = drill.completed_failures(marker, 'workerd')
    assert 'wipe start precedes the committed receipt' in problems


def test_completed_failures_requires_the_expected_path():
    marker = {
        drill.go_erase_db.RECEIPT_AT: NOW,
        drill.go_erase_db.WIPE_AT: NOW + timedelta(seconds=1),
        drill.go_erase_db.PATH: 'workerd',
    }
    assert drill.completed_failures(marker, 'postgres', PIN) == [
        "path is 'workerd', expected 'postgres'",
        'recovery receipt is not bound to the verified queue pin',
    ]


def test_completed_failures_binds_the_recovery_receipt_to_the_pin():
    marker = {
        drill.go_erase_db.RECEIPT_AT: NOW,
        drill.go_erase_db.WIPE_AT: NOW + timedelta(seconds=1),
        drill.go_erase_db.PATH: 'postgres',
        drill.go_erase_db.RECOVERY_QUEUE_ID: PIN,
    }
    assert drill.completed_failures(marker, 'postgres', PIN) == []


def test_wrong_pin_is_well_formed_but_different():
    wrong = drill.wrong_pin(PIN)
    assert drill.PIN_PATTERN.fullmatch(wrong)
    assert wrong != PIN
    assert wrong[1:] == PIN[1:]


def test_recovery_pin_is_required_for_recovery_phases(monkeypatch):
    monkeypatch.delenv('GO_QUEUE_ERASE_RECOVERY_QUEUE_ID', raising=False)
    with pytest.raises(drill.DrillRefused, match='writer pin'):
        drill.configure_recovery('recovery', None)
    assert drill.configure_recovery('recovery', PIN) == PIN
    assert drill.wrong_pin(PIN) == drill.configure_recovery('wrong-pin', PIN)


def test_fenced_phase_clears_any_recovery_pin(monkeypatch):
    monkeypatch.setenv('GO_QUEUE_ERASE_RECOVERY_QUEUE_ID', PIN)
    assert drill.configure_recovery('fenced', PIN) is None
    assert drill.os.environ.get('GO_QUEUE_ERASE_RECOVERY_QUEUE_ID') is None


def test_each_phase_selects_its_fault():
    assert drill.PHASE_FAULT == {
        'route': 'none',
        'fenced': 'worker-unavailable',
        'inverse': 'none',
        'recovery': 'ack-loss',
        'wrong-pin': 'ack-loss',
    }


def test_ack_loss_reports_the_commit_before_failing():
    fake = FakeBarrier()
    committed = []
    drill.install_fault('recovery', fake, on_commit=lambda: committed.append(True))
    with pytest.raises(FakeBarrier.EraseUnavailable):
        fake._erase_at_worker('tenant', 'job', 'claim')
    assert committed == [True]


def fenced_marker() -> dict:
    return {
        drill.go_erase_db.ARMED_AT: NOW,
        drill.go_erase_db.RECEIPT_AT: None,
        drill.go_erase_db.WIPE_AT: None,
        'wipe_status': 'running',
    }


def test_fenced_problems_requires_an_uncommitted_worker():
    marker = fenced_marker()
    unavailable = drill.barrier.EraseUnavailable('worker route unavailable')
    assert drill.fenced_problems(marker, unavailable, False) == []
    assert 'worker erased during the fence' in drill.fenced_problems(marker, unavailable, True)
    assert any(
        'availability' in problem
        for problem in drill.fenced_problems(marker, drill.barrier.EraseRejected('nope'), False)
    )


def test_wrong_pin_requires_the_specific_mismatch():
    marker = fenced_marker()
    mismatch = drill.barrier.EraseRejected('Go queue erase recovery target does not match the intended queue')
    assert drill.wrong_pin_problems(marker, mismatch, True) == []
    assert any(
        'pin mismatch' in problem
        for problem in drill.wrong_pin_problems(marker, drill.barrier.EraseRejected('something else'), True)
    )
    assert any(
        'did not reach' in problem
        for problem in drill.wrong_pin_problems(marker, drill.barrier.EraseUnavailable('down'), True)
    )
    assert any('commit' in problem for problem in drill.wrong_pin_problems(marker, mismatch, False))


def test_drill_owned_requires_both_fields():
    marker = {drill.DRILL_OWNER_FIELD: drill.DRILL_OWNER, 'wipe_drill_tenant': 'erase-drill-a'}
    assert drill.drill_owned(marker, 'erase-drill-a')
    assert not drill.drill_owned(marker, 'erase-drill-b')
    assert not drill.drill_owned({drill.DRILL_OWNER_FIELD: drill.DRILL_OWNER}, 'erase-drill-a')
    assert not drill.drill_owned({}, 'erase-drill-a')


def test_generation_is_not_reconciler_eligible():
    fields = drill.generation_fields(NOW, 'token', 'drill-1', reuse=False)
    # The serving reconciler reclaims only running markers with a stale
    # wipe_running_at, so the drill must never write one.
    assert 'wipe_running_at' not in fields
    assert fields['wipe_job_id'] == 'drill-1'
    assert fields[drill.DRILL_OWNER_FIELD] == drill.DRILL_OWNER
    assert 'wipe_job_id' not in drill.generation_fields(NOW, 'token', 'drill-1', reuse=True)


def test_billing_evidence_never_carries_the_value(monkeypatch):
    monkeypatch.setattr(drill.stripe_utils, 'stripe', SimpleNamespace(api_key='sk_test'))
    monkeypatch.setattr(drill.users_db, 'get_stripe_customer_id', lambda uid: 'cus_present')
    monkeypatch.setattr(drill.users_db, 'get_existing_user_subscription', lambda uid: None)
    monkeypatch.setattr(drill.stripe_utils, 'find_billable_app_subscription_ids', lambda uid: ['sub_1'])
    monkeypatch.setattr(
        drill.users_db,
        'get_paypal_payment_details',
        lambda uid: {'email': 'secret@example.com', 'url': 'https://paypal.example/secret'},
    )
    monkeypatch.setattr(drill.play_publisher, 'recoverable_play_purchase', lambda uid: None)
    checks = drill._billing_checks('erase-drill-a')
    blob = json.dumps(checks)
    assert 'secret@example.com' not in blob
    assert 'paypal.example' not in blob
    assert checks['paypal']['detail'] == 'present'
    assert checks['app_subscriptions']['detail'] == '1 present'


def test_missing_stripe_credentials_fail_closed(monkeypatch):
    monkeypatch.setattr(drill.stripe_utils, 'stripe', SimpleNamespace(api_key=''))
    monkeypatch.setattr(drill.users_db, 'get_stripe_customer_id', lambda uid: None)
    monkeypatch.setattr(drill.users_db, 'get_existing_user_subscription', lambda uid: None)
    monkeypatch.setattr(drill.stripe_utils, 'find_billable_app_subscription_ids', lambda uid: [])
    monkeypatch.setattr(drill.users_db, 'get_paypal_payment_details', lambda uid: None)
    monkeypatch.setattr(drill.play_publisher, 'recoverable_play_purchase', lambda uid: None)
    checks = drill._billing_checks('erase-drill-a')
    assert checks['stripe_credentials']['ok'] is False
    assert not all(item['ok'] for item in checks.values())

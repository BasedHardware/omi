"""Operator drill harness for the Go queue-erase barrier (scripts/erase_barrier_drill.py).

Injected barrier modules and clocks only: no Firestore, no network, no worker.
The drill's live path is exercised by the SCA-3883 runbook, not by this test.
"""

from datetime import datetime, timedelta, timezone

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

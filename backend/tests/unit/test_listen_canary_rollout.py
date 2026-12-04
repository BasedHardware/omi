from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from scripts.listen_canary_admission import AdmissionError
from scripts.listen_canary_rollout import RolloutError, run


class TestListenCanaryRollout(TestCase):
    def setUp(self):
        self.ops = Mock()
        self.admission = Mock()
        self.clock = 0
        self.journal = {'incumbent': 'a', 'release_revision': 55, 'candidate': 'b'}
        self.ops.record_dispatch.return_value = self.journal

    def wait(self, seconds):
        self.clock += seconds

    def execute(self, *actions, deadline=10_000):
        with patch('scripts.listen_canary_rollout.evaluate') as guard:
            guard.side_effect = [SimpleNamespace(action=action, reason=action) for action in actions]
            run(
                self.ops,
                self.admission,
                deadline=deadline,
                clock=lambda: self.clock,
                wait=self.wait,
                wall_clock=lambda: datetime(2026, 12, 4, tzinfo=timezone.utc) + timedelta(seconds=self.clock),
            )

    def test_trip_restores_saved_incumbent_and_never_requests_another_shift(self):
        with self.assertRaisesRegex(RolloutError, 'TRIP'):
            self.execute('TRIP')
        self.admission.request.assert_called_once_with(0, 10, 10_000)
        self.ops.shift.assert_called_once_with(0, 10)
        self.ops.rollback.assert_called_once_with(self.journal)
        self.ops.commit.assert_not_called()

    def test_hold_waits_at_same_share_until_deadline(self):
        with self.assertRaisesRegex(RolloutError, 'budget exhausted'):
            self.execute('HOLD', deadline=2_191)
        self.ops.shift.assert_called_once_with(0, 10)
        self.ops.rollback.assert_called_once_with(self.journal)

    def test_pass_advances_one_stage_then_guard_runs_again(self):
        with self.assertRaisesRegex(RolloutError, 'TRIP'):
            self.execute('PASS', 'TRIP')
        self.assertEqual([entry.args for entry in self.ops.shift.call_args_list], [(0, 10), (10, 25)])
        self.assertEqual([entry.args[0].share for entry in self.ops.evidence.call_args_list], [10, 25])
        self.ops.rollback.assert_called_once_with(self.journal)

    def test_admission_failure_does_not_shift(self):
        for reason in ('denied', 'unreadable', 'mismatched', 'late'):
            with self.subTest(reason=reason):
                self.ops.reset_mock()
                self.clock = 0
                self.admission.request.side_effect = AdmissionError(reason)
                with self.assertRaisesRegex(AdmissionError, reason):
                    self.execute()
                self.ops.shift.assert_not_called()
                self.ops.rollback.assert_called_once_with(self.journal)

    def test_withdrawal_during_bake_rolls_back_without_another_request(self):
        def withdraw():
            if self.clock >= 240:
                raise AdmissionError('withdrawn')

        self.admission.check_withdrawal.side_effect = withdraw
        with self.assertRaisesRegex(AdmissionError, 'withdrawn'):
            self.execute()
        self.ops.shift.assert_called_once_with(0, 10)
        self.admission.request.assert_called_once_with(0, 10, 10_000)
        self.ops.rollback.assert_called_once_with(self.journal)

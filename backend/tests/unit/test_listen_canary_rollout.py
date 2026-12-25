from datetime import datetime, timedelta, timezone
import json
from subprocess import TimeoutExpired
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from scripts.listen_canary_admission import AdmissionError
from scripts.listen_canary_cloud import Cloud, JOURNAL
from scripts.listen_canary_guard import STAGES
from scripts.listen_canary_rollout import RolloutError, run
from scripts.listen_canary_routes import SECOND_SLOT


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
                rollback_deadline=21_000,
                clock=lambda: self.clock,
                wait=self.wait,
                wall_clock=lambda: datetime(2026, 12, 4, tzinfo=timezone.utc) + timedelta(seconds=self.clock),
            )

    def test_trip_restores_saved_incumbent_and_never_requests_another_shift(self):
        with self.assertRaisesRegex(RolloutError, 'TRIP'):
            self.execute('TRIP')
        self.admission.request.assert_called_once_with(0, 10, 10_000)
        self.ops.shift.assert_called_once_with(0, 10)
        self.ops.rollback.assert_called_once_with(self.journal, 21_000)
        self.ops.commit.assert_not_called()

    def test_hold_waits_at_same_share_until_deadline(self):
        with self.assertRaisesRegex(RolloutError, 'budget exhausted'):
            self.execute('HOLD', deadline=991)  # 120 s propagation + 600 s bake + 270 s ingestion
        self.ops.shift.assert_called_once_with(0, 10)
        self.ops.rollback.assert_called_once_with(self.journal, 21_000)

    def test_one_sample_gated_stage_then_all_new_sockets_then_active_drain(self):
        self.assertEqual([(stage.share, stage.bake_seconds) for stage in STAGES], [(10, 600)])
        self.execute('PASS', deadline=20_000)
        self.assertEqual([entry.args for entry in self.ops.shift.call_args_list], [(0, 10), (10, 100)])
        self.assertEqual([entry.args[0].share for entry in self.ops.evidence.call_args_list], [10])
        self.ops.verify_final.assert_called_once()
        self.ops.commit.assert_called_once_with(self.journal)
        self.ops.drain_incumbent.assert_called_once_with(self.journal, 20_000)
        self.ops.rollback.assert_not_called()
        # Route work end to end, before the bounded drain: bake + ingestion, two
        # propagations, final watch + ingestion.
        self.assertLessEqual(self.clock, 30 * 60)

    def test_final_watch_failure_rolls_back_before_commit(self):
        self.ops.verify_final.side_effect = RolloutError('final Listen STT watch failed')
        with self.assertRaisesRegex(RolloutError, 'final'):
            self.execute('PASS', deadline=20_000)
        self.ops.rollback.assert_called_once_with(self.journal, 21_000)
        self.ops.commit.assert_not_called()

    def test_admission_failure_does_not_shift(self):
        for reason in ('denied', 'unreadable', 'mismatched', 'late'):
            with self.subTest(reason=reason):
                self.ops.reset_mock()
                self.clock = 0
                self.admission.request.side_effect = AdmissionError(reason)
                with self.assertRaisesRegex(AdmissionError, reason):
                    self.execute()
                self.ops.shift.assert_not_called()
                self.ops.rollback.assert_called_once_with(self.journal, 21_000)

    def test_withdrawal_during_bake_rolls_back_without_another_request(self):
        def withdraw():
            if self.clock >= 240:
                raise AdmissionError('withdrawn')

        self.admission.check_withdrawal.side_effect = withdraw
        with self.assertRaisesRegex(AdmissionError, 'withdrawn'):
            self.execute()
        self.ops.shift.assert_called_once_with(0, 10)
        self.admission.request.assert_called_once_with(0, 10, 10_000)
        self.ops.rollback.assert_called_once_with(self.journal, 21_000)

    def test_commit_reply_lost_after_patch_keeps_the_candidate_route_for_drain(self):
        self.journal.update(candidate=SECOND_SLOT, candidate_digest='sha256:' + 'b' * 64, run_id='42')
        cloud = Cloud(f'gcr.io/based-hardware/backend@{self.journal["candidate_digest"]}', '42', 'test-token', [])
        self.ops.commit.side_effect = cloud.commit
        self.ops.promotion_committed.side_effect = cloud.promotion_committed
        entry = {'data': {'dispatch': json.dumps(self.journal)}}

        def kube(verb, resource, name, *args):
            self.assertEqual((resource, name), ('configmap', JOURNAL))
            if verb == 'patch':
                entry['data'].update(json.loads(args[-1])['data'])
                raise TimeoutExpired('kubectl', 35)
            self.assertEqual((verb, args), ('get', ('-o', 'json')))
            return json.dumps(entry)

        def drain(journal, deadline):
            self.ops.shift.assert_called_with(10, 100)
            self.ops.rollback.assert_not_called()
            self.assertEqual(
                json.loads(entry['data']['promoted']),
                {'active': 'b', 'digest': journal['candidate_digest'], 'run_id': journal['run_id']},
            )

        self.ops.drain_incumbent.side_effect = drain
        with patch('scripts.listen_canary_cloud.kube', side_effect=kube):
            self.execute(*(['PASS'] * len(STAGES)), deadline=20_000)
        self.ops.drain_incumbent.assert_called_once_with(self.journal, 20_000)

    def test_failed_commit_without_a_marker_rolls_back(self):
        self.ops.commit.side_effect = TimeoutExpired('kubectl', 35)
        self.ops.promotion_committed.return_value = False
        with self.assertRaises(TimeoutExpired):
            self.execute(*(['PASS'] * len(STAGES)), deadline=20_000)
        self.ops.rollback.assert_called_once_with(self.journal, 21_000)
        self.ops.drain_incumbent.assert_not_called()

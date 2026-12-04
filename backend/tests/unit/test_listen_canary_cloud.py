"""Verify the production adapter only restores its route and drains its candidate."""

import json
from unittest import TestCase
from unittest.mock import patch

from scripts.listen_canary_cloud import Cloud, JOURNAL, RELEASES, main, recover
from scripts.listen_canary_routes import INCUMBENT, SECOND_SLOT, plan
from tests.unit.test_listen_canary_routes import snapshot


class TestListenCanaryCloud(TestCase):
    def test_rollback_uses_the_journal_and_never_mutates_incumbent_release(self):
        incumbent_digest = 'sha256:' + 'a' * 64
        candidate_digest = 'sha256:' + 'b' * 64
        image = f'gcr.io/based-hardware/backend@{candidate_digest}'
        cloud = Cloud(image, '42', 'test-token', [])
        journal = {
            'incumbent': INCUMBENT,
            'candidate': SECOND_SLOT,
            'revision': '55',
            'pod_revision': 'old-replicaset',
            'digest': incumbent_digest,
            'candidate_digest': candidate_digest,
        }
        live = snapshot()
        live.update(plan(live, INCUMBENT, 0, 10))
        deployment = {'spec': {'replicas': 3, 'template': {'spec': {'containers': [{'image': image}]}}}}
        with (
            patch.object(cloud, 'helm_revision', return_value='55') as history,
            patch.object(cloud, 'pods', return_value=[{}]) as pods,
            patch.object(cloud, 'healthy', return_value=True),
            patch.object(cloud, 'pod_identity', return_value=('old-replicaset', incumbent_digest)),
            patch.object(cloud, 'deployment', return_value=deployment) as read_deployment,
            patch.object(cloud, 'shift') as shift,
            patch.object(cloud, 'verify_route') as verify,
            patch.object(cloud, '_drain') as drain,
            patch('scripts.listen_canary_cloud.compute', return_value=live),
            patch('scripts.listen_canary_cloud.kube') as kube,
            patch('scripts.listen_canary_cloud.sleep'),
            patch('scripts.listen_canary_cloud.monotonic', return_value=300),
        ):
            cloud.rollback(journal)
        history.assert_called_once_with(INCUMBENT)
        pods.assert_called_once_with(INCUMBENT)
        read_deployment.assert_called_once_with(SECOND_SLOT, optional=True)
        shift.assert_called_once_with(10, 0)
        verify.assert_called_once_with(0)
        drain.assert_called_once_with(SECOND_SLOT, 900)
        kube.assert_called_once_with('delete', 'configmap', JOURNAL, '--ignore-not-found')

    def test_dispatch_refuses_a_stale_helm_target_without_writing_a_journal(self):
        image = 'gcr.io/based-hardware/backend@sha256:' + 'b' * 64
        cloud = Cloud(image, '42', 'test-token', ['', '', '', '', '', RELEASES[INCUMBENT]])
        with (
            patch('scripts.listen_canary_cloud.compute', return_value=snapshot()),
            patch('scripts.listen_canary_cloud.kube') as kube,
            self.assertRaisesRegex(RuntimeError, 'changed after Helm target selection'),
        ):
            cloud.record_dispatch()
        kube.assert_not_called()

    def test_rollback_recovery_takes_precedence_over_a_single_backend_route(self):
        with (
            patch('sys.argv', ['listen_canary_cloud', 'select', '--mode', 'rollback']),
            patch('scripts.listen_canary_cloud.kube', return_value='{"data":{"dispatch":"{}"}}'),
            patch('scripts.listen_canary_cloud.compute') as compute,
            self.assertRaisesRegex(RuntimeError, 'requires recovery'),
        ):
            main()
        compute.assert_not_called()

    def test_recovery_drains_only_the_old_incumbent_after_commit(self):
        journal = {
            'incumbent': INCUMBENT,
            'candidate': SECOND_SLOT,
            'run_id': '42',
            'candidate_digest': 'sha256:' + 'b' * 64,
        }
        entry = {'data': {'dispatch': json.dumps(journal), 'promoted': '{}'}}
        live = snapshot()
        live.update(plan(live, SECOND_SLOT, 100, 0))
        with (
            patch('scripts.listen_canary_cloud.compute', return_value=live),
            patch('scripts.listen_canary_cloud.monotonic', return_value=300),
            patch.object(Cloud, 'drain_incumbent') as drain,
            patch.object(Cloud, 'rollback') as rollback,
        ):
            recover(entry, 'test-token')
        drain.assert_called_once_with(journal, 900)
        rollback.assert_not_called()

    def test_drain_waits_for_socket_reading_and_for_terminating_pods(self):
        cloud = Cloud('gcr.io/based-hardware/backend@sha256:' + 'b' * 64, '42', 'test-token', [])
        pod = {'metadata': {'name': 'old-pod'}}
        replica_counts = [1, 1, 1, 0, 0]
        with (
            patch.object(cloud, 'deployment', side_effect=[{'spec': {'replicas': n}} for n in replica_counts]),
            patch.object(cloud, 'pods', side_effect=[[pod], [pod], [pod], []]),
            patch.object(cloud, 'healthy', return_value=True),
            patch.object(
                cloud,
                '_metric',
                side_effect=[
                    [],
                    [{'metric': {'pod': 'old-pod'}, 'value': [0, '0']}],
                ],
            ) as metric,
            patch('scripts.listen_canary_cloud.kube') as kube,
            patch('scripts.listen_canary_cloud.sleep') as sleep,
        ):
            cloud._drain(INCUMBENT, float('inf'))
        self.assertEqual(sleep.call_count, 3)
        self.assertEqual(metric.call_count, 2)
        self.assertEqual(
            [call.args for call in kube.call_args_list],
            [
                ('delete', f'hpa/{RELEASES[INCUMBENT]}', '--ignore-not-found'),
                ('scale', f'deployment/{RELEASES[INCUMBENT]}', '--current-replicas=1', '--replicas=0'),
            ],
        )

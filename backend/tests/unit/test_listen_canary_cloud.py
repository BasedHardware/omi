"""Verify the production adapter only restores its route and drains its candidate."""

from contextlib import ExitStack
import json
import os
from unittest import TestCase
from unittest.mock import patch

from scripts.listen_canary_cloud import Cloud, JOURNAL, MAP, RELEASES, ROOT, ZONES, main, prepare_slot_b, recover
from scripts.listen_canary_routes import DISPLAY_PATHS, INCUMBENT, PATHS, SECOND_SLOT, plan
from tests.unit.test_listen_canary_routes import snapshot


class TestListenCanaryCloud(TestCase):
    def test_absent_slot_b_backend_is_created_and_protected_while_dark(self):
        source_groups = [
            {
                'group': f'{ROOT}/zones/{zone}/networkEndpointGroups/prod-backend-listen-neg',
                'balancingMode': 'IN_FLIGHT',
            }
            for zone in ZONES
        ]
        source = {
            'loadBalancingScheme': 'EXTERNAL_MANAGED',
            'sessionAffinity': 'NONE',
            'healthChecks': [f'{ROOT}/global/healthChecks/prod-backend-listen-healthcheck'],
            'securityPolicy': f'{ROOT}/global/securityPolicies/prod-omi-backend-listen-cloud-armor-policy',
            'backends': source_groups,
        }
        slot_b = {}
        writes = []

        def compute(url, *, method='GET', payload=None):
            if method == 'POST':
                writes.append(url)
                if url == ROOT + '/global/backendServices':
                    slot_b.update(payload)
                elif url == SECOND_SLOT + '/setSecurityPolicy':
                    slot_b.update(payload)
                else:
                    self.fail(f'unexpected mutation {url}')
                return {'name': 'operation-test'}
            if url == MAP:
                return snapshot()
            if url == INCUMBENT:
                return source
            if url == SECOND_SLOT:
                return slot_b
            raise AssertionError(url)

        def optional(url):
            if url == SECOND_SLOT:
                return slot_b or None
            return {'size': 2, 'networkEndpointType': 'GCE_VM_IP_PORT'}

        with (
            patch('scripts.listen_canary_cloud.compute', side_effect=compute),
            patch('scripts.listen_canary_cloud.compute_if_present', side_effect=optional) as reads,
            patch('scripts.listen_canary_cloud.wait_global'),
        ):
            prepare_slot_b()
            self.assertEqual(writes, [ROOT + '/global/backendServices', SECOND_SLOT + '/setSecurityPolicy'])
            self.assertEqual(len(slot_b['backends']), len(ZONES))
            self.assertEqual(slot_b['securityPolicy'], source['securityPolicy'])
            slot_b['backends'] = [{'group': source_groups[0]['group']}]
            with self.assertRaisesRegex(RuntimeError, 'unexpected attachments'):
                prepare_slot_b()
            writes.clear()
            reads.side_effect = lambda url: None
            with (
                patch('scripts.listen_canary_cloud.monotonic', side_effect=[0, 181]),
                self.assertRaisesRegex(RuntimeError, 'missing or empty zonal NEG'),
            ):
                prepare_slot_b()
            self.assertEqual(writes, [])

    def test_split_display_route_refuses_dispatch_before_any_mutation(self):
        live = snapshot()
        live['pathMatchers'][0]['pathRules'][0]['paths'] = sorted(PATHS)
        live['pathMatchers'][0]['pathRules'].append({'paths': sorted(DISPLAY_PATHS), 'service': INCUMBENT})
        cloud = Cloud('gcr.io/based-hardware/backend@sha256:' + 'b' * 64, '42', 'test-token', [])
        with (
            patch('scripts.listen_canary_cloud.compute', return_value=live) as compute,
            patch('scripts.listen_canary_cloud.kube') as kube,
            patch('scripts.listen_canary_cloud.command') as command,
            self.assertRaisesRegex(ValueError, 'separate Listen display route'),
        ):
            cloud.record_dispatch()
        compute.assert_called_once_with(MAP)
        kube.assert_not_called()
        command.assert_not_called()

    def test_denied_readback_refuses_preparation_without_moving_the_route(self):
        cloud = Cloud('gcr.io/based-hardware/backend@sha256:' + 'b' * 64, '42', 'test-token', [])
        cloud.journal = {'candidate': SECOND_SLOT, 'ready': 4}
        with (
            patch.object(cloud, 'deployment', return_value={'spec': {'replicas': 4}}),
            patch.object(cloud, 'shift') as shift,
            patch('scripts.listen_canary_cloud.kube'),
            patch('scripts.listen_canary_cloud.prepare_slot_b') as prepare,
            patch('scripts.listen_canary_cloud.readback', return_value=False) as readback,
            self.assertRaisesRegex(RuntimeError, 'IAM readback refused'),
        ):
            cloud.prepare(10)
        prepare.assert_called_once_with()
        readback.assert_called_once_with(include_slot_b=True)
        shift.assert_not_called()

    def test_rollback_uses_the_journal_and_never_mutates_incumbent_release(self):
        incumbent_digest = 'sha256:' + 'a' * 64
        candidate_digest = 'sha256:' + 'b' * 64
        image = f'gcr.io/based-hardware/backend@{candidate_digest}'
        cloud = Cloud(image, '42', 'test-token', [])
        journal = {
            'run_id': '42',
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
        ):
            cloud.rollback(journal, 2_000)
        history.assert_called_once_with(INCUMBENT)
        pods.assert_called_once_with(INCUMBENT)
        read_deployment.assert_called_once_with(SECOND_SLOT, optional=True)
        shift.assert_called_once_with(10, 0)
        verify.assert_called_once_with(0)
        drain.assert_called_once_with(SECOND_SLOT, 2_000, batch=True)
        self.assertEqual(kube.call_args_list[0].args[:3], ('patch', 'configmap', JOURNAL))
        self.assertEqual(kube.call_args_list[1].args, ('delete', 'configmap', JOURNAL, '--ignore-not-found'))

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

    def test_candidate_rollback_drains_in_one_batch_or_next_dispatch_resumes(self):
        incumbent_digest = 'sha256:' + 'a' * 64
        candidate_digest = 'sha256:' + 'b' * 64
        image = f'gcr.io/based-hardware/backend@{candidate_digest}'
        journal = {
            'run_id': '42',
            'incumbent': INCUMBENT,
            'candidate': SECOND_SLOT,
            'revision': '55',
            'pod_revision': 'old-replicaset',
            'digest': incumbent_digest,
            'candidate_digest': candidate_digest,
        }
        for share, replicas, stalls in ((10, 4, False), (10, 4, True)):
            with self.subTest(share=share, stalls=stalls), ExitStack() as stack:
                cloud = Cloud(image, '42', 'test-token', [])
                live = snapshot()
                previous = 0
                for stage in (10,):
                    live.update(plan(live, INCUMBENT, previous, stage))
                    if stage == share:
                        break
                    previous = stage
                entry = {'data': {'dispatch': json.dumps(journal)}}
                deployment = {'spec': {'replicas': replicas, 'template': {'spec': {'containers': [{'image': image}]}}}}
                clock = 0
                active_sockets = int(stalls)
                scales = []

                def wait(seconds):
                    nonlocal clock
                    clock += seconds

                def shift(before, after):
                    live.update(plan(live, INCUMBENT, before, after))

                def pods(backend):
                    if backend == INCUMBENT:
                        return [{'metadata': {'name': 'incumbent-pod'}}] * 40
                    return [{'metadata': {'name': f'candidate-{i}'}} for i in range(deployment['spec']['replicas'])]

                def sockets(_query, _at):
                    return [
                        {'metric': {'pod': pod['metadata']['name']}, 'value': [0, str(active_sockets if i == 0 else 0)]}
                        for i, pod in enumerate(pods(SECOND_SLOT))
                    ]

                def kube(verb, resource, *args):
                    if verb == 'get':
                        return json.dumps(entry)
                    if verb == 'patch':
                        entry['data'].update(json.loads(args[-1])['data'])
                    elif verb == 'scale':
                        self.assertIn('rolled_back', entry['data'])
                        scales.append((resource, *args))
                        deployment['spec']['replicas'] = int(args[-1].split('=')[1])
                    elif (verb, resource) == ('delete', 'configmap'):
                        entry.clear()
                    else:
                        self.assertEqual((verb, resource), ('delete', f'hpa/{RELEASES[SECOND_SLOT]}'))

                stack.enter_context(patch('scripts.listen_canary_cloud.compute', return_value=live))
                stack.enter_context(patch('scripts.listen_canary_cloud.kube', side_effect=kube))
                stack.enter_context(patch('scripts.listen_canary_cloud.monotonic', side_effect=lambda: clock))
                stack.enter_context(patch('scripts.listen_canary_cloud.sleep', side_effect=wait))
                stack.enter_context(patch.object(cloud, 'helm_revision', return_value='55'))
                stack.enter_context(patch.object(cloud, 'pods', side_effect=pods))
                stack.enter_context(patch.object(cloud, 'healthy', return_value=True))
                stack.enter_context(
                    patch.object(cloud, 'pod_identity', return_value=('old-replicaset', incumbent_digest))
                )
                stack.enter_context(patch.object(cloud, 'deployment', return_value=deployment))
                stack.enter_context(patch.object(cloud, 'shift', side_effect=shift))
                stack.enter_context(patch.object(cloud, '_metric', side_effect=sockets))

                if stalls:
                    with self.assertRaisesRegex(RuntimeError, 'b drain incomplete'):
                        cloud.rollback(journal, 155)
                    cloud.verify_route(0)
                    self.assertEqual(scales, [])
                    self.assertEqual(
                        json.loads(entry['data']['rolled_back']),
                        {'run_id': '42', 'candidate_digest': candidate_digest},
                    )
                    active_sockets = 0
                    stack.enter_context(patch('scripts.listen_canary_cloud.Cloud', return_value=cloud))
                    stack.enter_context(patch.dict(os.environ, {'LISTEN_JOB_DEADLINE': '500'}))
                    stack.enter_context(patch('sys.argv', ['listen_canary_cloud', 'select', '--mode', 'deploy']))
                    with patch('builtins.print') as output:
                        main()
                    output.assert_called_once_with(RELEASES[INCUMBENT])
                else:
                    cloud.rollback(journal, 300)
                    self.assertLess(clock, 300)

                cloud.verify_route(0)
                self.assertEqual(
                    scales, [(f'deployment/{RELEASES[SECOND_SLOT]}', f'--current-replicas={replicas}', '--replicas=0')]
                )
                self.assertEqual(entry, {})
                self.assertEqual(cloud.terminal_receipt[0], 'rolled_back')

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
            recover(entry, 'test-token', 2_000)
        drain.assert_called_once_with(journal, 900)
        rollback.assert_not_called()

    def test_incumbent_drain_scales_to_zero_and_lets_pod_prestop_trickle_sockets(self):
        cloud = Cloud('gcr.io/based-hardware/backend@sha256:' + 'b' * 64, '42', 'test-token', [])
        journal = {
            'incumbent': INCUMBENT,
            'candidate': SECOND_SLOT,
            'run_id': '42',
            'candidate_digest': 'sha256:' + 'b' * 64,
        }
        clock = [0.0]
        remaining = [[{'metadata': {'name': 'old-pod'}}]] * 9 + [[]]

        def wait(seconds):
            clock[0] += seconds

        with (
            patch(
                'scripts.listen_canary_cloud.compute', return_value={'connectionDraining': {'drainingTimeoutSec': 300}}
            ),
            patch.object(cloud, 'deployment', return_value={'spec': {'replicas': 30}}),
            patch.object(cloud, 'pods', side_effect=remaining),
            patch.object(cloud, '_drain') as passive,
            patch('scripts.listen_canary_cloud.kube') as kube,
            patch('scripts.listen_canary_cloud.monotonic', side_effect=lambda: clock[0]),
            patch('scripts.listen_canary_cloud.sleep', side_effect=wait),
        ):
            cloud.drain_incumbent(journal, float('inf'))
        passive.assert_not_called()
        self.assertEqual(
            [call.args for call in kube.call_args_list][:2],
            [
                ('delete', f'hpa/{RELEASES[INCUMBENT]}', '--ignore-not-found'),
                ('scale', f'deployment/{RELEASES[INCUMBENT]}', '--replicas=0'),
            ],
        )
        # Bounded by the pod grace, not by when the last client happens to hang up.
        self.assertLessEqual(clock[0], 360 + 60)
        self.assertEqual(cloud.terminal_receipt[0], 'promoted')

    def test_incumbent_drain_is_bounded_and_waits_passively_without_lb_draining(self):
        cloud = Cloud('gcr.io/based-hardware/backend@sha256:' + 'b' * 64, '42', 'test-token', [])
        clock = [0.0]

        def wait(seconds):
            clock[0] += seconds

        with (
            patch(
                'scripts.listen_canary_cloud.compute', return_value={'connectionDraining': {'drainingTimeoutSec': 300}}
            ),
            patch.object(cloud, 'deployment', return_value={'spec': {'replicas': 30}}),
            patch.object(cloud, 'pods', return_value=[{'metadata': {'name': 'stuck-pod'}}]),
            patch('scripts.listen_canary_cloud.kube'),
            patch('scripts.listen_canary_cloud.monotonic', side_effect=lambda: clock[0]),
            patch('scripts.listen_canary_cloud.sleep', side_effect=wait),
            self.assertRaisesRegex(RuntimeError, 'a drain incomplete'),
        ):
            cloud._active_drain(INCUMBENT, float('inf'))
        self.assertEqual(clock[0], 360 + 60)

        # The live Listen backend has drainingTimeoutSec 0 (read 2026-12-14): the LB would cut
        # every socket when the endpoint leaves the NEG, so keep the old passive wait.
        with (
            patch(
                'scripts.listen_canary_cloud.compute', return_value={'connectionDraining': {'drainingTimeoutSec': 0}}
            ),
            patch('scripts.listen_canary_cloud.kube') as kube,
            patch('builtins.print'),
        ):
            self.assertFalse(cloud._active_drain(INCUMBENT, float('inf')))
        kube.assert_not_called()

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

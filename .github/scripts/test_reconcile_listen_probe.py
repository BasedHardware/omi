"""Tests for reconcile_listen_probe."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import reconcile_listen_probe as subject  # noqa: E402

RENDER = """\
apiVersion: apps/v1
kind: Deployment
metadata:
  name: dev-omi-backend-listen
spec:
  template:
    spec:
      containers:
        - name: backend-listen
          readinessProbe:
            httpGet:
              path: /v1/ready
              port: 8080
            failureThreshold: 3
            periodSeconds: 10
          livenessProbe:
            tcpSocket:
              port: 8080
            failureThreshold: 30
"""


class Result:
    def __init__(self, returncode=0, stdout='', stderr=''):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def live_deployment(containers):
    return json.dumps({'spec': {'template': {'spec': {'containers': containers}}}})


def tcp_probe(port=8080):
    return {'tcpSocket': {'port': port}, 'failureThreshold': 3, 'periodSeconds': 10}


def http_probe(path='/v1/ready'):
    return {'httpGet': {'path': path, 'port': 8080}, 'failureThreshold': 3, 'periodSeconds': 10}


DEPLOY_ARGV = ['helm', '-n', 'dev-omi-backend', 'upgrade', '--install', 'dev-omi-backend-listen',
               './backend/charts/backend-listen', '-f', './dev_values.yaml',
               '--set', 'image.repository=gcr.io/based-hardware-dev/backend',
               'image.tag=8e7733f', '--set-string', 'image.digest=sha256:00',
               '--dry-run=client', '--wait', '--timeout', '70m']


class Harness(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.original = subject.run
        self.responses = []

    def tearDown(self):
        subject.run = self.original

    def script(self, *responses):
        pending = list(responses)

        def fake(args):
            self.calls.append(args)
            return pending.pop(0)
        subject.run = fake

    def reconcile(self, argv=None, namespace=None, release=None):
        self.original_run = subject.run
        return subject.reconcile(argv or DEPLOY_ARGV, namespace, release)


class TemplateArgvTests(unittest.TestCase):
    def test_drops_upgrade_lifecycle_flags_and_keeps_render_flags(self):
        argv, release, chart = subject.template_argv(DEPLOY_ARGV)
        self.assertEqual(argv[0:4], ['helm', '-n', 'dev-omi-backend', 'template'])
        self.assertNotIn('upgrade', argv)
        self.assertNotIn('--install', argv)
        self.assertNotIn('--dry-run=client', argv)
        self.assertNotIn('--wait', argv)
        self.assertNotIn('--timeout', argv)
        self.assertEqual(release, 'dev-omi-backend-listen')
        self.assertEqual(chart, './backend/charts/backend-listen')
        self.assertEqual(argv[-2:], ['dev-omi-backend-listen', './backend/charts/backend-listen'])
        self.assertIn('-f', argv)
        self.assertIn('image.repository=gcr.io/based-hardware-dev/backend', argv)

    def test_rejects_non_helm_argv(self):
        with self.assertRaises(subject.Refused):
            subject.template_argv(['kubectl', 'get', 'pods'])

    def test_namespace_comes_from_the_deploy_argv(self):
        self.assertEqual(subject.namespace_of(DEPLOY_ARGV), 'dev-omi-backend')


class HandlerTests(unittest.TestCase):
    def test_handlers_reads_the_probe_handler_only(self):
        self.assertEqual(subject.handlers({'tcpSocket': {'port': 1}, 'failureThreshold': 3}),
                         frozenset({'tcpSocket'}))
        self.assertEqual(subject.handlers({'httpGet': {'path': '/'}, 'tcpSocket': None}),
                         frozenset({'httpGet'}))
        self.assertEqual(subject.handlers(None), frozenset())


class ReconcileTests(Harness):
    def test_replaces_a_stale_handler_with_the_rendered_probe(self):
        self.script(
            Result(stdout=RENDER),
            Result(stdout=live_deployment([{'name': 'backend-listen',
                                            'readinessProbe': tcp_probe(),
                                            'livenessProbe': tcp_probe()}])),
            Result(),
        )
        subject.reconcile(DEPLOY_ARGV)
        patch = self.calls[-1]
        self.assertEqual(patch[0:5], ['kubectl', '-n', 'dev-omi-backend', 'patch', 'deployment'])
        self.assertEqual(patch[6], '--type=json')
        operations = json.loads(patch[patch.index('-p') + 1])
        self.assertEqual(operations, [{'op': 'replace',
                                       'path': '/spec/template/spec/containers/0/readinessProbe',
                                       'value': http_probe()}])

    def test_matching_handlers_issue_no_patch(self):
        self.script(
            Result(stdout=RENDER),
            Result(stdout=live_deployment([{'name': 'backend-listen',
                                            'readinessProbe': http_probe(),
                                            'livenessProbe': tcp_probe()}])),
        )
        subject.reconcile(DEPLOY_ARGV)
        self.assertEqual(len(self.calls), 2)

    def test_missing_release_is_a_noop(self):
        self.script(
            Result(stdout=RENDER),
            Result(returncode=1, stderr='Error from server (NotFound): deployments.apps "x" not found'),
        )
        subject.reconcile(DEPLOY_ARGV)
        self.assertEqual(len(self.calls), 2)

    def test_drifted_probe_absent_from_the_render_is_removed(self):
        render = RENDER.replace("""          livenessProbe:
            tcpSocket:
              port: 8080
            failureThreshold: 30
""", '')
        self.script(
            Result(stdout=render),
            Result(stdout=live_deployment([{'name': 'backend-listen',
                                            'readinessProbe': http_probe(),
                                            'livenessProbe': tcp_probe()}])),
            Result(),
        )
        subject.reconcile(DEPLOY_ARGV)
        operations = json.loads(self.calls[-1][self.calls[-1].index('-p') + 1])
        self.assertEqual(operations, [{'op': 'remove',
                                       'path': '/spec/template/spec/containers/0/livenessProbe'}])

    def test_container_is_matched_by_name(self):
        self.script(
            Result(stdout=RENDER),
            Result(stdout=live_deployment([
                {'name': 'linkerd-proxy', 'readinessProbe': tcp_probe(4143)},
                {'name': 'backend-listen', 'readinessProbe': tcp_probe(),
                 'livenessProbe': tcp_probe()},
            ])),
            Result(),
        )
        subject.reconcile(DEPLOY_ARGV)
        operations = json.loads(self.calls[-1][self.calls[-1].index('-p') + 1])
        self.assertEqual(operations[0]['path'],
                         '/spec/template/spec/containers/1/readinessProbe')

    def test_broken_object_carrying_both_handlers_is_repaired(self):
        broken = {'httpGet': {'path': '/v1/ready', 'port': 8080},
                  'tcpSocket': {'port': 8080}, 'failureThreshold': 3}
        self.script(
            Result(stdout=RENDER),
            Result(stdout=live_deployment([{'name': 'backend-listen',
                                            'readinessProbe': broken,
                                            'livenessProbe': tcp_probe()}])),
            Result(),
        )
        subject.reconcile(DEPLOY_ARGV)
        operations = json.loads(self.calls[-1][self.calls[-1].index('-p') + 1])
        self.assertEqual(operations[0]['value'], http_probe())

    def test_render_failure_refuses_before_touching_the_cluster(self):
        self.script(Result(returncode=1, stderr='Error: chart not found'))
        with self.assertRaises(subject.Refused):
            subject.reconcile(DEPLOY_ARGV)
        self.assertEqual(len(self.calls), 1)

    def test_a_failed_patch_refuses(self):
        self.script(
            Result(stdout=RENDER),
            Result(stdout=live_deployment([{'name': 'backend-listen',
                                            'readinessProbe': tcp_probe(),
                                            'livenessProbe': tcp_probe()}])),
            Result(returncode=1, stderr='patch rejected'),
        )
        with self.assertRaises(subject.Refused):
            subject.reconcile(DEPLOY_ARGV)


class MainTests(unittest.TestCase):
    def test_reads_the_deploy_argv_file_and_reports_a_fixed_code(self):
        with tempfile.TemporaryDirectory() as folder:
            argv_file = os.path.join(folder, 'listen-deploy.argv')
            with open(argv_file, 'w', encoding='utf-8') as handle:
                handle.write('\n'.join(['kubectl', 'get', 'pods']) + '\n')
            self.assertEqual(subject.main(['reconcile', '--argv-file', argv_file]), 3)

    def test_requires_a_command_and_argv_file(self):
        self.assertEqual(subject.main([]), 3)
        self.assertEqual(subject.main(['reconcile']), 3)
        self.assertEqual(subject.main(['reconcile', '--argv-file']), 3)


if __name__ == '__main__':
    unittest.main()

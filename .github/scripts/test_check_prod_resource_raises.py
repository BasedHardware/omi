import io
import json
import os
import subprocess
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from shutil import copytree
import tempfile
import unittest
from unittest.mock import patch

import yaml

import check_prod_resource_raises as guard
from check_prod_resource_raises import declared, increases, render, resources

TODAY = date(2026, 12, 22)


class ApprovalTest(unittest.TestCase):
    def run_guard(self, cost, labels=(), event='pull_request', error='', expiry=True, manifests=()):
        with tempfile.TemporaryDirectory() as directory:
            body = Path(directory) / 'body'
            declaration = f'cost-delta-usd-day: {cost}\n' + (f'expires: {TODAY}' if expiry else '')
            body.write_text(declaration if cost else '')
            payload = Path(directory) / 'event'
            payload.write_text(json.dumps({'pull_request': {'number': 42, 'labels': []}}))
            env = {'GITHUB_EVENT_NAME': event, 'GITHUB_EVENT_PATH': str(payload), 'GITHUB_REPOSITORY': 'org/repo'}
            response = json.dumps({'labels': [{'name': label} for label in labels]})
            result = subprocess.CompletedProcess(['gh'], int(bool(error)), response, error)
            output = io.StringIO()
            with (
                patch.dict(os.environ, env if event else {}, clear=True),
                patch('sys.argv', ['guard', '--pr-body-file', str(body)]),
                patch.object(guard, 'datetime') as clock,
                patch.object(guard, 'changed', return_value=manifests),
                patch.object(guard.subprocess, 'run', return_value=result) as self.run_gh,
                redirect_stdout(output),
            ):
                clock.now.return_value.date.return_value = TODAY
                status = guard.main()
            self.output = output.getvalue()
            return status

    def test_threshold_needs_no_lookup(self):
        for cost in ('0', '20'):
            self.assertEqual(self.run_guard(cost), 0)
            self.run_gh.assert_not_called()

    def test_above_threshold_requires_approval(self):
        self.assertEqual(self.run_guard('20.01'), 1)
        self.assertIn("David's approval", self.output)
        self.assertIn('Re-run', self.output)
        self.assertIn('deploy-approved', self.output)

    def test_rerun_reads_live_labels(self):
        self.assertEqual(self.run_guard('123', ['deploy-approved']), 0)
        self.assertEqual(self.run_gh.call_args.args[0], ['gh', 'api', 'repos/org/repo/pulls/42'])

    def test_unreadable_labels_fail(self):
        for event in ('pull_request', None):
            self.assertEqual(self.run_guard('123', error='read failed', event=event), 1)
            self.assertIn('Cannot read live PR labels', self.output)

    def test_local_before_pr_warns(self):
        self.assertEqual(self.run_guard('123', event=None, error='no pull requests found for branch "test"'), 0)
        self.assertIn('Warning', self.output)

    def test_after_merge_skips_lookup(self):
        for event in ('push', 'merge_group'):
            self.assertEqual(self.run_guard('123', event=event), 0)
            self.run_gh.assert_not_called()

    def test_missing_expiry_does_not_bypass_approval(self):
        self.assertEqual(self.run_guard('123', expiry=False), 1)
        self.assertIn('deploy-approved', self.output)

    def annotated(self, cost, maximum=4):
        return (
            f'metadata:\n  annotations: {{cost-delta-usd-day: "{cost}", expires: "{TODAY}"}}\n'
            f'spec: {{maxReplicas: {maximum}}}'
        )

    def test_manifest_annotation_requires_approval(self):
        path = 'backend/deploy/ops/prod.yaml'
        plain = 'spec: {maxReplicas: 2}'
        cases = (
            (plain, self.annotated('20'), 0),
            (plain, self.annotated('20.01'), 1),
            (plain, self.annotated('123'), 1),
            (self.annotated('5'), self.annotated('123'), 1),
            (self.annotated('123', 2), self.annotated('123'), 1),
            (self.annotated('123'), self.annotated('123') + '\n# comment', 0),
        )
        # The body may omit the cost or understate it.
        for cost in ('', '5'):
            for before, after, status in cases:
                with self.subTest(cost=cost, before=before, after=after):
                    self.assertEqual(self.run_guard(cost, manifests=[(path, before, after)]), status)
                    self.assertEqual('deploy-approved' in self.output, bool(status))
        manifests = [(path, plain, self.annotated('123'))]
        self.assertEqual(self.run_guard('', ['deploy-approved'], manifests=manifests), 0)

    def test_rendered_annotation_requires_approval(self):
        path = 'backend/charts/worker/templates/hpa.yaml'
        snapshots = [resources(self.annotated('123')), resources('spec: {maxReplicas: 2}')]
        with patch.object(guard, 'rendered', side_effect=snapshots):
            self.assertEqual(self.run_guard('', manifests=[(path, '', '')]), 1)
        self.assertIn('deploy-approved', self.output)


class ResourceRaisesTest(unittest.TestCase):
    def diff(self, old, new):
        return list(increases(resources(old, retention=True), resources(new, retention=True), TODAY))

    def test_ops_ceiling_and_normalized_quantities(self):
        old = 'cloud_run: {sync: {cpu: 2, memory: 2Gi, min_instances: 1, max_instances: {floor: 3, ceiling: 20}}}'
        new = old.replace('2Gi', '2048Mi').replace('cpu: 2', 'cpu: 1500m')
        self.assertFalse(self.diff(old, new))
        self.assertEqual(len(self.diff(old, new.replace('20}', '21}').replace('1, max', '2, max'))), 2)
        self.assertEqual(len(self.diff(old, old.replace('2Gi', '3Gi').replace('cpu: 2', 'cpu: 3'))), 2)

    def test_cloud_run_action(self):
        old = """runs:
  steps:
    - id: deploy-sync
      with:
        flags: >-
          --cpu=2 --min-instances=${{ inputs.runtime_env == 'prod' && '3' || '0' }}
"""
        self.assertEqual(len(self.diff(old, old.replace("'3'", "'4'"))), 1)
        self.assertFalse(self.diff(old, old.replace("'0'", "'1'")))

    def assert_workflow_raise(self, path, old, new):
        from run_checks import load_manifest, trigger_matches

        manifest = load_manifest(guard.ROOT / '.github/checks-manifest.yaml')
        check = next(check for check in manifest.checks if check.id == 'prod-resource-raises')
        self.assertTrue(any(trigger_matches(pattern, path) for pattern in check.triggers))
        with patch.object(guard, 'changed', return_value=[(path, old, new)]) as changes:
            errors = list(guard.check('base', 'head', TODAY))
        self.assertTrue(any(trigger_matches(pattern, path) for pattern in changes.call_args.args[2:]))
        self.assertEqual(len(errors), 2)
        self.assertTrue(any('cpu 2 -> 4' in error for error in errors))
        self.assertTrue(any('memory ' in error for error in errors))

    def test_desktop_production_cloud_run_flags(self):
        path = '.github/workflows/desktop_backend_prod.yml'
        workflow = yaml.safe_load((guard.ROOT / path).read_text())
        deploy = next(step for step in workflow['jobs']['deploy']['steps'] if step.get('id') == 'deploy-candidate')
        # Exercise the real folded flags without relying on the current live sizing.
        flags = deploy['with']['flags']
        deploy['with']['flags'] = flags + ' --cpu=2 --memory=2Gi'
        old = yaml.safe_dump(workflow)
        deploy['with']['flags'] = flags + ' --cpu=4 --memory=4Gi'
        new = yaml.safe_dump(workflow)
        self.assert_workflow_raise(path, old, new)
        with patch.object(
            guard, 'changed', return_value=[('.github/workflows/desktop_backend_auto_dev.yml', old, new)]
        ):
            self.assertFalse(list(guard.check('base', 'head', TODAY)))

    def test_workflow_ignores_nonprod_jobs_and_unrelated_action_flags(self):
        old = """jobs:
  deploy:
    environment: {name: development}
    steps:
      - uses: google-github-actions/deploy-cloudrun@v3
        with: {flags: '--cpu=2'}
  build:
    steps:
      - uses: example/build@v1
        with: {flags: '--memory=2Gi'}
"""
        self.assertFalse(self.diff(old, old.replace('=2', '=4')))

    def test_finops_workflow_triggers_and_checks_cloud_run_flags(self):
        # Match the FinOps multiline job command without pinning live sizing.
        old = r"""jobs:
  deploy:
    steps:
      - id: deploy
        run: |
          gcloud run jobs deploy "${{ env.SERVICE }}" \
            --memory=2Gi \
            --cpu=2 \
            --quiet
"""
        new = old.replace('--cpu=2', '--cpu=4').replace('--memory=2Gi', '--memory=4Gi')
        self.assert_workflow_raise('.github/workflows/gcp_finops_unit_cost_job.yml', old, new)

    def test_workflow_service_flags_ignore_other_commands_and_artifact_retention(self):
        old = """jobs:
  ship:
    steps:
      - run: |
          gcloud run deploy svc --min-instances 1 --max-instances="8"
          docker run image --memory=1Gi
      - uses: actions/upload-artifact@v4
        with: {retention-days: 7}
"""
        new = old.replace('instances 1', 'instances 2').replace('"8"', '"9"')
        self.assertEqual(len(self.diff(old, new)), 2)
        self.assertFalse(self.diff(old, old.replace('1Gi', '4Gi').replace('days: 7', 'days: 30')))

    def test_production_deployment_resources(self):
        with tempfile.TemporaryDirectory() as temp:
            chart = Path(temp) / 'translation-worker'
            (chart / 'templates').mkdir(parents=True)
            (chart / 'Chart.yaml').write_text('apiVersion: v2\nname: translation-worker\nversion: 1.0.0')
            (chart / 'templates/deployment.yaml').write_text("""apiVersion: apps/v1
kind: Deployment
metadata: {name: translation-worker}
spec:
  replicas: {{ .Values.replicaCount }}
  template:
    spec:
      containers:
        - name: worker
          resources: {{ .Values.resources | toJson }}
""")
            overlay = chart / 'prod_omi_translation_worker_values.yaml'
            overlay.write_text('replicaCount: 1\nresources: {requests: {cpu: 500m, memory: 2Gi, nvidia.com/gpu: 1}}')
            old = render(chart)
            overlay.write_text('replicaCount: 2\nresources: {requests: {cpu: 1, memory: 4Gi, nvidia.com/gpu: 2}}')
            errors = list(increases(old, render(chart), TODAY))
        self.assertEqual(len(errors), 4, errors)
        self.assertTrue(any('spec.replicas 1 -> 2' in error for error in errors), errors)
        for field in ('cpu', 'memory', 'nvidia.com/gpu'):
            self.assertTrue(any(f'resources.requests.{field} ' in error for error in errors), errors)

    def test_production_overlays_even_when_suppressed_in_default_render(self):
        cases = (
            ('backend-listen/prod_omi_backend_listen_values.yaml', 'resources.limits'),
            ('batch-pipeline-worker/prod_projection_jobs_values.yaml', 'autoscaling'),
            ('diarizer/prod_omi_diarizer_batch_spot_steady_values.yaml', 'autoscaling'),
            ('diarizer/prod_omi_diarizer_batch_rollback_prepare_values.yaml', 'autoscaling'),
            ('diarizer/prod_omi_diarizer_batch_bootstrap_values.yaml', 'autoscaling'),
        )
        for filename, section in cases:
            with self.subTest(filename=filename):
                path = 'backend/charts/' + filename
                old = (guard.ROOT / path).read_text()
                values = yaml.safe_load(old)
                fields = values
                for key in section.split('.'):
                    fields = fields[key]
                if section == 'autoscaling':
                    fields['maxReplicas'] += 1
                    fields = values.setdefault('resources', {}).setdefault('requests', {})
                fields.update(cpu=32, memory='64Gi', **{'nvidia.com/gpu': 8})
                values['replicaCount'] = values.get('replicaCount', 0) + 1
                with patch.object(guard, 'changed', return_value=[(path, old, yaml.safe_dump(values))]), patch.object(
                    guard, 'rendered', return_value={}
                ):
                    errors = list(guard.check('base', 'head', TODAY))
                expected = ['cpu', 'memory', 'nvidia.com/gpu', 'replicaCount']
                if section == 'autoscaling':
                    expected.append('maxReplicas')
                for field in expected:
                    self.assertTrue(any(f'{field} ' in error for error in errors), errors)

    def test_node_pool_and_hpa(self):
        old = 'node_pools: {gpu: {max_node_count: 2}}\n---\nspec: {minReplicas: 2, maxReplicas: 2}'
        self.assertEqual(len(self.diff(old, old.replace('2', '3'))), 3)

    def test_run_monitoring_label_metadata_is_a_list(self):
        monitoring = """kind: RunMonitoring
metadata: {name: backend}
spec:
  targetLabels:
    metadata: [service, revision]
  limits: {samples: 25000}
"""
        self.assertFalse(resources(monitoring))
        self.assertTrue(self.diff(monitoring, monitoring + '---\ncloud_run: {api: {max_instances: 4}}'))

    def test_batchshadowd_release_checks_cpu_and_memory(self):
        source = guard.ROOT / 'backend-go/deploy/batchshadowd'
        old = render(source)
        self.assertTrue(old, 'prod-omi-batchshadow must render its enabled deployment')
        with tempfile.TemporaryDirectory() as temp:
            chart = copytree(source, Path(temp) / source.name)
            overlay = chart / 'values-prod.yaml'
            values = yaml.safe_load(overlay.read_text())
            requests = values['resources']['requests']
            for field in ('cpu', 'memory'):
                requests[field] = str(2 * guard.quantity(requests[field]))
            overlay.write_text(yaml.safe_dump(values))
            errors = list(increases(old, render(chart), TODAY))
        for field in ('cpu', 'memory'):
            self.assertTrue(any(f'batchshadowd.resources.requests.{field} ' in error for error in errors), errors)

    def test_go_prod_replicas_without_autoscaler(self):
        for name, kind, count in (('workerd', 'Deployment', 2), ('apid', 'StatefulSet', 6)):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp:
                chart = Path(temp) / 'backend-go/deploy' / name
                (chart / 'templates').mkdir(parents=True)
                (chart / 'Chart.yaml').write_text(f'apiVersion: v2\nname: {name}\nversion: 1.0.0')
                (chart / 'values.yaml').write_text('replicaCount: 1')
                (chart / 'templates/workload.yaml').write_text(
                    f'kind: {kind}\napiVersion: apps/v1\nmetadata: {{name: {name}}}\n'
                    'spec: {replicas: {{ .Values.replicaCount }} }'
                )
                overlay = chart / 'values-prod.yaml'
                overlay.write_text(f'replicaCount: {count}')
                with patch.object(guard, 'ROOT', Path(temp)):
                    old = guard.rendered(None, f'backend-go/deploy/{name}')
                    overlay.write_text(f'replicaCount: {count * 10}')
                    new = guard.rendered(None, f'backend-go/deploy/{name}')
                errors = list(increases(old, new, TODAY))
                self.assertEqual(len(errors), 1)
                self.assertIn(f'{name}.spec.replicas {count} -> {count * 10}', errors[0])

    def test_pusher_container_requests_and_limits(self):
        with tempfile.TemporaryDirectory() as temp:
            chart = Path(temp) / 'pusher'
            (chart / 'templates').mkdir(parents=True)
            (chart / 'Chart.yaml').write_text('apiVersion: v2\nname: pusher\nversion: 1.0.0')
            (chart / 'templates/workload.yaml').write_text("""apiVersion: apps/v1
kind: Deployment
metadata: {name: pusher}
spec:
  template:
    spec:
      containers:
        - name: pusher
          resources: {{ .Values.resources | toJson }}
""")
            overlay = chart / 'prod_omi_pusher_values.yaml'
            overlay.write_text('resources: {requests: {cpu: 0.45, memory: 2Gi}, limits: {cpu: 1, memory: 3.5Gi}}')
            old = render(chart)
            overlay.write_text(
                'resources: {requests: {cpu: 32, memory: 4Gi, nvidia.com/gpu: 1}, '
                'limits: {cpu: 32, memory: 8Gi, nvidia.com/gpu: 1}}'
            )
            errors = list(increases(old, render(chart), TODAY))
            self.assertEqual(len(errors), 6)
            for section in ('requests', 'limits'):
                for metric in ('cpu', 'memory', 'nvidia.com/gpu'):
                    self.assertTrue(any(f'pusher.resources.{section}.{metric} ' in error for error in errors))

    def test_effective_helm_values_and_template(self):
        with tempfile.TemporaryDirectory() as temp:
            chart = Path(temp) / 'worker'
            (chart / 'templates').mkdir(parents=True)
            (chart / 'Chart.yaml').write_text('apiVersion: v2\nname: worker\nversion: 1.0.0')
            (chart / 'values.yaml').write_text('maximum: 4')
            overlay = chart / 'prod_omi_worker_values.yaml'
            overlay.write_text('maximum: 2')
            template = chart / 'templates/hpa.yaml'
            template.write_text(
                'kind: HorizontalPodAutoscaler\napiVersion: autoscaling/v2\nmetadata: {name: worker}\n'
                'spec: {maxReplicas: {{ .Values.maximum }} }'
            )
            old = render(chart)
            (chart / 'values.yaml').write_text('maximum: 9')
            self.assertEqual(render(chart), old)
            template.write_text(template.read_text().replace('.Values.maximum', 'add 1 .Values.maximum'))
            self.assertTrue(list(increases(old, render(chart), TODAY)))

    def test_gcs_reorder_extension_and_removed_delete_rule(self):
        rules = [{'action': {'type': 'Delete'}, 'condition': {'age': i, 'matchesPrefix': [str(i)]}} for i in (1, 7)]
        old = json.dumps({'lifecycle': {'rule': rules}})
        self.assertFalse(self.diff(old, json.dumps({'lifecycle': {'rule': rules[::-1]}})))
        self.assertTrue(self.diff(old, old.replace('"age": 1', '"age": 3')))
        self.assertTrue(self.diff(old, '{}'))
        self.assertTrue(self.diff('{}', 'softDeletePolicy: {retentionDurationSeconds: "604800"}'))

    def test_firestore_ttl(self):
        old = 'collection_groups: [jobs, receipts]\nreceipt_retention_days: 45'
        self.assertTrue(self.diff(old, old.replace('45', '90')))
        self.assertTrue(self.diff(old, old.replace(', receipts', '')))
        self.assertFalse(self.diff(old, old.replace('45', '30')))

    def test_lease_is_local_and_bounded(self):
        body = 'cost-delta-usd-day: 2.5\nexpires: 2027-01-05'
        self.assertTrue(declared(body, TODAY))
        for invalid in ('2026-12-21', '2027-01-06', 'tomorrow'):
            self.assertFalse(declared(body.replace('2027-01-05', invalid), TODAY))
        for invalid in ('NaN', '-1', 'infinite', ''):
            self.assertFalse(declared(body.replace('2.5', invalid), TODAY))
        annotated = 'metadata:\n  annotations:\n    ' + body.replace('\n', '\n    ') + '\nspec: {maxReplicas: 2}'
        self.assertFalse(self.diff('', annotated))
        self.assertTrue(self.diff('', annotated + '\n---\nspec: {minReplicas: 2}'))


if __name__ == '__main__':
    unittest.main()

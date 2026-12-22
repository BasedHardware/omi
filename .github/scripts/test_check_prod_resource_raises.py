import json
from datetime import date
from pathlib import Path
import tempfile
import unittest

from check_prod_resource_raises import declared, increases, render, resources

TODAY = date(2026, 12, 22)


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

    def test_node_pool_and_hpa(self):
        old = 'node_pools: {gpu: {max_node_count: 2}}\n---\nspec: {minReplicas: 2, maxReplicas: 2}'
        self.assertEqual(len(self.diff(old, old.replace('2', '3'))), 3)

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

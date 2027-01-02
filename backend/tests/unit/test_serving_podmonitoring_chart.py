"""Listen/pusher GMP discovery must match the serving pods and authenticated metrics route."""

import csv
import json
import re
import shutil
import subprocess
from copy import deepcopy
from pathlib import Path

import pytest
import yaml

from tests.support.gmp_queue_rules import queue_recording_names

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize('chart,values_suffix', [('backend-listen', 'backend_listen'), ('pusher', 'pusher')])
@pytest.mark.parametrize('stage', ['dev', 'prod'])
def test_serving_podmonitoring_render(chart, values_suffix, stage):
    helm = shutil.which('helm')
    if helm is None:
        pytest.skip('helm is not installed')
    chart_dir = ROOT / 'backend/charts' / chart
    command = [
        helm,
        'template',
        'synthetic-release',
        str(chart_dir),
        '--namespace',
        f'{stage}-omi-backend',
        '-f',
        str(chart_dir / f'{stage}_omi_{values_suffix}_values.yaml'),
        '--set-string',
        'image.tag=synthetic',
        '--set-string',
        'fullnameOverride=synthetic-serving',
        '--set-string',
        'nameOverride=synthetic-name',
    ]

    def render(*extra):
        result = subprocess.run(command + list(extra), check=True, capture_output=True, text=True, timeout=30)
        return [doc for doc in yaml.safe_load_all(result.stdout) if doc]

    default = render()
    monitors = [doc for doc in default if doc['kind'] == 'PodMonitoring']
    assert len(monitors) == (2 if stage == 'prod' else 1)
    monitor = next(m for m in monitors if m['metadata']['name'] == 'synthetic-serving')
    assert monitor['apiVersion'] == 'monitoring.googleapis.com/v1'
    assert monitor['metadata']['name'] == 'synthetic-serving'
    deployment = next(doc for doc in default if doc['kind'] == 'Deployment')
    service = next(doc for doc in default if doc['kind'] == 'Service')
    selector = monitor['spec']['selector']['matchLabels']
    assert selector == deployment['spec']['selector']['matchLabels'] == service['spec']['selector']
    assert selector.items() <= deployment['spec']['template']['metadata']['labels'].items()
    port = deployment['spec']['template']['spec']['containers'][0]['ports'][0]
    assert port['name'] == service['spec']['ports'][0]['targetPort'] == 'http'
    assert port['containerPort'] == service['spec']['ports'][0]['port'] == 8080
    expected_endpoint = {
        'port': port['name'],
        'path': '/metrics',
        # Prod GMP fast job is 60s (SCA-3881); local Prometheus keeps 15s for HPA and pages.
        'interval': '60s' if stage == 'prod' else '15s',
        'authorization': {
            'type': 'Bearer',
            'credentials': {'secret': {'name': 'metrics-scrape-token', 'key': 'token'}},
        },
    }
    if stage == 'prod':
        fast = monitor['spec']['endpoints'][0]['metricRelabeling']
        assert len(fast) == 3
        assert fast[1]['action'] == 'drop' and fast[1]['sourceLabels'] == ['__name__']
        assert fast[2]['action'] == 'drop' and fast[2]['sourceLabels'] == ['__name__']
        assert fast[0]['action'] == 'keep' and fast[0]['sourceLabels'] == ['__name__']
        expected_endpoint['metricRelabeling'] = fast
        bulk = next(m for m in monitors if m['metadata']['name'] == 'synthetic-serving-bulk')
        assert bulk['spec']['selector'] == monitor['spec']['selector']
        assert bulk['spec']['targetLabels'] == monitor['spec']['targetLabels']
        bulk_endpoint = dict(expected_endpoint, interval='120s')
        bulk_endpoint['metricRelabeling'] = [dict(fast[0], action='drop'), fast[1], fast[2]]
        assert bulk['spec']['endpoints'] == [bulk_endpoint]
        rollback_bulk = deepcopy(bulk)
        rollback_bulk['spec']['endpoints'][0]['interval'] = '60s'
        assert render('--set-string', 'podMonitoring.bulkInterval=60s') == [
            rollback_bulk if doc is bulk else doc for doc in default
        ]
        # Only PodMonitoring changes: the pod template, HPA, RBAC and service
        # must be identical to the single 15s scrape configuration.
        unsplit = render('--set-string', 'podMonitoring.bulkInterval=')
        assert [d for d in default if d['kind'] != 'PodMonitoring'] == [
            d for d in unsplit if d['kind'] != 'PodMonitoring'
        ]
        original = next(d for d in unsplit if d['kind'] == 'PodMonitoring')
        assert original['spec']['endpoints'] == [
            {k: v for k, v in expected_endpoint.items() if k != 'metricRelabeling'}
        ]

        def retained(rules, name):
            return all(bool(re.fullmatch(r['regex'], name)) == (r['action'] == 'keep') for r in rules)

        assert retained(fast, "omi_conversation_typesense_delete_total")
        assert not retained(bulk_endpoint["metricRelabeling"], "omi_conversation_typesense_delete_total")

        excluded = {
            'omi_stt_cost_routing_ignored_deaths_total',
            'omi_stt_cost_routing_ignored_deaths_created',
            *(
                family + suffix
                for family in ('privacy_session_cycle_operations', 'omi_batch_pipeline_inter_upload_gap_seconds')
                for suffix in ('', '_bucket', '_count', '_sum', '_created')
            ),
        }
        # Complements are checked against the observed inventory AND future names.
        metrics = json.loads((ROOT / 'backend/charts/monitoring/metric-inventory.prod.json').read_text())
        with (ROOT / 'backend/docs/monitoring/2026-11-17-serving-metrics-consumers.csv').open() as stream:
            observed_names = {row['metric'] for row in csv.DictReader(stream)}
        names = (
            set(metrics['declared_metrics'])
            | observed_names
            | excluded
            | {
                'future_metric_total',
                'omi_fallback_total',
                'omi_stt_cost_routing_ignored_deaths_total',
                'omi_firestore_billed_reads_by_origin_total',
            }
        )
        # Families no GMP consumer reads stay only in local Prometheus (unreadFamilies).
        unread = re.compile(fast[2]['regex']).fullmatch
        excluded |= {name for name in names if unread(name)}
        assert 'omi_stt_provider_circuit_trip_total' in excluded
        for name in names:
            copies = retained(fast, name) + retained(bulk_endpoint['metricRelabeling'], name)
            assert copies == int(name not in excluded), name
        if chart == 'pusher':
            for name in (
                'omi_pusher_http_requests_total',
                'omi_pusher_http_response_seconds_bucket',
                'omi_pusher_http_response_seconds_count',
                'omi_pusher_http_response_seconds_sum',
            ):
                assert retained(fast, name)
                assert not retained(bulk_endpoint['metricRelabeling'], name)
        for name in (
            'backend_listen_active_ws_connections',
            'pusher_active_ws_connections',
            'privacy_check_calls_total',
            'privacy_ttl_cache_disabled',
            'omi_firestore_billed_reads_by_caller_total',
            'omi_firestore_caller_label_overflow_total',
            'omi_batch_pipeline_completed_audio_seconds_total',
            'omi_batch_pipeline_backlog_refused_total',
            'omi_batch_pipeline_privacy_post_window_pending',
            'omi_audio_pcm_storage_total',
            'omi_audio_pcm_storage_seconds_bucket',
            'omi_audio_custody_failures_total',
            'omi_audio_raw_read_total',
            'omi_record_token_late_append_total',
            'omi_stt_cost_routing_snapshot_timestamp_seconds',
        ):
            assert retained(fast, name), name
        for name in (
            'omi_firestore_billed_writes_by_caller_total',
            'omi_firestore_billed_writes_by_origin_total',
            'omi_conversations_v3_end_or_landing_to_summary_seconds_bucket',
            'omi_conversations_v3_end_to_summary_by_arm_seconds_bucket',
            'omi_conversations_v3_finish_to_visible_by_arm_seconds_bucket',
            'omi_conversations_v3_end_to_done_shown_seconds_bucket',
            'omi_conversations_v3_end_request_to_summary_seconds_bucket',
            'omi_conversations_v3_end_request_to_summary_by_arm_seconds_bucket',
            'omi_conversations_v3_end_request_to_title_seconds_bucket',
            'omi_conversations_v3_end_request_to_title_by_arm_seconds_bucket',
            'omi_conversations_v3_end_request_matches_total',
            'omi_conversations_v3_end_tap_to_request_seconds_bucket',
            'omi_conversations_v3_end_tap_to_request_by_arm_seconds_bucket',
            'omi_translation_errors_total',
            'omi_translation_requests_total',
            'omi_conversations_v3_end_tap_to_summary_seconds_bucket',
            'omi_conversations_v3_end_tap_to_summary_by_arm_seconds_bucket',
            'omi_conversations_v3_end_tap_to_title_seconds_bucket',
            'omi_conversations_v3_end_tap_to_title_by_arm_seconds_bucket',
            'omi_conversations_v3_end_request_taps_total',
            'omi_conversations_v3_speech_gap_seconds_bucket',
            'omi_conversations_v3_group_max_speech_gap_seconds_count',
            'omi_conversations_v3_summary_wait_total',
            'omi_conversations_v3_fast_finish_skipped_total',
            'omi_batch_pipeline_fresh_ambient_admitted_to_text_seconds_bucket',
            'omi_batch_pipeline_fresh_ambient_ready_to_commit_seconds_bucket',
            'omi_batch_pipeline_fresh_ambient_end_to_summary_seconds_bucket',
            'omi_batch_pipeline_admitted_to_text_by_priority_seconds_count',
            'omi_batch_pipeline_sync_priority_assigned_total',
            'omi_batch_pipeline_sync_tail_priority_candidates_total',
            'omi_batch_pipeline_sync_tail_sibling_order_total',
            *(
                f'omi_batch_pipeline_sync_tail_{family}_to_text_seconds_{suffix}'
                for family in ('admitted', 'pcm_end')
                for suffix in ('bucket', 'sum', 'count')
            ),
        ):
            # These diagnostic families get the lower-cost 120s production scrape.
            assert retained(bulk_endpoint['metricRelabeling'], name), name
        # All application metrics referenced by a GMP page keep the fast GMP resolution.
        from scripts.alert_backtest import metric_names
        from tests.unit.test_go_session_audio_deploy import NAME as saver_name, ONLY, RUN, documents

        # The standalone playback saver has its own fast scrape and keep list.
        saver = documents(*RUN, *ONLY)['PodMonitoring', saver_name]
        (saver_endpoint,) = saver['spec']['endpoints']
        assert saver_endpoint['interval'] == '15s'

        # Long-window warnings may read the 120s scrape: each window holds at least 30 samples.
        # omi_fallback_total has ~69k live series (2026-12-03), so a 15s scrape would cost
        # tens of dollars a day; the GMP shadow matched in-cluster decisions at 120s.
        bulk_resolution_ok = {
            'omi-live-translation-failure-rate',  # 24h window includes the Listen bulk job.
            'omi-stt-fallback-leg-dead',
            'omi-owner-identified-share-drop',
            'omi-capture-retry-cap-shadow-7d',
            'omi-merge-leftovers-failed',
            'omi-merge-held-for-a-person',
            'omi-v3-backoff-owners',
            'omi-v3-recent-speech-park',
        }
        rules = json.loads((ROOT / 'backend/charts/monitoring/alert-rules.json').read_text())
        recorded = queue_recording_names()
        # Go services export these under their own PodMonitoring, which relabels nothing (checked below),
        # so the listen and pusher fast lists need not keep them.
        go_owned = ('omi_go_batch_', 'omi_api_', 'omi_session_privacy_')
        for chart in ('workerd', 'apid'):
            go_monitoring = (ROOT / 'backend-go/deploy' / chart).rglob('*.yaml')
            texts = [path.read_text() for path in go_monitoring if 'templates' in path.parts]
            monitors = [t for t in texts if 'kind: PodMonitoring' in t]
            assert monitors and not any('metricRelabeling' in t for t in monitors), chart
        for rule in rules:
            for node in rule['data']:
                if node.get('datasourceUid') != 'gmp-cloud-run':
                    continue
                if rule['uid'] in bulk_resolution_ok:
                    windows = re.findall(r'\[(\d+)([mhd])[:\]]', node['model']['expr'])
                    assert windows, rule['uid']
                    assert all(int(n) * {'m': 60, 'h': 3600, 'd': 86400}[u] >= 3600 for n, u in windows), (
                        rule['uid'],
                        windows,
                    )
                    continue
                for name in metric_names(node.get('model', {}).get('expr', '')) - recorded:
                    if (
                        name.startswith(('omi_', 'privacy_'))
                        and not name.startswith(go_owned)
                        and 'cluster="__run__"' not in node['model']['expr']
                    ):
                        if f'job="{saver_name}"' in node['model']['expr'] or name.startswith('omi_go_audio_saver_'):
                            assert f'job="{saver_name}"' in node['model']['expr']
                            assert retained(saver_endpoint['metricRelabeling'], name), (rule['uid'], name)
                        else:
                            assert retained(fast, name), (rule['uid'], name)
        # A missing partition expression must fail rather than drop all fast metrics.
        failed = subprocess.run(
            command + ['--set-string', 'podMonitoring.fastMetrics='], capture_output=True, text=True, timeout=30
        )
        assert failed.returncode != 0
        assert 'fastMetrics is required' in failed.stderr
    assert monitor['spec']['endpoints'] == [expected_endpoint]
    roles = [doc for doc in default if doc['kind'] == 'Role']
    bindings = [doc for doc in default if doc['kind'] == 'RoleBinding']
    assert len(roles) == len(bindings) == 1
    role, binding = roles[0], bindings[0]
    for resource in (role, binding):
        assert resource['apiVersion'] == 'rbac.authorization.k8s.io/v1'
        assert resource['metadata']['name'] == 'synthetic-serving-metrics-scrape'
        assert resource['metadata']['namespace'] == f'{stage}-omi-backend'
    assert role['rules'] == [
        {
            'apiGroups': [''],
            'resources': ['secrets'],
            'resourceNames': [monitor['spec']['endpoints'][0]['authorization']['credentials']['secret']['name']],
            'verbs': ['get', 'list', 'watch'],
        }
    ]
    assert binding['roleRef'] == {
        'apiGroup': 'rbac.authorization.k8s.io',
        'kind': 'Role',
        'name': role['metadata']['name'],
    }
    assert binding['subjects'] == [{'kind': 'ServiceAccount', 'name': 'collector', 'namespace': 'gmp-system'}]
    assert not any(doc['kind'] == 'Secret' for doc in default)
    assert render('--set', 'podMonitoring.enabled=true') == default
    assert render('--set', 'podMonitoring.enabled=false') == [
        doc for doc in default if doc['kind'] not in {'PodMonitoring', 'Role', 'RoleBinding'}
    ]
    overridden = next(
        doc
        for doc in render('--set-string', 'podMonitoring.interval=30s')
        if doc['kind'] == 'PodMonitoring' and doc['metadata']['name'] == 'synthetic-serving'
    )
    assert overridden['spec']['endpoints'][0]['interval'] == '30s'
    if chart == 'pusher':
        # The isolated prod canary borrows the shared KSA and the shared collector Role; the CI
        # deployer cannot create RBAC, so the canary must render none of its own.
        canary = render('--set', 'serviceAccount.create=false', '--set-string', 'serviceAccount.name=shared')
        assert [doc for doc in canary if doc['kind'] == 'PodMonitoring'] == monitors
        assert not any(doc['kind'] in {'Role', 'RoleBinding'} for doc in canary)


def _gmp_queries():
    """Every query that reads GMP: gmp-cloud-run panels/rules and the GMP Rules/GlobalRules."""
    monitoring = ROOT / 'backend/charts/monitoring'
    found = []

    def walk(node, datasource):
        if isinstance(node, dict):
            source = node.get('datasource')
            if isinstance(source, dict) and source.get('uid'):
                datasource = source['uid']
            if node.get('datasourceUid'):
                datasource = node['datasourceUid']
            for key in ('expr', 'expression'):
                if isinstance(node.get(key), str) and datasource == 'gmp-cloud-run':
                    found.append(node[key])
            for value in node.values():
                walk(value, datasource)
        elif isinstance(node, list):
            for value in node:
                walk(value, datasource)

    for path in sorted(monitoring.rglob('*.json')):
        if 'inventory' in path.name or 'shadow' in path.name or 'backtest' in path.name:
            continue
        walk(json.loads(path.read_text()), 'prometheus')
    for rules in (monitoring / 'batch-cost/recording-rules.yaml', monitoring / 'queue-flow/recording-rules.json'):
        document = yaml.safe_load(rules.read_text())
        found += [rule['expr'] for group in document['spec']['groups'] for rule in group['rules']]
    return found


@pytest.mark.parametrize('chart,values_suffix', [('backend-listen', 'backend_listen'), ('pusher', 'pusher')])
def test_unread_families_have_no_gmp_reader(chart, values_suffix):
    # SCA-3881: unreadFamilies stop the GMP copy only. A GMP panel, alert or rule that reads one
    # would go blank, so move the family out of unreadFamilies before pointing GMP at it.
    values = yaml.safe_load((ROOT / f'backend/charts/{chart}/prod_omi_{values_suffix}_values.yaml').read_text())
    families = values['podMonitoring']['unreadFamilies']
    assert families == sorted(set(families))
    unread = re.compile('(' + '|'.join(families) + ')(_total|_created|_bucket|_sum|_count)?')
    queries = _gmp_queries()
    assert len(queries) > 100
    readers = sorted(
        {name for query in queries for name in re.findall(r'[A-Za-z_:][A-Za-z0-9_:]*', query) if unread.fullmatch(name)}
    )
    assert not readers, readers

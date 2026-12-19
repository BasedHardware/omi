"""Guard the direct GMP cutover, including normalized names and recording rules.

Production no longer installs a copy-back job. Development retains its two
exporter configs. New local selectors must identify a GKE job whenever a
family also has a Cloud Run producer.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Iterator

import pytest
import yaml

MONITORING = Path(__file__).resolve().parents[3] / 'backend/charts/monitoring'
EXPORTERS = MONITORING / 'prometheus-stackdriver-exporter'
COPYBACK_JOB = 'cloud-run-application-metrics'
NOT_IN_CLUSTER = {'gmp-cloud-run', '__expr__'}
# Inventories, backtests and shadow mappings describe queries; they are not readers.
NOT_READERS = (
    'prometheus-stackdriver-exporter',
    'metric-inventory',
    'gmp-query-migration',
    'gmp-shadow',
    'backtest',
    'live-alert-gate',
    'expected-targets',
    '/templates/',
)

NO_LONGER_COPIED = (
    'omi_chat_search_tool_outcomes_total',
    'omi_client_app_startup_duration_seconds',
    'omi_client_journey_issues_total',
    'omi_conversation_duration_seconds',
    'omi_daily_summary_resumed_cohort_age_seconds',
    'omi_fallback_total',
    'omi_firestore_read_operations_total',
    'omi_home_rows_user_day_count_total',
    'omi_home_rows_user_day_sum_total',
    'omi_journey_failure_reason_total',
    'omi_listen_audio_decode_failures_total',
    'omi_listen_demand_failure_detail_total',
    'omi_product_event_total',
    'omi_stt_chain_exhausted_total',
    'omi_stt_provider_circuit_open',
    'omi_stt_provider_retired',
    'omi_stt_stream_close_total',
    'omi_conversation_finalization_dead_letter_total',
    'omi_stt_cap_recovery_reconciliation_total',
    # Every held-content family but the snapshot clock the alerts read.
    'omi_held_content_backlog_items',
    'omi_held_content_backlog_release_total',
    'omi_held_content_capture_total',
    'omi_held_content_choice_total',
    'omi_held_content_choice_5xx_total',
    'omi_held_content_choice_latency_seconds',
    'omi_held_content_cohort_percent',
    'omi_held_content_cohort_refresh_failures_total',
    'omi_held_content_cohort_source',
    'omi_held_content_deferred_seconds_total',
    'omi_held_content_erasure_total',
    'omi_held_content_live_storage_quota_refusals_total',
    'omi_held_content_oldest_age_seconds',
    'omi_held_content_paid_observed_at_seconds',
    'omi_held_content_paid_oldest_age_seconds',
    'omi_held_content_pcm_custody_seconds',
    'omi_held_content_pending_count',
    'omi_held_content_pending_seconds',
    'omi_held_content_publication_retry_total',
    'omi_held_content_recovery_total',
    'omi_held_content_recovery_skipped_total',
    'omi_held_content_staging_retry_total',
    'omi_held_content_transition_tail_total',
    'omi_held_content_undated_pending_count',
    # SCA-3881 W2A-2: families read only by dashboards, an unused recording rule, the
    # pending vertex rule, or nothing; their readers query gmp-cloud-run.
    'omi_capture_finalization_reconciliations_total',
    'omi_client_events_total',
    'omi_client_journey_accepted_total',
    'omi_client_journey_duration_seconds',
    'omi_client_journey_terminal_total',
    'omi_client_telemetry_rejected_total',
    'omi_conversation_relevance_decision_total',
    'omi_conversation_summary_vector_upserts_total',
    'omi_journey_latency_seconds',
    'omi_live_session_transcript_outcome_total',
    'omi_owner_recognition_conversations_total',
    'omi_record_token_lease_renewal_failures_total',
    'omi_record_token_lease_signal_gap_seconds',
    'omi_stt_provider_connect_total',
    'omi_subscription_events_total',
    'omi_sync_intake_total',
    'omi_sync_upload_total',
    'omi_translation_cache_ops_total',
    'omi_translation_chars_total',
    'omi_translation_errors_total',
    'omi_translation_latency_seconds',
    'omi_translation_requests_total',
    'omi_translation_skip_total',
    'omi_vertex_managed_25_attempts_total',
    'omi_vertex_managed_25_on_demand_responses_total',
    'omi_vertex_non_dream_flash_after_cutover_attempts_total',
)


def _queries(node: Any, datasource: str) -> Iterator[tuple[str, str]]:
    if isinstance(node, dict):
        source = node.get('datasource')
        if isinstance(source, dict) and source.get('uid'):
            datasource = source['uid']
        elif isinstance(source, str) and source:
            datasource = source
        if node.get('datasourceUid'):
            datasource = node['datasourceUid']
        for key in ('expr', 'expression', 'query', 'definition'):
            value = node.get(key)
            if isinstance(value, str) and ('omi_' in value or COPYBACK_JOB in value):
                yield datasource, value
        for value in node.values():
            yield from _queries(value, datasource)
    elif isinstance(node, list):
        for value in node:
            yield from _queries(value, datasource)


def _in_cluster_queries() -> list[tuple[str, str]]:
    found = []
    for path in sorted(MONITORING.rglob('*')):
        if not path.is_file() or any(part in str(path) for part in NOT_READERS):
            continue
        if path.suffix == '.json':
            documents = [json.loads(path.read_text(encoding='utf-8'))]
        elif path.suffix in ('.yaml', '.yml'):
            documents = list(yaml.safe_load_all(path.read_text(encoding='utf-8')))
        else:
            continue
        for document in documents:
            # Managed Prometheus evaluates GlobalRules directly against GMP.
            if isinstance(document, dict) and document.get('kind') == 'GlobalRules':
                assert document['apiVersion'] == 'monitoring.googleapis.com/v1'
                continue
            for datasource, query in _queries(document, 'prometheus'):
                if datasource not in NOT_IN_CLUSTER:
                    found.append((str(path.relative_to(MONITORING)), query))
    return found


def _selects_copyback_job(selector: str | None) -> bool:
    for match in re.finditer(r'job\s*(=~|!~|!=|=)\s*"([^"]*)"', selector or ''):
        operator, value = match.groups()
        matches = re.fullmatch(value, COPYBACK_JOB) if '~' in operator else value == COPYBACK_JOB
        if bool(matches) == operator.startswith('!'):
            return False
    return True


def _imported_prefixes() -> list[str]:
    prefixes = []
    for path in EXPORTERS.glob('*_cloud_run_metrics_exporter.yaml'):
        values = yaml.safe_load(path.read_text(encoding='utf-8'))
        prefixes += [p.split('/', 1)[1] for p in values['stackdriver']['metrics']['prefixes']]
    return prefixes


@pytest.mark.parametrize('family', NO_LONGER_COPIED)
def test_family_is_no_longer_pinned_by_either_exporter(family):
    # The remaining dev bridge must not grow new imports.
    assert f'{family}/' not in _imported_prefixes()


@pytest.mark.parametrize('family', NO_LONGER_COPIED)
def test_no_in_cluster_reader_selects_a_family_that_is_no_longer_copied(family):
    pattern = re.compile(
        r'(?<![A-Za-z0-9_:])' + re.escape(family) + r'(?:_bucket|_sum|_count)?(?![A-Za-z0-9_:])\s*(\{[^}]*\})?'
    )
    readers = [
        (path, match.group(0))
        for path, query in _in_cluster_queries()
        for match in pattern.finditer(query)
        if _selects_copyback_job(match.group(1))
    ]
    assert (
        not readers
    ), f'{family} is read from in-cluster Prometheus; use gmp-cloud-run or scope to a local job: {readers}'


@pytest.mark.parametrize(
    'prefix',
    (
        'omi_journey_',
        'omi_client_journey_',
        'omi_sync_intake',
        'omi_record_token_lease_',
        'omi_capture_finalization_',
        'omi_batch_pipeline_fresh_ambient_',
    ),
)
def test_blanket_prefixes_stay_pinned_to_alerted_families(prefix):
    # A blanket prefix re-imports every family under it on every scrape; pin alerted families instead.
    assert prefix not in _imported_prefixes()


def test_the_reader_scan_sees_a_known_in_cluster_reader():
    assert any('omi_journey_terminal_total{job="pusher-metrics"' in query for _, query in _in_cluster_queries())


def test_production_has_no_copyback_jobs_or_implicit_readers():
    assert not list(EXPORTERS.glob('prod*cloud_run_metrics_exporter.yaml'))
    values = MONITORING / 'kube-prometheus-stack/prod_omi_monitoring_values.yaml'
    assert COPYBACK_JOB not in values.read_text()
    # Include the last production prefixes, even when a counter is dormant.
    families = re.compile(
        r'\b(omi_(?:journey_|sync_dispatch_attempts_|sync_transcription_job_|backlog_state_|capture_retry_cap_|'
        r'capture_finalization_|batch_(?:pipeline_census_|timeliness_|held_expired_|held_oldest_|projection_drain_|'
        r'record_dead_letter_|record_pending_)|client_device_signal_|enrichment_(?:obligation_|summary_repair_)|'
        r'finalization_(?:byok_|pair_)|firestore_documents_per_operation|held_content_fleet_snapshot_|'
        r'queue_oldest_ready_|record_(?:seal_nojob_|token_lease_|token_late_append_))\w*)\s*(\{[^}]*\})?'
    )
    for path, query in _in_cluster_queries():
        assert COPYBACK_JOB not in query, path
        for metric, labels in families.findall(query):
            assert not _selects_copyback_job(labels), (path, metric, labels)


def test_direct_health_rules_fail_on_absent_samples():
    from scripts.alert_backtest import evaluate

    rules = {r['uid']: r for r in json.loads((MONITORING / 'alert-rules.json').read_text())}
    # Values on a missing namespace include the PromQL fallback, before Grafana math.
    for uid, missing, healthy in (
        ('omi-cloud-run-metric-names-unnormalized', 2, 0),
        ('omi-cloud-run-egress-query-rejected', 1, 0),
        ('omi-cloud-run-egress-down', 0, 1),
        ('omi-scrape-cloud-run-application-metrics', 1, 0),
        ('omi-census-snapshot-blind', 1e9, 0),
    ):
        rule = rules[uid]
        node = rule['data'][0]
        assert node['datasourceUid'] == node['model']['datasource']['uid'] == 'gmp-cloud-run'
        assert 'or vector(' in node['model']['expr']
        assert evaluate(rule, {'A': {(): [missing]}}) == {(): 1}
        assert evaluate(rule, {'A': {(): [healthy]}}) == {(): 0}
    stocks = rules['omi-census-stocks-blind']
    assert stocks['noDataState'] == 'Alerting'
    assert 'topk(1, omi_batch_pipeline_census_snapshot_timestamp_seconds' in stocks['data'][0]['model']['expr']
    assert evaluate(stocks, {'A': {(): [61 - 58]}}) == {(): 1}
    assert evaluate(stocks, {'A': {(): [61 - 61]}}) == {(): 0}


def test_retry_cap_quarantines_include_worker_lease_expiry_and_cloud_run():
    uid = 'omi-backlog-retry-cap-quarantine-rate'
    for path in ('alerts/backlog-state-machine.json', 'alert-rules.json'):
        rules = json.loads((MONITORING / path).read_text())
        rule = next(rule for rule in rules if rule['uid'] == uid)
        query, threshold = rule['data'][:2]
        assert query['datasourceUid'] == 'gmp-cloud-run'
        assert query['model']['expr'] == (
            'sum(increase(omi_capture_retry_cap_total{project_id="based-hardware",location="us-central1",'
            'cluster=~"__run__|prod-omi-gke",'
            'job=~"omi-cloud-run-application-metrics|prod-omi-batch-pipeline-worker(-.*)?",'
            'namespace=~"backend-integration|backend-sync|backend-sync-backfill|prod-omi-backend",'
            'outcome="quarantine"}[30m])) or vector(0)'
        )
        assert threshold['model']['expression'] == '$A > 50'

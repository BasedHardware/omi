"""No in-cluster reader depends on a Cloud Run family dev stopped copying back.

The two Cloud Run stackdriver exporters copy GMP families into in-cluster Prometheus
as job="cloud-run-application-metrics", billed per time series returned on every
scrape (SCA-3881). Production keeps the live SCA-3881 W2A-2 imports pending reader parity.
Readers of these families should query gmp-cloud-run. This test fails if an alert rule,
dashboard panel or recording rule that runs on in-cluster Prometheus could still
select one of them from the copy-back job.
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
    'omi_held_content_intake_waiting_oldest_age_seconds',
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
)
DEV_ONLY_DROPS = (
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
        for key in ('expr', 'expression', 'query'):
            value = node.get(key)
            if isinstance(value, str) and 'omi_' in value:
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


def _imported_prefixes(env: str) -> list[str]:
    prefixes = []
    for profile in ('', 'sync_'):
        path = EXPORTERS / f'{env}_{profile}omi_cloud_run_metrics_exporter.yaml'
        values = yaml.safe_load(path.read_text(encoding='utf-8'))
        prefixes += [p.split('/', 1)[1] for p in values['stackdriver']['metrics']['prefixes']]
    return prefixes


@pytest.mark.parametrize('env', ('prod', 'dev'))
def test_exporters_omit_retired_family_pins(env):
    prefixes = _imported_prefixes(env)
    retired = NO_LONGER_COPIED + DEV_ONLY_DROPS if env == 'dev' else NO_LONGER_COPIED
    for family in retired:
        assert f'{family}/' not in prefixes


@pytest.mark.parametrize('family', NO_LONGER_COPIED + DEV_ONLY_DROPS)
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
    assert not readers, f'{family} is read from in-cluster Prometheus; use gmp-cloud-run or keep the import: {readers}'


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
def test_dev_blanket_prefixes_stay_pinned_to_alerted_families(prefix):
    # A blanket prefix re-imports every family under it on every scrape; pin alerted families instead.
    assert prefix not in _imported_prefixes('dev')


def test_the_reader_scan_sees_a_known_in_cluster_reader():
    # Guards the scan itself: the record-token lease alerts read the copy-back job in-cluster.
    assert any('omi_record_token_lease_' in query for _, query in _in_cluster_queries())

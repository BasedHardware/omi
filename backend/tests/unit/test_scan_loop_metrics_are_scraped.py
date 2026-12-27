"""Guarded-scan progress metrics must reach GMP from every workload that runs a scan loop (SCA-7909).

The sync/integration and backend-sync Cloud Run keep rules list metric families explicitly, and the GKE batch
worker and record-seal worker serve private registries (FC-metric-dropped-by-scrape-allowlist).
"""

import re
from pathlib import Path

import pytest
import yaml
from prometheus_client import CollectorRegistry

from database import guarded_scan

BACKEND = Path(__file__).resolve().parents[2]
FAMILIES = (
    'omi_scan_loop_rows_total',
    'omi_scan_loop_last_pass_timestamp_seconds',
    'omi_scan_loop_last_progress_timestamp_seconds',
    'omi_scan_loop_saturated_passes_total',
    'omi_go_conversation_deletes_waiting',
    'omi_go_conversation_delete_oldest_seconds',
    'omi_go_conversation_deletes_observed_at_seconds',
)


def _keep_regex(profile):
    config = yaml.safe_load((BACKEND / 'deploy' / profile).read_text(encoding='utf-8'))
    keep = [rule for rule in config['spec']['endpoints'][0]['metricRelabeling'] if rule['action'] == 'keep']
    assert len(keep) == 1, profile
    return keep[0]['regex']


@pytest.mark.parametrize(
    'profile',
    (
        'cloud_run_gmp_sidecar.yaml',
        'cloud_run_gmp_sync.yaml',
        'cloud_run_gmp_backend_sync.yaml',
        'cloud_run_gmp_backend_integration.yaml',
    ),
)
@pytest.mark.parametrize('name', FAMILIES)
def test_scan_loop_families_survive_the_keep_rule(profile, name):
    assert re.fullmatch(_keep_regex(profile), name), (profile, name)


def test_a_private_registry_can_carry_every_scan_loop_collector():
    registry = CollectorRegistry()
    for collector in guarded_scan.COLLECTORS:
        registry.register(collector)
    guarded_scan.ROWS.labels(loop='scrape_check', outcome='progressed').inc()
    names = {metric.name for metric in registry.collect()}
    assert {
        'omi_scan_loop_rows',
        'omi_scan_loop_last_pass_timestamp_seconds',
        'omi_scan_loop_last_progress_timestamp_seconds',
        'omi_scan_loop_saturated_passes',
    } <= names


def test_private_registry_workloads_register_the_scan_loop_collectors():
    worker = (BACKEND / 'diarizer' / 'batch_pipeline_runtime.py').read_text(encoding='utf-8')
    assert 'SCAN_LOOP_COLLECTORS' in worker.split('def health_server', 1)[1]
    seal = (BACKEND / 'utils' / 'batch_pipeline' / 'record_seal_worker.py').read_text(encoding='utf-8')
    assert 'SCAN_LOOP_COLLECTORS' in seal.split('class Metrics', 1)[1]

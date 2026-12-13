from __future__ import annotations

import os
from pathlib import Path
import socket
import subprocess
import sys
from urllib.request import urlopen

import pytest
from prometheus_client.parser import text_string_to_metric_families

from utils import metrics


def _unused_port() -> int:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return int(sock.getsockname()[1])


def test_sidecar_server_is_loopback_only_and_needs_no_bearer(monkeypatch):
    port = _unused_port()
    monkeypatch.setenv('PROMETHEUS_SIDECAR_PORT', str(port))
    try:
        metrics.start_metrics_sidecar_server()
        assert metrics._sidecar_server.server_address[0] == '127.0.0.1'
        with urlopen(f'http://127.0.0.1:{port}/metrics', timeout=2) as response:
            body = response.read().decode('utf-8')
        assert response.status == 200
        assert 'omi_journey_accepted_total' in body
    finally:
        metrics.stop_metrics_sidecar_server()


def test_sidecar_server_rejects_invalid_port(monkeypatch):
    monkeypatch.setenv('PROMETHEUS_SIDECAR_PORT', 'not-a-port')

    with pytest.raises(RuntimeError, match='must be an integer'):
        metrics.start_metrics_sidecar_server()


@pytest.mark.parametrize('revision', ['backend-integration-00001-abc', 'backend-integration-00002-def', None])
def test_tokenless_write_shadow_exposition_preserves_emitting_revision(revision):
    env = os.environ.copy()
    env.pop('K_REVISION', None)
    env.pop('PROMETHEUS_MULTIPROC_DIR', None)
    if revision is not None:
        env['K_REVISION'] = revision

    body = subprocess.check_output(
        [
            sys.executable,
            '-c',
            'from database.batch_privacy_write_cache import tokenless_shadow_counter\n'
            'from prometheus_client import generate_latest\n'
            'tokenless_shadow_counter("lease", "unavailable").inc()\n'
            'print(generate_latest().decode(), end="")\n',
        ],
        cwd=Path(__file__).resolve().parents[2],
        env=env,
        timeout=10,
        text=True,
    )
    samples = [
        sample
        for family in text_string_to_metric_families(body)
        for sample in family.samples
        if sample.name == 'omi_batch_pipeline_privacy_tokenless_write_shadow_total'
    ]
    expected = {
        (site, outcome): float(site == 'lease' and outcome == 'unavailable')
        for site in ('probe', 'lease')
        for outcome in ('match', 'changed_within_window', 'mismatch_outside_window', 'unavailable')
    }
    assert len(samples) == len(expected)
    assert {(sample.labels['site'], sample.labels['outcome']): sample.value for sample in samples} == expected
    label_names = {'site', 'outcome'} if revision is None else {'site', 'outcome', 'cloud_run_revision'}
    for sample in samples:
        assert sample.labels.keys() == label_names
        assert sample.labels.get('cloud_run_revision') == revision

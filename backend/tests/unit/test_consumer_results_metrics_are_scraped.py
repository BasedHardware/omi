"""Queue consumer outcome counters must reach GMP from backend-integration.

2026-12-09 (ro-prod): ``omi_consumer_results_total`` had no metric descriptor in Cloud Monitoring at all,
while ``omi_delivery_outcome_total`` from the same ``/v2/enrichment/run`` request was present. The counter
was registered and incremented on the default registry the scrape server exports; backend-integration's
GMP profile (``cloud_run_gmp_sync.yaml``) keeps explicit names only and never listed it. The enrichment
queue's 3.75x delivery regression therefore had no outcome split.

These tests pin both halves: the producer increments the series on the scraped (default) registry, and
every sample name the families expose survives the keep rules of both Cloud Run profiles.
"""

import re
from pathlib import Path

import pytest
import yaml
from prometheus_client import REGISTRY, generate_latest

from scripts.check_prometheus_gmp_keep import effective_rules
from database.outbox import Claim, OutboxKind, Outcome
from utils.enrichment.consumer import EnrichmentConsumer
from utils.observability.reasons import ConsumerReason
from utils.workers import consumer as consumer_module
from utils.workers.consumer import Result, Role, run_push

DEPLOY = Path(__file__).resolve().parents[2] / 'deploy'
PROFILES = ('cloud_run_gmp_sync.yaml', 'cloud_run_gmp_sidecar.yaml')
FAMILIES = ('omi_consumer_results_total', 'omi_consumer_unexpected_total')


def _kept(name: str, profile: str) -> bool:
    config = yaml.safe_load((DEPLOY / profile).read_text(encoding='utf-8'))
    labels = {'__name__': name, 'component': ''}
    for rule in effective_rules(config['spec']['endpoints'][0]['metricRelabeling']):
        value = ';'.join(labels.get(key, '') for key in rule['sourceLabels'])
        matched = re.fullmatch(rule['regex'], value)
        if rule['action'] == 'keep' and not matched:
            return False
        if rule['action'] == 'drop' and matched:
            return False
    return True


class _Outbox:
    """Answers claim_key with a scripted outcome or a claim; acks always settle."""

    def __init__(self, answer):
        self.answer = answer

    def claim_key(self, row_id, wake_token, lease_seconds, *, now):
        return self.answer

    def heartbeat(self, claim, lease_seconds, *, now):
        return True

    def ack(self, claim, reason, *, now):
        return True


class _Consumer:
    kind = OutboxKind.ENRICHMENT
    role = Role.WORKERS
    lease_seconds = 120.0
    heartbeat_seconds = 30.0

    def process(self, claim, heartbeat):
        return Result(Outcome.DONE, ConsumerReason.PROCESSED)


def _sample(outcome: str, reason: str, kind: str = 'enrichment') -> float:
    return (
        REGISTRY.get_sample_value('omi_consumer_results_total', {'kind': kind, 'outcome': outcome, 'reason': reason})
        or 0.0
    )


def _claim() -> Claim:
    return Claim(
        kind=OutboxKind.ENRICHMENT,
        row_id='0' * 64,
        lease_token='lease',
        wake_token='f' * 32,
        attempt=1,
        lease_until=1e10,
        owner_id='owner',
        payload={},
        policy_id=None,
    )


def test_families_register_on_the_default_registry_the_scrape_server_exports():
    collectors = REGISTRY._names_to_collectors  # type: ignore[attr-defined]
    assert collectors['omi_consumer_results_total'] is consumer_module.CONSUMER_RESULTS_TOTAL
    assert collectors['omi_consumer_unexpected_total'] is consumer_module.CONSUMER_UNEXPECTED_TOTAL


def test_push_delivery_increments_the_scraped_series():
    busy, done = _sample('busy', 'lease_held'), _sample('done', 'processed')

    run_push(_Consumer(), _Outbox(Outcome.BUSY), '0' * 64, 'f' * 32, now=1.0)
    run_push(_Consumer(), _Outbox(_claim()), '0' * 64, 'f' * 32, now=1.0)

    assert _sample('busy', 'lease_held') == busy + 1
    assert _sample('done', 'processed') == done + 1
    exposition = generate_latest(REGISTRY).decode()
    assert re.search(
        r'^omi_consumer_results_total\{kind="enrichment",outcome="done",reason="processed"\} ', exposition, re.M
    )


def test_enrichment_consumer_counts_under_its_own_kind():
    before = _sample('busy', 'lease_held')
    EnrichmentConsumer(_Outbox(Outcome.BUSY), process=lambda *a, **k: None).run_push('0' * 64, 'f' * 32, now=1.0)
    assert _sample('busy', 'lease_held') == before + 1


@pytest.mark.parametrize('profile', PROFILES)
@pytest.mark.parametrize('name', FAMILIES)
def test_every_cloud_run_profile_keeps_the_consumer_families(profile, name):
    assert _kept(name, profile), f'{profile} drops {name}'


def test_sync_profile_keeps_only_the_counter_samples():
    # prometheus_client also exposes ``*_created`` gauges; the explicit-name profile bills only the counters.
    assert not _kept('omi_consumer_results_created', 'cloud_run_gmp_sync.yaml')
    assert not _kept('omi_consumer_unexpected_created', 'cloud_run_gmp_sync.yaml')

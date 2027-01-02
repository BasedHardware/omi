"""Batch and vendor kill switches obey every off word, not just one of them."""

import pytest

from config import (
    batch_pipeline,
    batch_pipeline_ambient,
    batch_pipeline_language,
    batch_pipeline_vendor_failover,
    batch_pipeline_vendor_overflow,
    batch_pipeline_vendor_routing,
)

SWITCHES = [
    (batch_pipeline.pull_multi_lease_enabled, 'BATCH_PULL_MULTI_LEASE_ENABLED'),
    (batch_pipeline.silence_read_skip_enabled, 'BATCH_PIPELINE_SILENCE_READ_SKIP_ENABLED'),
    (batch_pipeline.sweep_leader_only_enabled, 'BATCH_PIPELINE_SWEEP_LEADER_ONLY'),
    (batch_pipeline_ambient.idle_only, 'BATCH_PIPELINE_AMBIENT_IDLE_ONLY_ENABLED'),
    (batch_pipeline_language.admission_language_exclusion_enabled, 'BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED'),
    (batch_pipeline_vendor_failover.failover_enabled, 'BATCH_VENDOR_FAILOVER_ENABLED'),
    (batch_pipeline_vendor_overflow.overflow_enabled, 'BATCH_VENDOR_OVERFLOW_ENABLED'),
    (batch_pipeline_vendor_routing.paid_soniox_first_enabled, 'BATCH_VENDOR_PAID_SONIOX_FIRST_ENABLED'),
]


@pytest.mark.parametrize('enabled,key', SWITCHES)
@pytest.mark.parametrize('mode', ['off', 'shadow', 'serve'])
def test_every_off_word_turns_the_switch_off(monkeypatch, enabled, key, mode):
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', mode)
    monkeypatch.delenv(key, raising=False)
    assert enabled() is True
    for word, expected in {
        'false': False,
        '0': False,
        'no': False,
        ' OFF ': False,
        '': True,
        'true': True,
        'FLASE': True,
    }.items():
        monkeypatch.setenv(key, word)
        assert enabled() is expected, word

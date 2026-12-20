"""Check the actual scrape before any worker observes eligible traffic."""

from prometheus_client import generate_latest
from prometheus_client.parser import text_string_to_metric_families

from utils.observability import memory_call_reuse


def _samples(counter):
    return [
        sample
        for family in text_string_to_metric_families(generate_latest(counter).decode())
        for sample in family.samples
        if sample.name.endswith('_total')
    ]


def test_idle_worker_exports_zero_for_all_skip_reasons_and_decisions():
    skips = _samples(memory_call_reuse.SKIPPED)
    assert {(s.labels['lane'], s.labels['reason']) for s in skips} == {
        ('memory-l1', 'translations_added'),
        ('memories', 'identical_profile'),
        ('memory-l2', 'validated_partition'),
    }
    checks = _samples(memory_call_reuse.DECISIONS)
    assert {s.labels['lane'] for s in checks} == {s.labels['lane'] for s in skips}
    assert all(set(s.labels) == {'lane', 'outcome'} for s in checks)
    assert all(s.value == 0 for s in skips + checks)

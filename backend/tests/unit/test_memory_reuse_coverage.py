import pytest

from evals.memory_accuracy import reuse_coverage as coverage
from utils.observability import memory_call_reuse

SERVICE = 'backend-sync-backfill'


def _scrapes(revision='blue', instance='one', stamps=(1, 121)):
    labels = dict(namespace=SERVICE, job=coverage.JOB, revision_name=revision, instance=instance)
    rows = [dict(__name__='up', **labels)]
    for counter in (memory_call_reuse.SKIPPED, memory_call_reuse.DECISIONS):
        for family in counter.collect():
            for sample in family.samples:
                if sample.name.endswith('_total'):
                    rows.append(dict(__name__=sample.name, **labels, **sample.labels))
    return [{'metric': row, 'values': [[t, '1' if i == 0 else '0'] for t in stamps]} for i, row in enumerate(rows)]


def _check(rows, counts, *, start=0, minutes=3, revisions=None):
    matrix = {'status': 'success', 'data': {'resultType': 'matrix', 'result': rows}}
    inventory = {
        'service': SERVICE,
        'revisions': {str(i * 60): revisions or list(counts) for i in range(5)},
        'counts': {str(i * 60): counts for i in range(5)},
    }
    return coverage.check(matrix, inventory, SERVICE, start, minutes)['minutes']


def test_split_requires_all_instances_for_each_revision_and_both_families():
    blue = _scrapes()
    green = _scrapes('green')
    expected = {'blue': 1, 'green': 1}
    assert len(blue) == 23
    assert _check(blue + green, expected) == {'covered': 3}
    assert _check(blue, expected) == {'unknown': 3}
    assert _check(blue + _scrapes('green', stamps=(121,)), expected) == {'unknown': 3}
    assert _check(blue + _scrapes(instance='two'), {'blue': 2}) == {'covered': 3}
    assert _check(blue, {'blue': 2}) == {'unknown': 3}
    assert _check(blue, {'blue': 1}, start=60, minutes=1) == {'covered': 1}


@pytest.mark.parametrize('index', [0, 1, -1])
def test_partial_scrape_unattributed_sample_and_reset(index):
    rows = _scrapes()
    rows[index]['values'].pop()
    assert _check(rows, {'blue': 1}) == {'unknown': 3}
    rows = _scrapes()
    del rows[index]['metric']['revision_name']
    assert _check(rows, {'blue': 1}) == {'unknown': 3}
    rows = _scrapes()
    rows[index]['values'][0][1] = '2'
    assert _check(rows, {'blue': 1}) == {'unknown': 3}


@pytest.mark.parametrize('stamps', [(1,), (1, 31, 61, 91, 121), (1, 241)])
def test_sparse_or_lookback_samples_never_prove_coverage(stamps):
    assert _check(_scrapes(stamps=stamps), {'blue': 1}, minutes=5) == {'unknown': 5}


def test_idle_requires_explicit_zero_for_all_expected_revisions():
    assert _check([], {'blue': 0, 'green': 0}) == {'verified_idle': 3}
    assert _check([], {'blue': 0}, revisions=['blue', 'green']) == {'unknown': 3}
    assert _check([], {'blue': 0, 'green': None}) == {'unknown': 3}
    assert _check([], {}) == {'unknown': 3}
    assert _check(_scrapes(), {'blue': 0}) == {'unknown': 2, 'verified_idle': 1}

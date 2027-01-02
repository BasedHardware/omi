"""Synthetic raw matrices for both census readers. Times are UTC seconds from each replay's base."""

from collections import defaultdict

import pytest

from config.batch_census import BY_KEY
from scripts import census_history as history

STOCK = 'batch:committed'
FAMILIES = (history.SNAPSHOT, history.UNITS, history.AGE, history.OBSERVED)


@pytest.fixture(params=['local', 'gmp'])
def reader(request):
    return request.param


def matrices(reader, *scrapes, bridge='bridge'):
    """Scrapes are (instance, sample time, pass clock, stock overrides). None omits one gauge."""
    data = {name: defaultdict(list) for name in FAMILIES}
    for instance, scrape, clock, overrides in scrapes:
        # Two instances on the same revision still have different producer identities.
        # Revision labels are deliberately absent.
        if reader == 'local':
            source = dict(job='cloud-run-application-metrics', instance=bridge, exported_instance=instance)
        else:
            source = dict(
                job='omi-cloud-run-application-metrics',
                instance=instance,
                project_id='based-hardware',
                cluster='__run__',
            )
        source['namespace'] = 'backend-sync'

        def add(name, value, **stock):
            if value is not None:
                labels = dict(__name__=name, **source, **stock)
                data[name][tuple(labels.items())].append([scrape, str(value)])

        add(history.SNAPSHOT, clock)
        if clock == 0:
            continue
        for key, entry in BY_KEY.items():
            values = overrides.get(key, (1, 20, clock))
            for family, value in zip(FAMILIES[1:], values, strict=True):
                add(family, value, machine=entry.machine, state=entry.state)
    return {
        name: [dict(metric=dict(labels), values=values) for labels, values in series.items()]
        for name, series in data.items()
    }


@pytest.mark.parametrize(
    'old, latest, next_pass, start',
    [
        # Dec 23 from 16:10, same revision. From 20:50, cross-revision.
        (('r1/a', 1200, 56), ('r1/b', 955, 719), ('r1/c', 1295, 1248), 1260),
        (('r1/a', 1945, 742), ('r1/b', 1925, 1863), ('r2/c', 2545, 2461), 2230),
        # Dec 24 from 08:00. Only the 08:11:53 observation scrape was confirmed locally.
        (('r1/a', 770, 152), ('r1/b', 713, 645), ('r2/c', 1330, 1243), 1055),
    ],
)
def test_turnover(reader, old, latest, next_pass, start):
    data = matrices(reader, (*old, {}), (*latest, {STOCK: (3, -1, latest[2])}), (*next_pass, {}))
    for now in range(start, next_pass[1], 5):
        selected = history.select(reader, data, now)
        assert (selected.observed_at, selected.scraped_at) == (latest[2], latest[1])
        assert len(selected.stocks) == len(BY_KEY)
        assert selected.stocks[STOCK] == (3, -1)
    assert history.select(reader, data, next_pass[1]).observed_at == next_pass[2]


@pytest.mark.parametrize(
    'bad',
    [
        (9, 100, 100),  # failed stock, retained by the exporter
        (None, 10, 700),
        (2, None, 700),
        (2, 10, None),
        (None, None, None),
        (2, 'NaN', 700),
        (0, 10, 700),
        (-1, 10, 700),
    ],
)
def test_partial_never_borrows_from_another_source_or_scrape(reader, bad):
    data = matrices(reader, ('a', 120, 100, {}), ('b', 250, 200, {}), ('a', 720, 700, {STOCK: bad}))
    result = history.select(reader, data, 750)
    assert result.observed_at == 700
    assert result.stocks.keys() == BY_KEY.keys() - {STOCK}


def test_local_bridge_replacement_keeps_one_producer_and_latest_scrape():
    data = matrices('local', ('a', 720, 700, {}), bridge='old')
    replacement = matrices('local', ('a', 840, 700, {}), bridge='new')
    for name in FAMILIES:
        data[name].extend(replacement[name])

    selected = history.select('local', data, 850)
    assert (selected.observed_at, selected.scraped_at) == (700, 840)
    assert selected.stocks.keys() == BY_KEY.keys()
    assert history.select('local', data, 1601) is None

    # A missing gauge on the replacement cannot come from the old bridge.
    data[history.AGE].pop()
    assert len(history.select('local', data, 850).stocks) == len(BY_KEY) - 1


def test_simultaneous_local_bridges_must_agree():
    data = matrices('local', ('a', 720, 700, {}), bridge='old')
    replacement = matrices('local', ('a', 720, 700, {}), bridge='new')
    for name in FAMILIES:
        data[name].extend(replacement[name])
    assert history.select('local', data, 750).stocks.keys() == BY_KEY.keys()
    data[history.AGE].pop()
    assert history.select('local', data, 750) is None


def test_repeated_pass_uses_one_whole_scrape(reader):
    data = matrices(reader, ('a', 720, 700, {}), ('a', 840, 700, {STOCK: (2, None, 700)}))
    assert STOCK not in history.select(reader, data, 850).stocks


def test_incomplete_new_publisher_cannot_promote_old_snapshot(reader):
    data = matrices(reader, ('a', 120, 100, {}), ('b', 720, 700, {}))
    data[history.SNAPSHOT].pop()
    assert history.select(reader, data, 750) is None


def test_metric_shifted_by_a_millisecond_is_missing(reader):
    data = matrices(reader, ('a', 720, 700.125, {}))
    age = next(
        s for s in data[history.AGE] if s['metric']['state'] == 'committed' and s['metric']['machine'] == 'batch'
    )
    age['values'][0][0] -= 0.001
    selected = history.select(reader, data, 750)
    assert selected.observed_at == 700.125
    assert selected.stocks.keys() == BY_KEY.keys() - {STOCK}


def test_publisher_loss_expires_by_original_clock_even_if_rescraped(reader):
    data = matrices(reader, ('a', 100, 100, {STOCK: (0, 0, 100)}), ('b', 900, 0, {}))
    assert history.select(reader, data, 1000).stocks[STOCK] == (0, 0)
    assert history.select(reader, data, 1001) is None
    assert history.select(reader, matrices(reader, ('a', 990, 100, {})), 1001) is None
    # Missed 08:10:45 pass. The previous pass is 903s old at 08:17:35.
    assert history.select(reader, matrices(reader, ('a', 770, 152, {})), 1055) is None


def test_tied_producers_are_ambiguous_even_with_different_scrape_times(reader):
    a, b = ('a', 713, 700, {}), ('b', 740, 700, {STOCK: (5, 9, 700)})
    for order in ((a, b), (b, a)):
        assert history.select(reader, matrices(reader, *order), 750) is None


@pytest.mark.parametrize('reset', [0, 50, None, 'NaN', 800])
def test_reset_or_incomplete_snapshot_never_restores_an_older_pass(reader, reset):
    data = matrices(reader, ('b', 120, 100, {}), ('a', 500, 450, {}), ('a', 720, reset, {}))
    assert history.select(reader, data, 750) is None


def test_empty_or_unidentifiable(reader):
    assert history.select(reader, matrices(reader), 750) is None
    assert history.select(reader, matrices(reader, ('a', 720, 0, {})), 750) is None
    with pytest.raises(ValueError, match='unexpected census source'):
        history.select(reader, matrices(reader, ('', 720, 700, {})), 750)


def test_bounded_exact_family_reads(reader):
    queries = history.queries(reader)
    assert set(queries) == set(FAMILIES)
    for name, expr in queries.items():
        assert expr.startswith(name + '{') and expr.endswith('}[901s]')
        assert 'namespace="backend-sync"' in expr
        assert '=~' not in expr
    # Eight regular scrapes per series at most in 901s at 120s cadence,
    # excluding startup/shutdown. One snapshot and three gauges per stock.
    data = matrices(reader, *(('a', t, 100, {}) for t in range(100, 1001, 120)))
    assert sum(len(s['values']) for family in data.values() for s in family) == 8 * (1 + 3 * len(BY_KEY))

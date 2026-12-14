"""The oldest-job alert must skip healthy missing-audio waits and still see every stuck job."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from database import conversation_finalization_jobs as jobs
from database import finalization_queue_age as queue_age

NOW = datetime(2026, 12, 14, 1, 0, tzinfo=timezone.utc)
HOUR = 3600.0


def _wait(hours, **fields):
    """A missing-audio wait whose last hourly recheck ran 30 minutes ago."""
    started = NOW - timedelta(hours=hours)
    return {
        'status': 'queued',
        'created_at': started,
        'live_archive_wait_started_at': started,
        'last_failure_code': 'live_archive_uncommitted',
        'leased_at': NOW - timedelta(minutes=30),
        'reconcile_after_at': NOW + timedelta(minutes=30),
        **fields,
    }


def _job(hours, **fields):
    """Ordinary work. Like most healthy rows it has no ``last_failure_code`` at all."""
    return {
        'status': 'queued',
        'created_at': NOW - timedelta(hours=hours),
        'reconcile_after_at': NOW + timedelta(minutes=5),
        **fields,
    }


class _Jobs:
    """Firestore's rules for this read: missing fields never match, and only an indexed order is served."""

    def __init__(self, rows, reads, filters=(), clock=None, cap=None, after=None, fail=None):
        self.rows, self.reads, self.filters, self.fail = rows, reads, filters, fail
        self.clock, self.cap, self.after = clock, cap, after

    def _with(self, **change):
        state = {'filters': self.filters, 'clock': self.clock, 'cap': self.cap, 'after': self.after, **change}
        return _Jobs(self.rows, self.reads, fail=self.fail, **state)

    def where(self, *, filter):
        assert filter.op_string in ('==', '>=', '<=')
        return self._with(filters=(*self.filters, (filter.field_path, filter.op_string, filter.value)))

    def order_by(self, clock):
        return self._with(clock=clock)

    def limit(self, cap):
        return self._with(cap=cap)

    def start_after(self, snapshot):
        return self._with(after=snapshot.id)

    def _matching(self):
        compare = {'==': lambda a, b: a == b, '>=': lambda a, b: a >= b, '<=': lambda a, b: a <= b}
        return [
            (index, row)
            for index, row in enumerate(self.rows)
            if all(field in row and compare[op](row[field], value) for field, op, value in self.filters)
        ]

    def count(self):
        return SimpleNamespace(get=lambda: [[SimpleNamespace(value=len(self._matching()))]])

    def stream(self):
        assert self.cap, 'every document read must be bounded'
        if self.fail and self.fail(self):
            raise RuntimeError('Firestore unavailable')
        if self.clock:
            # status + created_at and status + terminal_at are the only composites this read may use.
            assert [field for field, _op, _value in self.filters] == ['status']
            assert self.clock in ('created_at', 'terminal_at')
        rows = self._matching()
        if self.clock:
            rows = sorted((r for r in rows if self.clock in r[1]), key=lambda r: (r[1][self.clock], r[0]))
        if self.after is not None:
            rows = rows[[index for index, _row in rows].index(self.after) + 1 :]
        rows = rows[: self.cap]
        self.reads.append((dict((f, v) for f, _op, v in self.filters), len(rows)))
        return iter([SimpleNamespace(id=index, to_dict=lambda row=row: dict(row)) for index, row in rows])


@pytest.fixture
def summarize(monkeypatch):
    def run(*rows, ages=None, at=NOW, fail=None):
        monkeypatch.setattr(jobs, '_now', lambda: at)
        reads = []
        no_shard = SimpleNamespace(get=lambda: SimpleNamespace(exists=False))
        projection = SimpleNamespace(document=lambda _id: no_shard)
        client = SimpleNamespace(
            collection=lambda name: (
                projection if name == jobs.FINALIZATION_PROJECTION_COLLECTION else _Jobs(list(rows), reads, fail=fail)
            )
        )
        result = jobs.get_finalization_job_summary(firestore_client=client, queue_ages=ages)
        return SimpleNamespace(
            oldest=result['oldest_nonterminal_age_seconds'],
            waits=result['archive_waits'],
            oldest_wait=result['oldest_archive_wait_age_seconds'],
            queue_reads=sum(n for where, n in reads if where == {'status': 'queued'}),
            stock_reads=sum(n for where, n in reads if 'last_failure_code' in where and 'queued' in where.values()),
        )

    return run


def test_only_waits_read_as_no_unfinished_job_and_stay_visible(summarize):
    result = summarize(_wait(5), _wait(72), _wait(2))

    assert result.oldest == 0.0
    assert (result.waits, result.oldest_wait) == (3, 72 * HOUR)


def test_an_older_wait_does_not_hide_a_stuck_job(summarize):
    result = summarize(_wait(72), _wait(50), _job(3), _job(1), _wait(0.5))

    assert result.oldest == 3 * HOUR
    assert (result.waits, result.oldest_wait) == (3, 72 * HOUR)


def test_an_ordinary_queue_costs_one_read_and_needs_no_failure_code(summarize):
    result = summarize(*[_job(hours) for hours in (4, 3, 2)])

    assert (result.oldest, result.waits, result.oldest_wait) == (4 * HOUR, 0, 0.0)
    assert result.queue_reads == 1


@pytest.mark.parametrize(
    'fields',
    [
        {'reconcile_after_at': NOW - timedelta(minutes=16)},
        {'reconcile_after_at': None},
        # The due time keeps moving, but no worker has looked for longer than one hourly recheck allows.
        {'leased_at': NOW - timedelta(minutes=76)},
        {'leased_at': None},
        {'live_archive_wait_started_at': None},
        {'last_failure_code': 'processing_failed'},
    ],
    ids=['overdue', 'never-due', 'not-checked', 'never-checked', 'not-a-wait', 'other-failure'],
)
def test_a_wait_that_stopped_being_rechecked_counts_as_old(summarize, fields):
    assert summarize(_wait(72), _wait(30, **fields)).oldest == 30 * HOUR


def test_a_recheck_that_is_slightly_late_is_still_a_wait(summarize):
    late = _wait(30, reconcile_after_at=NOW - timedelta(minutes=14), leased_at=NOW - timedelta(minutes=74))

    assert summarize(late).oldest == 0.0


def test_an_overdue_wait_stays_in_the_wait_numbers(summarize):
    result = summarize(_wait(30, reconcile_after_at=NOW - timedelta(hours=2)))

    assert (result.waits, result.oldest_wait) == (1, 30 * HOUR)


def test_more_waits_than_one_page_still_reach_the_first_real_job(summarize):
    waits = [_wait(100 + n) for n in range(250)]
    result = summarize(*waits, _job(2), *[_job(1) for _ in range(900)])

    assert result.oldest == 2 * HOUR
    assert result.waits == 250


@pytest.mark.parametrize('count', [1, 11, 111])
def test_a_queue_that_ends_on_a_page_edge_is_not_the_cap(summarize, count):
    assert summarize(*[_wait(9) for _ in range(count)]).oldest == 0.0


def test_at_the_read_cap_the_age_is_never_below_the_unseen_job(summarize):
    cap = queue_age.QUEUE_AGE_READ_CAP
    waits = [_wait(100 + n) for n in range(cap + 50)]
    result = summarize(*waits, _job(60))

    assert result.queue_reads == cap
    # The last row read: older than the job it could not reach, so the one-hour alert still fires.
    assert result.oldest == 150 * HOUR
    assert result.waits == cap


def test_leased_jobs_count_as_before(summarize):
    assert summarize(_wait(72, status='leased'), _job(2)).oldest == 72 * HOUR
    assert summarize(_wait(72), _job(6, status='leased')).oldest == 6 * HOUR


def _later(**delta):
    return NOW + timedelta(**delta)


def test_two_runs_within_a_minute_walk_once_and_the_reused_age_keeps_growing(summarize):
    ages, rows = queue_age.QueueAges(), [*[_wait(50) for _ in range(20)], _job(3)]

    first = summarize(*rows, ages=ages)
    second = summarize(*rows, ages=ages, at=_later(seconds=59))

    assert first.queue_reads == 21
    assert second.queue_reads == 1
    assert (first.oldest, second.oldest) == (3 * HOUR, 3 * HOUR + 59)


def test_after_a_minute_the_walk_runs_again_and_sees_a_new_real_job(summarize):
    ages, waits = queue_age.QueueAges(), [_wait(50) for _ in range(20)]

    assert summarize(*waits, ages=ages).oldest == 0.0
    result = summarize(*waits, _job(2), ages=ages, at=_later(minutes=1))

    assert result.oldest == 2 * HOUR + 60
    assert result.queue_reads == 21


def test_a_finished_job_is_dropped_by_the_next_walk(summarize):
    ages = queue_age.QueueAges()

    assert summarize(_wait(50), _job(3), ages=ages).oldest == 3 * HOUR
    assert summarize(_wait(50), ages=ages, at=_later(seconds=30)).oldest == 3 * HOUR + 30
    assert summarize(_wait(50), ages=ages, at=_later(minutes=1)).oldest == 0.0


def test_ordinary_work_at_the_head_is_exact_on_every_run(summarize):
    ages = queue_age.QueueAges()
    summarize(_wait(50), _job(3), ages=ages)

    result = summarize(_job(7), _wait(5), ages=ages, at=_later(seconds=10))
    assert (result.oldest, result.queue_reads) == (7 * HOUR + 10, 1)
    assert summarize(ages=ages, at=_later(seconds=20)).oldest == 0.0


def test_the_wait_stock_is_read_once_per_five_minutes_and_keeps_aging(summarize):
    ages, rows = queue_age.QueueAges(), [_wait(50), _wait(40)]

    assert summarize(*rows, ages=ages).stock_reads == 2
    reused = summarize(*rows, _wait(60), ages=ages, at=_later(seconds=299))
    assert (reused.stock_reads, reused.waits, reused.oldest_wait) == (0, 2, 50 * HOUR + 299)
    fresh = summarize(*rows, _wait(60), ages=ages, at=_later(minutes=5))
    assert (fresh.stock_reads, fresh.waits, fresh.oldest_wait) == (3, 3, 60 * HOUR + 300)


def test_a_new_lease_holder_reads_for_itself(summarize):
    old_holder, rows = queue_age.QueueAges(), [_wait(50), _job(3)]
    summarize(*rows, ages=old_holder)

    result = summarize(*rows, ages=queue_age.QueueAges(), at=_later(seconds=10))

    assert (result.oldest, result.waits) == (3 * HOUR + 10, 1)
    assert (result.queue_reads, result.stock_reads) == (2, 1)


@pytest.mark.parametrize(
    'failing',
    [lambda query: query.after is not None, lambda query: query.clock is None],
    ids=['walk', 'stock'],
)
def test_a_failed_read_stores_nothing_healthy(summarize, failing):
    ages, rows = queue_age.QueueAges(), [_wait(50), _job(3)]
    with pytest.raises(RuntimeError):
        summarize(*rows, ages=ages, fail=failing)

    result = summarize(*rows, ages=ages, at=_later(seconds=10))

    assert (result.oldest, result.waits, result.oldest_wait) == (3 * HOUR + 10, 1, 50 * HOUR + 10)


def test_a_failed_refresh_is_not_papered_over_with_the_old_walk(summarize):
    ages, waits = queue_age.QueueAges(), [_wait(50)]
    assert summarize(*waits, ages=ages).oldest == 0.0
    with pytest.raises(RuntimeError):
        summarize(*waits, _job(3), ages=ages, at=_later(minutes=2), fail=lambda query: query.after is not None)

    assert summarize(*waits, _job(3), ages=ages, at=_later(minutes=2, seconds=5)).oldest == 3 * HOUR + 125

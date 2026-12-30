"""The oldest-job alert must skip healthy missing-audio waits and still see every stuck job.

The imported ages are what the PromQL test feeds to the real rule, so the two together cover row to alert.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from database import conversation_finalization_jobs as jobs
from database import finalization_queue_age as queue_age
from tests.promql.oldest_finalization_job import HUNG_RECHECK_AGE, RECHECK_IN_PROGRESS_AGE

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

    def __init__(self, rows, reads, filters=(), clock=None, cap=None, after=None, fail_at=None):
        self.rows, self.reads, self.filters, self.fail_at = rows, reads, filters, fail_at
        self.clock, self.cap, self.after = clock, cap, after

    def _with(self, **change):
        state = {'filters': self.filters, 'clock': self.clock, 'cap': self.cap, 'after': self.after, **change}
        return _Jobs(self.rows, self.reads, fail_at=self.fail_at, **state)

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
        if len(self.reads) + 1 == self.fail_at:
            raise RuntimeError('page read failed')
        self.reads.append((dict((f, v) for f, _op, v in self.filters), len(rows)))
        return iter([SimpleNamespace(id=index, to_dict=lambda row=row: dict(row)) for index, row in rows])


@pytest.fixture
def summarize(monkeypatch):
    monkeypatch.setattr(jobs, '_now', lambda: NOW)

    def run(*rows, fail_at=None):
        reads = []
        no_shard = SimpleNamespace(get=lambda: SimpleNamespace(exists=False))
        projection = SimpleNamespace(document=lambda _id: no_shard)
        client = SimpleNamespace(
            collection=lambda name: (
                projection
                if name == jobs.FINALIZATION_PROJECTION_COLLECTION
                else _Jobs(list(rows), reads, fail_at=fail_at)
            )
        )
        result = jobs.get_finalization_job_summary(firestore_client=client)
        return SimpleNamespace(
            oldest=result['oldest_nonterminal_age_seconds'],
            waits=result['archive_waits'],
            oldest_wait=result['oldest_archive_wait_age_seconds'],
            queue_reads=sum(n for where, n in reads if where == {'status': 'queued'}),
            queue_pages=sum(1 for where, _n in reads if where == {'status': 'queued'}),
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
    # Pages grow: one round trip per row would cost 251 here.
    assert result.queue_pages == 4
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
    # The count is server-side, so the cap does not limit it.
    assert result.waits == cap + 50


def _recheck(lease_minutes):
    """A 30-hour wait that a worker claimed ``lease_minutes`` ago: the claim keeps the wait fields."""
    claimed = NOW - timedelta(minutes=lease_minutes)
    return _wait(30, status='leased', leased_at=claimed, reconcile_after_at=claimed + timedelta(minutes=25))


@pytest.mark.parametrize('lease_minutes', [0, 1, 2])
def test_a_recheck_in_progress_is_not_a_stuck_job(summarize, lease_minutes):
    result = summarize(_recheck(lease_minutes), _job(0.5), _job(0.1, status='leased'))

    assert result.oldest == 0.5 * HOUR
    assert result.oldest_wait == 30 * HOUR
    assert summarize(_recheck(lease_minutes)).oldest == RECHECK_IN_PROGRESS_AGE


@pytest.mark.parametrize('lease_minutes', [2.1, 10, 24])
def test_a_worker_that_hangs_with_the_lease_counts(summarize, lease_minutes):
    assert summarize(_recheck(0), _recheck(lease_minutes), _job(1)).oldest == HUNG_RECHECK_AGE


def test_a_leased_wait_without_a_claim_time_counts(summarize):
    assert summarize(_wait(30, status='leased', leased_at=None)).oldest == 30 * HOUR


def test_a_recheck_in_progress_does_not_hide_a_stuck_lease_behind_it(summarize):
    assert summarize(*[_recheck(1) for _ in range(30)], _job(6, status='leased')).oldest == 6 * HOUR


def test_the_older_of_queued_and_leased_work_wins(summarize):
    assert summarize(_job(6), _job(1 / 60, status='leased')).oldest == 6 * HOUR
    assert summarize(_job(1 / 60), _job(6, status='leased')).oldest == 6 * HOUR


def test_a_job_created_now_does_not_inherit_the_age_of_the_wait_before_it(summarize):
    assert summarize(_wait(72), _job(0)).oldest == 0.0


def test_only_queued_waits_are_counted(summarize):
    closed = _wait(40, status='dead_letter', terminal_at=NOW)

    assert summarize(_wait(5), closed, _recheck(1)).waits == 1


@pytest.mark.parametrize('fail_at', [1, 2, 3])
def test_a_failed_page_read_never_reports_a_healthy_age(summarize, fail_at):
    with pytest.raises(RuntimeError, match='page read failed'):
        summarize(*[_wait(9) for _ in range(40)], _job(6), fail_at=fail_at)

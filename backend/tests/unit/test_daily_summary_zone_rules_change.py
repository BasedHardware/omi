"""New time zone rules reach the recap job between two ticks: each person still gets each day once.

Vancouver goes forward an hour (UTC-8 to UTC-7) and Casablanca back one (UTC+1 to UTC+0); New York
does not move. The old image is the real job reading the old offsets and saving no rules version.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
import pytz

from tests.unit.test_daily_summary_job_resilience import FakeClock, _fixed_clock, _loaded_job, _schedule
from utils.other import daily_summary_budget as budget

VANCOUVER, CASABLANCA, NEW_YORK = 'America/Vancouver', 'Africa/Casablanca', 'America/New_York'
ZONES = [VANCOUVER, CASABLANCA, NEW_YORK]
OLD_ZONES = {VANCOUVER: pytz.FixedOffset(-480), CASABLANCA: pytz.FixedOffset(60)}
TICK = timedelta(minutes=15)


def _old_zone(name: str) -> Any:
    return OLD_ZONES.get(name) or pytz.timezone(name)


def _utc(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, 20, tzinfo=timezone.utc)


def _groups(zone_of, zones=ZONES):
    def grouped(at: datetime) -> Dict[int, List[str]]:
        hours: Dict[int, List[str]] = {}
        for name in zones:
            hours.setdefault(at.astimezone(zone_of(name)).hour, []).append(name)
        return hours

    return grouped


class Night:
    """The real job, with a recap store that has the day lock, the by-date guard and the receipt."""

    def __init__(self, n: Any, db: Any, hours=range(24)) -> None:
        self.n = n
        self.people = {f'{zone}:{hour:02d}': (zone, hour) for zone in ZONES for hour in hours}
        self.locks: set = set()
        self.recaps: Dict[str, Dict[str, Any]] = {}
        self.pushes: List[Any] = []
        self.failing: set = set()
        self.wall = _fixed_clock(n, _utc(26, 0))
        db.get_users_for_daily_summary_indexed = lambda zones, hour: [
            (uid, [], zone) for uid, (zone, at_hour) in self.people.items() if at_hour == hour and zone in zones
        ]
        n._generate_and_store_daily_summary = self.generate
        n._deliver_current_day_summary = self.deliver
        n.release_daily_summary_lock = lambda uid, date: self.locks.discard((uid, date))
        n.daily_summaries_db.mark_daily_summary_delivery_completed = lambda _uid, key: self.recaps[key].update(
            notification_delivery_completed=True
        )
        n._deliver_day_summary_webhook = lambda *_args: None
        n._start_open_loops_passes = lambda *_args: []

    def generate(self, uid, date, *_args, **_kwargs):
        key = f'{uid} {date}'
        if (uid, date) in self.locks:
            return None, False, self.n._DECLINE_LOCKED
        self.locks.add((uid, date))
        if key in self.recaps:
            return self.recaps[key], False, None
        self.recaps[key] = {'id': key}
        return self.recaps[key], True, None

    def deliver(self, uid, date, _summary, _tokens):
        if uid in self.failing:
            self.failing.discard(uid)
            raise RuntimeError('push provider unavailable')
        self.pushes.append((uid, date))

    def tick(self, at: datetime, old: bool = False, locked: bool = True) -> Any:
        self.wall['now'] = at
        self.n.pytz = SimpleNamespace(utc=pytz.utc, all_timezones=ZONES, timezone=_old_zone if old else pytz.timezone)
        outcome = asyncio.run(self.n.send_daily_summary_notification(run_locked=locked))
        if old and locked:
            saved = _schedule(self.n)
            saved.pop('zone_rules', None)
            budget_module = self.n.summary_budget
            budget_module.write_job_cursor(budget_module.job_cursor_key(), saved)
        return outcome

    def got(self, zone: str, hour: int) -> List[str]:
        return [date for uid, date in self.pushes if uid == f'{zone}:{hour:02d}']


@pytest.fixture(params=['false', 'true'], ids=['legacy', 'paged'])
def night(request, monkeypatch):
    monkeypatch.setenv('DAILY_SUMMARY_PAGED_COHORTS_ENABLED', request.param)
    with _loaded_job() as (n, db, _redis, _fallbacks):
        yield Night(n, db, hours=range(20, 24))


# Vancouver is at 21:xx by the old rules from 05:00 UTC, and at 22:xx by the new ones.
@pytest.mark.parametrize(
    'deploy', [_utc(26, 5, 15), _utc(26, 5, 30), _utc(26, 6, 0)], ids=['quarter', 'half', 'on_hour']
)
def test_a_deploy_that_jumps_over_an_hour_still_sends_that_recap_once(night, deploy):
    at = _utc(26, 3, 45)
    while at < _utc(26, 8, 15):
        night.tick(at, old=at < deploy)
        at += TICK
    for hour in (20, 21, 22, 23):
        assert night.got(VANCOUVER, hour) == ['2026-12-25'], hour
    assert _schedule(night.n)['cohorts'] == []


# Casablanca is at 22:xx by the old rules from 21:00 UTC, and at 21:xx by the new ones.
@pytest.mark.parametrize('deploy', [_utc(26, 21, 30), _utc(26, 22, 0)], ids=['half', 'on_hour'])
def test_a_zone_that_moves_back_does_not_send_an_hour_twice(night, deploy):
    at = _utc(26, 18, 45)
    while at < _utc(27, 0, 15):
        night.tick(at, old=at < deploy)
        at += TICK
        night.locks.clear()  # Redis lost every day lock: the stored recap must be enough
    for hour in (20, 21, 22, 23):
        assert night.got(CASABLANCA, hour) == ['2026-12-26'], hour


def test_a_failed_send_in_the_added_hour_is_retried_once(night):
    night.tick(_utc(26, 5, 15), old=True)
    night.failing.add(f'{VANCOUVER}:22')
    night.tick(_utc(26, 5, 30))
    assert night.got(VANCOUVER, 22) == []
    night.tick(_utc(26, 5, 45))
    night.tick(_utc(26, 6, 0))
    assert night.got(VANCOUVER, 22) == ['2026-12-25']


def test_two_workers_send_the_added_hour_once(night):
    night.tick(_utc(26, 5, 15), old=True)
    before = _schedule(night.n)
    night.tick(_utc(26, 5, 30), locked=False)  # it could not take the run lock and saves nothing
    assert _schedule(night.n) == before
    night.tick(_utc(26, 5, 30))
    after = _schedule(night.n)
    # A second lock holder that read the checkpoint before the first one saved.
    night.n.summary_budget.write_job_cursor(night.n.summary_budget.job_cursor_key(), before)
    night.tick(_utc(26, 5, 31))
    assert _schedule(night.n)['zone_rules'] == after['zone_rules'] == pytz.OLSON_VERSION
    assert night.got(VANCOUVER, 22) == ['2026-12-25']


def test_a_stopped_first_run_starts_the_added_hour_again(night, monkeypatch):
    night.tick(_utc(26, 5, 15), old=True)

    def stopped(*_args):
        raise RuntimeError('worker stopped')

    with monkeypatch.context() as patch:
        patch.setattr(night.n.summary_budget, 'write_job_cursor', stopped)
        with pytest.raises(RuntimeError, match='worker stopped'):
            night.tick(_utc(26, 5, 30))
    night.tick(_utc(26, 6, 0))
    assert night.got(VANCOUVER, 22) == ['2026-12-25']
    assert night.got(VANCOUVER, 23) == ['2026-12-25']


def _pause_after(night, zone: str, hour: int, count: int, monkeypatch) -> Any:
    """``count`` people at one hour, and a job that stops after eight recaps until ``clock.full`` is set."""
    night.people = {f'{zone}:{i:02d}': (zone, hour) for i in range(count)}
    clock = FakeClock()
    clock.full = False
    night.n.monotonic = clock
    night.n.DAILY_SUMMARY_JOB_BUDGET_SECONDS = 8
    generate = night.generate

    def slow(*args, **kwargs):
        clock.advance(0 if clock.full else 1)
        return generate(*args, **kwargs)

    monkeypatch.setattr(night.n, '_generate_and_store_daily_summary', slow)
    return clock


# Both groups change sides of noon, where the recap's day changes: 11:00 in Vancouver becomes 12:00, and
# 12:00 in Casablanca becomes 11:00.
@pytest.mark.parametrize('old_server_writes_again', [False, True], ids=['restart', 'old_server_after_new'])
@pytest.mark.parametrize(
    ('zone', 'hour', 'opens', 'days'),
    [
        (VANCOUVER, 11, _utc(26, 19), ['2026-12-25', '2026-12-26']),
        (CASABLANCA, 12, _utc(26, 11), ['2026-12-26', '2026-12-27']),
    ],
    ids=['forward', 'back'],
)
def test_a_half_finished_group_keeps_its_day(night, monkeypatch, zone, hour, opens, days, old_server_writes_again):
    count = 60
    clock = _pause_after(night, zone, hour, count, monkeypatch)
    night.tick(opens - TICK, old=True)
    night.tick(opens, old=True)
    assert 0 < len(night.pushes) < count, 'the group is half finished'
    if old_server_writes_again:
        night.tick(opens + TICK)
        night.tick(opens + TICK + timedelta(minutes=5), old=True)
        assert len(night.pushes) < count and 'zone_rules' not in _schedule(night.n)
    clock.full = True
    # The rest of that group, then the same hour by the new rules on the next day.
    at = opens + 2 * TICK
    while at < opens + 6 * TICK:
        night.tick(at)
        at += TICK
    at = opens + timedelta(days=1, hours=-1) - TICK
    while at < opens + timedelta(days=1, hours=1) + 2 * TICK:
        night.tick(at)
        at += TICK
    got = {uid: [date for who, date in night.pushes if who == uid] for uid in night.people}
    assert got == {uid: days for uid in night.people}


def test_a_checkpoint_from_before_versions_keeps_the_day_of_its_group(night, monkeypatch):
    _pause_after(night, VANCOUVER, 11, 6, monkeypatch).full = True
    # As the old image writes it: 11:00 in Vancouver at UTC-8, two people sent, one owed a retry.
    saved = {
        'version': 2,
        'admitted_utc': '2026-12-26T19:00:20+00:00',
        'cohorts': [
            {
                'cohort_utc': '2026-12-26T19:00:20+00:00',
                'parts': [
                    {
                        'hour': 11,
                        'zones': [VANCOUVER],
                        'uid': f'{VANCOUVER}:03',
                        'retry_recipients': {f'{VANCOUVER}:00': False},
                        'retry_only': False,
                    }
                ],
                'legacy': {},
            }
        ],
    }
    night.n.summary_budget.write_job_cursor(night.n.summary_budget.job_cursor_key(), saved)
    night.tick(_utc(26, 19, 15))
    assert sorted(night.pushes) == [(f'{VANCOUVER}:{i:02d}', '2026-12-25') for i in (0, 3, 4, 5)]


def test_the_day_comes_from_the_group_hour_on_every_hour():
    """Moved an hour either way, every group keeps the day it had, midnight and noon included."""
    with _loaded_job() as (n, _db, _redis, _fallbacks):
        for zone in ZONES:
            for quarter in range(96):
                at = _utc(26, 0) + quarter * TICK
                old = at.astimezone(_old_zone(zone))
                day = old.date() - timedelta(days=old.hour < 12)
                assert n._display_date_for_now(zone, at, old.hour) == day, (zone, old)


def _saved(at: datetime, queue=(), **fields: Any) -> dict:
    cursor = budget.schedule_cursor(at, list(queue))
    cursor.pop('zone_rules')
    return {**cursor, **fields}


def _admitted(queue: List[budget.DueCohort]) -> List[Any]:
    return [(cohort.at, part.hour, part.zones) for cohort in queue for part in cohort.parts]


def test_the_saved_queue_stays_and_is_not_added_twice():
    previous = _utc(26, 5, 15)
    waiting = [
        budget.DueCohort(
            _utc(26, 4), [budget.RecipientPartition(23, [NEW_YORK], uid='m', retry_recipients={'a': True})]
        ),
        budget.DueCohort(_utc(26, 5), [budget.RecipientPartition(5, [CASABLANCA], uid='c')]),
    ]
    queue, _ = budget.admit_cohorts(_utc(26, 5, 30), _saved(previous, waiting), _groups(pytz.timezone))
    assert queue[0].parts == waiting[0].parts and queue[1].parts == waiting[1].parts
    assert _admitted(queue[2:]) == [(previous, 22, [VANCOUVER])]


def test_the_same_rules_and_unmoved_zones_add_nothing():
    grouped = _groups(pytz.timezone)
    same = budget.schedule_cursor(_utc(26, 5, 15), [])
    assert _admitted(budget.admit_cohorts(_utc(26, 5, 30), same, grouped)[0]) == []
    unmoved = budget.admit_cohorts(_utc(26, 5, 30), _saved(_utc(26, 5, 15)), _groups(pytz.timezone, [NEW_YORK]))
    assert _admitted(unmoved[0]) == []


def test_a_later_change_of_rules_looks_at_every_zone():
    cursor = _saved(_utc(26, 5, 15), zone_rules='2027a')
    queue, _ = budget.admit_cohorts(_utc(26, 5, 30), cursor, _groups(pytz.timezone))
    assert _admitted(queue) == [
        (_utc(26, 5, 15), 0, [NEW_YORK]),
        (_utc(26, 5, 15), 5, [CASABLANCA]),
        (_utc(26, 5, 15), 22, [VANCOUVER]),
    ]


def test_every_quarter_hour_of_a_day_is_a_safe_time_to_deploy():
    """Every recap hour in every zone is admitted for every day, whenever the new rules arrive."""
    ticks = [_utc(24, 0) + i * TICK for i in range(5 * 96)]

    def recaps(i: int, old: bool, previous_old: bool) -> set:
        cursor = _saved(ticks[i - 1]) if previous_old else budget.schedule_cursor(ticks[i - 1], [])
        zone_of = _old_zone if old else pytz.timezone
        found = set()
        for at, hour, names in _admitted(budget.admit_cohorts(ticks[i], cursor, _groups(zone_of))[0]):
            for name in names:
                local = at.astimezone(zone_of(name))
                found.add((name, hour, str(local.date() - timedelta(days=local.hour < 12))))  # _display_date_for_now
        return found

    # A tick depends on the one before it only, so the runs before and after a deploy are shared.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(budget, 'ZONES_MOVED_SINCE_2024A', frozenset())  # the old image adds nothing
        before = [recaps(i, True, True) for i in range(1, 3 * 96)]
    after = [recaps(i, False, False) for i in range(2 * 96, len(ticks))]
    wanted = {
        (name, hour, day) for name in ZONES for hour in range(24) for day in ('2026-12-25', '2026-12-26', '2026-12-27')
    }
    for quarter in range(96):
        first = 2 * 96 + quarter
        seen = set().union(*before[: first - 1], recaps(first, False, True), *after[quarter + 1 :])
        assert wanted <= seen, (ticks[first], sorted(wanted - seen))

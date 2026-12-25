"""A year of recap ticks over invented people, with the real admission and local-date code.

The clock and the scheduler are invented: it starts late, twice, or not at all for up to an hour. Only
the store is a set, standing in for the by-date guard that keeps one recap per local date.
"""

import random
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Dict, List, NamedTuple, Optional, Set, Tuple

import pytest
import pytz

import utils.other.daily_summary_budget as budget
import utils.other.notifications as notifications

UTC = timezone.utc
START = datetime(2026, 1, 1, tzinfo=UTC)
DAYS = 365
# Clocks that change at midnight, by half an hour, on odd dates or never, and the date line's two sides.
ZONES = [
    'America/New_York',
    'America/Los_Angeles',
    'America/St_Johns',
    'America/Havana',
    'America/Santiago',
    'America/Asuncion',
    'America/Nuuk',
    'America/Sao_Paulo',
    'Atlantic/Azores',
    'Europe/London',
    'Europe/Berlin',
    'Africa/Cairo',
    'Africa/Casablanca',
    'Asia/Beirut',
    'Asia/Jerusalem',
    'Asia/Tehran',
    'Asia/Kolkata',
    'Asia/Kathmandu',
    'Asia/Tokyo',
    'Australia/Lord_Howe',
    'Australia/Adelaide',
    'Pacific/Auckland',
    'Pacific/Chatham',
    'Pacific/Apia',
    'Pacific/Honolulu',
]


class Person(NamedTuple):
    uid: str
    hour: int
    # (from this instant, stored zone); None is an account that never stored one.
    zones: List[Tuple[datetime, Optional[str]]]

    def zone(self, at: datetime) -> Optional[str]:
        return [zone for since, zone in self.zones if since <= at][-1]


def _people() -> List[Person]:
    people = [Person(f'default-{zone}', 22, [(START, zone)]) for zone in ZONES]
    # Night workers and early risers: an hour in or beside every clock change above.
    people += [Person(f'night-{i % 4}-{zone}', i % 4, [(START, zone)]) for i, zone in enumerate(ZONES)]
    people += [Person(f'two-{zone}', 2, [(START, zone)]) for zone in ('America/New_York', 'Europe/Berlin')]
    people += [Person(f'midnight-{zone}', 0, [(START, zone)]) for zone in ('Africa/Cairo', 'America/Havana')]
    day = timedelta(days=1)
    people += [
        Person(
            'dateline',
            22,
            [(START, 'Pacific/Honolulu'), (START + 100 * day, 'Pacific/Auckland')]
            + [(START + 114 * day, 'Pacific/Honolulu')],
        ),
        Person('by-hand', 9, [(START + i * 40 * day, ZONES[i]) for i in range(9)]),
        Person('no-zone', 22, [(START, None)]),
    ]
    return people


def _ticks() -> List[datetime]:
    """Every 15 minutes, now and then late, twice, or missing for up to an hour."""
    rng = random.Random(7)
    ticks: List[datetime] = []
    quarter = 0
    while quarter < DAYS * 96:
        at = START + timedelta(minutes=15 * quarter)
        roll = rng.random()
        if roll < 0.01:
            quarter += rng.randint(1, 4)
            continue
        ticks.append(at + timedelta(minutes=rng.randint(1, 13)) if roll < 0.05 else at)
        if roll > 0.98:
            ticks.append(ticks[-1] + timedelta(seconds=20))
        quarter += 1
    return ticks


@pytest.fixture(scope='module')
def sent() -> Dict[str, List[Tuple[datetime, str]]]:
    """Per person, each recap sent: the instant of its cohort and the local date it is for."""
    people = _people()
    by_slot: Dict[Tuple[Optional[str], int], List[Person]] = {}
    for person in people:
        for zone in {zone for _since, zone in person.zones}:
            by_slot.setdefault((zone, person.hour), []).append(person)
    stored: Set[Tuple[str, str]] = set()
    out: Dict[str, List[Tuple[datetime, str]]] = {person.uid: [] for person in people}
    cursor = None
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(notifications.pytz, 'all_timezones', ZONES)
        for now in _ticks():
            cohorts, _age = budget.admit_cohorts(now, cursor, notifications._get_timezones_grouped_by_hour)
            for cohort in cohorts:
                for part in cohort.parts:
                    for zone in part.zones:
                        for person in by_slot.get((zone, part.hour), []):
                            if person.zone(now) != zone:
                                continue
                            date = notifications._display_date_for_now(zone, cohort.at).isoformat()
                            if (person.uid, date) not in stored:
                                stored.add((person.uid, date))
                                out[person.uid].append((cohort.at, date))
            cursor = budget.schedule_cursor(now, [])
    return out


def _settled() -> List[Person]:
    return [person for person in _people() if len(person.zones) == 1 and person.zones[0][1]]


def test_everyone_who_stays_put_gets_one_recap_for_every_local_day(sent):
    first = START.date() + timedelta(days=2)
    days = {(first + timedelta(days=n)).isoformat() for n in range(DAYS - 5)}
    missing = {}
    for person in _settled():
        dates = Counter(date for _at, date in sent[person.uid])
        assert max(dates.values()) == 1
        if days - set(dates):
            missing[person.uid] = sorted(days - set(dates))
    assert missing == {}


def test_every_recap_goes_out_in_the_hour_that_was_promised(sent):
    """Or, on the one day the clock skips that hour, as soon as it has passed."""
    for person in _settled():
        zone = pytz.timezone(person.zones[0][1])
        for at, _date in sent[person.uid][1:]:
            if at.astimezone(zone).hour == person.hour:
                continue
            before = (at - timedelta(minutes=15)).astimezone(zone)
            assert before.hour == (person.hour - 1) % 24 and at.astimezone(zone).hour == (person.hour + 1) % 24


def test_a_moved_phone_never_gets_two_recaps_for_a_day_and_no_zone_gets_none(sent):
    for uid in ('dateline', 'by-hand'):
        dates = [date for _at, date in sent[uid]]
        assert len(dates) == len(set(dates)) and len(dates) > DAYS - 15
    assert sent['no-zone'] == []

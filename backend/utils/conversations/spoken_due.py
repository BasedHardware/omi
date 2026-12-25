"""Turn the date a person said into a due date. Pure rules: no model, store or clock reads.

The model translates the spoken phrase, in any language, into one word of the small vocabulary below and quotes
the words it heard. It never calculates. This module checks the quote against the transcript and does the calendar
work from the recording's own local time, so a late or re-run summary gives the same day.

One rule per phrase. "The day" is the speaker's day: until 04:00 it is still the evening before.

===================  ==================================================================================
``today``            the calendar date the words were said
``tomorrow``         the day after the speaker's day, so at 00:30 it is the morning that is coming
``friday``           the next Friday after the speaker's day, never that same day ("next friday" is the same)
``next week friday`` the Friday of the week after this one; weeks start on Monday
``next week``        Monday of next week
``end of week``      this week's Friday; on Saturday or Sunday, the Friday after
``end of month``     the last date of this month, today included
``next month``       the first of next month
``in 2 hours``       exactly that long after the words were said (also minutes)
``in 3 days``        that many days after the speaker's day (also weeks and months; a short month ends it early)
``2027-01-15``       that date
===================  ==================================================================================

A day may carry a spoken hour (``friday 15:00``), read on the clock where it was said. A day without one reminds at
09:00 in the person's own time zone, or 18:00 when 09:00 has already passed. A day already over, or a recording that
ended more than three days ago, keeps its day in ``due`` and gets no ``due_at``, so no client arms a reminder.
"""

import calendar
import re
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Any, Mapping, Optional
from zoneinfo import ZoneInfo

from config.action_item_counts import TaskChangeReason
from models.task_due import TaskDue

NIGHT_ENDS = timedelta(hours=4)
REMIND_AT, REMIND_LATER_AT = time(9), time(18)
OLD_RECORDING = timedelta(days=3)  # the same age at which automatic task creation and export stop
DAY_ONLY = 'day_only'  # TaskDue.reason of an instant whose hour is ours, not the speaker's
SAID = 'said:'  # TaskDue.reason prefix of an answer nobody has resolved yet

_WEEKDAYS = {name.lower(): index for index, name in enumerate(calendar.day_name)}
_TOKEN = re.compile(r'(.+?)(?:(?: |(?<=\d)t)(\d{1,2}:\d{2})(?::\d{2}(?:\.\d+)?)?\s*(z|[+-]\d{2}:?\d{2})?)?', re.ASCII)
_COUNT = re.compile(r'in (\d{1,3}) (minute|hour|day|week|month)s?', re.ASCII)
_WEEKDAY = re.compile(rf'(next week )?(?:next )?({"|".join(_WEEKDAYS)})', re.ASCII)
_SEGMENT_HEADER = re.compile(r'\[[^\]\n]{1,120}\]|<omi-wake-word-invocation/>')


def zone_named(name: Any) -> Optional[ZoneInfo]:
    try:
        return ZoneInfo(name) if isinstance(name, str) and name else None
    except (ValueError, KeyError, OSError):
        return None


def _utc(value: Any) -> Optional[datetime]:
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


@dataclass(frozen=True)
class SpokenClock:
    """What the server knows about when, where and in which words the tasks were said."""

    transcript: str = ''
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    capture_zone: Optional[ZoneInfo] = None
    person_zone: Optional[ZoneInfo] = None
    segment_starts: Mapping[str, float] = field(default_factory=dict)

    @classmethod
    def build(
        cls,
        *,
        transcript: Optional[str],
        started_at: Any,
        ended_at: Any = None,
        timezone_name: Optional[str],
        capture_timezone: Optional[str] = None,
        segment_starts: Optional[Mapping[str, float]] = None,
        trusted: bool = True,
    ) -> 'SpokenClock':
        person = zone_named(timezone_name)
        captured = zone_named(capture_timezone)
        return cls(
            transcript=normalized_words(_SEGMENT_HEADER.sub(' ', transcript or '')),
            started_at=_utc(started_at) if trusted else None,
            ended_at=_utc(ended_at) if trusted else None,
            capture_zone=captured or person,
            person_zone=person or captured,
            segment_starts=segment_starts or {},
        )

    @classmethod
    def of(cls, conversation: Any, timezone_name: Optional[str], transcript: str = '') -> 'SpokenClock':
        """Segment offsets count from the recorded start when there is one."""

        def value(*names: str) -> Any:
            return next((found for name in names if (found := getattr(conversation, name, None)) is not None), None)

        return cls.build(
            transcript=transcript,
            started_at=value('recorded_start', 'started_at'),
            ended_at=value('recorded_end', 'finished_at'),
            timezone_name=timezone_name,
            capture_timezone=value('capture_timezone'),
            segment_starts={
                row.id: float(row.start)
                for row in value('transcript_segments') or ()
                if getattr(row, 'id', None) and isinstance(getattr(row, 'start', None), (int, float))
            },
            trusted=value('capture_time_trust') != 'untrusted',
        )

    def heard(self, transcript: Optional[str]) -> 'SpokenClock':
        """The same clock with the transcript the model read."""
        return replace(self, transcript=normalized_words(_SEGMENT_HEADER.sub(' ', transcript or '')))

    def said_at(self, segment_ids: Any) -> Optional[datetime]:
        """When the cited words began. The latest cited segment: that is where the date usually is."""
        if self.started_at is None:
            return None
        starts = [self.segment_starts[ref] for ref in segment_ids or () if ref in self.segment_starts]
        return self.started_at + timedelta(seconds=max(0.0, *starts) if starts else 0.0)


def normalized_words(text: Any) -> str:
    folded = unicodedata.normalize('NFKC', str(text or '')).casefold()
    folded = folded.replace('\u0307', '').replace('\u0131', 'i')  # Turkish dotted and dotless i
    return ' '.join(
        ''.join(char if char.isalnum() or unicodedata.category(char)[0] == 'M' else ' ' for char in folded).split()
    )


def was_said(words: Any, transcript: str) -> bool:
    """True when the quoted words are in the (normalized) transcript.

    Latin, Greek and Cyrillic need whole words. Elsewhere words may carry attached particles (Korean, Arabic) or
    have no spaces at all (Chinese, Japanese, Thai), so any run of two or more characters counts.
    """
    quoted = normalized_words(words)
    if any(char.isalpha() and char >= '\u0530' and not '\u1e00' <= char <= '\u1eff' for char in quoted):
        quoted = quoted.replace(' ', '')
        return len(quoted) > 1 and quoted in transcript.replace(' ', '')
    return bool(quoted) and f' {quoted} ' in f' {transcript} '


def _at(day: date, clock: time, zone: tzinfo) -> datetime:
    return datetime.combine(day, clock, tzinfo=zone).astimezone(timezone.utc)


def _add_months(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def _day(token: str, local: datetime) -> Optional[date]:
    """The calendar day of a phrase said at ``local``, by the rules in the module docstring."""
    today = local.date()
    speaker_day = (local.replace(tzinfo=None) - NIGHT_ENDS).date()
    monday = speaker_day - timedelta(days=speaker_day.weekday())
    if token in ('today', 'tonight'):
        return today
    if token == 'tomorrow':
        return speaker_day + timedelta(days=1)
    if token == 'next week':
        return monday + timedelta(days=7)
    if token == 'end of week':
        friday = monday + timedelta(days=4)
        return friday if friday >= speaker_day else friday + timedelta(days=7)
    if token == 'end of month':
        return today.replace(day=calendar.monthrange(today.year, today.month)[1])
    if token == 'next month':
        return _add_months(today.replace(day=1), 1)
    if match := _WEEKDAY.fullmatch(token):
        weekday = _WEEKDAYS[match[2]]
        if match[1]:
            return monday + timedelta(days=7 + weekday)
        return speaker_day + timedelta(days=(weekday - speaker_day.weekday() - 1) % 7 + 1)
    if match := _COUNT.fullmatch(token):
        count = int(match[1])
        if match[2] == 'month':
            return _add_months(speaker_day, count)
        return speaker_day + timedelta(days=count * (7 if match[2] == 'week' else 1))
    return date.fromisoformat(token) if re.fullmatch(r'\d{4}-\d\d-\d\d', token, re.ASCII) else None


def _instant(token: str, said_at: datetime, clock: SpokenClock, now: datetime) -> tuple[Optional[datetime], bool]:
    """(due instant, whether the hour is ours). (None, _) when the answer is outside the vocabulary."""
    zone, person_zone = clock.capture_zone, clock.person_zone
    assert zone is not None and person_zone is not None
    match = _TOKEN.fullmatch(token)
    if match is None:
        return None, False
    phrase, hour, offset = match.groups()
    phrase = phrase.removesuffix(' at')
    elapsed = _COUNT.fullmatch(phrase)
    if elapsed and elapsed[2] in ('minute', 'hour'):
        return said_at + timedelta(**{f'{elapsed[2]}s': int(elapsed[1])}), False
    day = _day(phrase, said_at.astimezone(zone))
    if day is None:
        return None, False
    if hour is None:
        return remind_day(day, person_zone, now), True
    at: tzinfo = datetime.strptime(offset.upper(), '%z').tzinfo or zone if offset else zone
    return _at(day, time.fromisoformat(hour.zfill(5)), at), False


def remind_day(day: date, zone: tzinfo, now: datetime) -> datetime:
    """09:00 on a day that carried no hour, or 18:00 when 09:00 has already passed."""
    morning = _at(day, REMIND_AT, zone)
    return morning if morning > now else _at(day, REMIND_LATER_AT, zone)


def is_old(ended_at: Any, now: datetime) -> bool:
    ended = _utc(ended_at)
    return ended is not None and now - ended > OLD_RECORDING


def settle(due: TaskDue, *, now: datetime, old: bool) -> tuple[TaskDue, Optional[TaskChangeReason]]:
    """Take the reminder off a day that is over or a recording that is old; the day itself stays.

    Runs when the note is written and again when the task is saved, which can be hours later on a retry.
    """
    if due.kind != 'instant' or due.instant is None:
        return due, None
    zone = zone_named(due.timezone) or timezone.utc
    day = due.instant.astimezone(zone).date()
    past = day < now.astimezone(zone).date()
    if past or old:
        kept = type(due)(
            kind='date',
            date=day.isoformat(),
            timezone=due.timezone,
            expression=due.expression,
            year_basis=due.year_basis,
        )
        return kept, TaskChangeReason.DATE_PAST if past else TaskChangeReason.DATE_OLD_RECORDING
    if due.reason == DAY_ONLY:
        return due.model_copy(update={'instant': remind_day(day, zone, now)}), None
    return due, None


def day_only(
    day: str, zone_name: str, *, now: datetime, expression: Optional[str] = None, basis: Any = None
) -> TaskDue:
    """A stated day as a reminder instant; ``settle`` still decides whether it may remind."""
    instant = remind_day(date.fromisoformat(day), zone_named(zone_name) or timezone.utc, now)
    return TaskDue(
        kind='instant', instant=instant, timezone=zone_name, expression=expression, year_basis=basis, reason=DAY_ONLY
    )


def resolve_said(
    due: TaskDue, segment_ids: Any, *, clock: SpokenClock, now: datetime
) -> tuple[Optional[TaskDue], Optional[TaskChangeReason]]:
    """Resolve one ``said:`` answer. The task is always kept; only its date can be reduced or removed."""
    words = due.expression
    if not was_said(words, clock.transcript):
        return None, TaskChangeReason.DATE_NOT_QUOTED
    said_at = clock.said_at(segment_ids)
    if said_at is None or clock.capture_zone is None or clock.person_zone is None:
        return type(due)(kind='unresolved', expression=words, reason='no_clock'), TaskChangeReason.DATE_NO_CLOCK
    token = ' '.join((due.reason or '')[len(SAID) :].casefold().replace('_', ' ').split())
    try:
        instant, ours = _instant(token, said_at, clock, now)
    except (ValueError, OverflowError):
        instant, ours = None, False
    if instant is None:
        return type(due)(kind='unresolved', expression=words, reason='unreadable'), TaskChangeReason.DATE_UNREADABLE
    zone = clock.person_zone if ours else clock.capture_zone
    resolved = type(due)(
        kind='instant', instant=instant, timezone=zone.key, expression=words, reason=DAY_ONLY if ours else None
    )
    return settle(resolved, now=now, old=is_old(clock.ended_at or clock.started_at, now))

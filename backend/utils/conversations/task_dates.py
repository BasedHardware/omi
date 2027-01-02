"""The date of a task, from the words that were said.

The notes know nothing of this. Once their tasks are saved, one small question about those without a date has a model
copy the words that say when each is due and name the day, date and hour in them. It never calculates: this module finds
the words in the task's turns and counts from the moment they were spoken. What they leave open stays without a date.
"""

from __future__ import annotations

import calendar
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
import json
import logging
import re
import threading
from time import monotonic
from typing import Any, Callable, Mapping, Sequence
import unicodedata
from zoneinfo import ZoneInfo

import regex

from config.action_item_reminder_policy import action_item_reminder_lifecycle_allows_delivery
from config.refactor_modes import default_on
from database import action_items as action_items_db, notifications as notification_db
from database.action_items_cache import bump_action_items_list_version
from database.space_store import FirestoreSpaceStore
from database.conversation_effect_fence import conversation_tombstoned
from utils.llm.clients import get_llm
from utils.llm.usage_tracker import track_usage
from utils.observability.fallback import record_fallback
from utils.speakers.display import display_participants

logger = logging.getLogger(__name__)

KILL_SWITCH_ENV = 'SPOKEN_TASK_DATES_ENABLED'
DAY_HOURS = (9, 18, 22)  # a day without an hour is due at the first of these still to come
PARTS = {'morning': 9, 'afternoon': 14, 'evening': 18, 'night': 18}
TURN_CHARS = 1500  # of one turn in the question, so that a recording that is a single turn is not sent whole
ROOM = 6  # questions at once, of the 24 workers that also deliver everything else
_room = threading.BoundedSemaphore(ROOM)
RULES = """You get turns of a recorded conversation and the tasks that were noted from them. For each task, say on or by
which day it is to be done, if these turns say so: a weekday, a word like tomorrow or tonight, or a date like January 4th.
Repeat what was said; never calculate a date.

Return only JSON: {"due": [{"task": 1, "words": "", "day": null, "date": null, "time": null}]}, with at most one entry
for a task. Copy the words from the turns named beside the task. Leave out a task whose day is not said: vague words
("soon", "next week", "in a few days"), a day that was only floated or was taken back, a day that is past, the day of
somebody else's part, or a day the task is about ("tell Eva the course starts on the 18th", "book a table for Friday").%s

words: one unbroken piece of one turn, copied exactly, in the spoken language: "by next Thursday the 14th at 9 am".
day: always filled when `words` has a day word, always in English, in one of these forms:
- today, tomorrow, day after tomorrow, or a weekday: "by Friday" is friday, "tonight" is today, "вторник" is tuesday
- next friday: they say "next" or "coming" with the weekday ("next Friday", "el próximo viernes")
- friday next week: they name next week with it (下周五, 来週の金曜, "vendredi de la semaine prochaine")
date: a day of the month, when one is said: "14". With its month, in English, when that is said too: "le quatorze mars"
is "14 march".
time: an hour, when one is said: "9:00 am", "9:00 pm" or "15:00". A part of the day beside it shows am or pm: "three in
the afternoon" is "3:00 pm". Leave out am or pm when nothing said shows which. Only when no hour is said, the part of
the day: morning, afternoon, evening or night."""
# Asked only of a recording that knows the owner's voice.
OTHERS = ' Leave out a task that another speaker, not the Owner, promises to do ("I\'ll bring it to you on Monday").'

Turn = tuple[str, datetime, datetime]  # the words, and when they began and ended, in the recording's time zone
Turns = dict[str, Turn]
Asked = tuple[dict[str, Any], list[int]]  # a task and the places of the turns it cites
Tasks = Sequence[dict[str, Any]]

_NEAR = ('today', 'tomorrow', 'day after tomorrow')
_WEEKDAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')
_MONTHS = tuple(name.lower() for name in calendar.month_name[1:])
_WEEKDAY = re.compile(rf'(next |this )?({"|".join(_WEEKDAYS)})( next week)?')
_DATE = re.compile(rf'([0-9]{{1,2}})(?: ({"|".join(_MONTHS)})(?: ([0-9]{{4}}))?)?')
_TIME = re.compile(r'([0-9]{1,2}):([0-9]{2})(?: ?([ap])m)?')
# How people name next week, in the languages they use most.
_NEXT_WEEK = (
    r'(?:next week|week after|nächste[rn]? woche|semaine prochaine|(?:próxima|otra) semana|semana que vi?en?e?m?|'
    r'settimana prossima|prossima settimana|volgende week|следующ\w+ недел\w|下下?[個个]?(?:星期|[周週])|来週|다음 ?주)'
)
_NEXT = r'(?:next|last|pr[óo]xim[oa]|prochaine?|prossim[oa]|nächste[nrs]?|volgende|следующ\w+|अगले)'
# Words that move the quoted weekday, so that an answer with the weekday alone is wrong.
_MOVED = re.compile(rf'{_NEXT_WEEK}|{_NEXT}\b|\bweeks? from\b|day week\b|\ben (?:huit|quinze)\b|через')
_WEEK_FROM = re.compile(r'\bweeks? from\b')  # "a week from tomorrow" is none of the days an answer can name


def _zone(name: str | None) -> ZoneInfo | None:
    try:
        return ZoneInfo(name or '')
    except (ValueError, OSError, KeyError):
        return None


def turns(conversation: Any, uid: str) -> Turns:
    """What dates are read from: nothing without a trusted clock and time zone, the recording's before the profile's."""
    start = conversation.started_at
    zone = _zone(getattr(conversation, 'capture_timezone', None)) or _zone(notification_db.get_user_time_zone(uid))
    merged = (getattr(conversation, 'external_data', None) or {}).get('merge_metadata') or {}
    if (
        not zone
        or not start
        or not start.tzinfo
        or getattr(conversation, 'capture_time_trust', None) == 'untrusted'
        # A merge places a source without a start behind the one before it, at no real time.
        or any(not source.get('started_at') for source in merged.get('source_details') or ())
    ):
        return {}
    rows = getattr(conversation, 'transcript_segments', None) or ()
    seen = Counter(row.id for row in rows)

    def at(seconds: float | None) -> datetime:
        return (start + timedelta(seconds=seconds or 0)).astimezone(zone)

    return {
        row.id: (row.text or '', at(row.start), at(max(row.start or 0, row.end or 0)))
        for row in rows
        if row.id and seen[row.id] == 1 and getattr(row, 'audio_alignment', None) != 'unplaced'
    }


def undated(conversation: Any, tasks: Tasks) -> list[Asked]:
    """The new tasks worth a question: without a date, and with a turn they come from."""
    if not default_on(KILL_SWITCH_ENV):
        return []
    rows = getattr(conversation, 'transcript_segments', None) or ()
    place = {row.id: n for n, row in enumerate(rows)}
    asked: list[Asked] = []
    for task in tasks:
        cited = {place[i] for ref in task.get('provenance') or () for i in ref['transcript_segment_ids'] if i in place}
        if cited and not task.get('due_at') and not task.get('completed'):
            asked.append((task, sorted(cited)))
    return asked


def question(rows: Sequence[Any], asked: Sequence[Asked]) -> str:
    speakers = display_participants(rows, owner_name='Owner')
    shown = sorted({n for _, cited in asked for n in cited})
    lines = [f'{n + 1}. {speakers.label(rows[n])}: {rows[n].text[:TURN_CHARS]}' for n in shown]
    tasks = [
        f'Task {number} (turn {", ".join(str(n + 1) for n in cited)}): {task["description"]}'
        for number, (task, cited) in enumerate(asked, 1)
    ]
    return '\n'.join(['Turns:', *lines, '', *tasks])


def ask_then(uid: str, conversation: Any, tasks: Tasks, deliver: Callable[[Tasks, set[str]], None]) -> None:
    """Deliver tasks as they stand after the question, with the ids of those it dated, all in the caller's job.

    Without room for a question right now they are delivered at once.
    """
    if not undated(conversation, tasks):
        return deliver(tasks, set())
    if not _room.acquire(blocking=False):
        record_fallback(
            component='conversation_notes',
            from_mode='spoken_task_dates',
            to_mode='undated_tasks',
            reason='capacity_full',
            outcome='degraded',
        )
        return deliver(tasks, set())
    dated: dict[str, datetime] = {}
    try:
        dated = give(uid, conversation, tasks)
        tasks = undelivered(action_items_db.get_action_items_by_ids(uid, [task['id'] for task in tasks]))
    except Exception:
        # A task app may mark this export final even when the reload failed.
        tasks = [{**row, 'due_at': dated[row['id']]} if row['id'] in dated else row for row in tasks]
        raise
    finally:
        try:
            deliver(tasks, set(dated))
        finally:
            _room.release()


def drain(timeout: float = 30) -> None:
    """At shutdown, ask nothing more and wait for the running questions: their exports need pools that close next."""
    end = monotonic() + timeout
    for _ in range(ROOM):
        _room.acquire(timeout=max(0, end - monotonic()))


def undelivered(rows: Tasks) -> list[dict[str, Any]]:
    """Without those that are finished, deleted or in a task app already."""
    return [
        row
        for row in rows
        if action_item_reminder_lifecycle_allows_delivery(
            completed=bool(row.get('completed')), status=row.get('status'), deleted=bool(row.get('deleted'))
        )
        and not (row.get('exported') or row.get('sync_requested') or row.get('apple_reminder_id'))
    ]


def give(uid: str, conversation: Any, tasks: Tasks) -> dict[str, datetime]:
    """Ask once about tasks that were just saved, and return only the dates committed. Never raises."""
    saved: dict[str, datetime] = {}
    try:
        candidates = undated(conversation, tasks)
        if not candidates or not (spoken := turns(conversation, uid)):
            return {}
        kept = _save(uid, conversation.id, [task for task, _ in candidates], {})
        asked = [(task, cited) for task, cited in candidates if task['id'] in kept]
        from utils.conversations import generation_disclosure

        if (
            not asked
            or not default_on(KILL_SWITCH_ENV)
            or not generation_disclosure.conversation_allowed(uid, conversation)
            or not generation_disclosure.current(uid, conversation)
        ):
            return {}
        rows = conversation.transcript_segments
        with track_usage(uid, 'spoken_task_dates'):
            model = get_llm('conv_action_items', request_timeout=15, max_retries=0)
            rules = RULES % (OTHERS if any(row.is_user for row in rows) else '')
            text = str(model.invoke([('system', rules), ('human', question(rows, asked))]).content)
        answers = json.loads(text[text.index('{') : text.rindex('}') + 1])['due']
        now = datetime.now(timezone.utc)
        dates: dict[str, datetime] = {}
        for number, (task, cited) in enumerate(asked, 1):
            mine = [answer for answer in answers if str(answer.get('task')) == str(number)]
            # "What about next week?" "Friday then": a weekday alone may mean either week.
            near = ' '.join(row.text for n in cited for row in rows[max(0, n - 1) : n + 2]).casefold()
            alone = any(str(answer.get('day')).lower() in _WEEKDAYS and not answer.get('date') for answer in mine)
            if alone and re.search(_NEXT_WEEK, near):
                continue
            said = [spoken[rows[n].id] for n in cited if rows[n].id in spoken]
            found = {due_at(answer, said, now) for answer in mine}
            if len(found) == 1 and (due := found.pop()):
                dates[task['id']] = due
        if not dates:
            return {}
        written = _save(uid, conversation.id, [task for task, _ in asked if task['id'] in dates], dates)
        saved = {key: dates[key] for key in written}
        bump_action_items_list_version(uid)
    except Exception as error:
        logger.warning('event=spoken_task_dates outcome=failed exception_type=%s', type(error).__name__)
    return saved


def _save(uid: str, conversation_id: str, tasks: Tasks, dates: Mapping[str, datetime]) -> set[str]:
    """Which tasks may have a date: those with one in ``dates`` get it in the same step.

    That is while the switch is on, the conversation is there and has the task, and the task is the version that was
    first written: nobody finished, dated, edited or deleted it.
    """
    store = FirestoreSpaceStore(uid)
    source = store.client.collection('users').document(uid).collection('conversations').document(conversation_id)

    def write(tx: Any) -> set[str]:
        if conversation_tombstoned(tx.transaction, store.client, uid, conversation_id):
            return set()
        row = source.get(field_paths=['deleted', 'discarded', 'sync_merged_into'], transaction=tx.transaction)
        if not default_on(KILL_SWITCH_ENV) or not row.exists or any((row.to_dict() or {}).values()):
            return set()
        generation = tx.action_items.read_control().get('account_generation', 0)
        same: set[str] = set()
        for task in tasks:
            live = tx.action_items.read_snapshot(task['id'])
            now = live.to_dict() or {}
            if (
                undelivered([now])
                and now.get('conversation_id') == conversation_id
                and now.get('account_generation', 0) == generation
                and not now.get('due_at')
                and not now.get('due')
                # A person's change stamps updated_at, and always after the task was created.
                and now['updated_at'] == task['updated_at'] <= live.create_time
            ):
                same.add(task['id'])
        stamp = dict.fromkeys(('updated_at', 'spoken_date_at', 'notes_written_at'), datetime.now(timezone.utc))
        for task_id in same & dates.keys():
            tx.action_items.stage_write('update', task_id, {'due_at': dates[task_id], 'due_confidence': 1.0, **stamp})
        return same

    return store.run(write)


def due_at(due: Mapping[str, Any], cited: Sequence[Turn], now: datetime) -> datetime | None:
    words = str(due.get('words') or '')
    day, number, hour = (str(due.get(k) or '').strip().lower().replace('_', ' ') for k in ('day', 'date', 'time'))
    # Check the quoted text and nearby digits and modifiers. We still rely on the model to interpret
    # spelled-out hours and translate day words.
    quote = _plain(words)
    if not any(char.isalnum() for char in quote):
        return None
    # Unicode word boundaries allow a date inside unspaced Chinese or Japanese text.
    pattern = regex.compile(r'\b' + regex.escape(quote) + r'\b', regex.WORD)
    found: set[datetime | None] = set()
    for turn in cited:
        text = _plain(turn[0])
        for match in pattern.finditer(text, overlapped=True):
            # Look far enough for "a week from Friday" or "Friday, the 20th", within this sentence.
            before = re.split(r'[.!?。！？]', text[max(0, match.start() - 24) : match.start()])[-1]
            after = re.split(r'[.!?。！？]', text[match.end() : match.end() + 24])[0]
            if re.search(r'\d', before + after):
                return None
            # Keep "Friday, next week" but stop at a new clause in "by Friday, next week I'm away".
            if not _MOVED.fullmatch(after.strip(' ,')):
                after = after.split(',', 1)[0]
            found.add(_moment(before + quote + after, day, number, hour, turn, now))
    return found.pop() if len(found) == 1 else None


def _plain(text: str) -> str:
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().split())


def _moment(words: str, day: str, number: str, hour: str, turn: Turn, now: datetime) -> datetime | None:
    _, said, ended = turn
    dated, clock = _DATE.fullmatch(number), _TIME.fullmatch(hour)
    if number and not dated:
        return None
    date_of_month, year = (int(dated[1]), int(dated[3] or 0)) if dated else (0, 0)
    month = _MONTHS.index(dated[2]) + 1 if dated and dated[2] else 0
    hours, minutes = (int(clock[1]), int(clock[2])) if clock else (0, 0)
    # A number that was said and is in no answer changes the meaning ("Friday the 14th", "in 10 days"), and so
    # does a day of the month that nobody said. An hour may be said as 21 and answered as 9:00 pm.
    said_numbers = {int(run) for run in re.findall('[0-9]+', unicodedata.normalize('NFKC', words))}
    evening = hours % 12 + 12 if clock and clock[3] == 'p' else 0
    if said_numbers - {0, year, month, date_of_month, hours, hours % 12, evening, minutes}:
        return None
    if said_numbers and date_of_month and date_of_month not in said_numbers:
        return None
    due = _day(day, year, month, date_of_month, said)
    if due is None or due != _day(day, year, month, date_of_month, ended):
        return None  # none: also when the turn runs past midnight and the day moves with it
    moves = _MOVED if day in _WEEKDAYS else _WEEK_FROM
    if not date_of_month and moves.search(unicodedata.normalize('NFKC', words).casefold()):
        return None
    times = [time(hours) for hours in ((PARTS[hour],) if hour in PARTS else DAY_HOURS)]
    if hour and hour not in PARTS:
        if clock and clock[3] and 1 <= hours <= 12:
            hours = hours % 12 + 12 * (clock[3] == 'p')
        elif not 13 <= hours <= 23:
            return None  # "at nine" does not say which nine, and no other hour stands in for it
        if minutes > 59:
            return None
        times = [time(hours, minutes)]
        first, second = (datetime.combine(due, time(hours, minutes, fold=fold), said.tzinfo) for fold in (0, 1))
        if first.utcoffset() != second.utcoffset():
            return None  # the clock changes then: that hour is skipped or comes twice
    moments = [datetime.combine(due, at, said.tzinfo).astimezone(timezone.utc) for at in times]
    return next((moment for moment in moments if moment > max(said, now)), None)


def _day(name: str, year: int, month: int, date_of_month: int, said: datetime) -> date | None:
    """The one day these answers name, counted from the day they were said; None when they fit two."""
    weekday = _WEEKDAY.fullmatch(name)
    if name and not weekday and name not in _NEAR or not name and not date_of_month:
        return None
    if said.hour < 4 and not date_of_month:
        return None  # late at night "tomorrow" and "Friday" may count from the day that has just ended
    monday = 7 - said.weekday()  # days until next week
    if name in _NEAR:
        first, last = _NEAR.index(name), _NEAR.index(name)
    elif date_of_month:
        # A date without a month is close; a month that has just passed is not next year's.
        first, last = (0, 365 if year else 300) if month else (0, 31) if name else (1, 20)
    elif weekday and weekday[3]:
        first, last = (monday, monday + 6) if monday > 1 else (1, 0)  # on a Sunday "next week" may start tomorrow
    elif weekday and weekday[1] == 'next ':
        first, last = monday, 7  # "next Friday": only when the nearest Friday is also next week's
    else:
        first, last = 1, 6  # "Friday" on a Friday is today or in a week
    for ahead in range(first, last + 1):
        day = said.date() + timedelta(days=ahead)
        if (
            (not weekday or day.weekday() == _WEEKDAYS.index(weekday[2]))
            and date_of_month in (0, day.day)
            and month in (0, day.month)
            and year in (0, day.year)
        ):
            return day
    return None

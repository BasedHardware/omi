"""What the two wear push sequences send and when, read from their Omi rules' payloads.

The trial lessons (utils/other/wear_morning.py, rule ``wear-trial-morning-v1``) and the
reactivation sequence (utils/other/wear_reactivation.py, rule ``wear-reactivation-v1``) keep
their copy, tap targets, order and timing here. Each rule's payload (JSON text) may replace any
of it without a deploy; a field the payload leaves out keeps its built-in value below, which is
what both sequences sent before the payload existed.

A payload is read whole or not at all. One unknown field, wrong type, value out of range, tap
target the app does not open or repeated id refuses it, and the sequence then runs on the
built-in values alone (the caller counts the fallback). The flag CLI reads a payload with the
same functions before it writes one (``scripts/omi_flags.py set KEY --payload ... --dry-run``).

Ids are how a person's place survives an edit: each sequence records the ids a person was sent
and never sends one of them again as a lesson or as a step, whatever the list says later.
Runbook: backend/docs/runbooks/wear-sequences.md.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Collection, Dict, List, Mapping, Optional, Sequence, Tuple

BUILT_IN, PAYLOAD = 'built_in', 'payload'

# Tap targets the shipped app opens from these pushes (app/lib/pages/home/home_deep_links.dart;
# a test pins each to that file). A new one needs an app that routes it, so it is added here.
ALLOWED_ROUTES = frozenset(
    {'/conversations', '/chat', '/action-items', '/memories', '/search', '/settings', '/settings/device'}
)
_ID = re.compile(r'[a-z][a-z0-9_]{0,39}\Z')
_LANGUAGE = re.compile(r'[a-z]{2,3}\Z')
# A lock screen shows about this much.
MAX_TITLE_CHARS, MAX_BODY_CHARS = 50, 150
MAX_LANGUAGES = 40

# No push leaves in the quiet hours (22:00 to 08:00 where the person is).
EARLIEST_SEND_HOUR, LATEST_SEND_HOUR = 8, 22

DEFAULT_DAILY_CAP = 3000
MAX_DAILY_CAP = 30000
MAX_STEPS, MAX_ROTATION = 12, 24
MIN_WAIT_HOURS, MAX_WAIT_HOURS = 24, 90 * 24
MAX_LESSONS, MAX_TIPS = 31, 31
MAX_WINDOW_DAYS = 60


class PayloadError(ValueError):
    """Why a payload is refused: the field at fault, never its text."""


@dataclass(frozen=True)
class Message:
    """One push: what it says, what its tap opens, and (a reactivation step after the first) how
    long after the step before it."""

    id: str
    title: str
    body: str
    route: str
    wait_hours: Optional[int] = None
    # (language, title, body) for people whose account language is not the default text's.
    texts: Tuple[Tuple[str, str, str], ...] = ()

    def text(self, language: Any = None) -> Tuple[str, str]:
        """(title, body) in the account's language when the payload carries it, else the default."""
        if self.texts and isinstance(language, str):
            wanted = language.strip().lower().replace('_', '-').split('-')[0]
            for code, title, body in self.texts:
                if code == wanted:
                    return title, body
        return self.title, self.body


class Pick(Tuple[Message, bool, Tuple[str, ...], Tuple[str, ...]]):
    """A reactivation step chosen for an owner: the message, whether it is one of the numbered
    steps, and the ids to store once it is taken (steps had, rotation round so far)."""

    __slots__ = ()

    @property
    def message(self) -> Message:
        return self[0]

    @property
    def numbered(self) -> bool:
        return self[1]

    @property
    def had(self) -> Tuple[str, ...]:
        return self[2]

    @property
    def round(self) -> Tuple[str, ...]:
        return self[3]


@dataclass(frozen=True)
class ReactivationPlan:
    source: str
    daily_cap: int
    entry_silent_hours: int
    send_from_hour: int
    send_until_hour: int
    repeat_every_days: int
    steps: Tuple[Message, ...]
    rotation: Tuple[Message, ...]

    def pick(self, had: Sequence[str], round_so_far: Sequence[str]) -> Optional[Pick]:
        """The next step for an owner who had the steps ``had`` and, of the rotation's current
        round, ``round_so_far``. The first numbered step they have not had; then the rotation,
        each entry once a round. None when there is nothing left to send."""
        for step in self.steps:
            if step.id not in had:
                return Pick((step, True, (*had, step.id), tuple(round_so_far)))
        left = [entry for entry in self.rotation if entry.id not in round_so_far]
        if left:
            return Pick((left[0], False, tuple(had), (*round_so_far, left[0].id)))
        if not self.rotation:
            return None
        # A new round. Its first entry is not the one just sent when there is another.
        first = self.rotation[0]
        if len(self.rotation) > 1 and round_so_far and round_so_far[-1] == first.id:
            first = self.rotation[1]
        return Pick((first, False, tuple(had), (first.id,)))

    def wait_hours(self, pick: Pick) -> int:
        """Hours between the step before ``pick`` and it, for an owner who already had a step."""
        if pick.numbered and pick.message.wait_hours is not None:
            return pick.message.wait_hours
        return self.repeat_every_days * 24

    def place_by_count(self, steps_taken: int) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
        """(steps had, rotation round so far) of an owner known only by how many steps they took."""
        had: Tuple[str, ...] = ()
        round_so_far: Tuple[str, ...] = ()
        for _ in range(max(steps_taken, 0)):
            pick = self.pick(had, round_so_far)
            if pick is None:
                break
            had, round_so_far = pick.had, pick.round
        return had, round_so_far


@dataclass(frozen=True)
class LessonPlan:
    source: str
    send_hour_local: int
    window_days: int
    lessons: Tuple[Message, ...]
    tips: Tuple[Message, ...]

    def pick(self, day: int, had: Collection[str]) -> Optional[Message]:
        """The push of trial day ``day`` (from 1) for a member who had the lessons ``had``: that
        day's lesson, or the next one they have not had when they already had it; after the
        lessons, the tips in turn. None before day 1 and when nothing is left."""
        if day < 1:
            return None
        if day <= len(self.lessons):
            for lesson in self.lessons[day - 1 :]:
                if lesson.id not in had:
                    return lesson
            return self.tips[(day - 1) % len(self.tips)] if self.tips else None
        return self.tips[(day - len(self.lessons) - 1) % len(self.tips)] if self.tips else None


# ------------------------------------------------------------------ built-in values

# No account content, no price, plan or billing word: these show on a lock screen. Every claim
# is one the shipped product keeps (the release notes of 1.0.568 and 1.0.603, Omi for Mac at
# macos.omi.me, Settings > Connect AI, the evening recap).
_WHATS_NEW = Message(
    'whats_new',
    "What's new in Omi",
    'Omi now keeps recording through reconnects, and recordings upload on their own. Put it on today.',
    '/conversations',
)
_OMI_FOR_MAC = Message(
    'omi_for_mac',
    'Omi for Mac',
    'Omi also runs on your Mac and records your calls there. Get it at macos.omi.me with the same account.',
    '/settings',
)
_CONNECT_AI = Message(
    'connect_ai',
    'Use Omi in ChatGPT and Claude',
    'Connect them in Settings. They can then answer from your Omi conversations and memories.',
    '/settings',
)

BUILT_IN_REACTIVATION = ReactivationPlan(
    source=BUILT_IN,
    daily_cap=DEFAULT_DAILY_CAP,
    entry_silent_hours=72,
    # A step goes out from 10:00 to 13:59 where the owner is. Owners who took a step the same
    # morning fall due together (thousands in one time zone), and one hour is four passes.
    send_from_hour=10,
    send_until_hour=14,
    repeat_every_days=14,
    steps=(
        _WHATS_NEW,
        Message(_OMI_FOR_MAC.id, _OMI_FOR_MAC.title, _OMI_FOR_MAC.body, _OMI_FOR_MAC.route, wait_hours=4 * 24),
        Message(_CONNECT_AI.id, _CONNECT_AI.title, _CONNECT_AI.body, _CONNECT_AI.route, wait_hours=7 * 24),
    ),
    # Round and round after the steps: use cases, with the three updates in between.
    rotation=(
        Message(
            'meeting',
            'Wear Omi to your next meeting',
            'Omi writes the summary and picks out the tasks. You can read them right after.',
            '/conversations',
        ),
        Message(
            'daily_recap',
            'A recap of your day',
            'Wear Omi today. In the evening it sends you a recap of what you talked about.',
            '/conversations',
        ),
        _WHATS_NEW,
        Message(
            'ask_about_today',
            'Ask Omi about your day',
            'Wear Omi today, then open chat tonight and ask what you talked about.',
            '/chat',
        ),
        Message(
            'tasks',
            'Let Omi keep your tasks',
            'Wear Omi today. It picks out the tasks you mention and lists them in Tasks.',
            '/action-items',
        ),
        _OMI_FOR_MAC,
        Message(
            'memories',
            'Omi remembers for you',
            'Wear Omi today. It saves the facts you mention, and you can read them in Memories.',
            '/memories',
        ),
        Message(
            'search',
            'Find anything you said',
            'Wear Omi today. Later, search a name or a topic and Omi shows the conversation.',
            '/search',
        ),
        _CONNECT_AI,
    ),
)

_TIP_ROUTE = '/settings/device'
BUILT_IN_LESSONS = LessonPlan(
    source=BUILT_IN,
    send_hour_local=10,
    # The sequence is for a new trial. A "trial" that runs for months (159 of the 652 on the
    # roster on 2026-12-17 ran 30 days, about 100 a year or more) stops getting a push every
    # morning here and is an ordinary account from then on.
    window_days=31,
    # One per trial day. Each names a thing the shipped app does and opens the page it is on.
    lessons=(
        Message(
            'wear_all_day',
            'Wear Omi all day',
            'Put Omi on this morning and keep it on. It writes a summary of each conversation on its own.',
            '/conversations',
        ),
        Message(
            'ask_about_yesterday',
            'Ask Omi about yesterday',
            'Open chat and ask what you talked about yesterday. Omi answers from your conversations.',
            '/chat',
        ),
        Message(
            'tasks',
            'Omi keeps your tasks',
            'Omi picks out the tasks you mention. Open Tasks and check one off.',
            '/action-items',
        ),
        Message(
            'memories',
            'Omi remembers for you',
            'Omi saves facts about you from your conversations. Open Memories to see what it has learned.',
            '/memories',
        ),
        Message(
            'omi_for_mac',
            'Omi for Mac',
            'Get it at macos.omi.me and sign in with the same account. It records your calls on the computer.',
            '/settings',
        ),
        Message(
            'connect_ai',
            'Use Omi in ChatGPT and Claude',
            'Connect them in Settings. They can then answer from your conversations and memories.',
            '/settings',
        ),
        Message(
            'habit',
            'Make it a habit',
            'Charge Omi overnight and put it on in the morning. Each evening Omi sends a recap of your day.',
            '/conversations',
        ),
        Message(
            'search',
            'Find anything you said',
            'Search a name, a place or a topic. Omi shows the conversations where it came up.',
            '/search',
        ),
    ),
    # Longer trials rotate these from the day after the last lesson. They open the device page.
    tips=(
        Message(
            'tip_1',
            'What matters today?',
            'Put on Omi and say your top priority out loud. Ask Omi about it tonight.',
            _TIP_ROUTE,
        ),
        Message(
            'tip_2',
            'One idea worth keeping',
            'Wear Omi on your walk. Say one idea aloud, then look for it in your notes.',
            _TIP_ROUTE,
        ),
        Message(
            'tip_3',
            'A head start on tomorrow',
            'Put on Omi and talk through the first step of a project you keep putting off.',
            _TIP_ROUTE,
        ),
        Message(
            'tip_4',
            'What did you decide?',
            'Wear Omi today. After a decision, say what you chose and why so you can find it later.',
            _TIP_ROUTE,
        ),
        Message(
            'tip_5',
            'Try a voice note',
            'Put on Omi and describe a problem in one minute. Read the summary for a fresh look.',
            _TIP_ROUTE,
        ),
        Message(
            'tip_6',
            'Save a good recommendation',
            'Wear Omi today. Say the name of a book or place you want to remember.',
            _TIP_ROUTE,
        ),
        Message(
            'tip_7',
            'A question for tonight',
            'Put on Omi. Say one thing you want to learn today, then ask Omi about it tonight.',
            _TIP_ROUTE,
        ),
    ),
)


def place(
    had: Optional[Sequence[str]], round_so_far: Sequence[str], steps_taken: int
) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    """(ids of the numbered steps had, ids had of the rotation's round) as stored for an owner.
    ``had`` is None for an owner whose steps were taken before ids were stored: they had the
    built-in ones, in order."""
    if had is None:
        return BUILT_IN_REACTIVATION.place_by_count(steps_taken)
    return tuple(had), tuple(round_so_far)


# ------------------------------------------------------------------ reading a payload


def _fields(raw: Any, allowed: Collection[str], where: str) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise PayloadError(f'{where}: not an object')
    unknown = sorted(str(name) for name in raw if name not in allowed)
    if unknown:
        raise PayloadError(f'{where}: unknown field {unknown[0]}')
    return raw


def _whole(value: Any, low: int, high: int, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise PayloadError(f'{where}: not a whole number from {low} to {high}')
    return value


def _line(value: Any, most: int, where: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip() or len(value) > most:
        raise PayloadError(f'{where}: not text of 1 to {most} characters without outer spaces')
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise PayloadError(f'{where}: control character')
    return value


def _message(raw: Any, where: str, waits: Optional[bool]) -> Message:
    """One list entry. ``waits``: True when it must say how long after the entry before it,
    False when it must not (a first step: the silence that starts the sequence times it), None
    for a list that has no such timing."""
    timing = ('after_hours', 'after_days') if waits is not None else ()
    item = _fields(raw, ('id', 'title', 'body', 'route', 'text', *timing), where)
    for name in ('id', 'title', 'body', 'route'):
        if name not in item:
            raise PayloadError(f'{where}: no {name}')
    if not isinstance(item['id'], str) or not _ID.match(item['id']):
        raise PayloadError(f'{where}.id: not a lower-case id of letters, digits and _')
    if item['route'] not in ALLOWED_ROUTES:
        raise PayloadError(f'{where}.route: not a page the app opens from this push')
    wait: Optional[int] = None
    given = [name for name in timing if name in item]
    if waits is False and given:
        raise PayloadError(f'{where}.{given[0]}: the first step is timed by entry_silent_hours')
    if waits:
        if len(given) != 1:
            raise PayloadError(f'{where}: exactly one of after_hours and after_days')
        wait = _whole(item[given[0]], 1, MAX_WAIT_HOURS, f'{where}.{given[0]}') * (
            24 if given[0] == 'after_days' else 1
        )
        if not MIN_WAIT_HOURS <= wait <= MAX_WAIT_HOURS:
            raise PayloadError(f'{where}.{given[0]}: not from {MIN_WAIT_HOURS} hours to {MAX_WAIT_HOURS // 24} days')
    texts: List[Tuple[str, str, str]] = []
    if 'text' in item:
        by_language = item['text']
        if not isinstance(by_language, dict) or not 1 <= len(by_language) <= MAX_LANGUAGES:
            raise PayloadError(f'{where}.text: not an object of 1 to {MAX_LANGUAGES} languages')
        for language in sorted(by_language, key=str):
            spot = f'{where}.text.{language if isinstance(language, str) and _LANGUAGE.match(language) else "?"}'
            if not isinstance(language, str) or not _LANGUAGE.match(language):
                raise PayloadError(f'{where}.text: a language is not a 2 or 3 letter lower-case code')
            entry = _fields(by_language[language], ('title', 'body'), spot)
            if 'title' not in entry or 'body' not in entry:
                raise PayloadError(f'{spot}: needs title and body')
            texts.append(
                (
                    language,
                    _line(entry['title'], MAX_TITLE_CHARS, f'{spot}.title'),
                    _line(entry['body'], MAX_BODY_CHARS, f'{spot}.body'),
                )
            )
    return Message(
        id=item['id'],
        title=_line(item['title'], MAX_TITLE_CHARS, f'{where}.title'),
        body=_line(item['body'], MAX_BODY_CHARS, f'{where}.body'),
        route=item['route'],
        wait_hours=wait,
        texts=tuple(texts),
    )


def _messages(raw: Any, where: str, fewest: int, most: int, first_waits: Optional[bool]) -> Tuple[Message, ...]:
    if not isinstance(raw, list) or not fewest <= len(raw) <= most:
        raise PayloadError(f'{where}: not a list of {fewest} to {most}')
    found = tuple(
        _message(item, f'{where}[{index}]', first_waits if first_waits is None else index > 0)
        for index, item in enumerate(raw)
    )
    ids = [message.id for message in found]
    if len(set(ids)) != len(ids):
        raise PayloadError(f'{where}: an id is used twice')
    return found


def _object(payload: Optional[str], allowed: Collection[str]) -> Dict[str, Any]:
    if not payload:
        return {}
    try:
        raw = json.loads(payload)
    except ValueError:
        raise PayloadError('payload: not JSON') from None
    return _fields(raw, allowed, 'payload')


# Shared with the single-message pushes (utils/other/retention_push_config.py).
fields, whole, line, payload_object, LANGUAGE = _fields, _whole, _line, _object, _LANGUAGE


def read_reactivation(payload: Optional[str]) -> ReactivationPlan:
    """The reactivation sequence as ``payload`` describes it. Raises ``PayloadError``."""
    raw = _object(
        payload, ('daily_cap', 'entry_silent_hours', 'send_hours_local', 'repeat_every_days', 'steps', 'rotation')
    )
    base = BUILT_IN_REACTIVATION
    send_from, send_until = base.send_from_hour, base.send_until_hour
    if 'send_hours_local' in raw:
        hours = raw['send_hours_local']
        if not isinstance(hours, list) or len(hours) != 2:
            raise PayloadError('send_hours_local: not [from hour, until hour]')
        send_from = _whole(hours[0], EARLIEST_SEND_HOUR, LATEST_SEND_HOUR - 1, 'send_hours_local[0]')
        send_until = _whole(hours[1], send_from + 1, LATEST_SEND_HOUR, 'send_hours_local[1]')
    cap = base.daily_cap
    if 'daily_cap' in raw:
        # More than the ceiling is the ceiling, as before the payload carried anything else.
        cap = min(_whole(raw['daily_cap'], 0, 10**9, 'daily_cap'), MAX_DAILY_CAP)
    return ReactivationPlan(
        source=PAYLOAD if raw else BUILT_IN,
        daily_cap=cap,
        entry_silent_hours=(
            _whole(raw['entry_silent_hours'], MIN_WAIT_HOURS, MAX_WAIT_HOURS, 'entry_silent_hours')
            if 'entry_silent_hours' in raw
            else base.entry_silent_hours
        ),
        send_from_hour=send_from,
        send_until_hour=send_until,
        repeat_every_days=(
            _whole(raw['repeat_every_days'], 1, MAX_WAIT_HOURS // 24, 'repeat_every_days')
            if 'repeat_every_days' in raw
            else base.repeat_every_days
        ),
        steps=_messages(raw['steps'], 'steps', 1, MAX_STEPS, False) if 'steps' in raw else base.steps,
        rotation=(
            _messages(raw['rotation'], 'rotation', 0, MAX_ROTATION, None) if 'rotation' in raw else base.rotation
        ),
    )


def read_lessons(payload: Optional[str]) -> LessonPlan:
    """The trial lessons as ``payload`` describes them. Raises ``PayloadError``."""
    raw = _object(payload, ('send_hour_local', 'window_days', 'lessons', 'tips'))
    base = BUILT_IN_LESSONS
    return LessonPlan(
        source=PAYLOAD if raw else BUILT_IN,
        send_hour_local=(
            _whole(raw['send_hour_local'], EARLIEST_SEND_HOUR, LATEST_SEND_HOUR - 1, 'send_hour_local')
            if 'send_hour_local' in raw
            else base.send_hour_local
        ),
        window_days=(
            _whole(raw['window_days'], 1, MAX_WINDOW_DAYS, 'window_days') if 'window_days' in raw else base.window_days
        ),
        lessons=_messages(raw['lessons'], 'lessons', 1, MAX_LESSONS, None) if 'lessons' in raw else base.lessons,
        tips=_messages(raw['tips'], 'tips', 0, MAX_TIPS, None) if 'tips' in raw else base.tips,
    )


# ------------------------------------------------------------------ writing one down


def _entry(message: Message, first: bool, timed: bool) -> Dict[str, Any]:
    entry: Dict[str, Any] = {'id': message.id, 'title': message.title, 'body': message.body, 'route': message.route}
    if timed and not first and message.wait_hours is not None:
        if message.wait_hours % 24:
            entry['after_hours'] = message.wait_hours
        else:
            entry['after_days'] = message.wait_hours // 24
    if message.texts:
        entry['text'] = {language: {'title': title, 'body': body} for language, title, body in message.texts}
    return entry


def reactivation_payload(plan: ReactivationPlan) -> Dict[str, Any]:
    """``plan`` as a payload that reads back to it: every field written out."""
    return {
        'daily_cap': plan.daily_cap,
        'entry_silent_hours': plan.entry_silent_hours,
        'send_hours_local': [plan.send_from_hour, plan.send_until_hour],
        'repeat_every_days': plan.repeat_every_days,
        'steps': [_entry(step, index == 0, True) for index, step in enumerate(plan.steps)],
        'rotation': [_entry(entry, True, False) for entry in plan.rotation],
    }


def lessons_payload(plan: LessonPlan) -> Dict[str, Any]:
    """``plan`` as a payload that reads back to it: every field written out."""
    return {
        'send_hour_local': plan.send_hour_local,
        'window_days': plan.window_days,
        'lessons': [_entry(lesson, True, False) for lesson in plan.lessons],
        'tips': [_entry(tip, True, False) for tip in plan.tips],
    }


def fingerprint(written: Mapping[str, Any]) -> str:
    """A short name for one exact set of values, the same wherever it is read."""
    text = json.dumps(written, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


# Rule key: (the reader of its payload, the writer of a plan as a payload).
READERS: Dict[str, Tuple[Callable[[Optional[str]], Any], Callable[[Any], Dict[str, Any]]]] = {
    'wear-reactivation-v1': (read_reactivation, reactivation_payload),
    'wear-trial-morning-v1': (read_lessons, lessons_payload),
}


def reading(key: str, payload: Optional[str]) -> Optional[Dict[str, Any]]:
    """How the sequence behind rule ``key`` would read ``payload``; None for any other rule.
    Raises ``PayloadError`` for a payload it would refuse."""
    if key not in READERS:
        return None
    read, write = READERS[key]
    plan = read(payload)
    written = write(plan)
    return {'source': plan.source, 'fingerprint': fingerprint(written), 'values': written}

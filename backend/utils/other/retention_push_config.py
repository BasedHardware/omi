"""What the single-message retention pushes say and when, read from their Omi rules' payloads.

| Push | Rule | Code |
|---|---|---|
| 24 h silent-device | ``silent-device-push`` | utils/other/silent_device_push.py |
| first-week daily silence | ``first-week-daily-silence-push`` | utils/other/first_week_silence_push.py |
| skip-day silence | ``skip-day-silence-push`` | utils/other/skip_day_silence_push.py |
| summary ready | ``summary-ready-push`` | utils/other/summary_ready_push.py |

The same contract as the wear sequences (utils/other/wear_sequence_config.py): a field the
payload leaves out keeps its built-in value below, which is what each push sent before the payload
existed; a payload is read whole or refused whole, and a refused one leaves the built-in values
(the caller counts the fallback). ``scripts/omi_flags.py set KEY --payload ... --dry-run`` reads a
payload with these functions before it is written. Runbook: backend/docs/runbooks/wear-sequences.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Tuple

import utils.other.wear_sequence_config as base
from utils.other.wear_sequence_config import BUILT_IN, PAYLOAD, PayloadError

SILENT_DEVICE_KEY = 'silent-device-push'
FIRST_WEEK_KEY = 'first-week-daily-silence-push'
SKIP_DAY_KEY = 'skip-day-silence-push'
SUMMARY_READY_KEY = 'summary-ready-push'

# The tap of a summary-ready push opens the conversation it announces.
CONVERSATION_ROUTE = '/conversation/{id}'
DAYS = '{days}'
# A capture outage makes every owner look silent: the cap holds the damage, so its ceiling is low.
MAX_SILENT_DEVICE_CAP = 5000
MAX_DAILY_CAP = 20000
# The 24 h push goes once per 7 days: its window of silence cannot be wider than that gap.
MIN_SILENT_HOURS, MAX_SILENT_HOURS, SILENT_GAP_HOURS = 24, 7 * 24, 7 * 24

# Rules that are also their push's switch (utils/other/retention_push_rule.py): inactive is off.
# The first-week and skip-day rules enroll accounts in an experiment instead.
SWITCH_KEYS = frozenset({SILENT_DEVICE_KEY, SUMMARY_READY_KEY})
DRY_RUN_VARIANT = 'dry_run'

Texts = Tuple[Tuple[str, Tuple[str, ...]], ...]


def _language(language: Any) -> Optional[str]:
    return language.strip().lower().replace('_', '-').split('-')[0] if isinstance(language, str) else None


def _in_language(default: Tuple[str, ...], texts: Texts, language: Any) -> Tuple[str, ...]:
    wanted = _language(language)
    for code, lines in texts:
        if code == wanted:
            return lines
    return default


@dataclass(frozen=True)
class SilentDevicePlan:
    source: str
    title_one_day: str
    # ``{days}`` is the whole days of silence, from 2.
    title_days: str
    body: str
    route: str
    send_hour_local: int
    daily_cap: int
    silent_after_hours: int
    silent_until_hours: int
    # (language, (title_one_day, title_days, body)).
    texts: Texts = ()

    def text(self, silent_days: int, language: Any = None) -> Tuple[str, str]:
        """(title, body) for an account silent ``silent_days`` whole days, in its language when the rule has it."""
        one_day, days, body = _in_language((self.title_one_day, self.title_days, self.body), self.texts, language)
        return (one_day if silent_days < 2 else days.replace(DAYS, str(silent_days))), body


@dataclass(frozen=True)
class SilencePlan:
    """The first-week and the skip-day push: one message, a tap target and a cap."""

    source: str
    title: str
    body: str
    route: str
    daily_cap: int
    # (language, (title, body)).
    texts: Texts = ()

    def text(self, language: Any = None) -> Tuple[str, str]:
        title, body = _in_language((self.title, self.body), self.texts, language)
        return title, body


@dataclass(frozen=True)
class SummaryReadyPlan:
    source: str
    title: str
    # What the push says when the summary gives too little to say, or ``body_from_summary`` is off.
    body: str
    # "3 topics and 2 tasks from <the conversation's title>", in English, when the summary has them.
    body_from_summary: bool
    route: str
    send_from_hour: int
    send_until_hour: int
    daily_cap: int
    # (language, (title, body)). An account that reads one gets its body as written, never the English counts.
    texts: Texts = ()

    def text(self, language: Any = None) -> Tuple[str, str, bool]:
        """(title, body, whether the body may be built from the summary) for this account."""
        lines = _in_language((), self.texts, language)
        if lines:
            return lines[0], lines[1], False
        return self.title, self.body, self.body_from_summary

    def navigate_to(self, conversation_id: str) -> str:
        return self.route.replace('{id}', conversation_id)


BUILT_IN_SILENT_DEVICE = SilentDevicePlan(
    source=BUILT_IN,
    title_one_day="Omi hasn't heard anything for a day",
    title_days="Omi hasn't heard anything for {days} days",
    body='Tap to check it.',
    # The device page the Home quiet row's Check opens.
    route='/settings/device',
    send_hour_local=10,
    # A few times the measured daily flow of newly silent owners (prod dry runs 2026-12-08).
    daily_cap=300,
    silent_after_hours=24,
    silent_until_hours=72,
)
_YESTERDAY_TITLE, _YESTERDAY_BODY = 'Omi heard nothing yesterday', "Put it on today. Tap to check it's connected."
BUILT_IN_FIRST_WEEK = SilencePlan(BUILT_IN, _YESTERDAY_TITLE, _YESTERDAY_BODY, '/settings/device', 2000)
BUILT_IN_SKIP_DAY = SilencePlan(BUILT_IN, _YESTERDAY_TITLE, _YESTERDAY_BODY, '/settings/device', 2000)
BUILT_IN_SUMMARY_READY = SummaryReadyPlan(
    source=BUILT_IN,
    title='Your summary is ready',
    body='Tap to read it.',
    body_from_summary=True,
    route=CONVERSATION_ROUTE,
    send_from_hour=8,
    send_until_hour=22,
    # The prod dry run on 2026-12-08 gave about 100 a day; this leaves room for daytime and growth.
    daily_cap=1000,
)


# ------------------------------------------------------------------ reading a payload


def _title(value: Any, where: str) -> str:
    return base.line(value, base.MAX_TITLE_CHARS, where)


def _body(value: Any, where: str) -> str:
    return base.line(value, base.MAX_BODY_CHARS, where)


def _days_title(value: Any, where: str) -> str:
    text = _title(value, where)
    if text.count(DAYS) != 1 or text.replace(DAYS, '').count('{') or text.replace(DAYS, '').count('}'):
        raise PayloadError(f'{where}: needs {DAYS} once and no other brace')
    return text


def _route(value: Any, allowed: Sequence[str], where: str) -> str:
    if value not in allowed:
        raise PayloadError(f'{where}: not a page the app opens from this push')
    return str(value)


def _texts(raw: Any, readers: Mapping[str, Callable[[Any, str], str]]) -> Texts:
    """``text``: {language: {every text field of the push}}, read with the field's own reader."""
    if not isinstance(raw, dict) or not 1 <= len(raw) <= base.MAX_LANGUAGES:
        raise PayloadError(f'text: not an object of 1 to {base.MAX_LANGUAGES} languages')
    found = []
    for language in sorted(raw, key=str):
        if not isinstance(language, str) or not base.LANGUAGE.match(language):
            raise PayloadError('text: a language is not a 2 or 3 letter lower-case code')
        spot = f'text.{language}'
        entry = base.fields(raw[language], tuple(readers), spot)
        missing = [name for name in readers if name not in entry]
        if missing:
            raise PayloadError(f'{spot}: no {missing[0]}')
        found.append((language, tuple(read(entry[name], f'{spot}.{name}') for name, read in readers.items())))
    return tuple(found)


def _cap(raw: Mapping[str, Any], default: int, ceiling: int) -> int:
    return base.whole(raw['daily_cap'], 0, ceiling, 'daily_cap') if 'daily_cap' in raw else default


def read_silent_device(payload: Optional[str]) -> SilentDevicePlan:
    """The 24 h silent-device push as ``payload`` describes it. Raises ``PayloadError``."""
    allowed = (
        'title_one_day',
        'title_days',
        'body',
        'route',
        'send_hour_local',
        'daily_cap',
        'silent_after_hours',
        'silent_until_hours',
        'text',
    )
    raw, built_in = base.payload_object(payload, allowed), BUILT_IN_SILENT_DEVICE
    after = (
        base.whole(raw['silent_after_hours'], MIN_SILENT_HOURS, MAX_SILENT_HOURS, 'silent_after_hours')
        if 'silent_after_hours' in raw
        else built_in.silent_after_hours
    )
    # Wide enough that an account missed at one send hour is still inside it at the next, and no
    # wider than the 7-day gap, or one silence could earn two pushes.
    until_low, until_high = after + 24, after + SILENT_GAP_HOURS
    if 'silent_until_hours' in raw:
        until = base.whole(raw['silent_until_hours'], until_low, until_high, 'silent_until_hours')
    elif until_low <= built_in.silent_until_hours <= until_high:
        until = built_in.silent_until_hours
    else:
        raise PayloadError('silent_until_hours: needed with this silent_after_hours')
    readers = {'title_one_day': _title, 'title_days': _days_title, 'body': _body}
    return SilentDevicePlan(
        source=PAYLOAD if raw else BUILT_IN,
        title_one_day=(
            _title(raw['title_one_day'], 'title_one_day') if 'title_one_day' in raw else built_in.title_one_day
        ),
        title_days=_days_title(raw['title_days'], 'title_days') if 'title_days' in raw else built_in.title_days,
        body=_body(raw['body'], 'body') if 'body' in raw else built_in.body,
        route=_route(raw['route'], sorted(base.ALLOWED_ROUTES), 'route') if 'route' in raw else built_in.route,
        send_hour_local=(
            base.whole(raw['send_hour_local'], base.EARLIEST_SEND_HOUR, base.LATEST_SEND_HOUR - 1, 'send_hour_local')
            if 'send_hour_local' in raw
            else built_in.send_hour_local
        ),
        daily_cap=_cap(raw, built_in.daily_cap, MAX_SILENT_DEVICE_CAP),
        silent_after_hours=after,
        silent_until_hours=until,
        texts=_texts(raw['text'], readers) if 'text' in raw else (),
    )


def _read_silence(payload: Optional[str], built_in: SilencePlan) -> SilencePlan:
    raw = base.payload_object(payload, ('title', 'body', 'route', 'daily_cap', 'text'))
    return SilencePlan(
        source=PAYLOAD if raw else BUILT_IN,
        title=_title(raw['title'], 'title') if 'title' in raw else built_in.title,
        body=_body(raw['body'], 'body') if 'body' in raw else built_in.body,
        route=_route(raw['route'], sorted(base.ALLOWED_ROUTES), 'route') if 'route' in raw else built_in.route,
        daily_cap=_cap(raw, built_in.daily_cap, MAX_DAILY_CAP),
        texts=_texts(raw['text'], {'title': _title, 'body': _body}) if 'text' in raw else (),
    )


def read_first_week(payload: Optional[str]) -> SilencePlan:
    """The first-week daily silence push as ``payload`` describes it. Raises ``PayloadError``."""
    return _read_silence(payload, BUILT_IN_FIRST_WEEK)


def read_skip_day(payload: Optional[str]) -> SilencePlan:
    """The skip-day silence push as ``payload`` describes it. Raises ``PayloadError``."""
    return _read_silence(payload, BUILT_IN_SKIP_DAY)


def read_summary_ready(payload: Optional[str]) -> SummaryReadyPlan:
    """The summary-ready push as ``payload`` describes it. Raises ``PayloadError``."""
    raw = base.payload_object(
        payload, ('title', 'body', 'body_from_summary', 'route', 'send_hours_local', 'daily_cap', 'text')
    )
    built_in = BUILT_IN_SUMMARY_READY
    send_from, send_until = built_in.send_from_hour, built_in.send_until_hour
    if 'send_hours_local' in raw:
        hours = raw['send_hours_local']
        if not isinstance(hours, list) or len(hours) != 2:
            raise PayloadError('send_hours_local: not [from hour, until hour]')
        send_from = base.whole(hours[0], base.EARLIEST_SEND_HOUR, base.LATEST_SEND_HOUR - 1, 'send_hours_local[0]')
        send_until = base.whole(hours[1], send_from + 1, base.LATEST_SEND_HOUR, 'send_hours_local[1]')
    from_summary = built_in.body_from_summary
    if 'body_from_summary' in raw:
        if not isinstance(raw['body_from_summary'], bool):
            raise PayloadError('body_from_summary: not true or false')
        from_summary = raw['body_from_summary']
    return SummaryReadyPlan(
        source=PAYLOAD if raw else BUILT_IN,
        title=_title(raw['title'], 'title') if 'title' in raw else built_in.title,
        body=_body(raw['body'], 'body') if 'body' in raw else built_in.body,
        body_from_summary=from_summary,
        route=(
            _route(raw['route'], (CONVERSATION_ROUTE, *sorted(base.ALLOWED_ROUTES)), 'route')
            if 'route' in raw
            else built_in.route
        ),
        send_from_hour=send_from,
        send_until_hour=send_until,
        daily_cap=_cap(raw, built_in.daily_cap, MAX_DAILY_CAP),
        texts=_texts(raw['text'], {'title': _title, 'body': _body}) if 'text' in raw else (),
    )


# ------------------------------------------------------------------ writing one down


def _written_texts(texts: Texts, names: Sequence[str]) -> Dict[str, Dict[str, str]]:
    return {language: dict(zip(names, lines)) for language, lines in texts}


def silent_device_payload(plan: SilentDevicePlan) -> Dict[str, Any]:
    """``plan`` as a payload that reads back to it: every field written out."""
    written: Dict[str, Any] = {
        'title_one_day': plan.title_one_day,
        'title_days': plan.title_days,
        'body': plan.body,
        'route': plan.route,
        'send_hour_local': plan.send_hour_local,
        'daily_cap': plan.daily_cap,
        'silent_after_hours': plan.silent_after_hours,
        'silent_until_hours': plan.silent_until_hours,
    }
    if plan.texts:
        written['text'] = _written_texts(plan.texts, ('title_one_day', 'title_days', 'body'))
    return written


def silence_payload(plan: SilencePlan) -> Dict[str, Any]:
    written: Dict[str, Any] = {
        'title': plan.title,
        'body': plan.body,
        'route': plan.route,
        'daily_cap': plan.daily_cap,
    }
    if plan.texts:
        written['text'] = _written_texts(plan.texts, ('title', 'body'))
    return written


def summary_ready_payload(plan: SummaryReadyPlan) -> Dict[str, Any]:
    written: Dict[str, Any] = {
        'title': plan.title,
        'body': plan.body,
        'body_from_summary': plan.body_from_summary,
        'route': plan.route,
        'send_hours_local': [plan.send_from_hour, plan.send_until_hour],
        'daily_cap': plan.daily_cap,
    }
    if plan.texts:
        written['text'] = _written_texts(plan.texts, ('title', 'body'))
    return written


READERS: Dict[str, Tuple[Callable[[Optional[str]], Any], Callable[[Any], Dict[str, Any]]]] = {
    **base.READERS,
    SILENT_DEVICE_KEY: (read_silent_device, silent_device_payload),
    FIRST_WEEK_KEY: (read_first_week, silence_payload),
    SKIP_DAY_KEY: (read_skip_day, silence_payload),
    SUMMARY_READY_KEY: (read_summary_ready, summary_ready_payload),
}


def fingerprint_of(key: str, plan: Any) -> str:
    """The short name of the values ``plan`` holds, as the flag CLI prints it for rule ``key``."""
    return base.fingerprint(READERS[key][1](plan))


def reading(key: str, payload: Optional[str]) -> Optional[Dict[str, Any]]:
    """How the push or sequence behind rule ``key`` would read ``payload``; None for any other
    rule. Raises ``PayloadError`` for a payload it would refuse."""
    if key not in READERS:
        return None
    read, write = READERS[key]
    plan = read(payload)
    written = write(plan)
    return {'source': plan.source, 'fingerprint': base.fingerprint(written), 'values': written}


def switch(key: str, active: bool, variant: Optional[str]) -> Optional[str]:
    """What a rule written this way does to its push's switch; None for a rule that is no switch."""
    if key not in SWITCH_KEYS:
        return None
    if not active:
        return 'off'
    return 'dry_run' if variant == DRY_RUN_VARIANT else 'as the env var says'

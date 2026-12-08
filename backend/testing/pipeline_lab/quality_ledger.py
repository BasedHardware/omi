"""Evaluate local ledger windows without returning any ledger or artifact text."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Mapping
from zoneinfo import ZoneInfo

import re

from testing.pipeline_lab.quality_metrics import Numbers, contract_card
from testing.pipeline_lab.stack.io import parse_time
from testing.pipeline_lab.store import read_json, safe_segment

_KINDS = ('bystander_capture', 'media_as_conversation', 'attribution_error', 'title_error', 'timestamp_error')
_DEVICE_ALIASES = {
    'omi': 'omi',
    'pendant': 'omi',
    'omi pendant': 'omi',
    'desktop': 'desktop',
    'mac': 'desktop',
    'macos': 'desktop',
    'phone': 'phone',
    'mobile': 'phone',
    'iphone': 'phone',
    'ios': 'phone',
    'android': 'phone',
}


def devices(value: Any) -> set[str]:
    values = [value] if isinstance(value, str) else value or []
    return {_DEVICE_ALIASES.get(str(item).strip().casefold(), '') for item in values}


def _window(day: str, value: Any, tz: ZoneInfo) -> tuple[datetime, datetime]:
    if isinstance(value, Mapping):
        value = (value.get('start'), value.get('end'))
    elif isinstance(value, str):
        value = re.split(r'\s*(?:[–—]|\.\.|\s+-\s+|(?<=\d:\d\d)-(?=\d{1,2}:))\s*', value)
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError('invalid ledger window')

    def instant(raw: Any) -> tuple[datetime, bool]:
        raw = str(raw).strip()
        if re.fullmatch(r'\d{1,2}:\d{2}(?::\d{2})?', raw):
            parts = [int(part) for part in raw.split(':')]
            if parts == [24, 0] or parts == [24, 0, 0]:
                return datetime.combine(date.fromisoformat(day) + timedelta(days=1), time(), tz), True
            return datetime.combine(date.fromisoformat(day), time(*parts), tz), True
        value = datetime.fromisoformat(raw)
        return (value if value.tzinfo is not None else value.replace(tzinfo=tz)), False

    start, local_start = instant(value[0])
    end, local_end = instant(value[1])
    if end < start and local_start and local_end:
        end += timedelta(days=1)
    if end <= start:
        raise ValueError('invalid ledger window order')
    return start, end


def evaluate(run_dir: Path, rows: list[dict[str, Any]], ledger: list[dict[str, Any]]) -> Numbers:
    meta = read_json(run_dir / 'quality_inputs.json') or {}
    day_artifact = read_json(run_dir / 'day.json') or {}
    record = read_json(run_dir / 'run.json') or {}
    day_id = record.get('day_id')
    corpus = {}
    if day_id and run_dir.parent.name == 'runs':
        corpus = read_json(run_dir.parents[1] / 'corpus' / safe_segment(day_id) / 'day.json') or {}
    day = meta.get('day') or corpus.get('date') or (day_artifact.get('daily_summary') or {}).get('date') or day_id
    if not day:
        raise ValueError('run has no day metadata for ledger scoring')
    tz = ZoneInfo(meta.get('timezone') or corpus.get('timezone') or 'UTC')
    day_start = datetime.combine(date.fromisoformat(day), time(), tz)
    day_end = day_start + timedelta(days=1)
    cards = [(contract_card(row), devices(row.get('sources') or row.get('source'))) for row in rows]
    out: Numbers = {'ledger_assertions': 0, 'ledger_passed': 0, 'ledger_unscored': 0}
    for kind in _KINDS:
        for field in ('windows', 'passed', 'flags'):
            out[f'ledger_{kind}_{field}'] = 0
    for entry in ledger:
        if entry.get('day') != day:
            continue
        kind = entry.get('kind')
        requested = devices(entry.get('devices'))
        if kind not in _KINDS or '' in requested:
            out['ledger_unscored'] += 1
            continue
        start, end = _window(day, entry.get('window'), tz)
        candidates = []
        unknown_device = False
        for card, sources in cards:
            # A reversed finish can still be matched by its start and flagged as anomalous.
            # A missing start can still be matched by its finish so timestamp_error flags it.
            in_window = (
                card.start is not None
                and card.start < end
                and (card.start >= start or (card.end is not None and card.end > start))
            ) or (card.start is None and card.end is not None and start < card.end <= end)
            if in_window:
                unknown_device |= bool(requested and not (sources - {''}))
                if not requested or requested & sources:
                    candidates.append(card)
        if unknown_device:
            out['ledger_unscored'] += 1
            continue
        if kind in ('bystander_capture', 'media_as_conversation'):
            flags = sum(int(card.shown) + card.memories + card.actions for card in candidates)
        elif kind == 'attribution_error':
            flags = sum(card.owner_words > 0 for card in candidates)
        elif kind == 'title_error':
            flags = sum(card.shown and card.generic for card in candidates)
        else:
            flags = sum(
                card.duration is None
                or card.start is None
                or card.end is None
                or card.start < day_start
                or card.end > day_end
                for card in candidates
            )
        passed = int(flags == 0)
        out[f'ledger_{kind}_windows'] += 1
        out[f'ledger_{kind}_passed'] += passed
        out[f'ledger_{kind}_flags'] += flags
        out['ledger_assertions'] += 1
        out['ledger_passed'] += passed
    out['ledger_pass_rate'] = out['ledger_passed'] / out['ledger_assertions'] if out['ledger_assertions'] else 0
    return out

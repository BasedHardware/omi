"""Which side wins, field by field, for a task that lives in Omi and in a to-do app.

Pure: no provider call and no database. ``utils/task_app_sync.py`` applies the result.
"""

from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Mapping, Optional
from zoneinfo import ZoneInfo

from config.task_app_sync import task_app_sync_enabled
from utils.task_app_feeds import TASK_APPS, Row, parse_time, utc_text

FIELDS = ('title', 'due', 'done')


def omi_values(row: Mapping[str, Any]) -> dict[str, Any]:
    due_at, due = row.get('due_at'), row.get('due') or {}
    if isinstance(due_at, datetime):
        when: Optional[str] = utc_text(due_at)
    else:
        when = due.get('date') if due.get('kind') == 'date' else None
    return {'title': row.get('description') or '', 'due': when, 'done': bool(row.get('completed'))}


def local_date(value: str, zone: ZoneInfo) -> str:
    return value if len(value) == 10 else parse_time(value).astimezone(zone).date().isoformat()


def _same(name: str, ours: Any, theirs: Any, zone: ZoneInfo) -> bool:
    if name == 'title':
        return str(ours).strip() == str(theirs).strip()
    if name == 'due' and ours and theirs:
        if len(ours) == 10 or len(theirs) == 10:
            return local_date(ours, zone) == local_date(theirs, zone)
        # Neither app keeps seconds.
        return ours[:16] == theirs[:16]
    return ours == theirs


@dataclass(frozen=True)
class Decision:
    take: frozenset[str]
    send: frozenset[str]


def decide(row: Mapping[str, Any], app: Mapping[str, Any], zone: ZoneInfo) -> Decision:
    """Which fields Omi takes from the outside app and which it writes there."""
    omi = omi_values(row)
    before: Mapping[str, Any] = row.get('external_app_state') or {}
    agreed: Mapping[str, Any] = row.get('external_omi_state') or {}
    take: set[str] = set()
    send: set[str] = set()
    for name in FIELDS:
        if _same(name, omi[name], app.get(name), zone) or (name == 'title' and not str(app.get('title')).strip()):
            continue
        if name in agreed.get('take', ()):
            take.add(name)
        elif name not in agreed:
            # First comparison: the outside value counts, but a tick or a date only Omi has is not undone.
            only_in_omi = (name == 'done' and omi['done']) or (name == 'due' and app.get('due') is None)
            (send if only_in_omi else take).add(name)
        elif app.get(name) != before.get(name):
            take.add(name)
        elif omi[name] != agreed[name]:
            send.add(name)
    if 'due' in send and app.get('recurring'):
        # Writing a plain date would end the repeat the person set up there.
        send.discard('due')
        take.add('due')
    return Decision(frozenset(take), frozenset(send))


def _taken_due(row: Mapping[str, Any], value: Optional[str], zone: ZoneInfo) -> dict[str, Any]:
    if value is None:
        return {'due_at': None}
    if len(value) > 10:
        return {'due_at': parse_time(value)}
    due = row.get('due') or {}
    if due.get('kind') == 'date':
        return {'due': {**due, 'date': value}}
    # A date-only app keeps Omi's time of day; without one, the end of that day.
    previous = row.get('due_at')
    clock = previous.astimezone(zone).time() if isinstance(previous, datetime) else None
    day = date.fromisoformat(value)
    local = datetime(day.year, day.month, day.day, 23, 59) if clock is None else datetime.combine(day, clock)
    return {'due_at': local.replace(tzinfo=zone).astimezone(timezone.utc)}


def taken_fields(row: Mapping[str, Any], app: Mapping[str, Any], names: frozenset[str], zone: ZoneInfo) -> Row:
    update: Row = {}
    if 'title' in names:
        update['description'] = str(app['title']).strip()
    if 'due' in names:
        update.update(_taken_due(row, app.get('due'), zone))
    if 'done' in names:
        update['completed'] = app['done']
        update['completed_at'] = datetime.now(timezone.utc) if app['done'] else None
    return update


def link_state(app: Mapping[str, Any], omi: Mapping[str, Any]) -> dict[str, Any]:
    return {'external_app_state': dict(app), 'external_omi_state': dict(omi)}


def created_link(app_key: str, result: Mapping[str, Any], row: Mapping[str, Any]) -> dict[str, Any]:
    """What to store with a task Omi just created outside: both sides agree on these values."""
    if app_key not in TASK_APPS or not task_app_sync_enabled():
        return {}
    task = TASK_APPS[app_key].parse(result.get('task') or {}, ZoneInfo('UTC'), result.get('list_id'))
    if task is None or task.deleted:
        return {}
    return {'external_list_id': task.list_id, **link_state(task.state(), {**omi_values(row), 'done': False})}

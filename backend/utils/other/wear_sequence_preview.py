"""An operator's look at a wear sequence or retention push before its rule is written: counts only.

``scripts/omi_flags.py set KEY --payload ... --dry-run`` prints this as ``next_pass``: where the
people in the sequence stand now, and which step or lesson each group gets next under the rule as
it reads today and as the proposed payload would make it read. For a single-message push
(utils/other/retention_push_config.py) it is the values that would change and the room left under
today's cap. Nothing here writes, and nothing names an account.
"""

from __future__ import annotations

import os
import importlib
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

import utils.other.retention_push_config as push_config
import utils.other.wear_sequence_config as config
from database.firestore_retry import within

DAY_SECONDS = 86400
# The reactivation pass looks at a next step from two hours before its full wait (GAP_SLACK there).
_SLACK_SECONDS = 2 * 3600
# Above every owner there is.
MAX_OWNERS = 500000
_NOTHING = 'nothing'
# Where each single-message push counts the pushes it took in a UTC day.
_PUSH_CLAIMS = {
    push_config.SILENT_DEVICE_KEY: 'database.silent_device_push_claims',
    push_config.FIRST_WEEK_KEY: 'database.first_week_silence_push_claims',
    push_config.SKIP_DAY_KEY: 'database.skip_day_silence_push_claims',
    push_config.SUMMARY_READY_KEY: 'database.summary_ready_push_claims',
}


def _read(read: Any, payload: Optional[str]) -> Any:
    """The plan a live pass runs on: a payload it refuses leaves the built-in values."""
    try:
        return read(payload)
    except config.PayloadError:
        return read(None)


def reactivation_counts(
    now_plan: config.ReactivationPlan, proposed: config.ReactivationPlan, owners: Iterable[Any], now_epoch: int
) -> Dict[str, Any]:
    """Owners waiting in the sequence, by steps taken and the step each gets next under both plans.
    ``owners``: database.wear_reactivation_state.Owner rows."""
    groups: Counter[Tuple[int, str, str]] = Counter()
    due: Counter[Tuple[int, str, str]] = Counter()
    held: Counter[Tuple[int, str, str]] = Counter()
    total = 0
    for owner in owners:
        total += 1
        place = config.place(owner.had, owner.round, owner.step)
        before, after = now_plan.pick(*place), proposed.pick(*place)
        group = (
            min(owner.step, len(proposed.steps) + 1),
            before.message.id if before is not None else _NOTHING,
            after.message.id if after is not None else _NOTHING,
        )
        groups[group] += 1
        looked_at = owner.next_at if owner.next_at is not None else now_epoch
        if looked_at <= now_epoch + DAY_SECONDS:
            due[group] += 1
        if after is not None and owner.step > 0 and owner.last_step_at is not None:
            # A longer wait holds an owner already waiting; a shorter one starts with the next step taken.
            if looked_at < owner.last_step_at + proposed.wait_hours(after) * 3600 - _SLACK_SECONDS:
                held[group] += 1
        elif owner.step == 0 and owner.lapse is not None:
            if looked_at < owner.lapse + proposed.entry_silent_hours * 3600:
                held[group] += 1
    rows: List[Dict[str, Any]] = [
        {
            'steps_taken': steps,
            'next_step_now': before,
            'next_step_proposed': after,
            'owners': count,
            'looked_at_within_24h': due[(steps, before, after)],
            'held_longer_by_proposed': held[(steps, before, after)],
        }
        for (steps, before, after), count in sorted(groups.items())
    ]
    return {
        'owners_waiting': total,
        'owners_whose_next_step_changes': sum(
            row['owners'] for row in rows if row['next_step_now'] != row['next_step_proposed']
        ),
        'groups': rows,
    }


def lesson_counts(
    now_plan: config.LessonPlan, proposed: config.LessonPlan, members: Mapping[str, Any], now_epoch: int
) -> Dict[str, Any]:
    """Trials on the roster (both arms: the control tenth gets no lesson), by trial day and the
    lesson each gets next under both plans. The roster carries no time zone, so a day is 24 hours
    from the trial's start; a member is taken to have had the lesson of each earlier day."""
    groups: Counter[Tuple[int, str, str]] = Counter()
    total = 0
    for interval in members.values():
        if not isinstance(interval, (list, tuple)) or len(interval) != 2:
            continue
        start, end = interval
        if not 0 < start <= now_epoch < end:
            continue
        total += 1
        day = (now_epoch - start) // DAY_SECONDS + 1
        had: set[str] = set()
        for earlier in range(1, day):
            if earlier > now_plan.window_days:
                break
            sent = now_plan.pick(earlier, had)
            if sent is not None:
                had.add(sent.id)
        before = now_plan.pick(day, had) if day <= now_plan.window_days else None
        after = proposed.pick(day, had) if day <= proposed.window_days else None
        groups[(int(day), before.id if before else _NOTHING, after.id if after else _NOTHING)] += 1
    rows = [
        {'trial_day': day, 'lesson_now': before, 'lesson_proposed': after, 'trials': count}
        for (day, before, after), count in sorted(groups.items())
    ]
    return {
        'trials_on_roster': total,
        'trials_whose_next_lesson_changes': sum(
            count for (_day, before, after), count in groups.items() if before != after
        ),
        'send_hour_local': {'now': now_plan.send_hour_local, 'proposed': proposed.send_hour_local},
        'groups': rows,
    }


def push_changes(
    key: str, current_payload: Optional[str], proposed_payload: Optional[str], taken_today: Optional[int]
) -> Dict[str, Any]:
    """What the next pass of a single-message push would do differently under ``proposed_payload``:
    each value that changes, and the room under the day's cap now and then."""
    read, write = push_config.READERS[key]
    now_plan, proposed = _read(read, current_payload), read(proposed_payload)
    before, after = write(now_plan), write(proposed)
    changes = {
        name: {'now': before.get(name), 'proposed': after.get(name)}
        for name in sorted(set(before) | set(after))
        if before.get(name) != after.get(name)
    }
    found: Dict[str, Any] = {'changes': changes, 'same_push_as_now': not changes}
    if taken_today is not None:
        found['taken_today_utc'] = taken_today
        found['room_now'] = max(0, now_plan.daily_cap - taken_today)
        found['room_proposed'] = max(0, proposed.daily_cap - taken_today)
    return found


def _taken_today(key: str, now_epoch: int) -> Optional[int]:
    if not os.getenv('REDIS_DB_HOST'):
        return None
    try:
        # Imported here: the module opens the Redis client it is configured for.
        claims = importlib.import_module(_PUSH_CLAIMS[key])
        return int(claims.daily_count(datetime.fromtimestamp(now_epoch, tz=timezone.utc).strftime('%Y-%m-%d')))
    except Exception:
        return None


def next_pass(
    key: str, current_payload: Optional[str], proposed_payload: Optional[str], flags_client: Any, now_epoch: int
) -> Optional[Dict[str, Any]]:
    """Counts for the sequence behind rule ``key``; None for any other rule. ``proposed_payload``
    must already read (the caller refuses one that does not)."""
    if key == 'wear-trial-morning-v1':
        now_plan, proposed = _read(config.read_lessons, current_payload), config.read_lessons(proposed_payload)
        try:
            row = flags_client.collection('wear_experiments').document(key).get(**within(10)).to_dict() or {}
        except Exception as error:
            return {'unavailable': f'the trial roster could not be read ({type(error).__name__})'}
        members = row.get('members')
        return lesson_counts(now_plan, proposed, members if isinstance(members, dict) else {}, now_epoch)
    if key == 'wear-reactivation-v1':
        now_plan = _read(config.read_reactivation, current_payload)
        proposed = config.read_reactivation(proposed_payload)
        if not os.getenv('REDIS_DB_HOST'):
            return {'unavailable': 'set REDIS_DB_HOST, REDIS_DB_PORT and REDIS_DB_PASSWORD to count owners by step'}
        try:
            # Imported here: the module opens the Redis client it is configured for.
            import database.wear_reactivation_state as state

            owners = state.everyone_waiting(MAX_OWNERS)
        except Exception as error:
            return {'unavailable': f'the sequence state could not be read ({type(error).__name__})'}
        return reactivation_counts(now_plan, proposed, owners, now_epoch)
    if key in _PUSH_CLAIMS:
        return push_changes(key, current_payload, proposed_payload, _taken_today(key, now_epoch))
    return None

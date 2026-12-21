"""An operator's look at a wear sequence before its rule is written: counts only.

``scripts/omi_flags.py set KEY --payload ... --dry-run`` prints this as ``next_pass``: where the
people in the sequence stand now, and which step or lesson each group gets next under the rule as
it reads today and as the proposed payload would make it read. Nothing here writes, and nothing
names an account.
"""

from __future__ import annotations

import os
from collections import Counter
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

import utils.other.wear_sequence_config as config

DAY_SECONDS = 86400
# The reactivation pass looks at a next step from two hours before its full wait (GAP_SLACK there).
_SLACK_SECONDS = 2 * 3600
# Above every owner there is.
MAX_OWNERS = 500000
_NOTHING = 'nothing'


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
            row['trials'] for row in rows if row['lesson_now'] != row['lesson_proposed']
        ),
        'send_hour_local': {'now': now_plan.send_hour_local, 'proposed': proposed.send_hour_local},
        'groups': rows,
    }


def next_pass(
    key: str, current_payload: Optional[str], proposed_payload: Optional[str], flags_client: Any, now_epoch: int
) -> Optional[Dict[str, Any]]:
    """Counts for the sequence behind rule ``key``; None for any other rule. ``proposed_payload``
    must already read (the caller refuses one that does not)."""
    if key == 'wear-trial-morning-v1':
        now_plan, proposed = _read(config.read_lessons, current_payload), config.read_lessons(proposed_payload)
        try:
            row = flags_client.collection('wear_experiments').document(key).get(timeout=10).to_dict() or {}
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
    return None

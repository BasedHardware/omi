"""Bounding primitives for the daily-summary notifications job (#12530).

The daily-summary cron is a time-limited Cloud Run Job. Two
unbounded quantities used to make it unsurvivable:

1. **Per-user input.** ``generate_comprehensive_daily_summary`` renders *every*
   conversation of the user's day into one prompt. A heavy day overflowed the
   model context window (observed ~290k tokens against a 272k limit), which
   raised a provider 400 every single day for the same account.
2. **Job scope.** Every execution restarted the hour groups from the beginning,
   so whoever sat past the deadline was never reached — a silent, permanent
   tail loss rather than a visible failure.

This module holds the two bounds, kept out of ``utils/other/notifications.py``
so they are unit-testable without importing the job's dependency graph:

* ``select_conversations_within_budget`` — most-recent-first selection under a
  rendered-character budget.
* ``read_job_cursor`` / ``write_job_cursor`` / ``clear_job_cursor`` — a
  fail-soft Redis checkpoint so the next execution resumes at the unfinished
  tail instead of re-walking the head.

Every Redis helper here is *synchronous* and must be called through
``run_blocking(db_executor, ...)`` from async code.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, TypeVar, cast

import pytz

logger = logging.getLogger(__name__)

# One stable key across hour rollovers. Every rewrite renews the Redis TTL,
# so each queued cohort also ages out against its immutable admission instant.
# Default 2 h. A large cohort (03:00Z hour-22 America/New_York, ~25k) outlasts that and its later
# uids get no recap, so ops raise it with DAILY_SUMMARY_COHORT_MAX_AGE_SECONDS; unset restores 2 h.
JOB_CURSOR_TTL_SECONDS = int(os.getenv('DAILY_SUMMARY_COHORT_MAX_AGE_SECONDS') or 60 * 60 * 2)
JOB_CURSOR_KEY = 'daily_summary_job_cursor'

# Fallback bound when the deployed budget is missing or nonpositive. ~360k chars
# is roughly 90k tokens, comfortably inside the 272k-token model limit.
DEFAULT_MAX_HISTORY_CHARS = 360_000

# Version of the time zone rules that the job groups local hours with, saved in the checkpoint.
ZONE_RULES = str(pytz.OLSON_VERSION)  # type: ignore[reportAttributeAccessIssue]  # missing from the stubs
# A checkpoint without a version was written under 2024a. These zones get another local hour from
# 2026f at some time up to the end of 2027 (compared file by file). A later change of rules has no
# such list and looks at every zone.
ZONES_MOVED_SINCE_2024A = frozenset('''
    Africa/Casablanca Africa/El_Aaiun America/Asuncion America/Edmonton America/Havana America/Inuvik
    America/Rainy_River America/Vancouver America/Winnipeg America/Yellowknife Canada/Central
    Canada/Mountain Canada/Pacific Cuba Europe/Chisinau Europe/Tiraspol
    '''.split())

_CURSOR_HOUR = 'hour'
_CURSOR_UID = 'uid'

T = TypeVar('T')


class BoundedConversations(NamedTuple):
    """Result of applying the per-user input bound."""

    conversations: List[Any]
    dropped: int
    rendered_chars: int

    @property
    def truncated(self) -> bool:
        return self.dropped > 0


class DeferredTokens(NamedTuple):
    """Legacy token already read with the owner; only device tokens remain unread."""

    legacy_token: Optional[str]


def _sort_key(conversation: Any) -> datetime:
    """Recency key that tolerates naive datetimes and missing fields."""
    value = getattr(conversation, 'started_at', None) or getattr(conversation, 'created_at', None)
    if not isinstance(value, datetime):
        return datetime.min.replace(tzinfo=timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _default_render(conversation: Any) -> str:
    # Imported lazily: this module is loaded by unit tests that do not want the
    # conversation model graph, and the renderer is only needed for measurement.
    from utils.conversations.render import conversations_to_string

    return conversations_to_string([conversation])


def select_conversations_within_budget(
    conversations: Sequence[Any],
    max_chars: int,
    render: Optional[Callable[[Any], str]] = None,
) -> BoundedConversations:
    """Keep the most recent conversations that fit inside ``max_chars``.

    The summary prompt is built from the *whole* day, so a user with an
    exceptional day could exceed the model's context window and get a provider
    400 forever. Selection is most-recent-first (the part of the day a recap is
    actually about), and the kept conversations are returned in their original
    chronological order so the prompt's ``Conversation #N`` numbering and the
    generator's id map stay consistent.

    The first conversation is always kept: a single oversized conversation must
    still produce a summary attempt rather than an empty prompt.
    """
    if not conversations:
        return BoundedConversations([], 0, 0)
    if max_chars <= 0:
        # A nonpositive budget used to return the whole day, i.e. it removed the
        # only bound protecting the prompt from the context overflow this module
        # exists for. Misconfiguration falls back to the bound, never past it.
        logger.warning('daily_summary_budget_invalid_max_chars value=%s', max_chars)
        max_chars = DEFAULT_MAX_HISTORY_CHARS

    render_one = render or _default_render
    original_order = {id(c): i for i, c in enumerate(conversations)}
    by_recency = sorted(conversations, key=_sort_key, reverse=True)

    kept: List[Any] = []
    used = 0
    dropped = 0
    for conversation in by_recency:
        try:
            size = len(render_one(conversation))
        except Exception as e:  # a single unrenderable conversation must not sink the recap
            # Counting it as zero and keeping it only moved the failure into the
            # summary render, where it costs the whole recap instead of one
            # conversation. Drop it and report it as dropped.
            logger.warning('daily_summary_budget_render_failed error=%s', e)
            dropped += 1
            continue
        if kept and used + size > max_chars:
            dropped += 1
            continue
        kept.append(conversation)
        used += size

    if not kept:
        # Every render failed, so the fault is in the renderer, not in any one
        # conversation. Dropping the whole day would turn that into a silently
        # missing recap; hand the material over and let the generator fail
        # loudly on its own instead.
        logger.warning('daily_summary_budget_all_renders_failed count=%d', len(conversations))
        return BoundedConversations(list(conversations), 0, 0)
    kept.sort(key=lambda c: original_order[id(c)])
    return BoundedConversations(kept, dropped, used)


def job_cursor_key() -> str:
    """Checkpoint key for the daily-summary job. Stable across hour rollovers."""
    return JOB_CURSOR_KEY


def make_cursor(
    target_hour: Optional[int], uid: Optional[str], cohort_utc: Optional[datetime] = None
) -> Dict[str, Any]:
    cursor: Dict[str, Any] = {_CURSOR_HOUR: target_hour, _CURSOR_UID: uid}
    if cohort_utc is not None:
        cursor['cohort_utc'] = cohort_utc.astimezone(timezone.utc).isoformat()
    return cursor


def cursor_cohort_utc(cursor: Optional[Dict[str, Any]]) -> Optional[datetime]:
    """Old checkpoints have no instant; malformed or naive timestamps are ignored."""
    return _parse_instant((cursor or {}).get('cohort_utc'))


def _parse_instant(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None


def cursor_retry_only(cursor: Optional[Dict[str, Any]]) -> bool:
    """True when the saved cohort was fully walked and only failed recipients remain."""
    return bool((cursor or {}).get('retry_only') is True)


def cursor_hour(cursor: Optional[Dict[str, Any]]) -> Optional[int]:
    if not cursor:
        return None
    value = cursor.get(_CURSOR_HOUR)
    return value if isinstance(value, int) else None


def cursor_uid(cursor: Optional[Dict[str, Any]]) -> Optional[str]:
    if not cursor:
        return None
    value = cursor.get(_CURSOR_UID)
    return value if isinstance(value, str) and value else None


def rotate_to(items: Sequence[T], start: Optional[T]) -> List[T]:
    """Only legacy checkpoints need a full rotated pass to cover unknown gaps."""
    ordered = list(items)
    if start is None:
        return ordered
    try:
        index = ordered.index(start)
    except ValueError:
        return ordered
    return ordered[index:] + ordered[:index]


@dataclass
class RecipientPartition:
    """One indexed query. Only the forward frontier and undelivered work survive a restart."""

    hour: int
    zones: List[str]
    uid: str = ''
    retry_recipients: Dict[str, bool] = field(default_factory=dict)
    retry_only: bool = False

    def select(self, rows: List[tuple], legacy: dict) -> tuple[List[tuple], List[tuple]]:
        # Old cursors rotated a complete walk, so their prefix is not known to be
        # finished. Preserve that order once, with a stable lower bound even if the
        # saved user leaves. New cohorts always sort from the beginning.
        pivot = (cursor_uid(legacy) or '') if self.hour == cursor_hour(legacy) else ''

        def order(uid: str) -> tuple:
            return uid < pivot, uid

        pending, retries = [], []
        for row in rows:
            uid = str(row[0])
            if uid in legacy.get('retry_recipients', {}):
                self.retry_recipients[uid] = legacy['retry_recipients'].pop(uid)
            if uid in self.retry_recipients:
                retries.append(row)
            elif not self.retry_only and (not self.uid or order(uid) >= order(self.uid)):
                pending.append(row)
        # Recipients who opted out or moved out of the partition are no longer due.
        self.retry_recipients = {str(row[0]): self.retry_recipients[str(row[0])] for row in retries}
        return sorted(pending, key=lambda row: order(str(row[0]))), sorted(retries, key=lambda row: str(row[0]))


@dataclass
class DueCohort:
    at: datetime
    parts: List[RecipientPartition]
    legacy: dict = field(default_factory=dict)
    resumed: bool = False


def _quarter(at: datetime) -> datetime:
    return at.replace(minute=at.minute // 15 * 15, second=0, microsecond=0)


def _partitions(hour: int, zones: List[str], retry_only: bool = False) -> List[RecipientPartition]:
    return [RecipientPartition(hour, zones[i : i + 30], retry_only=retry_only) for i in range(0, len(zones), 30)]


def _hours_moved_by_new_rules(
    cursor: dict, groups: Dict[int, List[str]], queue: List[DueCohort]
) -> List[RecipientPartition]:
    """The local hours, by the new rules, of the last tick that ran under other rules.

    That tick saw these zones in another hour, and the walk below compares it with the next tick by
    the new rules only, so without this an hour the clocks jumped over is never admitted. It is the
    last tick's hour and not this tick's: 21:45 can be followed by 23:00, and 22 was then the hour
    skipped. A zone that moved back repeats an hour already sent; the per-day recap lock and the
    by-date guard decline it, as they do after a crash replay.
    """
    if cursor.get('zone_rules') == ZONE_RULES:
        return []
    queued = {(part.hour, zone) for cohort in queue for part in cohort.parts for zone in part.zones}
    parts = []
    for hour in sorted(groups):
        zones = [
            zone
            for zone in groups[hour]
            if ('zone_rules' in cursor or zone in ZONES_MOVED_SINCE_2024A) and (hour, zone) not in queued
        ]
        parts.extend(_partitions(hour, zones))
    logger.info('daily_summary_zone_rules_changed from=%s to=%s', cursor.get('zone_rules'), ZONE_RULES)
    return parts


def _hours_jumped_over(prior: Dict[int, List[str]], groups: Dict[int, List[str]]) -> Dict[int, List[str]]:
    """Zones by the local hour their clocks skipped in this quarter (01:59 to 03:00 skips 2): its owners are due now."""
    hour_before = {zone: hour for hour, zones in prior.items() for zone in zones}
    jumped: Dict[int, List[str]] = {}
    for hour, zones in groups.items():
        for zone in zones:
            if (hour - hour_before.get(zone, hour)) % 24 == 2:
                jumped.setdefault((hour - 1) % 24, []).append(zone)
    return jumped


def admit_cohorts(
    now: datetime, cursor: Optional[dict], grouped_hours: Callable[[datetime], Dict[int, List[str]]]
) -> tuple[List[DueCohort], float]:
    """Rebuild the ordered queue, then admit every local-hour change through this tick."""
    cursor = cursor or {}
    age_limit = timedelta(seconds=JOB_CURSOR_TTL_SECONDS)
    saved = cursor.get('cohorts', [])
    previous = _parse_instant(cursor.get('admitted_utc'))
    legacy_at = cursor_cohort_utc(cursor)
    oldest = legacy_at or now
    queue = []
    for entry in saved:
        at = cursor_cohort_utc(entry)
        if at is None:
            raise ValueError('missing daily summary cohort instant')
        oldest = min(oldest, at)
        if now - at > age_limit:
            logger.error(
                'daily_summary_cursor_abandoned_stale cohort_utc=%s age_seconds=%s', at, (now - at).total_seconds()
            )
            continue
        queue.append(
            DueCohort(at, [RecipientPartition(**p) for p in entry['parts']], entry.get('legacy', {}), resumed=True)
        )

    legacy = cursor if 'cohorts' not in cursor else {}
    if legacy_at and now - legacy_at > age_limit:
        logger.error(
            'daily_summary_cursor_abandoned_stale cohort_utc=%s age_seconds=%s',
            legacy_at,
            (now - legacy_at).total_seconds(),
        )
        legacy, legacy_at = {}, None
    if previous and (previous > now or now - previous > age_limit):
        previous = None
    # A cold start covers the whole current local hour. Advancing by UTC
    # quarters afterwards also catches skipped ticks in fractional zones.
    step = timedelta(minutes=15)
    at = _quarter(previous) + step if previous else legacy_at or now
    prior = grouped_hours(previous) if previous else {}
    if previous:
        moved = _hours_moved_by_new_rules(cursor, prior, queue)
        if moved:
            queue.append(DueCohort(previous, moved))
    while _quarter(at) <= _quarter(now):
        groups = grouped_hours(at)
        jumped = _hours_jumped_over(prior, groups)
        parts = []
        for hour in rotate_to(sorted({*groups, *jumped}), cursor_hour(legacy)):
            unchanged = set(prior.get(hour, []))
            zones = [zone for zone in groups.get(hour, []) if zone not in unchanged] + jumped.get(hour, [])
            parts.extend(_partitions(hour, zones, retry_only=cursor_retry_only(legacy)))
        if parts:
            queue.append(DueCohort(at, parts, legacy, resumed=bool(legacy)))
        prior, legacy = groups, {}
        at = _quarter(at) + step
    return queue, (now - oldest).total_seconds()


def schedule_cursor(now: datetime, queue: List[DueCohort]) -> dict:
    """One SET commits both admission and progress. Never store selected rows or tokens."""
    return {
        'version': 2,
        'admitted_utc': now.isoformat(),
        'zone_rules': ZONE_RULES,
        'cohorts': [
            {'cohort_utc': c.at.isoformat(), 'parts': [vars(part) for part in c.parts], 'legacy': c.legacy}
            for c in queue
            if c.parts
        ],
    }


def _redis_client() -> Any:
    from database.redis_db import r

    return r


def read_job_cursor(key: str, *, raise_on_error: bool = False) -> Optional[Dict[str, Any]]:
    """Writers must distinguish an unreadable checkpoint from a missing one."""
    try:
        raw = _redis_client().get(key)
    except Exception as e:
        logger.warning('daily_summary_cursor_read_failed key=%s error=%s', key, e)
        if raise_on_error:
            raise
        return None
    if not raw:
        return None
    try:
        loaded: object = json.loads(raw)
    except Exception:
        return None
    return cast(Dict[str, Any], loaded) if isinstance(loaded, dict) else None


def write_job_cursor(key: str, cursor: Dict[str, Any], ttl: int = JOB_CURSOR_TTL_SECONDS) -> None:
    """Best effort. An outage can lose retry state or cause a re-walk."""
    try:
        _redis_client().set(key, json.dumps(cursor), ex=ttl)
    except Exception as e:
        logger.warning('daily_summary_cursor_write_failed key=%s error=%s', key, e)


def clear_job_cursor(key: str) -> None:
    """Drop the checkpoint after a full pass. Never raises."""
    try:
        _redis_client().delete(key)
    except Exception as e:
        logger.warning('daily_summary_cursor_clear_failed key=%s error=%s', key, e)

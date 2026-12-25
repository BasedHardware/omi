"""Expected enrolment of a server-assigned experiment (``utils/flag_experiments.py``).

Reads the accounts whose phone app called the API in the last 7 days (``last_active_at_mobile``,
written at most every 10 minutes per account) and applies the rule's deny list, platform limit,
rollout percentage and audience, with the server's own audience code. A pendant condition costs a
query per account, so it is read for a fixed, uid-hashed sample and scaled. Prints counts only.

An account is enrolled the first time a build that shows the experiment asks, so day one enrols
the eligible accounts active that day and the first week those active in the week. ``per_day`` is
the first week divided by seven, the number ``experiment-start`` holds against ``MIN_PER_DAY``.
Not applied: ``min_build`` and how many phones run a build that shows the experiment.
"""

from __future__ import annotations

import hashlib
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any, Callable, Optional

from google.cloud.firestore_v1.base_query import FieldFilter

from database._client import get_firestore_client
from models.pre_pairing_quarantine import utc_datetime
from utils import flag_experiments, omi_flags
from utils.other import first_week_silence_push as first_week

WINDOW_DAYS = 7
# Nik, 2026-12-21: an experiment needs hundreds of people a day, at least 1,000 a week.
MIN_PER_DAY = 150
DEFAULT_SAMPLE = 1500
_WORKERS = 48
_FIELDS = ['last_active_at_mobile', 'last_active_os', 'subscription', 'first_device_paired_at', 'paired_pendants']


def _first_pendant_end(uid: str) -> Optional[datetime]:
    first = first_week.first_pendant_conversation(uid)
    return first.last_activity_at if first is not None else None


def _facts(uid: str, user: dict[str, Any], now: datetime) -> flag_experiments.Facts:
    # The serving readers without the Redis cache: an operator's shell has none.
    return flag_experiments.Facts(uid, user, now, first_pendant_end=_first_pendant_end)


def _sample_order(uid: str) -> str:
    return hashlib.sha256(f'experiment-preview:{uid}'.encode()).hexdigest()


def _interval(hits: int, sampled: int, population: int) -> list[int]:
    """95% Wilson interval of ``hits`` of ``sampled``, scaled to ``population``."""
    if sampled == 0:
        return [0, 0]
    z, share = 1.96, hits / sampled
    centre = share + z * z / (2 * sampled)
    spread = z * math.sqrt(share * (1 - share) / sampled + z * z / (4 * sampled * sampled))
    scale = population / (1 + z * z / sampled)
    return [max(0, round((centre - spread) * scale)), min(population, round((centre + spread) * scale))]


def estimate(
    rule: omi_flags.FlagRule,
    config: flag_experiments.Config,
    *,
    now: datetime,
    sample: int = DEFAULT_SAMPLE,
    firestore_client: Any = None,
    facts_for: Callable[[str, dict[str, Any], datetime], flag_experiments.Facts] = _facts,
) -> dict[str, Any]:
    client = firestore_client if firestore_client is not None else get_firestore_client()
    week_ago, day_ago = now - timedelta(days=WINDOW_DAYS), now - timedelta(days=1)
    active = {'last_24h': 0, 'last_7d': 0}
    admitted: list[tuple[str, dict[str, Any], bool]] = []
    audience = config.audience
    query = client.collection('users').where(filter=FieldFilter('last_active_at_mobile', '>=', week_ago))
    for doc in query.select(_FIELDS).stream():
        user = doc.to_dict() or {}
        seen = utc_datetime(user.get('last_active_at_mobile'))
        today = seen is not None and seen >= day_ago
        active['last_7d'] += 1
        active['last_24h'] += today
        uid = str(doc.id)
        if not rule.active or uid in rule.deny_uids:
            continue
        if rule.platforms and user.get('last_active_os') not in rule.platforms:
            continue
        listed = uid in rule.allow_uids
        if not listed:
            share = rule.rollout_percentage / 100
            if share <= 0 or (share < 1 and omi_flags.rollout_hash(rule.key, uid) >= share):
                continue
            # The plan is on the document; the pendant conditions are read below.
            if audience.plans and flag_experiments.Facts(uid, user, now).plan not in audience.plans:
                continue
        admitted.append((uid, user, today))
    result: dict[str, Any] = {
        'key': rule.key,
        'window_days': WINDOW_DAYS,
        'active_accounts': active,
        'not_applied': ['min_build', 'share of phones on a build that shows the experiment'],
    }
    if rule.platforms:
        result['platform_note'] = (
            'by the platform of each account\'s last request; an account last seen on a computer is left out'
        )
    if not audience.needs_pendant:
        week, first_day = len(admitted), sum(today for _, _, today in admitted)
    else:
        admitted.sort(key=lambda row: _sample_order(row[0]))
        chosen = admitted[: max(sample, 1)]

        def eligible(row: tuple[str, dict[str, Any], bool]) -> bool:
            uid, user, _ = row
            return uid in rule.allow_uids or flag_experiments.admits(audience, facts_for(uid, user, now), now)

        with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
            hits = list(pool.map(eligible, chosen))
        scale = len(admitted) / len(chosen) if chosen else 0.0
        week_hits = sum(hits)
        day_hits = sum(hit for hit, (_, _, today) in zip(hits, chosen) if today)
        week, first_day = round(week_hits * scale), round(day_hits * scale)
        result['sampled'] = {
            'accounts': len(chosen),
            'of': len(admitted),
            'first_week_95': _interval(week_hits, len(chosen), len(admitted)),
        }
    result['expected'] = {'first_day': first_day, 'first_week': week, 'per_day': round(week / WINDOW_DAYS)}
    return result

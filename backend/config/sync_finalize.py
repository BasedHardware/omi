"""Default-on stale-target recovery; explicit off restores strict bridge failures."""

import hashlib
import os
import re
from functools import lru_cache

from config.refactor_switches import default_on as rollout_default_on


def sync_finalize_target_recovery_enabled() -> bool:
    raw = os.getenv('SYNC_FINALIZE_TARGET_RECOVERY_ENABLED', '').strip().lower()
    return rollout_default_on(
        'SYNC_FINALIZE_TARGET_RECOVERY_ENABLED', not raw or raw in {'1', 'true', 'on', 'yes', 'enabled'}
    )


CUSTODY_KEEPS_SOURCE_OWNERS_ENV = 'SYNC_BRIDGE_CUSTODY_KEEPS_SOURCE_OWNERS'
CUSTODY_KEEP_EXCLUDED_OWNERS_ENV = 'SYNC_BRIDGE_CUSTODY_KEEP_EXCLUDED_OWNERS'
_OWNER_TAG = re.compile(r'[0-9a-f]{12}')


def _in_percent_cohort(digest: str, entry: str) -> bool:
    """``pct:<N>`` admits owners whose hash bucket is below N (0-100); anything else admits no one."""
    raw = entry[len('pct:') :].strip()
    if not raw.isascii() or not raw.isdigit():
        return False
    raw = raw.lstrip('0') or '0'
    if len(raw) > 3 or int(raw) > 100:
        return False
    return int(digest[:8], 16) % 100 < int(raw)


# Closed admission labels, most specific first: an owner listed by tag and also in the
# hash bucket or under ``*`` counts as ``fixed_tag``; a bucket owner under ``*`` counts as
# ``percent``. ``other`` is everyone the setting does not admit.
FIXED_TAG, PERCENT, WILDCARD, OTHER = 'fixed_tag', 'percent', 'wildcard', 'other'
ADMISSIONS = (FIXED_TAG, PERCENT, WILDCARD)
COHORTS = (*ADMISSIONS, OTHER)


@lru_cache(maxsize=4)
def _excluded_tags(raw: str) -> frozenset[str] | None:
    """The exclusion list, or None when it cannot be trusted as complete.

    ``count:<N>`` followed by exactly N different owner tags, so a truncated, partly pasted
    or doubled value is refused instead of silently admitting whoever is missing from it.
    """
    head, *tags = (entry.strip().lower() for entry in raw.split(','))
    if head != f'count:{len(set(tags))}' or len(set(tags)) != len(tags) or not all(map(_OWNER_TAG.fullmatch, tags)):
        return None
    return frozenset(tags)


def custody_keep_admission(uid: str) -> str | None:
    """Which entry of the keep-source setting admits ``uid``, or None when none does.

    The same rule as ``sync_bridge_custody_keeps_source``; the label only names the entry.
    The exclusion list wins over every entry, and without a readable one nobody is admitted.
    """
    listed = {tag.strip().lower() for tag in os.getenv(CUSTODY_KEEPS_SOURCE_OWNERS_ENV, '').split(',')}
    listed.discard('')
    if not uid or not listed:
        return None
    digest = hashlib.sha256(str(uid).encode()).hexdigest()
    excluded = _excluded_tags(os.getenv(CUSTODY_KEEP_EXCLUDED_OWNERS_ENV, ''))
    if excluded is None or digest[:12] in excluded:
        return None
    if digest[:12] in listed:
        return FIXED_TAG
    if any(_in_percent_cohort(digest, entry) for entry in listed if entry.startswith('pct:')):
        return PERCENT
    return WILDCARD if '*' in listed else None


def custody_keep_cohort(uid: str) -> str:
    """Closed cohort label for aggregate guard counters; never an identifier."""
    return custody_keep_admission(uid) or OTHER


def sync_bridge_custody_keeps_source(uid: str) -> bool:
    """Owners whose pending live bridge keeps the source when v3 custody refuses the fold.

    Owner tags (sha256(uid)[:12]), ``pct:<N>`` (owners whose ``int(sha256(uid)[:8], 16) % 100``
    is below N) or ``*``, read per call. A malformed ``pct`` entry admits no one. Default empty:
    everyone keeps the re-raise until an owner is admitted, so old stuck receipts move only in
    pilot steps. ``SYNC_BRIDGE_CUSTODY_KEEP_EXCLUDED_OWNERS`` always wins over this setting.
    """
    return custody_keep_admission(uid) is not None

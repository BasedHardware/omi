"""Pure rollout predicates; the application injects membership resolution."""

from __future__ import annotations

import os
from typing import Any, Callable

COLLECTION = 'rollout_cohorts'


class RolloutCohortUnavailable(RuntimeError):
    """Membership is unknown, rather than an authoritative negative grant."""


# Owners returned to legacy v3 intake at any stage (SCA-2918). Unknown membership raises
# RolloutCohortUnavailable at runtime; config.conversations_v3 then admits and records the fallback.
V3_HOLDOUT_COHORT = 'conversations-v3-holdout'
# A failed read is not a "no" either: database.conversations_v3.full_card_rule answers for an unknown member.
V3_FULL_CARDS_COHORT = 'v3-full-cards'
V3_LOCKED_CLOSURE_COHORT = 'v3-locked-closure'
# Owners whose sound the server never turns into text (utils.stt.server_text). Runtime membership only.
NO_SERVER_TEXT_COHORT = 'no-server-text'
# Owners whose uploads are not refused for their age, for sound that waited out such a stop. A failed read raises:
# the refusal is final on the phone. Runtime membership only.
NO_UPLOAD_AGE_LIMIT_COHORT = 'no-upload-age-limit'
PREPAID_TRIAL_OVERLAP_FLAG_KEY = 'prepaid-trial-overlap'

# Literal env reads keep the migration fallbacks visible to the flag registry.
COHORT_ENVS = {
    'conversations-v3': lambda: os.getenv('CONVERSATIONS_V3_UID_ALLOWLIST', ''),
    # Conversations v3 holdout (V3_HOLDOUT_COHORT): runtime membership only, no env fallback.
    'conversations-v3-holdout': lambda: '',
    'v3-recording-rotation': lambda: '',
    # Extended groups on a V3 closure budget overflow. Runtime membership only.
    'v3-budget-groups': lambda: '',
    # The locked-closure allowance, beside CONVERSATIONS_V3_LOCKED_CLOSURE_OWNERS. Runtime membership only.
    V3_LOCKED_CLOSURE_COHORT: lambda: '',
    # A closed card past Firestore's document limit is left as stored. Runtime membership only.
    # Temporary: owner kodjima33, remove by 2027-01-31.
    V3_FULL_CARDS_COHORT: lambda: '',
    # Manual-finish first transcript (SCA-3024): runtime membership only, no env fallback.
    'v3-fast-finish': lambda: '',
    NO_SERVER_TEXT_COHORT: lambda: '',
    NO_UPLOAD_AGE_LIMIT_COHORT: lambda: '',
    'batch-pipeline-shadow': lambda: '',
    # The composition root injects scoped policy env readers with the runtime.
    'batch-pipeline': lambda: '',
    'batch-pipeline-recovery': lambda: '',
    'audio-archive': lambda: '',
    'dream-agent': lambda: os.getenv('DREAM_AGENT_UID_ALLOWLIST', ''),
    'stt-live-demand': lambda: os.getenv('STT_LIVE_DEMAND_UID_ALLOWLIST', ''),
    'sync-lineage-resolve': lambda: os.getenv('SYNC_LINEAGE_RESOLVE_UID_ALLOWLIST', ''),
    'transcription-final-pass': lambda: os.getenv('TRANSCRIPTION_FINAL_PASS_UID_ALLOWLIST', ''),
    'android-play-billing': lambda: '',
    'prepaid-code-redeem': lambda: '',
    PREPAID_TRIAL_OVERLAP_FLAG_KEY: lambda: '',
    'messaging-telegram': lambda: os.getenv('OMI_MESSAGING_CHANNELS_UIDS', ''),
    'messaging-imessage': lambda: os.getenv('OMI_MESSAGING_CHANNELS_UIDS', ''),
}


def rollout_environment() -> str:
    """Existing runtime identity, independent of the shared customer project."""
    stage = os.getenv('OMI_ENV_STAGE', 'local').strip().lower()
    if stage not in {'prod', 'dev', 'local', 'offline'}:
        raise ValueError('invalid rollout environment')
    return stage


# Reserved control-document ids in COLLECTION (contract (f)); never a member uid.
RAMP_DOC_PREFIX = '_ramp'


def valid_uid(uid: object) -> bool:
    if not isinstance(uid, str) or not uid or uid.strip() != uid or '/' in uid or uid.startswith(RAMP_DOC_PREFIX):
        return False
    try:
        return len(uid.encode()) <= 256
    except UnicodeError:
        return False


_membership_resolver: Callable[..., bool] | None = None
_members_resolver: Callable[[str], tuple[str, ...]] | None = None
_load_resolver: Callable[[str], Any] | None = None
_warm_resolver: Callable[[str], Any] | None = None
_percent_resolver: Callable[[str, float], float] | None = None
_legacy_sync_resolver: Callable[[str | None], str] | None = None
_go_intake_resolver: Callable[[], bool] | None = None


def configured() -> bool:
    return _membership_resolver is not None


def configure_resolvers(
    membership, members, load, warm, *, env_readers: dict[str, Callable[[], str]] | None = None
) -> None:
    global _membership_resolver, _members_resolver, _load_resolver, _warm_resolver
    if env_readers is not None:
        COHORT_ENVS.update(env_readers)
    _membership_resolver, _members_resolver = membership, members
    _load_resolver, _warm_resolver = load, warm


def legacy_membership(uid, name, *, legacy_members=None, legacy_all=False) -> bool:
    if legacy_members is None:
        legacy_members = tuple(item.strip() for item in COHORT_ENVS[name]().split(',') if item.strip())
    return legacy_all or uid in legacy_members


def in_rollout_cohort(uid: str, name: str, *, legacy_members=None, legacy_all=False) -> bool:
    if not valid_uid(uid) or name not in COHORT_ENVS:
        return False
    if _membership_resolver is None:
        if name == 'dream-agent':
            raise RolloutCohortUnavailable('dream cohort resolver is unbound')
        if name == V3_HOLDOUT_COHORT:
            # Unknown holdout membership admits as a counted fallback (v3_intake_held_out), never a plain miss.
            raise RolloutCohortUnavailable('conversations v3 holdout cohort resolver is unbound')
        return False
    return _membership_resolver(uid, name, legacy_members=legacy_members, legacy_all=legacy_all)


def rollout_cohort_members(name: str) -> tuple[str, ...]:
    if name not in COHORT_ENVS:
        return ()
    if _members_resolver is None:
        if name == 'dream-agent':
            raise RolloutCohortUnavailable('dream cohort discovery is unbound')
        return ()
    return _members_resolver(name)


def load_rollout_cohorts(uid: str) -> None:
    if valid_uid(uid) and _load_resolver is not None:
        _load_resolver(uid)


async def warm_rollout_cohorts(uid: str) -> None:
    if valid_uid(uid) and _warm_resolver is not None:
        await _warm_resolver(uid)


def configure_runtime_percent(
    percent: Callable[[str, float], float],
    legacy_sync: Callable[[str | None], str],
    go_intake: Callable[[], bool] | None = None,
) -> None:
    """Bind the runtime `_ramp` reader (utils.rollout.runtime_percent); unbound processes keep env values."""
    global _percent_resolver, _legacy_sync_resolver, _go_intake_resolver
    _percent_resolver, _legacy_sync_resolver, _go_intake_resolver = percent, legacy_sync, go_intake


def go_intake_open() -> bool:
    """The operator's Go intake control. Unbound, unreadable or absent means paused."""
    return _go_intake_resolver is not None and _go_intake_resolver() is True


def runtime_percent(name: str, *, env_default: float) -> float:
    """Percent source for config predicates; the bucket functions stay where they are.

    Unbound (tests, tools, images without the runtime) means today's environment value.
    """
    if _percent_resolver is None:
        return env_default
    return _percent_resolver(name, env_default)


def legacy_sync_mode(uid: str | None = None) -> str:
    """'on' | 'draining' | 'dark' (contract (h)); unbound means 'on', today's behaviour."""
    if _legacy_sync_resolver is None:
        return 'on'
    return _legacy_sync_resolver(uid)


# The free-tier policy retired in #22238. Retain its pure token grammar and
# stable bucket here for environment-owned rollouts, without its retired remote
# control plane or any database membership reads.
def parse_cohort(raw: str | None) -> tuple[frozenset[str], int] | None:
    """Parse uid:<uid>,pct:<integer 0..100>; explicit all is the sole wildcard.

    Empty or any malformed token denies the entire configuration.
    """
    if raw is None or not raw.strip():
        return None
    if raw.strip().lower() == 'all':
        return frozenset(), 100
    uids: set[str] = set()
    percent: int | None = None
    for token in raw.split(','):
        kind, sep, value = token.strip().partition(':')
        kind, value = kind.strip().lower(), value.strip()
        if not sep or not value:
            return None
        if kind == 'uid' and valid_uid(value):
            uids.add(value)
        elif kind == 'pct' and value.isascii() and value.isdigit():
            normalized = value.lstrip('0') or '0'
            if percent is not None or len(normalized) > 3 or int(normalized) > 100:
                return None
            percent = int(normalized)
        else:
            return None
    return frozenset(uids), percent or 0


def cohort_bucket(uid: str) -> int:
    """Existing free-tier-cohort salt/bucket; stable across hosts and widening."""
    # Lazy import: policy.batch also imports runtime_percent from this module.
    from config.policy.batch import cohort_bucket as bucket

    return int(bucket(uid, 'free-tier-cohort', formula='modulo'))


def cohort_admits(uid: str, raw: str | None) -> bool:
    if not valid_uid(uid):
        return False
    parsed = parse_cohort(raw)
    return parsed is not None and (uid in parsed[0] or cohort_bucket(uid) < parsed[1])

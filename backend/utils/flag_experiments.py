"""Product experiments the server assigns and a client reads (``POST /v1/experiments/assignments``).

An experiment is an Omi flag store rule (``backend/docs/runbooks/omi-flags.md``) whose payload
carries an ``experiment`` object, so arms, weights, audience, start and each arm's payload change
with one ``omi_flags.py`` write and no app build:

    {"experiment": {
        "arms": {"control": 50, "test": 50},
        "payloads": {"test": {"title": "Wear Omi today"}},
        "audience": {"owner": true, "wore_within_days": 7, "first_connection_within_days": 7,
                     "plans": ["free", "trial", "paying"], "min_build": {"ios": 1800, "android": 1801},
                     "outside_paywall_tests": {"hard_position": "<paid readout end in UTC>"}},
        "start": "2026-12-22T00:00:00Z",
        "overrides": {"<uid>": "test"}
    }}

Every part is optional: ``{"experiment": {}}`` is control/test 50/50 for every account that asks.

Who is assigned. A client names the experiment keys its build can show. For each one whose rule is
active, in this order: the rule's deny list and platform limit refuse; an ``overrides`` entry is
served as is (QA: never stored, no exposure); a stored arm is served; otherwise the account is
assigned when the start time has passed, its build is at least ``min_build``, the rule's rollout
percentage admits it and it is in the audience (the rule's allow list skips those two). A stored
arm is served before the rollout and the audience are read, so ``--rollout 0`` stops enrolment and
keeps every assigned account on its arm; ``--inactive`` serves nobody.

The arm is ``sha256("<key>:<uid>")`` over the arm weights (``utils.experiments.assigned_variant``):
a separate draw per key, so one account is in every experiment at once. It is stored on
``users/{uid}.flag_experiments.<key>`` the first time, so a later change of weights moves only
accounts not assigned yet.

``outside_paywall_tests`` keeps accounts of an onboarding paywall test (``users/{uid}.paywall_tests``,
``utils/onboarding_paywall_tests.py``) out until its paid read: until the time given, an account with
a stored arm in that test is not assigned, nor one that has not finished onboarding, because that
test can still draw it. Both can be assigned after that time.

Exposure. The server records ``$feature_flag_called`` once per account and experiment, at the
first resolve, with the arm, platform and build (the event PostHog experiments read, kept in full
by the keep-list). An arm is served only after PostHog took its exposure: a failed send serves
nothing and the next request sends it again under the same event id.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import cached_property, lru_cache
from typing import Any, Callable, Mapping, Optional, Sequence
from uuid import NAMESPACE_URL, uuid5

import database.flag_experiments as store
import database.notifications as notification_db
import database.skip_day_silence_push_claims as first_pendant_cache
import database.wear_reactivation as pendant_db
import utils.other.first_week_silence_push as first_week
from config.plan_catalog import PAID_PLAN_IDS
from models.pre_pairing_quarantine import utc_datetime
from utils import omi_flags
from utils.experiments import ArmSpec, assigned_variant
from utils.observability.fallback import record_fallback
from utils.product_telemetry import emit_product_event

logger = logging.getLogger(__name__)

CONFIG_FIELD = 'experiment'
EXPOSURE_EVENT = '$feature_flag_called'
DEFAULT_ARMS: tuple[ArmSpec, ...] = (('control', 1.0), ('test', 1.0))
PLANS = ('free', 'trial', 'paying')
# Tests stored under ``users/{uid}.paywall_tests`` (``utils/onboarding_paywall_tests.py`` field names).
PAYWALL_TESTS = ('trial_terms', 'placement', 'hard_position')
# Keys one request may name; a build shows a handful of experiments.
MAX_KEYS = 20
# Newest pendant rows read to tell an owner and their last recording (wear_reactivation reads the same).
_PENDANT_ROWS = 5


class InvalidExperimentConfig(ValueError):
    """The rule's ``experiment`` object cannot be served; nobody is assigned under it."""


@dataclass(frozen=True)
class Audience:
    """Every condition set must hold. The default admits every account that asks."""

    owner: bool = False
    wore_within_days: Optional[int] = None
    first_connection_within_days: Optional[int] = None
    plans: frozenset[str] = frozenset()
    min_build: Mapping[str, int] = field(default_factory=dict)
    # Onboarding paywall test -> the time until which its accounts are left out.
    outside_paywall_tests: Mapping[str, datetime] = field(default_factory=dict)

    @property
    def needs_pendant(self) -> bool:
        return self.owner or self.wore_within_days is not None or self.first_connection_within_days is not None


@dataclass(frozen=True)
class Config:
    arms: tuple[ArmSpec, ...] = DEFAULT_ARMS
    payloads: Mapping[str, str] = field(default_factory=dict)
    audience: Audience = Audience()
    start: Optional[datetime] = None
    overrides: Mapping[str, str] = field(default_factory=dict)

    @property
    def arm_names(self) -> tuple[str, ...]:
        return tuple(name for name, _ in self.arms)


@dataclass(frozen=True)
class Assignment:
    key: str
    arm: str
    payload: Optional[str] = None


def _days(raw: Any, name: str) -> Optional[int]:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise InvalidExperimentConfig(f'audience.{name} must be a whole number of days, 1 or more')
    return raw


def _time(raw: Any, name: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(raw.replace('Z', '+00:00')) if isinstance(raw, str) else None
    except ValueError:
        parsed = None
    if parsed is None or parsed.tzinfo is None:
        raise InvalidExperimentConfig(f'{name} must be an ISO 8601 time with a zone, such as 2026-12-22T00:00:00Z')
    return parsed.astimezone(timezone.utc)


def _audience(raw: Any) -> Audience:
    if raw is None:
        return Audience()
    if not isinstance(raw, dict):
        raise InvalidExperimentConfig('audience must be an object')
    unknown = set(raw) - {
        'owner',
        'wore_within_days',
        'first_connection_within_days',
        'plans',
        'min_build',
        'outside_paywall_tests',
    }
    if unknown:
        # A misspelled condition would silently widen the audience.
        raise InvalidExperimentConfig(f'audience has unknown conditions: {sorted(unknown)}')
    owner = raw.get('owner', False)
    if not isinstance(owner, bool):
        raise InvalidExperimentConfig('audience.owner must be true or false')
    plans = raw.get('plans') or []
    if not isinstance(plans, list) or any(plan not in PLANS for plan in plans):
        raise InvalidExperimentConfig(f'audience.plans must be a list of {", ".join(PLANS)}')
    builds = raw.get('min_build') or {}
    if not isinstance(builds, dict) or any(
        platform not in omi_flags.FLAG_PLATFORMS or isinstance(build, bool) or not isinstance(build, int) or build < 1
        for platform, build in builds.items()
    ):
        raise InvalidExperimentConfig('audience.min_build must map ios or android to a build number')
    tests = raw.get('outside_paywall_tests') or {}
    if not isinstance(tests, dict) or set(tests) - set(PAYWALL_TESTS):
        raise InvalidExperimentConfig(
            f'audience.outside_paywall_tests must map {", ".join(PAYWALL_TESTS)} to the time it is left out until'
        )
    return Audience(
        owner=owner,
        wore_within_days=_days(raw.get('wore_within_days'), 'wore_within_days'),
        first_connection_within_days=_days(raw.get('first_connection_within_days'), 'first_connection_within_days'),
        plans=frozenset(plans),
        min_build=dict(builds),
        outside_paywall_tests={
            test: _time(until, f'audience.outside_paywall_tests.{test}') for test, until in tests.items()
        },
    )


def _arms(raw: Any) -> tuple[ArmSpec, ...]:
    if raw is None:
        return DEFAULT_ARMS
    if not isinstance(raw, dict) or len(raw) < 2:
        raise InvalidExperimentConfig('arms must map at least two arm names to weights')
    arms: list[ArmSpec] = []
    for name, weight in raw.items():
        if not isinstance(name, str) or not name.strip() or name != name.strip():
            raise InvalidExperimentConfig('arm names must be non-empty text')
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not math.isfinite(weight) or weight <= 0:
            raise InvalidExperimentConfig(f'arm {name!r} needs a positive weight')
        arms.append((name, float(weight)))
    return tuple(arms)


def config_from(value: Any) -> Config:
    """The experiment a rule's ``experiment`` object describes; raises InvalidExperimentConfig."""
    if not isinstance(value, dict):
        raise InvalidExperimentConfig('experiment must be an object')
    unknown = set(value) - {'arms', 'payloads', 'audience', 'start', 'overrides'}
    if unknown:
        raise InvalidExperimentConfig(f'experiment has unknown fields: {sorted(unknown)}')
    arms = _arms(value.get('arms'))
    names = {name for name, _ in arms}
    payloads = value.get('payloads') or {}
    if not isinstance(payloads, dict) or set(payloads) - names:
        raise InvalidExperimentConfig('payloads must map arm names to JSON values')
    overrides = value.get('overrides') or {}
    if not isinstance(overrides, dict) or any(arm not in names for arm in overrides.values()):
        raise InvalidExperimentConfig('overrides must map account ids to arm names')
    start = _time(value['start'], 'start') if value.get('start') is not None else None
    return Config(
        arms=arms,
        payloads={arm: json.dumps(payload, separators=(',', ':'), sort_keys=True) for arm, payload in payloads.items()},
        audience=_audience(value.get('audience')),
        start=start,
        overrides={str(uid): arm for uid, arm in overrides.items()},
    )


@lru_cache(maxsize=256)
def parse_payload(payload: Optional[str]) -> Optional[Config]:
    """The experiment in a rule payload; None when the rule is an ordinary flag. Raises InvalidExperimentConfig."""
    if not payload:
        return None
    try:
        value = json.loads(payload)
    except ValueError:
        return None
    if not isinstance(value, dict) or CONFIG_FIELD not in value:
        return None
    return config_from(value[CONFIG_FIELD])


def _config(rule: omi_flags.FlagRule) -> Optional[Config]:
    try:
        return parse_payload(rule.payload)
    except InvalidExperimentConfig:
        record_fallback(
            component='feature_flags',
            from_mode='experiment',
            to_mode='disabled',
            reason='other',
            outcome='degraded',
            log=logger,
            failure_subtype='invalid_experiment_config',
        )
        return None


def _build_number(value: Optional[str]) -> Optional[int]:
    if not value or not value.isascii() or not value.isdecimal() or len(value) > 12:
        return None
    return int(value)


def _proven_pendant(uid: str, history: pendant_db.PendantHistory) -> bool:
    return history.proven or any(
        notification_db.recording_relayed_by_phone_app(uid, recording_id) for recording_id in history.recording_ids
    )


def _first_pendant_end(uid: str) -> Optional[datetime]:
    """When the account's first proven pendant conversation ended. A found one never changes and
    is kept in the skip-day push's cache; "none yet" is read again, so a new owner is seen at once."""
    _, end = first_pendant_cache.cached_first(uid)
    if end is None:
        first = first_week.first_pendant_conversation(uid)
        if first is None:
            return None
        end = int(first.last_activity_at.timestamp())
        first_pendant_cache.cache_first(uid, end)
    return datetime.fromtimestamp(end, tz=timezone.utc)


class Facts:
    """What the audience needs to know about one account, each read at most once and only if asked.

    The server keeps no record of the pendant connection itself on older accounts: an owner is an
    account with a pairing stamp (``database/device_pairing_state.py``, newer app builds) or a
    conversation the phone app relayed from a pendant (the wear pushes' rule).
    """

    def __init__(
        self,
        uid: str,
        user: Mapping[str, Any],
        now: datetime,
        *,
        pendant_history: Callable[[str, int], Optional[pendant_db.PendantHistory]] = pendant_db.get_pendant_history,
        proven_pendant: Callable[[str, pendant_db.PendantHistory], bool] = _proven_pendant,
        first_pendant_end: Callable[[str], Optional[datetime]] = _first_pendant_end,
    ) -> None:
        self._uid, self._user, self._now = uid, user, now
        self._pendant_history, self._proven_pendant, self._first_pendant_end = (
            pendant_history,
            proven_pendant,
            first_pendant_end,
        )

    @cached_property
    def plan(self) -> str:
        """``trial`` while a paid plan's free days run, ``paying`` on any other paid plan, else ``free``."""
        subscription = self._user.get('subscription')
        if not isinstance(subscription, dict) or subscription.get('plan') not in PAID_PLAN_IDS:
            return 'free'
        trial_end = subscription.get('trial_end')
        if isinstance(trial_end, bool) or not isinstance(trial_end, (int, float)):
            return 'paying'
        return 'trial' if trial_end > self._now.timestamp() else 'paying'

    def in_paywall_test(self, test: str) -> bool:
        """Has an arm in that onboarding paywall test, or can still get one: it is drawn before onboarding ends."""
        tests = self._user.get('paywall_tests')
        if isinstance(tests, dict) and tests.get(test):
            return True
        onboarding = self._user.get('onboarding')
        return not isinstance(onboarding, dict) or not (
            onboarding.get('completed') is True or onboarding.get('device_onboarding_completed') is True
        )

    @cached_property
    def _paired_at(self) -> Optional[datetime]:
        stamps = [utc_datetime(self._user.get('first_device_paired_at'))]
        pendants = self._user.get('paired_pendants')
        if isinstance(pendants, dict):
            stamps += [
                utc_datetime(entry.get('first_paired_at')) for entry in pendants.values() if isinstance(entry, dict)
            ]
        found = [stamp for stamp in stamps if stamp is not None]
        return min(found) if found else None

    @cached_property
    def _history(self) -> Optional[pendant_db.PendantHistory]:
        return self._pendant_history(self._uid, _PENDANT_ROWS)

    @cached_property
    def _recorded(self) -> bool:
        """A pendant conversation exists and is proven a pendant's."""
        history = self._history
        return history is not None and (self._paired_at is not None or self._proven_pendant(self._uid, history))

    @cached_property
    def owner(self) -> bool:
        return self._paired_at is not None or self._recorded

    @cached_property
    def last_wear(self) -> Optional[datetime]:
        history = self._history
        return history.last_end if history is not None and self._recorded else None

    @cached_property
    def first_connection(self) -> Optional[datetime]:
        """The earlier of the first pairing stamp and the first pendant conversation: an owner of a
        year who pairs again on a newer build is not a new owner."""
        stamps = [self._paired_at, self._first_pendant_end(self._uid) if self._history is not None else None]
        found = [stamp for stamp in stamps if stamp is not None]
        return min(found) if found else None


def admits_account(audience: Audience, facts: Facts, now: datetime) -> bool:
    """The conditions the account document already read answers."""
    if audience.plans and facts.plan not in audience.plans:
        return False
    return not any(
        now < until and facts.in_paywall_test(test) for test, until in audience.outside_paywall_tests.items()
    )


def admits(audience: Audience, facts: Facts, now: datetime) -> bool:
    """Cheapest condition first: the pendant ones read more than the account document."""
    if not admits_account(audience, facts, now):
        return False
    if audience.needs_pendant and not facts.owner:
        return False
    if audience.wore_within_days is not None:
        last = facts.last_wear
        if last is None or last < now - timedelta(days=audience.wore_within_days):
            return False
    if audience.first_connection_within_days is not None:
        first = facts.first_connection
        if first is None or first < now - timedelta(days=audience.first_connection_within_days):
            return False
    return True


def may_enrol(
    rule: omi_flags.FlagRule, config: Config, uid: str, platform: Optional[str], build: Optional[str]
) -> bool:
    """Everything that decides a first assignment without reading the account: start is checked by the caller."""
    minimum = config.audience.min_build.get(platform or '')
    if config.audience.min_build:
        number = _build_number(build)
        if minimum is None or number is None or number < minimum:
            return False
    if uid in rule.allow_uids:
        return True
    if rule.rollout_percentage <= 0:
        return False
    return rule.rollout_percentage >= 100 or omi_flags.rollout_hash(rule.key, uid) < rule.rollout_percentage / 100


def _stored_arm(record: Any, config: Config) -> Optional[str]:
    arm = record.get('arm') if isinstance(record, dict) else None
    # An arm taken out of the rule is no longer shown: its accounts get the built-in default.
    return arm if arm in config.arm_names else None


def _expose(uid: str, key: str, record: Mapping[str, Any]) -> bool:
    """The account's one exposure for this experiment, timed at its assignment. False when PostHog did not take it."""
    arm = record['arm']
    properties: dict[str, Any] = {
        '$feature_flag': key,
        '$feature_flag_response': arm,
        f'$feature/{key}': arm,
        'assignment': 'server',
        'source_platform': record.get('platform'),
        # A replay after a lost acknowledgement is the same event.
        '$insert_id': str(uuid5(NAMESPACE_URL, f'{key}/{uid}')),
    }
    if record.get('build') is not None:
        properties['app_build'] = record['build']
    return emit_product_event(
        uid=uid,
        event=EXPOSURE_EVENT,
        properties=properties,
        timestamp=utc_datetime(record.get('assigned_at')),
        server_assigned=True,
    )


def assignments(
    uid: str,
    keys: Sequence[str],
    *,
    platform: Optional[str],
    build: Optional[str],
    now: Optional[datetime] = None,
    rules: Optional[Mapping[str, omi_flags.FlagRule]] = None,
    read_user: Callable[[str], Optional[dict[str, Any]]] = store.read_user,
    claim: Callable[..., Optional[dict[str, Any]]] = store.claim_arm,
    mark_exposed: Callable[[str, str, datetime], None] = store.mark_exposed,
    expose: Callable[[str, str, Mapping[str, Any]], bool] = _expose,
    facts_for: Callable[[str, Mapping[str, Any], datetime], Facts] = Facts,
) -> list[Assignment]:
    """The caller's arm in each named experiment it is in, assigning it the first time. A key that
    is absent from the answer means the built-in default: no rule, not in the audience, or nothing
    could be stored or recorded."""
    now = now or datetime.now(timezone.utc)
    rules = omi_flags.snapshot().rules if rules is None else rules
    served: list[Assignment] = []
    pending: list[tuple[omi_flags.FlagRule, Config]] = []
    for key in list(dict.fromkeys(keys))[:MAX_KEYS]:
        rule = rules.get(key)
        config = _config(rule) if rule is not None else None
        if rule is None or config is None or not rule.active or uid in rule.deny_uids:
            continue
        if rule.platforms and platform not in rule.platforms:
            continue
        forced = config.overrides.get(uid)
        if forced is not None:
            served.append(Assignment(key, forced, config.payloads.get(forced)))
        else:
            pending.append((rule, config))
    if not pending:
        return served
    try:
        user = read_user(uid)
    except Exception as error:
        _degraded('account_read', error)
        return served
    if user is None:
        return served
    records = user.get(store.USER_FIELD)
    records = records if isinstance(records, dict) else {}
    facts = facts_for(uid, user, now)
    exposure_refused = False
    for rule, config in pending:
        record = records.get(rule.key)
        arm = _stored_arm(record, config)
        try:
            if arm is None:
                if record is not None or (config.start is not None and now < config.start):
                    continue
                if not may_enrol(rule, config, uid, platform, build):
                    continue
                if uid not in rule.allow_uids and not admits(config.audience, facts, now):
                    continue
                drawn = assigned_variant(rule.key, uid, arms=config.arms)
                record = claim(uid, rule.key, drawn, platform=platform, build=_build_number(build), now=now)
                arm = _stored_arm(record, config)
            if arm is None or not isinstance(record, dict):
                continue
            if record.get('exposed_at') is None:
                # One refusal ends this request's sends: PostHog is not asked again for each key.
                if exposure_refused or not expose(uid, rule.key, record):
                    exposure_refused = True
                    continue
                mark_exposed(uid, rule.key, now)
        except Exception as error:
            _degraded('assignment', error)
            continue
        served.append(Assignment(rule.key, arm, config.payloads.get(arm)))
    return served


def _degraded(step: str, error: Exception) -> None:
    logger.error('flag_experiments %s_failed error_type=%s', step, type(error).__name__)
    record_fallback(
        component='feature_flags',
        from_mode='experiment',
        to_mode='default_arm',
        reason='other',
        outcome='degraded',
        log=logger,
        failure_subtype=f'{step}_{type(error).__name__}'[:64],
    )

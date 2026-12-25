"""Free accounts see their last 30 days. Decided at read time, never stored.

The Omi flag rule ``free-history-30d`` switches it on. It is served only to user-facing reads: a hidden
conversation is answered as a *copy* that says ``is_locked`` with ``lock_reason: history`` and carries no
content. The stored row, and every job that reads it, never sees that lock, so nothing can write it back.
Paying again shows everything on the next read. Export and deletion read the stored rows and stay complete.

Every failed or unclear read of the flag or the plan shows the notes. The Go detail read
(``backend-go`` ``readmodel/historygate``) makes the same decision; both run ``history_gate_cases.json``.
See ``backend/docs/free-history-30d.md``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import HTTPException

from config.subscription_promo import PROMO_FIELD, normalize_subscription_promo, promo_subscription_payload
from database import users as users_db
from models.users import PlanType
from utils import omi_flags
from utils.marketplace_reviewers import is_marketplace_reviewer
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

FLAG_KEY = 'free-history-30d'
REASON = 'history'
REASON_HEADER = 'X-Omi-Lock-Reason'
# The list route's locked wording, so released apps treat the answer as the lock they already know.
LOCKED_DETAIL = 'A paid plan is required to access this conversation.'
# An "off" must not be outlived by a snapshot the flag store could not refresh.
MAX_FLAG_AGE_SECONDS = 180.0
# A renewal can be recorded late. Until this long after the paid period ends, the plan is unclear.
RENEWAL_GRACE_SECONDS = 7 * 86400
AUDIENCES = ('all_free', 'lapsed_pro')
Plan = Literal['free', 'lapsed', 'not_free']

# What a hidden row still says: identity, time, state and the owner's filing. An allow list, so a content
# field added later stays out by default.
_KEPT_FIELDS = (
    'id',
    'created_at',
    'updated_at',
    'started_at',
    'finished_at',
    'arrival_at',
    'recorded_start',
    'recorded_end',
    'clock',
    'capture_timezone',
    'capture_time_trust',
    'sync_content_revision',
    'status',
    'discarded',
    'deleted',
    'sync_merged_into',
    'dream_duplicate_of',
    'source',
    'imported',
    'kind',
    'home_hidden',
    'home_hidden_reason',
    'home_step',
    'tile_state',
    'recording',
    'v3_derived',
    'visibility',
    'starred',
    'folder_id',
    'folder_name',
    'capture_group',
    'is_call',
    'client_device_id',
    'client_platform',
    'data_protection_level',
)


@dataclass(frozen=True)
class Settings:
    days: int
    audience: str


def parse_settings(payload: str | None) -> Settings | None:
    """The rule payload, or None when it is not exactly understood (nothing is hidden)."""
    try:
        data = json.loads(payload or '')
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    days, audience = data.get('days'), data.get('audience')
    if type(days) is not int or not 1 <= days <= 3650 or audience not in AUDIENCES:
        return None
    return Settings(days, audience)


def _utc(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def plan_of(user: Mapping[str, Any], now: datetime) -> Plan:
    """Whether a stored user row is on the free plan, and whether it had a paid one before.

    ``user`` holds the parsed ``subscription`` plus the raw promo, BYOK and first-paid fields. Anything
    unclear is ``not_free``: a paid plan with no period end, one that ended within the renewal grace, or a
    grant that cannot be read.
    """
    promo = user.get(PROMO_FIELD)
    if promo_subscription_payload(promo, now=now) is not None:
        return 'not_free'
    if isinstance(promo, Mapping):
        if promo.get('status') in (None, 'active') and normalize_subscription_promo(promo) is None:
            return 'not_free'
    elif promo:
        return 'not_free'
    byok = user.get('byok')
    if byok and users_db.is_byok_active('', user_data={'byok': byok}):
        return 'not_free'
    subscription = user.get('subscription')
    if subscription is None:
        return 'lapsed' if user.get('paid_since') else 'free'
    if subscription.plan != PlanType.basic:
        end = subscription.current_period_end
        if not end or end + RENEWAL_GRACE_SECONDS >= now.timestamp():
            return 'not_free'
        return 'lapsed'
    had_paid = subscription.stripe_subscription_id or subscription.provider == 'play' or user.get('paid_since')
    return 'lapsed' if had_paid else 'free'


def _shown(reason: str) -> None:
    record_fallback(
        component='feature_flags',
        from_mode='free_history',
        to_mode='show_notes',
        reason=reason,
        outcome='degraded',
        log=logger,
    )


class HistoryGate:
    """One request's decision for one owner. The plan is read once, and only when an old row needs it."""

    def __init__(self, uid: str):
        self.uid = uid
        self.now = datetime.now(timezone.utc)
        self._settings: Settings | None = None
        self._settings_read = False
        self._applies: bool | None = None

    def _rule(self) -> Settings | None:
        if not self._settings_read:
            self._settings_read = True
            try:
                rule = omi_flags.snapshot().rules.get(FLAG_KEY)
                resolved = omi_flags.evaluate(rule, self.uid) if rule is not None else None
                if resolved is not None and resolved.enabled:
                    self._settings = parse_settings(resolved.payload)
                    if self._settings is None:
                        _shown('config_incomplete')
                    elif omi_flags.snapshot_age_seconds() > MAX_FLAG_AGE_SECONDS:
                        self._settings = None
                        _shown('gate_unavailable')
            except Exception as error:
                self._settings = None
                logger.warning('free_history flag unreadable error_type=%s', type(error).__name__)
                _shown('gate_unavailable')
        return self._settings

    def _plan_applies(self, settings: Settings) -> bool:
        if self._applies is None:
            self._applies = False
            try:
                if is_marketplace_reviewer(self.uid):
                    return False
                subscription, fields = users_db.get_existing_user_subscription_and_fields(
                    self.uid, (PROMO_FIELD, 'byok', 'paid_since')
                )
                if not fields:
                    # No user document: nothing says this account is free.
                    return False
                plan = plan_of({**fields, 'subscription': subscription}, self.now)
                self._applies = plan == 'lapsed' or (plan == 'free' and settings.audience == 'all_free')
            except Exception as error:
                self._applies = False
                logger.warning('free_history plan unreadable error_type=%s', type(error).__name__)
                _shown('unavailable')
        return self._applies

    def cutoff(self) -> datetime | None:
        """Notes created before this instant are hidden; None hides nothing."""
        settings = self._rule()
        if settings is None or not self._plan_applies(settings):
            return None
        return self.now - timedelta(days=settings.days)

    def floor(self, start: datetime | None) -> datetime | None:
        """``start`` moved up to the cutoff, so hidden hits never fill a search page."""
        cutoff = self.cutoff()
        if cutoff is None:
            return start
        start_utc = _utc(start)
        return cutoff if start_utc is None or start_utc < cutoff else start

    def floor_timestamp(self, start: float | None) -> Any:
        cutoff = self.cutoff()
        if cutoff is None:
            return start
        floor = int(cutoff.timestamp())
        return floor if start is None or start < floor else start

    def hides(self, row: Mapping[str, Any] | None) -> bool:
        if not row or row.get('is_locked'):
            # A stored lock keeps its own meaning and wording.
            return False
        if getattr(row.get('status'), 'value', row.get('status')) == 'in_progress':
            return False
        settings = self._rule()
        if settings is None:
            return False
        created = _utc(row.get('created_at'))
        # Age first: a page of recent notes costs no plan read.
        if created is None or created >= self.now - timedelta(days=settings.days):
            return False
        return self._plan_applies(settings)

    def row(self, row: dict[str, Any]) -> dict[str, Any]:
        return withheld(row) if self.hides(row) else row

    def rows(self, rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        return [self.row(row) for row in rows]


def withheld(row: Mapping[str, Any]) -> dict[str, Any]:
    """A new row without any content. The stored row is left as it is."""
    structured = row.get('structured')
    category = structured.get('category') if isinstance(structured, Mapping) else None
    return {
        **{key: row[key] for key in _KEPT_FIELDS if key in row},
        'structured': {
            'title': '',
            'overview': '',
            **({'category': category} if category else {}),
            'action_items': [],
            'events': [],
        },
        'transcript_segments': [],
        'apps_results': [],
        'plugins_results': [],
        'suggested_summarization_apps': [],
        'match_snippets': [],
        'is_locked': True,
        'lock_reason': REASON,
    }


def apply(uid: str, rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """``rows`` as this owner may see them now. Hidden ones come back as withheld copies."""
    return HistoryGate(uid).rows(rows)


def home_cards(uid: str, cards: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The compact Home feed's cards, blanked the way it already blanks a stored lock."""
    gate = HistoryGate(uid)
    blank = {'title': '', 'emoji': '', 'preview': '', 'summary_available': False}
    return [{**card, **blank, 'is_locked': True, 'lock_reason': REASON} if gate.hides(card) else card for card in cards]


def hides(uid: str, row: Mapping[str, Any] | None) -> bool:
    return HistoryGate(uid).hides(row)


def locked_error() -> HTTPException:
    return HTTPException(status_code=402, detail=LOCKED_DETAIL, headers={REASON_HEADER: REASON})


def require_readable(uid: str, row: Mapping[str, Any] | None) -> None:
    if hides(uid, row):
        raise locked_error()


def search_note(cutoff: datetime | None) -> str:
    """What a search over the readable notes tells the model about the ones it could not see."""
    if cutoff is None:
        return ''
    return (
        f'[Conversations from before {cutoff.date().isoformat()} are hidden on the free plan and were not '
        'searched. Do not say they do not exist; the user can upgrade their plan to access them.]'
    )

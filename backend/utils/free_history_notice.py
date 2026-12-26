"""Tells a free account that its older notes will be hidden, before ``utils/conversations/history_gate.py`` does it.

The rule ``free-history-30d`` serves both, from its ``notice`` stage on; no rule tells nobody. An account it
reaches gets this notice in ``GET /v1/announcements/pending`` once a note of its own would be hidden on the date
the notice names. The app words it in the reader's language from ``starts_on`` and ``days``. Tapping OK stores
that date on the user document, and the gate hides nothing before it. Runbook: ``backend/docs/free-history-30d.md``.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone

from database import free_history as free_history_db
from models.announcement import Announcement, AnnouncementType, Display, Targeting, TriggerType
from utils import omi_flags
from utils.conversations import history_gate
from utils.marketplace_reviewers import is_marketplace_reviewer

logger = logging.getLogger(__name__)

NOTICE_ID = 'free-history-notice-v1'
TITLE = 'Older notes will need Pro'
BODY = (
    'Starting {date}, the free plan shows notes from the last {days} days. Older notes are hidden, not deleted. '
    'Pro shows all of them again. You can export everything at any time in Settings, under Data & Privacy.'
)


def settings_for(uid: str) -> history_gate.Settings | None:
    """The rule as it reaches this account; None for the control group and without a clear rule."""
    rule = omi_flags.snapshot().rules.get(history_gate.FLAG_KEY)
    resolved = omi_flags.evaluate(rule, uid) if rule is not None else None
    return history_gate.parse_settings(resolved.payload) if resolved and resolved.enabled else None


def day_to_show(settings: history_gate.Settings, now: datetime) -> date:
    """The rule's date, or a later one for an account that is told less than ``NOTICE_DAYS`` before it."""
    if history_gate.start_of(settings.starts_on) >= now + timedelta(days=history_gate.NOTICE_DAYS):
        return settings.starts_on
    return (now + timedelta(days=history_gate.NOTICE_DAYS + 1)).date()


def due(uid: str, settings: history_gate.Settings, now: datetime) -> date | None:
    """The date to name to an account that must be told now; None when there is nothing to tell it yet."""
    if is_marketplace_reviewer(uid):
        return None
    user = history_gate.read_account(uid)
    if user.get(free_history_db.NOTICE_FIELD) or not history_gate.in_audience(settings, user, now):
        return None
    day = day_to_show(settings, now)
    hidden_then = history_gate.start_of(day) - timedelta(days=settings.days)
    return day if free_history_db.has_note_before(uid, hidden_then) else None


def notice_for(uid: str, platform: str, app_version: str) -> Announcement | None:
    """The notice while this account still has to be told; None when unsure of anything."""
    try:
        settings = settings_for(uid)
        if settings is None or not history_gate.client_applies(settings, platform, app_version):
            return None
        now = datetime.now(timezone.utc)
        day = due(uid, settings, now)
    except Exception as error:
        logger.warning('free_history notice skipped error_type=%s', type(error).__name__)
        return None
    if day is None:
        return None
    return Announcement(
        id=NOTICE_ID,
        type=AnnouncementType.ANNOUNCEMENT,
        created_at=now,
        active=True,
        targeting=Targeting(trigger=TriggerType.IMMEDIATE),
        display=Display(priority=900, dismissible=True, show_once=True),
        content={
            'title': TITLE,
            'body': BODY.format(date=f'{day:%B} {day.day}', days=settings.days),
            'starts_on': day.isoformat(),
            'days': settings.days,
        },
    )


def record_shown(uid: str) -> bool:
    """The account read the notice and tapped OK. The stored date is never earlier than the one it read."""
    settings = settings_for(uid)
    if settings is None:
        return False
    now = datetime.now(timezone.utc)
    free_history_db.record_notice(uid, now, history_gate.start_of(day_to_show(settings, now)), channel='app')
    return True

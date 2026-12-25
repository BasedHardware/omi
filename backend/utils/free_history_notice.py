"""Tells a free account that its older notes will be hidden, before ``utils/conversations/history_gate.py`` does it.

The rule ``free-history-30d`` serves both. An account it reaches first gets this notice in ``GET
/v1/announcements/pending``, which released iOS and Android apps show as a dialog on launch. Closing the dialog
stores the date on the user document; the gate hides nothing until ``NOTICE_DAYS`` after that date. An account
told by email gets its date from ``scripts/record_free_history_notice.py``. Runbook: ``backend/docs/free-history-30d.md``.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from database import users as users_db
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


def notice_for(uid: str, platform: str, app_version: str) -> Announcement | None:
    """The notice while this account still has to be told; None when unsure of anything."""
    try:
        rule = omi_flags.snapshot().rules.get(history_gate.FLAG_KEY)
        resolved = omi_flags.evaluate(rule, uid) if rule is not None else None
        settings = history_gate.parse_settings(resolved.payload) if resolved and resolved.enabled else None
        if settings is None or not history_gate.client_applies(settings, platform, app_version):
            return None
        if is_marketplace_reviewer(uid):
            return None
        now = datetime.now(timezone.utc)
        user = history_gate.read_account(uid)
        if user.get(users_db.FREE_HISTORY_NOTICE_FIELD) or not history_gate.in_audience(settings, user, now):
            return None
    except Exception as error:
        logger.warning('free_history notice skipped error_type=%s', type(error).__name__)
        return None
    # A day later than the earliest start, so the date holds in every time zone.
    starts = now + timedelta(days=history_gate.NOTICE_DAYS + 1)
    return Announcement(
        id=NOTICE_ID,
        type=AnnouncementType.ANNOUNCEMENT,
        created_at=now,
        active=True,
        targeting=Targeting(trigger=TriggerType.IMMEDIATE),
        display=Display(priority=900, dismissible=True, show_once=True),
        content={'title': TITLE, 'body': BODY.format(date=f'{starts:%B} {starts.day}', days=settings.days)},
    )

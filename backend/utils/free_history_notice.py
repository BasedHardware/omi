"""Tells a free account that its older notes will be hidden, before ``utils/conversations/history_gate.py`` does it.

The rule ``free-history-30d`` serves both, from its ``notice`` stage on; no rule tells nobody. An account it
reaches gets this notice in ``GET /v1/announcements/pending`` once a note of its own would be hidden on the date
the notice names. The app words it in the reader's language from ``starts_on`` and ``days``. Tapping OK stores
that date on the user document, and the gate hides nothing before it. Runbook: ``backend/docs/free-history-30d.md``.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from database import free_history as free_history_db
from utils import omi_flags
from utils.conversations import history_gate
from utils.marketplace_reviewers import is_marketplace_reviewer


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

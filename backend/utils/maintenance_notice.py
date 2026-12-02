"""Scheduled-maintenance notice, served through channels released apps already render.

Omi flag store rule ``maintenance_notice`` (``config/feature-flags.yaml``). No rule or an inactive
rule is off, so the notice ships dark. Runbook: ``backend/docs/runbooks/maintenance-notice.md``.

- Mobile: ``GET /v1/announcements/pending`` adds the notice as an ``announcement`` for every uid
  the rule admits (allow lists work, so one account can see it first). Released iOS and Android
  builds show it as a dialog on launch. Its close X marks it seen per user.
- macOS: ``GET /v2/desktop/update-policy`` returns it as a dismissible ``banner`` when the rule
  admits everyone (the route has no uid). A stored ``required`` update policy keeps precedence.

The rule lives in the flag store (``OMI_FLAGS_FIRESTORE_DATABASE``, ``omi-flags`` in prod), not in
the customer ``(default)`` database, so a write freeze or a move of ``(default)`` does not change
it. Each process keeps its last good flag snapshot when the store is unreadable.

The rule's optional ``payload`` (JSON text) replaces the default copy when the date moves. It must
carry ``id``, ``title``, ``body`` and ``show_until`` (so a moved notice never inherits the old stop);
``cta_text`` and ``cta_url`` are optional. A malformed payload turns the notice off rather than
showing the wrong date, and is counted once per process.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from functools import lru_cache
from datetime import datetime, timezone
from typing import Any

from models.announcement import Announcement, AnnouncementType, Display, Targeting, TriggerType
from utils import omi_flags
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

MAINTENANCE_NOTICE_FLAG_KEY = 'maintenance_notice'


@dataclass(frozen=True)
class MaintenanceNotice:
    id: str
    title: str
    body: str
    # Safety stop if nobody turns the rule off; the rule is the real switch.
    show_until: datetime
    cta_text: str
    cta_url: str


# Firestore cutover, SCA-6184: Sat Dec 5 2026, 03:00-05:00 ET (08:00-10:00 UTC).
DEFAULT_NOTICE = MaintenanceNotice(
    id='maintenance-2026-12-05',
    title='Scheduled maintenance Saturday Dec 5, 3–5 AM ET',
    body='Syncing may pause briefly; your recordings are safe on your device and will sync automatically afterward.',
    show_until=datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc),
    cta_text='Help Center',
    cta_url='https://help.omi.me',
)


class InvalidNoticePayload(ValueError):
    pass


REQUIRED_PAYLOAD_FIELDS = ('id', 'title', 'body', 'show_until')


def _text(data: dict[str, Any], field: str, default: str) -> str:
    if field not in data:
        return default
    value = data[field]
    if not isinstance(value, str) or not value.strip():
        raise InvalidNoticePayload(field)
    return value.strip()


def parse_notice(payload: str | None) -> MaintenanceNotice:
    """The notice for a rule payload; no payload means the default copy."""
    if not payload:
        return DEFAULT_NOTICE
    try:
        data = json.loads(payload)
    except ValueError as exc:
        raise InvalidNoticePayload('json') from exc
    if not isinstance(data, dict):
        raise InvalidNoticePayload('json')
    missing = [field for field in REQUIRED_PAYLOAD_FIELDS if field not in data]
    if missing:
        raise InvalidNoticePayload(missing[0])
    raw = _text(data, 'show_until', '')
    try:
        show_until = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    except ValueError as exc:
        raise InvalidNoticePayload('show_until') from exc
    if show_until.tzinfo is None:
        raise InvalidNoticePayload('show_until')
    cta_url = _text(data, 'cta_url', DEFAULT_NOTICE.cta_url)
    if not cta_url.startswith('https://'):
        raise InvalidNoticePayload('cta_url')
    return MaintenanceNotice(
        id=_text(data, 'id', DEFAULT_NOTICE.id),
        title=_text(data, 'title', DEFAULT_NOTICE.title),
        body=_text(data, 'body', DEFAULT_NOTICE.body),
        show_until=show_until,
        cta_text=_text(data, 'cta_text', DEFAULT_NOTICE.cta_text),
        cta_url=cta_url,
    )


@lru_cache(maxsize=8)
def _parsed(payload: str | None) -> MaintenanceNotice | None:
    """Parse once per stored payload, so a bad payload is logged and counted once per process."""
    try:
        return parse_notice(payload)
    except InvalidNoticePayload as exc:
        logger.warning('maintenance_notice invalid payload field=%s', exc)
        record_fallback(
            component='feature_flags',
            from_mode='maintenance_notice',
            to_mode='disabled',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        return None


def _notice_from_payload(payload: str | None, now: datetime) -> MaintenanceNotice | None:
    notice = _parsed(payload)
    return notice if notice is not None and now < notice.show_until else None


def notice_for_uid(uid: str, *, now: datetime | None = None) -> MaintenanceNotice | None:
    """The notice when the rule admits ``uid``; None when off, absent, unreadable or past its stop."""
    resolved = omi_flags.resolve(MAINTENANCE_NOTICE_FLAG_KEY, uid)
    if resolved is None or not resolved.enabled:
        return None
    return _notice_from_payload(resolved.payload, now or datetime.now(timezone.utc))


def notice_for_everyone(*, now: datetime | None = None) -> MaintenanceNotice | None:
    """The notice when the rule admits every account (surfaces with no uid)."""
    rule = omi_flags.snapshot().rules.get(MAINTENANCE_NOTICE_FLAG_KEY)
    if rule is None or not omi_flags.admits_everyone(rule):
        return None
    return _notice_from_payload(rule.payload, now or datetime.now(timezone.utc))


def notice_ids() -> set[str]:
    """Ids the dismiss route accepts without an ``announcements`` doc: the default and the current payload's."""
    ids = {DEFAULT_NOTICE.id}
    rule = omi_flags.snapshot().rules.get(MAINTENANCE_NOTICE_FLAG_KEY)
    notice = _parsed(rule.payload) if rule is not None and rule.payload else None
    if notice is not None:
        ids.add(notice.id)
    return ids


def as_announcement(notice: MaintenanceNotice) -> Announcement:
    """Mobile shape: a dismissible ``announcement`` with title and body, no call to action."""
    return Announcement(
        id=notice.id,
        type=AnnouncementType.ANNOUNCEMENT,
        created_at=datetime(2026, 12, 2, tzinfo=timezone.utc),
        active=True,
        targeting=Targeting(trigger=TriggerType.IMMEDIATE),
        display=Display(priority=1000, expires_at=notice.show_until, dismissible=True, show_once=True),
        content={'title': notice.title, 'body': notice.body},
    )


def as_desktop_policy(notice: MaintenanceNotice) -> dict[str, Any]:
    """macOS shape: a dismissible update-policy ``banner``; dismissal is stored on the Mac by id."""
    return {
        'id': notice.id,
        'active': True,
        'severity': 'banner',
        'maximum_build_number': None,
        'latest_build_number': None,
        'title': notice.title,
        'message': notice.body,
        'cta_text': notice.cta_text,
        'download_url': notice.cta_url,
        'can_dismiss': True,
        'platforms': [],
    }


def overlay_desktop_policy(policy: dict[str, Any], platform: str) -> dict[str, Any]:
    """macOS only. A required update prompt wins; otherwise an active notice replaces the stored banner or none."""
    if platform != 'macos' or (policy.get('active') and policy.get('severity') == 'required'):
        return policy
    notice = notice_for_everyone()
    return as_desktop_policy(notice) if notice is not None else policy

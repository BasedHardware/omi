"""Erase a deleted account's person, events and recordings from PostHog.

Runs after the wipe has completed, on the service that holds the key, so a PostHog outage never delays
the wipe. Constraint: only finished deletions that the rollout rule admits, with no sign-in and no active
legal hold, are sent, and only while PostHog keeps no other live account on the same person; all checked
right before each request. No account id or response body is ever logged.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any

import httpx

from config import reliability_experiments
from database import account_deletion_analytics as erase_db
from database import legal_holds
from database.account_deletion_marker import read_account_deletion_marker
from database.guarded_scan import GuardedScan
from services.users.account_deletion_recheck import sign_in_exists
from utils import omi_flags

logger = logging.getLogger(__name__)

RECONCILE_INTERVAL_SECONDS = 300
# A personal API key limited to person:write on this project (see the runbook).
_KEY_ENV = 'POSTHOG_PERSON_ERASE_API_KEY'
_PERSONS_URL = 'https://us.posthog.com/api/projects/302298/persons/'
_BULK_DELETE_URL = f'{_PERSONS_URL}bulk_delete/'
# The ids an app gets before sign-in. Any other id on a person may be an account.
_ANONYMOUS_ID = re.compile(r'(\$device:)?[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}', re.IGNORECASE)
# The hold gate lives 20 seconds. httpx applies its connect limit to every address of the host.
_TIMEOUT = httpx.Timeout(legal_holds.ERASE_RPC_SECONDS, connect=1.0)
# About an hour and a half of failures in a row.
_ALARM_AFTER_FAILURES = 5
# While the flag store answers, its snapshot is at most a minute old. A failed read makes the age infinite.
_RULE_MAX_AGE_SECONDS = 2 * omi_flags.STORE_POLL_SECONDS
_SCAN = GuardedScan('account_analytics_erase', page_size=25, max_pages=1, deadline_seconds=120.0)


class AnalyticsEraseFailed(RuntimeError):
    """PostHog did not accept the whole request. The message carries a status only."""


def _key() -> str:
    return os.getenv(_KEY_ENV, '').strip()


def analytics_erase_configured() -> bool:
    return bool(_key())


def _open_for(uid: str) -> bool:
    """The rollout rule admits the account. No rule admits nobody.

    Other flags keep their last answer while the flag store cannot be read. An erase cannot be taken back,
    so it waits: the rule may have been turned off, or the account denied, since that answer.
    """
    admitted = reliability_experiments.enabled(reliability_experiments.ACCOUNT_ANALYTICS_ERASE_FLAG_KEY, uid)
    return admitted and omi_flags.snapshot_age_seconds() <= _RULE_MAX_AGE_SECONDS


def _call(method: str, url: str, **content: Any) -> Any:
    try:
        response = httpx.request(
            method, url, headers={'Authorization': f'Bearer {_key()}'}, timeout=_TIMEOUT, **content
        )
    except httpx.HTTPError as error:
        raise AnalyticsEraseFailed(type(error).__name__) from None
    if response.status_code not in (200, 202):
        raise AnalyticsEraseFailed(f'http_{response.status_code}')
    try:
        return response.json()
    except ValueError:
        raise AnalyticsEraseFailed('unreadable_answer') from None


def _other_accounts(uid: str) -> set[str]:
    """Other account ids PostHog keeps on the same person. A delete erases the person with all of them."""
    try:
        people = [person['id'] for person in _call('GET', _PERSONS_URL, params={'distinct_id': uid})['results']]
        # The list cuts a person off at 1000 ids. The page of one person has them all.
        ids = {str(found) for person in people for found in _call('GET', f'{_PERSONS_URL}{person}/')['distinct_ids']}
    except (KeyError, TypeError):
        raise AnalyticsEraseFailed('unreadable_answer') from None
    if people and uid not in ids:
        raise AnalyticsEraseFailed('incomplete_answer')
    return {distinct_id for distinct_id in ids - {uid} if not _ANONYMOUS_ID.fullmatch(distinct_id)}


def _also_deleted(uid: str) -> bool:
    """The other account may go too: this job erases it as well, and nothing protects it."""
    marker = read_account_deletion_marker(uid) or {}
    return (
        _open_for(uid)
        and marker.get('wipe_status') == 'completed'
        and 'analytics_erase_requests' in marker
        and not (legal_holds.read_legal_hold(uid) or {}).get('active')
        and not sign_in_exists(uid)
    )


def _request_erase(uid: str) -> int:
    """Ask PostHog to delete the person with all events and recordings; an unknown id is not an error."""
    body = _call(
        'POST', _BULK_DELETE_URL, json={'distinct_ids': [uid], 'delete_events': True, 'delete_recordings': True}
    )
    try:
        found, errors = int(body['persons_found']), body['deletion_errors']
        taken = int(body['persons_deleted']) + int(body['persons_queued_for_deletion'])
    except (ValueError, KeyError, TypeError):
        raise AnalyticsEraseFailed('unreadable_answer') from None
    if errors or taken < found:
        raise AnalyticsEraseFailed('partial')
    return found


def _erase(row: dict[str, Any]) -> bool:
    """Handle one due account. False, counted as ``stayed``, when it shares its person with a live account."""
    uid = row['uid']
    if not _open_for(uid):
        logger.info('event=account_analytics_erase outcome=not_open')
        erase_db.postpone_analytics_erase(row, erase_db.ANALYTICS_ERASE_NOT_OPEN_RETRY_AFTER)
        return True
    try:
        with legal_holds.background_erase_gate(uid):
            # Read inside the gate: from here until the answer no hold can be placed.
            if (read_account_deletion_marker(uid) or {}).get('wipe_status') != 'completed':
                logger.warning('event=account_analytics_erase outcome=stopped')
                erase_db.stop_analytics_erase(row)
                return True
            if sign_in_exists(uid):
                logger.warning('event=account_analytics_erase outcome=sign_in_exists')
                erase_db.postpone_analytics_erase(row, erase_db.ANALYTICS_ERASE_REPEAT_AFTER)
                return True
            if not all(_also_deleted(other) for other in _other_accounts(uid)):
                logger.warning('event=account_analytics_erase outcome=linked_account')
                logger.error('event=account_deletion_recheck_failed stage=analytics_linked_account')
                erase_db.postpone_analytics_erase(row, erase_db.ANALYTICS_ERASE_REPEAT_AFTER, linked_account=True)
                return False
            legal_holds.assert_background_erase_permitted(uid)
            with legal_holds.background_erase_request(uid):
                found = _request_erase(uid)
    except legal_holds.LegalHoldActive:
        logger.info('event=account_analytics_erase outcome=held')
        erase_db.postpone_analytics_erase(row, erase_db.ANALYTICS_ERASE_HELD_RETRY_AFTER)
        return True
    except Exception as error:
        failures = erase_db.record_analytics_erase_failure(row)
        reason = str(error) if isinstance(error, AnalyticsEraseFailed) else type(error).__name__
        logger.warning('event=account_analytics_erase outcome=failed reason=%s failures=%d', reason, failures)
        if failures >= _ALARM_AFTER_FAILURES:
            logger.error('event=account_deletion_recheck_failed stage=analytics failures=%d', failures)
        raise
    finished = erase_db.record_analytics_erase(row, found)
    if erase_db.analytics_person_returned(row, found):
        logger.warning('event=account_analytics_erase outcome=returned')
    logger.info(
        'event=account_analytics_erase outcome=accepted request=%d persons_found=%d finished=%s',
        int(row.get('analytics_erase_requests') or 0) + 1,
        found,
        str(finished).lower(),
    )
    return True


def reconcile_account_analytics_erases() -> dict[str, int]:
    """Send every due request; one account that fails is counted, retried later and never stops the others."""
    if not analytics_erase_configured():
        return {}
    result = _SCAN.run(
        lambda after, limit: erase_db.list_due_analytics_erases(limit, after=after),
        _erase,
        lambda row: row['analytics_erase_due_at'],
    )
    return {'handled': result.progressed, 'failed': result.error}

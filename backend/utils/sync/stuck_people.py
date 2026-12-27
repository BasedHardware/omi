"""How many PEOPLE have a stuck recording, by symptom, age and cause (SCA-6004).

``refused_upload``: the phone's upload was first refused over a day ago, has never
been accepted, and was refused again in the last day. ``held_upload``: the server
has held an accepted upload for over a day without a final status, plan holds
excluded. ``either``: the distinct union, which the two others do not add up to.

A person counts once per symptom, under the age and cause of their oldest stuck
item, so a symptom's series sum to people. The hourly census request measures and
publishes; a symptom that could not be measured keeps no fresh observation and is
never published as zero. ``BATCH_CENSUS_EXPORT_ENABLED=false`` stops all of it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from functools import wraps
from typing import Any, ParamSpec, TypeVar

from prometheus_client import Gauge

from database import batch_census_export, stuck_people
from database._client import get_data_plane_firestore_client
from utils.executors import db_executor, run_blocking, submit_with_context
from utils.sync import waiting_uploads
from utils.sync.upload_response_attribution import attribute

logger = logging.getLogger(__name__)

REFUSED, HELD, EITHER = 'refused_upload', 'held_upload', 'either'
AGES = ((30, '30d_plus'), (7, '7d_30d'), (3, '3d_7d'), (1, '1d_3d'))
# About 11,500 job reads a pass on 2026-12-22; 24 passes at the cap stay under 500,000 a day.
MAX_READS_PER_PASS = 20_000
CONCURRENCY = 4

PEOPLE = Gauge(
    'omi_stuck_people',
    'Distinct people with a recording stuck for over a day, by the age and cause of their oldest one. '
    'Read only the newest observation of a symptom',
    ['symptom', 'cause', 'age'],
)
# Use the refusal observation clock. Only create the series on the first complete measurement.
ANY_REFUSAL_24H_168H = Gauge(
    'omi_sync_stuck_people_any_refusal_24h_168h',
    'Distinct people with any unaccepted file first refused [24h, 168h) ago and last refused in the past 24h',
    ['symptom'],
)
OBSERVED_AT = Gauge(
    'omi_stuck_people_observed_at_seconds', 'Unix time of the last complete measurement of the symptom', ['symptom']
)

# The branch names a 409's cause, the reason a 503's, so the branch is looked up first.
_CAUSES = {
    'session_mismatch': 'session_mismatch',
    'owner_context_mismatch': 'device_or_owner_mismatch',
    'audio_coverage_unproven': 'coverage_unproven',
    'coverage_check_failed': 'coverage_unproven',
    'reservation_pending': 'recording_not_ready',
    'record_jobs_missing': 'recording_not_ready',
    'target_unresolved': 'recording_not_ready',
    'record_capture_pending': 'recording_not_ready',
    'record_capture_conflict': 'recording_conflict',
    'sync_batch_privacy_blocked': 'privacy',
    'record_capture_privacy_blocked': 'privacy',
    'audio_decode_failed': 'unusable_file',
    'invalid_capture_time': 'unusable_file',
    'invalid_file': 'unusable_file',
    'backfill_lookback_exceeded': 'unusable_file',
}
# One series per symptom always exists, so a measured zero differs from no measurement.
_ZERO = {REFUSED: ('other', '1d_3d'), HELD: ('transcript_held', '1d_3d'), EITHER: ('any', '1d_3d')}
_published: dict[str, set[tuple[str, str]]] = {}
CAUSES = frozenset(_CAUSES.values()) | {'server_unavailable', 'other'}
# Plan and rate limits are not stuck uploads.
_LIMIT_REASONS = frozenset({'backfill_capacity', 'cloud_admission_refused', 'fair_use_restricted'})
ACCEPTED = 'accepted'

P = ParamSpec('P')
R = TypeVar('R')


def classify(answer: Any) -> str | None:
    """``ACCEPTED``, a refusal cause, or None when the answer decides nothing about the file."""
    status, reason, branch, _memo = attribute(answer)
    if status in ('200', '202'):
        try:
            state = json.loads(answer.body).get('status')
        except (AttributeError, ValueError):
            state = None
        # A 202 the phone must retry, or keep on the device, did not take the audio.
        return None if state in ('failed', 'kept_on_device') else ACCEPTED
    if status.startswith('2') or status == '429' or reason in _LIMIT_REASONS:
        return None
    if status == 'exception':
        return 'server_unavailable'
    fallback = 'server_unavailable' if status.startswith('5') else 'other'
    return _CAUSES.get(branch) or _CAUSES.get(reason) or fallback


def _record(uid: str, names: list[str], outcome: str, waits: bool) -> None:
    waiting_uploads.observe(uid, names, waiting_uploads.WAITS if waits else outcome)
    try:
        if not batch_census_export.enabled():
            return
        if outcome == ACCEPTED:
            stuck_people.record_acceptance(uid, names)
        else:
            stuck_people.record_refusal(uid, names, outcome, time.time())
    except Exception as error:
        logger.warning('event=stuck_people_record outcome=error exception_type=%s', type(error).__name__)


def _names(kwargs: dict[str, Any]) -> list[str]:
    files = kwargs.get('files') or getattr(kwargs.get('payload'), 'files', None) or ()
    names = (getattr(file, 'filename', None) or getattr(file, 'name', None) for file in files)
    return [os.path.basename(name) for name in names if name]


def _observe(uid: str, names: list[str], answer: Any) -> None:
    try:
        outcome = classify(answer)
        if outcome is not None and names:
            submit_with_context(db_executor, _record, uid, names, outcome, waiting_uploads.proves_waiting(answer))
    except Exception as error:  # Measurement must never change the answer.
        logger.warning('event=stuck_people_record outcome=dropped exception_type=%s', type(error).__name__)


def observe_upload(handler: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
    """Outermost wrapper of an upload handler: remember which files its final answer refused."""

    @wraps(handler)
    async def run(*args: P.args, **kwargs: P.kwargs) -> R:
        # Before the handler: it renames same-second files in place, and both routes must agree.
        uid, names = str(kwargs.get('uid')), _names(kwargs)
        try:
            answer = await handler(*args, **kwargs)
        except Exception as error:
            _observe(uid, names, error)
            raise
        _observe(uid, names, answer)
        return answer

    return run


def _age(seconds: float) -> str | None:
    return next((label for days, label in AGES if seconds >= days * stuck_people.DAY), None)


def _older(people: dict[str, tuple[float, str]], owner: str, since: float, cause: str) -> None:
    if owner not in people or since < people[owner][0]:
        people[owner] = (since, cause)


def publish(measured: dict[str, dict[str, tuple[float, str]]], now: float) -> dict[str, int]:
    totals = {}
    for symptom, people in measured.items():
        counts = Counter((cause, age) for since, cause in people.values() if (age := _age(now - since)))
        # A label set this process published before and that is empty now must read zero.
        for cause, age in _published.setdefault(symptom, {_ZERO[symptom]}) | counts.keys():
            PEOPLE.labels(symptom=symptom, cause=cause, age=age).set(counts[cause, age])
        _published[symptom] |= counts.keys()
        OBSERVED_AT.labels(symptom=symptom).set(now)
        totals[symptom] = sum(counts.values())
    return totals


def _refused(now: float) -> stuck_people.Refusals | None:
    if now - stuck_people.refused_since(now) < stuck_people.DAY:
        return None
    return stuck_people.refused_people(now)


async def _held(client: Any) -> tuple[dict[str, tuple[float, str]], int]:
    budget = await run_blocking(db_executor, stuck_people.ReadBudget, MAX_READS_PER_PASS)
    gate = asyncio.Semaphore(CONCURRENCY)

    async def one(state: str, owners: tuple[str, str]) -> tuple[str, dict[str, float]]:
        async with gate:
            return state, await run_blocking(db_executor, stuck_people.held_people, client, state, owners, budget)

    slices = [one(state, owners) for state in stuck_people.HELD_CAUSES for owners in stuck_people.OWNER_SLICES]
    people: dict[str, tuple[float, str]] = {}
    # A failed slice fails the pass: a partial count would read as people unstuck.
    for state, owners in await asyncio.gather(*slices):
        for owner, accepted_at in owners.items():
            _older(people, owner, accepted_at, stuck_people.HELD_CAUSES[state])
    return people, budget.used


async def measure(*, firestore_client: Any = None, now: float | None = None) -> dict[str, int]:
    """One measurement of both symptoms. Returns people per symptom that could be measured."""
    if not await run_blocking(db_executor, batch_census_export.enabled):
        return {}
    moment = time.time() if now is None else now
    measured: dict[str, dict[str, tuple[float, str]]] = {}
    reads = 0
    try:
        client = firestore_client or await run_blocking(db_executor, get_data_plane_firestore_client)
        measured[HELD], reads = await _held(client)
    except Exception as error:
        logger.warning('event=stuck_people symptom=%s outcome=error exception_type=%s', HELD, type(error).__name__)
    try:
        refused = await run_blocking(db_executor, _refused, moment)
        if refused is not None:
            ANY_REFUSAL_24H_168H.labels(symptom=REFUSED).set(refused.any_24h_168h)
            measured[REFUSED] = refused.oldest
    except Exception as error:
        logger.warning('event=stuck_people symptom=%s outcome=error exception_type=%s', REFUSED, type(error).__name__)
    if len(measured) == 2:
        union: dict[str, tuple[float, str]] = {}
        for people in measured.values():
            for owner, (since, _cause) in people.items():
                _older(union, owner, since, 'any')
        measured[EITHER] = union
    totals = publish(measured, moment)
    logger.info('event=stuck_people outcome=ok reads=%d people=%s', reads, json.dumps(totals, sort_keys=True))
    return totals

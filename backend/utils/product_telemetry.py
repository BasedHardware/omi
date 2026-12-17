"""Shared fail-open server capture seam; no content or raw identity properties.

Credential admission stays family-scoped: product/integration/extraction prefer
POSTHOG_PRODUCT_CAPTURE_TOKEN, then use POSTHOG_PROJECT_API_KEY (legacy
POSTHOG_API_KEY only when project is absent); billing uses
POSTHOG_BILLING_API_KEY, and MCP uses POSTHOG_EVENTS_API_KEY.
The capture day mark is one product event with its own admission key,
POSTHOG_CAPTURE_MARK_TOKEN, ahead of the product keys: it can run on a service
whose product family is off and it enables no other event. The server-assigned
experiment events work the same way with POSTHOG_EXPERIMENT_CAPTURE_TOKEN.
An absent/invalid family key disables that family: no cross-family fallback.
In particular, project=disabled plus a valid billing key enables billing only.
At most one lazy SDK per family holds its own immutable capture key. Product
and MCP use bounded SDK queues; billing stays synchronous in its post-response
worker so webhook delivery can settle only after capture returns. The capture
day mark is synchronous too: its caller takes back the day's claim when the
send fails, so it must learn the result. So are the experiment events: no
push goes for a due moment whose exposure was not taken. No capture
lock spans network I/O. Queued acceptance does not prove ingestion.
Flag-only clients retain separate credentials and never emit events.
"""

from __future__ import annotations

import importlib
import logging
import os
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from threading import Lock
from typing import Any, Mapping, Optional

from config.refactor_modes import default_on
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)
_posthog_clients: dict[str, Any] = {}
_injected_client: Optional[Any] = None
_client_lock = Lock()
_invalid_key_logged = False
_context: ContextVar[Mapping[str, Any]] = ContextVar('server_product_telemetry', default={})
SOURCE_PLATFORMS = frozenset({'macos', 'ios', 'android', 'windows', 'web', 'mcp', 'server', 'unknown'})
BUILD_CHANNELS = frozenset(
    {
        'stable',
        'beta',
        'dev',
        'production',
        'testflight',
        'app_store',
        'appstore',
        'debug',
        'release',
        'canary',
        'unknown',
    }
)
_CAPTURE_KEYS = (
    'POSTHOG_CAPTURE_MARK_TOKEN',
    'POSTHOG_EXPERIMENT_CAPTURE_TOKEN',
    'POSTHOG_PRODUCT_CAPTURE_TOKEN',
    'POSTHOG_PROJECT_API_KEY',
    'POSTHOG_EVENTS_API_KEY',
    'POSTHOG_BILLING_API_KEY',
    'POSTHOG_API_KEY',
)
BILLING_EVENTS = frozenset(
    {
        'Billing Subscription Started',
        'Billing Subscription Churned',
        'Billing Subscription Cancellation Scheduled',
        'Billing Subscription Plan Changed',
    }
)

MCP_EVENTS = frozenset(
    {
        'MCP Active',
        'MCP Tool Call',
        'MCP Tool Use Succeeded',
        'MCP Daily Activity',
        'MCP Key Created',
        'MCP Key First Used',
    }
)
# utils.capture_day_mark: at most one row per account per captured day.
CAPTURE_MARK_EVENTS = frozenset({'Capture Day Marked'})
# Separate from the mobile row impression, which only the client can observe.
AUTO_MONTHLY_ASSIGNED = 'Subscription Auto Monthly Assigned'
AUTO_MONTHLY_EVENTS = frozenset(
    {
        AUTO_MONTHLY_ASSIGNED,
        'Subscription Auto Monthly Notice Sent',
        'Subscription Auto Monthly Paid',
        'Subscription Auto Monthly Declined',
        'Subscription Auto Monthly Skipped',
    }
)
# Server-assigned experiments' exposure and outcomes (utils/other/first_week_silence_push.py,
# utils/other/skip_day_silence_push.py), so the notifications job, whose product family is off,
# records them and nothing else.
EXPERIMENT_EVENTS = AUTO_MONTHLY_EVENTS | frozenset(
    {
        '$feature_flag_called',
        'Wear Morning Push Experiment Result',
        'First Week Silence Day Recorded',
        'First Week Recording Days',
        'Skip Day Silence Day Recorded',
        'Skip Day Recording Days',
    }
)
SYNC_FAMILIES = frozenset({'billing', 'capture_mark', 'experiment'})
# SCA-5516: server diagnostics that no reader breaks down by person (contract
# events[*].reader is empty) are sent with $process_person_profile=false, so
# PostHog bills them as anonymous events. distinct_id is still sent, so a row
# can still be filtered by account; only person-profile processing is skipped.
# Kill switch: POSTHOG_SERVER_PROPERTYLESS_EVENTS=false restores identified rows.
PROPERTYLESS_EVENTS_ENV = 'POSTHOG_SERVER_PROPERTYLESS_EVENTS'
PROPERTYLESS_SERVER_EVENTS = frozenset(
    {
        'Listen Session Realtime Demand',
        'Encoded Audio Duration Measured',
        'Speech Positive Duration Measured',
        'Diarization Completed',
        'Batch Speaker Identity Mix',
        'Speaker Identity Proposed',
        'Listen Socket Zero Transcript',
        'Transcript Started',
        'Transcript Completed',
        'Transcript Failed',
        'Transcript Cancelled',
        'Relevance Decision Recorded',
        'Conversation Memories Extracted',
        'Integration Sync Attempted',
        'Integration Sync Succeeded',
        'Integration Sync Failed',
        'Integration Auth Refresh Attempted',
        'Integration Auth Refresh Succeeded',
        'Integration Auth Refresh Failed',
        'Push Token Status',
    }
)
# SCA-3665: per-process cap on debug-named events (same tokens as DEBUG_TOKENS in
# scripts/check_posthog_config.py), so a server retry loop cannot flood PostHog.
# Billing, capture-mark, MCP and experiment events are never capped.
DEBUG_EVENT_HOURLY_CAP = 20
DEBUG_EVENT_DAILY_CAP = 100
_DEBUG_TOKENS = frozenset(
    ('failed', 'error', 'health', 'wedge', 'stuck', 'diagnostic', 'retry', 'throttled', '401')
    + ('observation', 'coverage', 'fallback')
)
_UNCAPPED_EVENTS = BILLING_EVENTS | CAPTURE_MARK_EVENTS | MCP_EVENTS | EXPERIMENT_EVENTS
_debug_counts: dict[str, list[int]] = {}  # event -> [utc hour, count, utc day, count]
_debug_lock = Lock()


def debug_cap_reached(event: str, now: Optional[float] = None) -> bool:
    """True when this process already sent the hourly or daily cap of a debug-named event."""
    if event in _UNCAPPED_EVENTS or not any(t in _DEBUG_TOKENS for t in re.split(r'[^a-z0-9]+', event.lower())):
        return False
    hour = int((time.time() if now is None else now) // 3600)
    with _debug_lock:
        counts = _debug_counts.setdefault(event, [hour, 0, hour // 24, 0])
        if counts[0] != hour:
            counts[0:2] = [hour, 0]
        if counts[2] != hour // 24:
            counts[2:4] = [hour // 24, 0]
        if counts[1] >= DEBUG_EVENT_HOURLY_CAP or counts[3] >= DEBUG_EVENT_DAILY_CAP:
            return True
        counts[1] += 1
        counts[3] += 1
    return False


def _family(event: str) -> str:
    if event in BILLING_EVENTS:
        return 'billing'
    if event in MCP_EVENTS:
        return 'mcp'
    if event in CAPTURE_MARK_EVENTS:
        return 'capture_mark'
    if event in EXPERIMENT_EVENTS:
        return 'experiment'
    return 'product'


def _capture_project_key(event: str) -> Optional[str]:
    """Resolve only the owning family's configuration; invalid is not absent."""
    global _invalid_key_logged
    if event in BILLING_EVENTS:
        raw = os.getenv('POSTHOG_BILLING_API_KEY')
    elif event in MCP_EVENTS:
        raw = os.getenv('POSTHOG_EVENTS_API_KEY')
    else:
        raw = (
            os.getenv('POSTHOG_PRODUCT_CAPTURE_TOKEN')
            or os.getenv('POSTHOG_PROJECT_API_KEY')
            or os.getenv('POSTHOG_API_KEY')
        )
        if event in CAPTURE_MARK_EVENTS:
            # A present mark token decides alone, valid or not.
            raw = os.getenv('POSTHOG_CAPTURE_MARK_TOKEN') or raw
        elif event in EXPERIMENT_EVENTS:
            # The webhook service only owns yearly-decline telemetry. In particular, never
            # create a second $feature_flag_called there for a client impression.
            if os.getenv('K_SERVICE') == 'backend' and event not in AUTO_MONTHLY_EVENTS:
                return None
            raw = os.getenv('POSTHOG_EXPERIMENT_CAPTURE_TOKEN') or raw
    key = raw.strip() if raw else ''
    if key.startswith('phc_'):
        return key
    if key and not _invalid_key_logged:
        _invalid_key_logged = True
        logger.warning('server telemetry disabled: invalid family project key')
    return None


def normalize_source_platform(value: Any) -> str:
    value = value.strip().lower() if isinstance(value, str) else ''
    return value if value in SOURCE_PLATFORMS else 'unknown'


@contextmanager
def product_telemetry_context(*, headers: Mapping[str, str]):
    """Request-scoped, non-authoritative client metadata; never trust exclusion headers."""
    token = _context.set(
        {
            'source_platform': normalize_source_platform(headers.get('x-app-platform')),
            'build_channel': headers.get('x-build-channel')
            or headers.get('x-app-build-channel')
            or headers.get('x-release-channel'),
        }
    )
    try:
        yield
    finally:
        _context.reset(token)


def bind_websocket_telemetry_context(headers: Mapping[str, str]) -> None:
    # The async listen dependency and handler share one connection-scoped task.
    _context.set(
        {
            'source_platform': normalize_source_platform(headers.get('x-app-platform')),
            'build_channel': headers.get('x-build-channel')
            or headers.get('x-app-build-channel')
            or headers.get('x-release-channel'),
        }
    )


def _roster_contains(name: str, uid: str) -> bool:
    # Owner-supplied UID rosters only, never email/domain inference or network IO.
    return uid in {value.strip() for value in os.getenv(name, '').split(',') if value.strip()}


def server_event_properties(uid: str, properties: Mapping[str, Any]) -> dict[str, Any]:
    """Enrich the emitter's closed dictionary, rejecting raw IDs and content.

    Explicit source metadata wins over request context (e.g. a background
    conversation was captured on a different device than the current viewer).
    Missing roster membership is unknown, never proof of external status.
    """
    forbidden = {
        'uid',
        'user_id',
        'distinct_id',
        'email',
        'ip',
        'user_agent',
        'content',
        'text',
        'query',
        'arguments',
        'result',
        'token',
        'transcript',
        'prompt',
    }
    safe = {
        key: value
        for key, value in properties.items()
        if (key not in forbidden and not key.endswith(('_id', '_ids'))) or key == '$insert_id'
    }
    # Experiment names are code-owned enum dimensions, not person/device IDs.
    # Preserve the existing experiment dashboard contract without admitting IDs
    # from arbitrary future callers.
    experiment = properties.get('experiment_id')
    if isinstance(experiment, str) and experiment in {
        'EXP-001-day3-reengagement',
    }:
        safe['experiment_id'] = experiment
    context = _context.get()
    source = next(
        (
            properties[key]
            for key in ('source_platform', 'client_platform', 'app_platform', 'platform')
            if properties.get(key) is not None
        ),
        context.get('source_platform'),
    )
    safe['source_platform'] = normalize_source_platform(source)
    safe['emitter'] = 'server'
    safe['environment'] = os.getenv('OMI_ENV_STAGE') or os.getenv('ENVIRONMENT') or 'unknown'
    channel = properties.get('build_channel', context.get('build_channel'))
    safe.pop('build_channel', None)
    if isinstance(channel, str) and channel.strip().lower() in BUILD_CHANNELS:
        safe['build_channel'] = channel.strip().lower()
    if type(safe.get('internal')) is not bool:
        safe.pop('internal', None)
    if _roster_contains('POSTHOG_INTERNAL_UIDS', uid):
        safe['internal'] = True
    synthetic = uid == 'omi-release-probe' or uid.startswith('cfc_')
    safe['test'] = synthetic or _roster_contains('POSTHOG_TEST_UIDS', uid) or safe.get('test') is True
    return safe


def _fallback(reason: str = 'other') -> None:
    record_fallback(component='other', from_mode='posthog', to_mode='none', reason=reason, outcome='degraded')


def _capture_error(error: Exception, batch: Any) -> None:
    # SDK callbacks receive content-bearing batches; never log or retain them.
    logger.warning('server telemetry delivery failed error_type=%s', type(error).__name__)
    _fallback()


def get_server_posthog_client(event: str = '') -> Optional[Any]:
    if _injected_client is not None:
        return _injected_client
    api_key = _capture_project_key(event)
    if api_key is None:
        return None
    family = _family(event)
    if family in _posthog_clients:
        return _posthog_clients[family]
    # Construction only: captures and consumer network I/O never hold this lock.
    with _client_lock:
        if family not in _posthog_clients:
            try:
                _posthog_clients[family] = importlib.import_module('posthog').Posthog(
                    project_api_key=api_key,
                    host=os.getenv('POSTHOG_HOST', 'https://app.posthog.com'),
                    sync_mode=family in SYNC_FAMILIES,
                    max_queue_size=1000,
                    on_error=_capture_error,
                    timeout=2,
                    max_retries=0,
                )
            except Exception as error:
                logger.warning('server telemetry unavailable error_type=%s', type(error).__name__)
        return _posthog_clients.get(family)


def emit_product_event(
    *,
    uid: str,
    event: str,
    properties: Mapping[str, Any],
    timestamp: Optional[datetime] = None,
) -> bool:
    """Return capture acceptance; telemetry failures never fail the owning operation."""
    if not uid:
        return False
    if debug_cap_reached(event):
        return False
    try:
        client = get_server_posthog_client(event)
        if client is None:
            _fallback('config_incomplete')
            return False
        enriched = server_event_properties(uid, properties)
        if event in PROPERTYLESS_SERVER_EVENTS and default_on(PROPERTYLESS_EVENTS_ENV):
            enriched['$process_person_profile'] = False
        capture_args: dict[str, Any] = dict(distinct_id=uid, event=event, properties=enriched)
        if timestamp is not None:
            capture_args['timestamp'] = timestamp
        if event in (AUTO_MONTHLY_ASSIGNED, '$feature_flag_called') and properties.get('$insert_id'):
            capture_args['uuid'] = properties['$insert_id']
        if event in BILLING_EVENTS and properties.get('$insert_id'):
            capture_args['uuid'] = properties['$insert_id']
            if properties.get('occurred_at'):
                capture_args['timestamp'] = datetime.fromisoformat(properties['occurred_at'].replace('Z', '+00:00'))
        result = client.capture(**capture_args)
        if result is False or (isinstance(result, tuple) and result[0] is False):
            _fallback('enqueue_failed')
            return False
        return True
    except Exception as error:
        logger.warning('product telemetry emit failed event=%s error_type=%s', event, type(error).__name__)
        _fallback()
        return False


def set_product_telemetry_client_for_tests(client: Optional[Any]) -> None:
    global _injected_client, _invalid_key_logged
    _posthog_clients.clear()
    _debug_counts.clear()
    _injected_client = client
    _invalid_key_logged = False

"""Listen finalization dispatch and recovery settings."""

import os
from collections import ChainMap
from pathlib import Path

from config.policy.batch import cohort_bucket
from config.refactor_modes import default_off, serving_for

# Whole-directory projection, never subPath. Release changes new sessions without
# terminating long-lived Listen connections. A mirror must never reach the writer.
_PUSHD_ROUTE = Path('/var/run/omi-pushd/route')
_PUSHD_SERVE = 'http://prod-omi-pushd-serve.prod-omi-backend.svc.cluster.local:8080'


def external_close_notice_enabled() -> bool:
    return default_off('LISTEN_EXTERNAL_FINALIZATION_NOTICE_ENABLED')


def local_byok_enabled() -> bool:
    return default_off('LISTEN_LOCAL_BYOK_FINALIZATION_ENABLED')


def pushd_endpoint(uid: str, *, cloud_tasks: bool, listen_local_byok: bool) -> str | None:
    """Select the guarded destination once when the listener starts its pusher session."""
    if not (cloud_tasks and listen_local_byok and external_close_notice_enabled()):
        return None
    mode = 'LISTEN_PUSHD_ROUTE_MODE'
    if os.getenv(mode) == 'shadow' and os.getenv('LISTEN_PUSHD_MIRROR_PERCENT') == '0':
        if not os.getenv('PUSHER_SHARED_SECRET'):
            return None
        try:
            route = _PUSHD_ROUTE.read_text(encoding='ascii')
        except (OSError, UnicodeError):
            return None
        action, _, percent = route.partition(':')
        if action != 'serve' or not (1 <= len(percent) <= 3 and percent.isdigit() and 1 <= int(percent) <= 100):
            return None
        # No inherited allowlist can bypass the exact Release percentage.
        cohort = {mode: 'shadow', f'{mode}_SERVE_PERCENT': percent}
        return _PUSHD_SERVE if serving_for(mode, uid, environ=cohort) else None
    # The kill switch is separate from cohort size. The common cohort parser
    # defaults to 0%, even if the mode is set to serve.
    if os.getenv(mode) != 'serve' or not serving_for(mode, uid, environ=ChainMap({mode: 'shadow'}, os.environ)):
        return None
    return os.getenv('HOSTED_PUSHD_API_URL') or None


def replay_enabled() -> bool:
    """Kill switch for replay only; admission keeps its dispatch-mode gate."""
    return os.getenv('LISTEN_FINALIZATION_REPLAY_ENABLED', 'true').strip().lower() in {
        '1',
        'true',
        'yes',
        'on',
    }


def durable_attempt_cap_enabled() -> bool:
    return os.getenv('LISTEN_FINALIZATION_DURABLE_ATTEMPT_CAP_ENABLED', 'true').strip().lower() in {
        '1',
        'true',
        'yes',
        'on',
    }


def pushd_mirror_endpoint(uid: str, *, private_cloud: bool) -> str | None:
    if not private_cloud or os.getenv('LISTEN_PUSHD_ROUTE_MODE') != 'shadow':
        return None
    try:
        percent = float(os.getenv('LISTEN_PUSHD_MIRROR_PERCENT', '0'))
    except ValueError:
        return None
    if 0 < percent <= 100 and cohort_bucket(uid, 'pushd-mirror') < percent:
        return os.getenv('HOSTED_PUSHD_API_URL') or None
    return None

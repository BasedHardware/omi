"""Listen finalization dispatch and recovery settings."""

import os
from collections import ChainMap

from config.policy.batch import cohort_bucket
from config.refactor_modes import default_off, serving_for


def external_close_notice_enabled() -> bool:
    return default_off('LISTEN_EXTERNAL_FINALIZATION_NOTICE_ENABLED')


def local_byok_enabled() -> bool:
    return default_off('LISTEN_LOCAL_BYOK_FINALIZATION_ENABLED')


def pushd_endpoint(uid: str, *, cloud_tasks: bool, listen_local_byok: bool) -> str | None:
    """Select the guarded destination once when the listener starts its pusher session."""
    if not (cloud_tasks and listen_local_byok and external_close_notice_enabled()):
        return None
    mode = 'LISTEN_PUSHD_ROUTE_MODE'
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

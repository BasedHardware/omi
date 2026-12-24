"""One cached Firestore control shared with the Go capture workers."""

import os
from threading import Lock
from time import monotonic

from config.rollout_cohorts import COLLECTION

_lock = Lock()
_until = 0.0
_mode = None


def mode(get_client, observe_failure) -> str | None:
    """Keep the last good decision. Only explicitly strict deployments wait on a cold failure."""
    global _until, _mode
    with _lock:
        strict = os.getenv('CAPTURE_DELETION_REQUIRE_CONTROL', '').strip().lower() == 'true'
        if monotonic() >= _until:
            failure = None
            try:
                ref = get_client().collection(COLLECTION).document('_ramp_capture_deletion_fence')
                snap = ref.get(timeout=1, retry=None)
                data = snap.to_dict() or {}
                version = data.get('schema_version')
                if not snap.exists:
                    if strict:
                        failure = 'missing'
                    else:
                        _mode = 'off'
                elif type(version) is int and version == 1 and data.get('mode') in ('off', 'shadow', 'on'):
                    _mode = data['mode']
                else:
                    failure = 'invalid'
            except Exception:
                failure = 'unavailable'
            _until = monotonic() + (2 if failure else 30)
            if failure:
                phase = 'cold' if _mode is None else 'warm'
                observe_failure(_mode or ('unavailable' if strict else 'off'), f'{phase}_{failure}')
        return _mode if strict or _mode is not None else 'off'

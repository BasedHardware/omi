"""One cached Firestore control shared with the Go capture workers."""

from threading import Lock
from time import monotonic

from config.rollout_cohorts import COLLECTION

_lock = Lock()
_until = 0.0
_mode = None


def mode(get_client) -> str | None:
    """Missing control is off. On failure keep the last good state, or wait on a cold start."""
    global _until, _mode
    with _lock:
        if monotonic() >= _until:
            try:
                ref = get_client().collection(COLLECTION).document('_ramp_capture_deletion_fence')
                snap = ref.get(timeout=1, retry=None)
                data = snap.to_dict() or {}
                version = data.get('schema_version')
                if not snap.exists:
                    _mode = 'off'
                elif type(version) is int and version == 1 and data.get('mode') in ('off', 'shadow', 'on'):
                    _mode = data['mode']
            except Exception:
                pass
            _until = monotonic() + 30
        return _mode

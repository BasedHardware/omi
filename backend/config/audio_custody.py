"""Dark custody rollout; independent of the fleet archive cohort."""

import hashlib
import os
import re

from config.policy.batch import cohort_bucket


def _framed_percent() -> float:
    try:
        percent = float(os.getenv('AUDIO_CUSTODY_FRAMED_PERCENT', '0'))
    except ValueError:
        return 0
    return percent if 0 < percent <= 100 else 0


def framed_pack(uid: str) -> bool:
    percent = _framed_percent()
    return bool(uid) and percent > 0 and cohort_bucket(uid, 'audio-custody', bits=64) < percent


def packet_projection_configured() -> bool:
    """Check whether any owner can qualify before accessing a Listen identity."""
    target = os.getenv('LISTEN_PACKET_PROJECTION_QA_OWNER_SHA256', '')
    return bool(target and re.fullmatch('[0-9a-f]{64}', target) and _framed_percent())


def packet_projection(uid: str | None) -> bool:
    """One explicit QA owner only. No percentage or wildcard can opt in."""
    target = os.getenv('LISTEN_PACKET_PROJECTION_QA_OWNER_SHA256')
    return bool(
        target
        and isinstance(uid, str)
        and uid
        and hashlib.sha256(uid.encode()).hexdigest() == target
        and framed_pack(uid)
    )

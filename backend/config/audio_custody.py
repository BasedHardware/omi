"""Dark custody rollout; independent of the fleet archive cohort."""

import hashlib
import os

from config.policy.batch import cohort_bucket


def framed_pack(uid: str) -> bool:
    try:
        percent = float(os.getenv('AUDIO_CUSTODY_FRAMED_PERCENT', '0'))
    except ValueError:
        return False
    return bool(uid) and 0 < percent <= 100 and cohort_bucket(uid, 'audio-custody', bits=64) < percent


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

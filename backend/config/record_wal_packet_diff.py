"""Record WAL packet proof rollout on the sync service."""

import hashlib
import os


def mode(uid: str) -> str:
    selected = os.getenv('RECORD_WAL_PACKET_DIFF_MODE', 'shadow')
    if os.getenv('K_SERVICE') != 'backend-sync' or selected not in {'shadow', 'enforce'}:
        return 'off'
    bucket = int.from_bytes(hashlib.sha256(uid.encode()).digest()[:8], 'big') % 100
    return selected if bucket < 10 else 'off'


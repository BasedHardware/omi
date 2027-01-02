"""Resolved transcription budget shared by enforcement and the subscription snapshot."""

from dataclasses import dataclass
from typing import Any, Dict, Optional

# Unlimited managed answer during the one 7-day window after an account's first pendant pairing.
FIRST_PAIRING_WINDOW_REASON = 'first_pairing_window'
PAID_RENEWAL_GRACE_REASON = 'paid_renewal_grace'


@dataclass(frozen=True)
class TranscriptionAllowance:
    """The one answer to "may this user's audio be transcribed on Omi's managed STT right now?".

    ``mode`` is what the client should open: ``managed`` (Omi-billed socket),
    ``on_device`` (no managed minutes to spend — the plan's are used up, the
    subscription is not active, or the answer could not be resolved; the local
    engine is free on every plan), or ``blocked`` (nothing opens).
    ``remaining_seconds`` is ``None`` when the allowance is unlimited (unlimited plans, BYOK, reviewers), else the managed seconds
    left under the current grant. ``reason`` is a low-cardinality label for logs and tests.
    """

    mode: str
    remaining_seconds: Optional[int]
    reason: str
    # Total managed budget, distinct from remaining after usage. None is unlimited.
    limit_seconds: Optional[int] = 0
    # Seconds Go sessions transcribed this month that the usage ledger already counts, so
    # remaining plus this is what the owner had before any Go work. None when it could not be read.
    go_published_seconds: Optional[int] = 0

    @property
    def managed(self) -> bool:
        return self.mode == 'managed'

    def as_dict(self) -> Dict[str, Any]:
        return {'mode': self.mode, 'remaining_seconds': self.remaining_seconds, 'reason': self.reason}

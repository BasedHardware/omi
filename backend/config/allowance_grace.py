"""Automatic grace credit for parked audio after a declined charge: identity, size and kill switch. Dependency-free."""

from config.refactor_modes import default_on

ENABLED_ENV = 'BATCH_ALLOWANCE_AUTO_GRACE_ENABLED'
# The key of the grant in users/{uid}.support_transcription_credit. One per account: any
# credit on record, this one included, means the account is no longer offered a grace.
GRANT_ID = 'auto_grace'
# Nik, 2026-12-12: two days on the server, then the phone transcribes.
DAYS = 2
# The most audio two days can hold; a larger parked stock keeps its remainder parked.
SECONDS = DAYS * 24 * 3600
# Parked stock the grace may release per hour across all owners. An owner at or under
# SMALL_UNITS (someone who just ran out) is never made to wait behind that stock.
UNITS_PER_HOUR = 5000
SMALL_UNITS = 200
# What one owner can charge the hourly limit: about SECONDS of audio in units.
MAX_UNITS = 6000


def enabled() -> bool:
    """Kill switch, on unless set off. Off writes no new grace; a stored one keeps running."""
    return default_on(ENABLED_ENV)

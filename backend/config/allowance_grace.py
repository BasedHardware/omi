"""Automatic grace credit for a free owner's parked audio: identity, size and kill switch. Dependency-free."""

from config.refactor_modes import default_on

ENABLED_ENV = 'BATCH_ALLOWANCE_AUTO_GRACE_ENABLED'
# The key of the grant in users/{uid}.support_transcription_credit. One at a time: a credit
# from support on record means the account is not offered a grace.
GRANT_ID = 'auto_grace'
DAYS = 3
# After a grace ends the owner is expected to transcribe on the phone. Audio that still
# reaches the server (a phone that cannot, a pendant's stored recordings) is parked for at
# most this long before the next grace transcribes it: nothing stays parked for good.
REST_DAYS = 4
# The most audio three days can hold; a larger parked stock keeps its remainder parked.
SECONDS = DAYS * 24 * 3600
# Parked stock the grace may release per hour across all owners. An owner at or under
# SMALL_UNITS (someone who just ran out) is never made to wait behind that stock.
UNITS_PER_HOUR = 5000
SMALL_UNITS = 200
# What one owner can charge the hourly limit: about SECONDS of audio in units.
MAX_UNITS = 9000


def enabled() -> bool:
    """Kill switch, on unless set off. Off writes no new grace; a stored one keeps running."""
    return default_on(ENABLED_ENV)

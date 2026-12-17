"""Configuration gates for the one-time self-heal pilot."""

from __future__ import annotations

import os

PILOT_ENABLED_ENV = 'SELFHEAL_PILOT_ENABLED'
PILOT_ID = 'sca-6701-gatekeeper-r-20261209-10'
PILOT_MAX_SPEND_USD = 100.0
PILOT_ID_HEADER = 'X-Omi-Selfheal-Pilot'
PILOT_CONVERSATION_HEADER = 'X-Omi-Selfheal-Conversation'


def pilot_enabled() -> bool:
    """Read the pilot kill switch at the call boundary. Default is off."""
    return (os.getenv(PILOT_ENABLED_ENV) or '').strip().lower() in {'1', 'true', 'yes', 'on'}

"""Tri-state playback index derivation. Unset or malformed values stay off."""

from config.refactor_modes import Mode, mode

PLAYBACK_INDEX_READ_DERIVE_ENV = 'PLAYBACK_INDEX_READ_DERIVE'


def read_mode() -> Mode:
    return mode(PLAYBACK_INDEX_READ_DERIVE_ENV)

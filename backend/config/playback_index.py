"""Read derivation is observational until every serving role is explicitly promoted."""

from config.refactor_modes import Mode, mode

PLAYBACK_INDEX_ENV = 'PLAYBACK_INDEX_READ_DERIVE'


def read_mode() -> Mode:
    return mode(PLAYBACK_INDEX_ENV)

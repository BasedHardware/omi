"""Socket and sync End barriers."""

from config.refactor_modes import default_on

END_CHECKPOINT_ENV = 'END_CHECKPOINT_ENABLED'


def enabled() -> bool:
    return default_on(END_CHECKPOINT_ENV)

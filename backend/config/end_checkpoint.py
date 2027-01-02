"""Socket and sync End barriers."""

from config.refactor_modes import default_on

END_CHECKPOINT_ENV = 'END_CHECKPOINT_ENABLED'
# Persisted batch ledger field for released clients, independent of the retired mobile rollout.
UPLOAD_FIELD = 'end_checkpoint'


def enabled() -> bool:
    return default_on(END_CHECKPOINT_ENV)

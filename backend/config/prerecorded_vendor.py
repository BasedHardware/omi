"""Default-on kill switches for pre-recorded vendor resilience."""

from config.refactor_modes import default_on


def vendor_fail_fast_enabled() -> bool:
    # Only an off word restores the old retry behaviour; malformed values stay safe.
    return default_on('STT_PRERECORDED_VENDOR_FAIL_FAST')


def soniox_failover_enabled() -> bool:
    """Unset stays on; only an off word restores Modulate-only pre-recorded STT."""
    return default_on('PRERECORDED_SONIOX_FAILOVER_ENABLED')

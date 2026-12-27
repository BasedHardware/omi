"""Home presentation switches: row projection, titles, transcription holds and age bounds.

These flags shape the Home conversation list. They moved here from ``config.episodes``
(SCA-5535) because Home outlives the retired Episodes engine; env names are unchanged.

Pure module: stdlib only, flags read at the call boundary, never at import.
"""

from __future__ import annotations

import os

from config.refactor_modes import default_on as modes_default_on

HOME_HIDE_BELOW_FLOOR_ROWS_ENV = 'HOME_HIDE_BELOW_FLOOR_ROWS'
HOME_NEUTRAL_MINIMUM_TITLES_ENV = 'HOME_NEUTRAL_MINIMUM_TITLES'
HOME_TRANSCRIPTION_PRESENTATION_GATE_ENV = 'HOME_TRANSCRIPTION_PRESENTATION_GATE'
HOME_TRANSCRIPTION_QUEUE_HOLD_ENABLED_ENV = 'HOME_TRANSCRIPTION_QUEUE_HOLD_ENABLED'
DEFAULT_HOME_TRANSCRIPTION_MAX_AGE_SECONDS = 86400
HOME_STEP_PROJECTION_ENV = 'HOME_STEP_PROJECTION'
HOME_EMPTY_OUTPUT_NOISE_ENV = 'HOME_EMPTY_OUTPUT_NOISE'
HOME_PROCESSING_MAX_AGE_SECONDS_ENV = 'HOME_PROCESSING_MAX_AGE_SECONDS'
HOME_SETTLED_EMPTY_WIRE_ENABLED_ENV = 'HOME_SETTLED_EMPTY_WIRE_ENABLED'
DEFAULT_HOME_PROCESSING_MAX_AGE_SECONDS = 21600
HOME_FAILURE_AGE_CUTOFF_ENABLED_ENV = 'HOME_FAILURE_AGE_CUTOFF_ENABLED'
HOME_FAILURE_AGE_CUTOFF_SECONDS_ENV = 'HOME_FAILURE_AGE_CUTOFF_SECONDS'
HOME_RECEIPT_KNOWN_DIRTY_SKIP_ENV = 'HOME_RECEIPT_KNOWN_DIRTY_SKIP'
HOME_PRODUCER_LEASE_SKIP_ENV = 'HOME_PRODUCER_LEASE_SKIP'
DEFAULT_HOME_FAILURE_AGE_CUTOFF_SECONDS = 7 * 86400


def legacy_empty_wire_enabled() -> bool:
    """Default-on neutral terminal title for affirmative settled-empty noise (released clients)."""
    return modes_default_on(HOME_SETTLED_EMPTY_WIRE_ENABLED_ENV)


def home_neutral_minimum_titles_enabled() -> bool:
    """Replace provisional transcript-echo Home titles without changing storage."""
    return modes_default_on(HOME_NEUTRAL_MINIMUM_TITLES_ENV)


def home_step_projection_enabled() -> bool:
    """Default-on Home row contract field on list reads; off omits ``home_step``."""
    return modes_default_on(HOME_STEP_PROJECTION_ENV)


def home_receipt_known_dirty_skip_enabled() -> bool:
    """Default-on: the Commit hook drops a dirty-receipt upsert its transaction proved is already dirty.

    Off restores the unconditional ``episode_links/{cid}`` ``home_dirty`` upsert on every conversation write.
    """
    return modes_default_on(HOME_RECEIPT_KNOWN_DIRTY_SKIP_ENV)


def home_producer_lease_skip_enabled() -> bool:
    """Default-on: a listen batch producer lease renewal is not a Home change.

    Off restores the Home receipt and control invalidation on every renewal (every 30 s per live producer).
    """
    return modes_default_on(HOME_PRODUCER_LEASE_SKIP_ENV)


def home_empty_output_noise_enabled() -> bool:
    """Default-on: no-output terminal summaries are noise regardless of title provenance."""
    return modes_default_on(HOME_EMPTY_OUTPUT_NOISE_ENV)


def home_processing_max_age_seconds() -> int | None:
    """6h by default; None tells the reader to count invalid config and use 6h.

    Nonpositive values are invalid, never a way to disable the age bound.
    Normal finalization takes minutes; 6h leaves headroom over the 2h batch SLA.
    """
    try:
        seconds = int(os.getenv(HOME_PROCESSING_MAX_AGE_SECONDS_ENV, str(DEFAULT_HOME_PROCESSING_MAX_AGE_SECONDS)))
    except ValueError:
        return None
    return seconds if seconds > 0 else None


def home_failure_age_cutoff_enabled() -> bool:
    """Count unresolved attention past the cutoff without changing visibility or retryability."""
    return modes_default_on(HOME_FAILURE_AGE_CUTOFF_ENABLED_ENV)


def home_failure_age_cutoff_seconds() -> int:
    """7 days by default; invalid or nonpositive values keep the default (use the switch to disable)."""
    try:
        seconds = int(os.getenv(HOME_FAILURE_AGE_CUTOFF_SECONDS_ENV, str(DEFAULT_HOME_FAILURE_AGE_CUTOFF_SECONDS)))
    except ValueError:
        return DEFAULT_HOME_FAILURE_AGE_CUTOFF_SECONDS
    return seconds if seconds > 0 else DEFAULT_HOME_FAILURE_AGE_CUTOFF_SECONDS


def home_transcription_presentation_gate_enabled() -> bool:
    """Default-on batch transcription presentation; off restores stored status/title."""
    return modes_default_on(HOME_TRANSCRIPTION_PRESENTATION_GATE_ENV)


def home_transcription_queue_hold_enabled() -> bool:
    """Keep queued captures transcribing up to the read-time bound; off restores stamped deadlines."""
    return modes_default_on(HOME_TRANSCRIPTION_QUEUE_HOLD_ENABLED_ENV)


def home_transcription_max_age_seconds() -> int:
    """24h per revision from pending, else deadline minus its interval, else creation.

    Reads never renew it; invalid/nonpositive values keep the default bound.
    """
    try:
        seconds = int(os.getenv('HOME_TRANSCRIPTION_MAX_AGE_SECONDS', str(DEFAULT_HOME_TRANSCRIPTION_MAX_AGE_SECONDS)))
    except ValueError:
        return DEFAULT_HOME_TRANSCRIPTION_MAX_AGE_SECONDS
    return seconds if seconds > 0 else DEFAULT_HOME_TRANSCRIPTION_MAX_AGE_SECONDS


def home_transcription_deadline_seconds() -> int:
    """New captures get 2h (batch timeliness SLA); invalid or nonpositive values use 2h."""
    try:
        seconds = int(os.getenv('HOME_TRANSCRIPTION_DEADLINE_SECONDS', '7200'))
    except ValueError:
        return 7200
    return seconds if seconds > 0 else 7200


def home_hide_below_floor_rows_enabled() -> bool:
    """Whether Home leaves out short captures under the notes floor."""
    return modes_default_on(HOME_HIDE_BELOW_FLOOR_ROWS_ENV)

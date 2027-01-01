"""The Home row contract: what each listed conversation is to the Home screen.

David's ruling (2026-11-05): noise never shows on Home; anything still being
processed shows as Processing with its current step, and a run of them is one
row. The server knows which rows are which; this projection says so on the
list wire as ``home_step`` so clients stop inferring it from titles.

- ``ready``: finished; may show as its own row.
- ``transcribing`` / ``writing_notes``: still being processed, at that step.
- ``failed``: processing gave up or exceeded the Home wait; default Home hides it.
- ``noise``: finished with nothing worth a Home row: no speech, below floor,
  a stand-in title (first sentence / "Recording · time") that no summary will
  ever replace, or a terminal empty-output block (``empty_output_exhausted`` /
  ``empty_output_lifetime_exhausted``) with no overview or section body and no
  banked receipt or open debt. ``HOME_EMPTY_OUTPUT_NOISE=false`` restores the
  legacy stand-in-title-only rule.

Presentation only: nothing is stored, search and direct links are unaffected,
and a completed curated row (user title, star, folder, photos) is always ``ready``.
Processing rows, including curated ones, have a bounded presentation wait.
The step is independent of the viewer's day: clients show processing on Home
only on the current local day and place older work in Activity instead.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any

from prometheus_client import Counter

from config.home import (
    DEFAULT_HOME_PROCESSING_MAX_AGE_SECONDS,
    home_empty_output_noise_enabled,
    home_processing_max_age_seconds,
    home_step_projection_enabled,
    home_transcription_max_age_seconds,
    home_transcription_queue_hold_enabled,
)
from utils.conversations import recording_state, transcribing_hold
from utils.conversations import home_latency, legacy_empty_wire
from utils.conversations import empty_capture
from utils.conversations.fragment_visibility import held_for_notes, is_completed_below_floor, is_user_curated
from utils.conversations.home_titles import summary_owed, untitled_pending
from utils.conversations.summary_delivery import EMPTY_BLOCKED_REASONS, present, repair_window_closed

READY = 'ready'
TRANSCRIBING = 'transcribing'
WRITING_NOTES = 'writing_notes'
FAILED = 'failed'
NOISE = 'noise'

# Written by database/conversations_v3_processing.py begin_processing when a notes pass begins.
PROCESS_STARTED_FIELD = 'v3_process_started_at'
# What a field mask must read, besides the capture end, to time a processing row (processing_anchor).
WAIT_FIELDS = ('go_recording_state', 'arrival_at', PROCESS_STARTED_FIELD)

# Matches the stamped HOME_TRANSCRIPTION_DEADLINE_SECONDS default and the batch SLA.
LEGACY_TRANSCRIPTION_SECONDS = 2 * 60 * 60


class HomeProcessingAgeReason(StrEnum):
    UNKNOWN = 'unknown'
    INVALID_CONFIG = 'invalid_config'
    MISSING_TIMESTAMP = 'missing_timestamp'
    EXPIRED = 'expired'
    AGED_UNRESOLVED = 'aged_unresolved'


PROCESSING_AGE_TOTAL = Counter(
    'omi_home_processing_age_total',
    'Home processing age decisions per classification, not unique conversations',
    ['reason'],
)


def _value(value: Any) -> Any:
    return getattr(value, 'value', value)


def classify(row: Mapping[str, Any], *, show_held: bool = False, count_processing_age: bool = True) -> str | None:
    """The row's Home step, or None for live rows and when the projection is off.

    Call on the stored read copy, before ``transcribing_hold.project`` rewrites
    status and title for the wire. ``show_held`` is the legacy Home list's
    opt-in for sync pieces held for notes (``held_for_notes``). Disable
    ``count_processing_age`` for synthetic processing states on the wire.
    """
    if not home_step_projection_enabled():
        return None
    if checkpoint := recording_state.state(row):
        if checkpoint in recording_state.STEPS:
            return recording_state.STEPS[checkpoint] or None
    if empty_capture.applies(row):
        return NOISE
    status = _value(row.get('status'))
    structured = row.get('structured') or {}
    title = str(structured.get('title') or '').strip()
    if status in ('processing', 'merging'):
        seconds = home_processing_max_age_seconds()
        if seconds is None:
            if count_processing_age:
                PROCESSING_AGE_TOTAL.labels(reason=HomeProcessingAgeReason.INVALID_CONFIG).inc()
            seconds = DEFAULT_HOME_PROCESSING_MAX_AGE_SECONDS
        # processing_admitted_at is a renewable lease, not an entry clock.
        # processing_anchor picks the stable clock. Never use updated_at or the
        # recording start (started_at) to measure a processing wait.
        anchor = processing_anchor(row)
        if anchor is None:
            if count_processing_age:
                PROCESSING_AGE_TOTAL.labels(reason=HomeProcessingAgeReason.MISSING_TIMESTAMP).inc()
        elif _older_than(anchor, seconds):
            if count_processing_age:
                PROCESSING_AGE_TOTAL.labels(reason=HomeProcessingAgeReason.EXPIRED).inc()
            return FAILED
        # A derived preview outside the live slot still shows its outline.
        # Keep the normal age bound if its source stops reaching the builder.
        if status == 'processing' and row.get('v3_derived') and row.get('tile_state') == 'live' and title:
            return READY
        # A placeholder stamped on a capture stub is not evidence of a transcript.
        return TRANSCRIBING if untitled_pending(structured) else WRITING_NOTES
    if status == 'failed' or row.get('tile_state') == 'failed':
        return FAILED
    if status != 'completed':
        return None
    if str(row.get('user_title') or '').strip() or is_user_curated(row):
        return READY
    if transcribing_hold.applies(row):
        _, presented = transcribing_hold.transcription_presentation(
            transcribing_hold.deadline(row),
            failed=transcribing_hold.failed(row),
        )
        return FAILED if presented == 'failed' else TRANSCRIBING
    if (
        row.get('finalization_status') == 'dead_letter'
        or row.get('summary_retryable')
        or row.get('record_upload_failed')
    ):
        return FAILED
    # The projection stamp records provenance on the row, not in structured, so
    # it does not suppress derived effects through is_server_minimum. Home still
    # needs to see the same provisional row the repair sees.
    provisional = (
        structured.get('title_provenance') == 'server_minimum'
        or row.get('summary_title_provenance') == 'server_minimum'
    )
    empty_output = (
        home_empty_output_noise_enabled()
        and row.get('summary_blocked_reason') in EMPTY_BLOCKED_REASONS
        and not present(structured)
        # A banked receipt or live debt outranks a stale terminal reason: the
        # row recovered, or a late revision re-opened it.
        and not row.get('summary_output_present')
        and not row.get('summary_completed_at')
        and not summary_owed(row)
    )
    if is_completed_below_floor(row) or empty_output or legacy_empty_wire.terminal_noise(row):
        return NOISE
    if provisional:
        # Debt past the repair age gate has no worker coming, so it is not a wait:
        # fall through to the row's settled disposition instead of Writing notes
        # forever (2026-11-30: 115,127 such rows across 3,511 accounts).
        if (summary_owed(row) and not repair_window_closed(row)) or (show_held and held_for_notes(row)):
            return WRITING_NOTES
        if row.get('summary_output_present') or row.get('summary_completed_at'):
            # A real summary landed; read projections may still re-stamp an echo title.
            return READY
        if structured.get('title_provenance') != 'server_minimum' and not row.get('summary_blocked_reason'):
            # Only the batch projection marks the row alone, and only when its
            # transcript text landed. Past the repair age gate it carries no debt
            # and no notes will come, but the speech stays on Home. A blocked row
            # (local-only, BYOK, empty output) keeps its terminal disposition.
            return READY
        # The stand-in title is final: nothing will ever summarize this row.
        return NOISE
    if not title and not str(structured.get('overview') or '').strip() and not row.get('transcript_segments'):
        # A capture whose speech has not landed. Unstamped legacy rows get the same
        # bound the stamped ones have, so none can stay Processing forever.
        if home_transcription_queue_hold_enabled():
            seconds = home_transcription_max_age_seconds()
            anchor = transcribing_hold.wait_started_at(row)
        else:
            seconds = LEGACY_TRANSCRIPTION_SECONDS
            anchor = row.get('finished_at')
        return FAILED if _older_than(anchor, seconds) else TRANSCRIBING
    return READY


def processing_anchor(row: Mapping[str, Any]) -> datetime | None:
    """Capture end, else creation, but never before the audio arrived or the running pass began.

    Go Batch stores a processing row before it transcribes, so a recording a phone
    kept offline for days starts its wait at ``arrival_at``. Writers keep the first
    arrival, so a later pass on the same row counts from ``PROCESS_STARTED_FIELD``.
    """
    captured = next((row[key] for key in ('finished_at', 'created_at') if isinstance(row.get(key), datetime)), None)
    if captured is None:
        return None
    later = (row.get(key) for key in WAIT_FIELDS)
    return max([captured, *(at for at in later if isinstance(at, datetime))], key=_utc)


def _utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment


def _older_than(moment: Any, seconds: float) -> bool:
    if not isinstance(moment, datetime):
        return False
    return (datetime.now(timezone.utc) - _utc(moment)).total_seconds() >= seconds


def project(row: dict[str, Any], *, show_held: bool = False) -> dict[str, Any]:
    """Return a wire copy carrying ``home_step`` (unchanged when there is none)."""
    if recording_state.state(row) in recording_state.STEPS:
        return recording_state.project(row)
    step = classify(row, show_held=True) if show_held else classify(row)
    if step == READY:
        home_latency.observe(row)
    wire = row if step is None else {**row, 'home_step': step}
    return legacy_empty_wire.project(empty_capture.project(wire), noise=step == NOISE)

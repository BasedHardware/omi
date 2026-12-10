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

Failures age out (``HOME_FAILURE_AGE_CUTOFF_ENABLED``, default on): a failure
whose capture ended more than ``HOME_FAILURE_AGE_CUTOFF_SECONDS`` (7 days) ago
presents as ``ready`` when it has content and ``noise`` when it is empty. The
wire copy's v3 ``tile_state``, ``failed``/``processing``/``merging`` status and
``summary_retryable`` follow, so released clients stop presenting it as failed or
processing. Storage, detail reads and retry are unchanged.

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
    home_failure_age_cutoff_enabled,
    home_failure_age_cutoff_seconds,
    home_processing_max_age_seconds,
    home_step_projection_enabled,
    home_transcription_max_age_seconds,
    home_transcription_queue_hold_enabled,
)
from utils.conversations import transcribing_hold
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

# Matches the stamped HOME_TRANSCRIPTION_DEADLINE_SECONDS default and the batch SLA.
LEGACY_TRANSCRIPTION_SECONDS = 2 * 60 * 60


class HomeProcessingAgeReason(StrEnum):
    UNKNOWN = 'unknown'
    INVALID_CONFIG = 'invalid_config'
    MISSING_TIMESTAMP = 'missing_timestamp'
    EXPIRED = 'expired'
    # A failure past the presentation cutoff, presented as ready or noise instead.
    AGED_OUT = 'aged_out'


PROCESSING_AGE_TOTAL = Counter(
    'omi_home_processing_age_total',
    'Home processing age decisions per classification, not unique conversations',
    ['reason'],
)


def _value(value: Any) -> Any:
    return getattr(value, 'value', value)


def classify(row: Mapping[str, Any], *, show_held: bool = False) -> str | None:
    """The row's Home step, or None for live rows and when the projection is off.

    Call on the stored read copy, before ``transcribing_hold.project`` rewrites
    status and title for the wire. ``show_held`` is the legacy Home list's
    opt-in for sync pieces held for notes (``held_for_notes``).
    """
    if not home_step_projection_enabled():
        return None
    if empty_capture.applies(row):
        return NOISE
    status = _value(row.get('status'))
    structured = row.get('structured') or {}
    title = str(structured.get('title') or '').strip()
    if status in ('processing', 'merging'):
        seconds = home_processing_max_age_seconds()
        if seconds is None:
            PROCESSING_AGE_TOTAL.labels(reason=HomeProcessingAgeReason.INVALID_CONFIG).inc()
            seconds = DEFAULT_HOME_PROCESSING_MAX_AGE_SECONDS
        # processing_admitted_at is a renewable lease, not an entry clock.
        # There is no stored processing_started. Capture end is the best stable
        # fallback; created_at covers legacy rows. Never use updated_at or the
        # recording start (started_at) to measure a processing wait.
        anchor = capture_anchor(row)
        if anchor is None:
            PROCESSING_AGE_TOTAL.labels(reason=HomeProcessingAgeReason.MISSING_TIMESTAMP).inc()
        elif _older_than(anchor, seconds):
            PROCESSING_AGE_TOTAL.labels(reason=HomeProcessingAgeReason.EXPIRED).inc()
            return FAILED
        # A derived preview outside the live slot still shows its outline.
        # Keep the normal age bound if its source stops reaching the builder.
        if status == 'processing' and row.get('v3_derived') and row.get('tile_state') == 'live' and title:
            return READY
        # A placeholder stamped on a capture stub is not evidence of a transcript.
        return TRANSCRIBING if untitled_pending(structured) else WRITING_NOTES
    if status == 'failed':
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


def capture_anchor(row: Mapping[str, Any]) -> datetime | None:
    """Capture end, else creation: the stable clock for Home ages (there is no stored failure time)."""
    return next((row[key] for key in ('finished_at', 'created_at') if isinstance(row.get(key), datetime)), None)


def failure_aged_out(anchor: Any) -> bool:
    """Whether a failure anchored at ``anchor`` is past the presentation cutoff; False with the switch off."""
    return home_failure_age_cutoff_enabled() and _older_than(anchor, home_failure_age_cutoff_seconds())


def _has_content(row: Mapping[str, Any]) -> bool:
    structured = row.get('structured') or {}
    return bool(
        str(row.get('user_title') or '').strip()
        or not untitled_pending(structured)
        or str(structured.get('overview') or '').strip()
        or row.get('transcript_segments')
    )


def aged_failure_step(row: Mapping[str, Any], step: str | None) -> str | None:
    """READY or NOISE for a presented failure past the cutoff, else None.

    A row presents a failure when its step is FAILED, its stored status is
    ``failed`` or its v3 tile is ``failed``. Released clients understand both
    replacement steps; no new value goes on the wire.
    """
    if step is None:
        return None
    if step != FAILED and _value(row.get('status')) != 'failed' and row.get('tile_state') != 'failed':
        return None
    if not failure_aged_out(capture_anchor(row)):
        return None
    record_aged_out()
    return READY if _has_content(row) else NOISE


def record_aged_out() -> None:
    """Count one failure presentation suppressed by the age cutoff (rows or attention items)."""
    PROCESSING_AGE_TOTAL.labels(reason=HomeProcessingAgeReason.AGED_OUT).inc()


def _aged_wire(wire: dict[str, Any], step: str) -> dict[str, Any]:
    # Clients also read a stranded processing status (web polls, macOS chip) and
    # summary_retryable (mobile "Summary failed" + Retry); detail keeps the stored row.
    updates: dict[str, Any] = {'summary_retryable': False}
    if _value(wire.get('status')) in ('failed', 'processing', 'merging'):
        updates['status'] = 'completed'
    if wire.get('tile_state') == 'failed':
        updates['tile_state'] = 'done'
        if step == NOISE:
            # The v3 Home's existing hidden marker, as for other empty captures.
            updates['home_hidden'] = True
    return {**wire, **updates}


def _older_than(moment: Any, seconds: float) -> bool:
    if not isinstance(moment, datetime):
        return False
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - moment).total_seconds() >= seconds


def project(row: dict[str, Any], *, show_held: bool = False) -> dict[str, Any]:
    """Return a wire copy carrying ``home_step`` (unchanged when there is none)."""
    step = classify(row, show_held=True) if show_held else classify(row)
    aged = aged_failure_step(row, step)
    if aged is not None:
        step = aged
    elif step == READY:
        home_latency.observe(row)
    wire = row if step is None else {**row, 'home_step': step}
    if aged is not None:
        wire = _aged_wire(wire, aged)
    return legacy_empty_wire.project(empty_capture.project(wire), noise=step == NOISE)

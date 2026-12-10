"""Read-only compatibility for released clients that infer STT from empty titles."""

from typing import Any, Mapping

from config.home import legacy_empty_wire_enabled
from utils.batch_pipeline.empty_transcription import terminal as stt_terminal_empty
from utils.conversations.home_titles import summary_owed
from utils.conversations.summary_delivery import present
from utils.summary_quality import valid_title

TERMINAL_TITLE = 'No summary'


def empty_terminal_result(row: Mapping[str, Any]) -> bool:
    """The Home noise contract, independent of presentation feature switches.

    Summary exhaustion/below-floor decisions alone never settle transcription.
    A validated STT-empty receipt must cover the closed audio and current wait
    generation; renewed summary debt or a recovered summary receipt wins.
    Late speech is evaluated by the normal evidence/fingerprint path.
    """
    return bool(
        row.get('status') == 'completed'
        and stt_terminal_empty(row)
        and not any(
            str(s.get('text') or '').strip() for s in row.get('transcript_segments') or [] if isinstance(s, Mapping)
        )
        and not present(row.get('structured') or {})
        and not row.get('summary_output_present')
        and not row.get('summary_completed_at')
        and not summary_owed(row)
    )


def terminal_noise(row: Mapping[str, Any]) -> bool:
    return legacy_empty_wire_enabled() and empty_terminal_result(row)


def project(row: dict[str, Any], *, noise: bool) -> dict[str, Any]:
    """Keep authoritative noise metadata, but prevent the old empty-text fallback.

    Do not invent a summary, transcript or lifecycle result. A terminal caption
    is used only on affirmative noise, and never replaces a nonempty title.
    Old clients merge list rows by ID.
    """
    if not noise or not legacy_empty_wire_enabled() or not empty_terminal_result(row):
        return row
    structured = row.get('structured') or {}
    if valid_title(structured.get('title')):
        return row
    return {**row, 'structured': {**structured, 'title': TERMINAL_TITLE}}

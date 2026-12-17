"""Stamp a raw batch result without importing the model pipeline into the projection worker."""

from config import historical_tier
from utils.conversations.deterministic_minimum import fallback_title, first_sentence, truncate_on_word_boundary
from utils.conversations.summary_delivery import present


def stamp_batch(row: dict) -> None:
    """Settle automatic work in the same write as the speech. Keep any existing notes or edits."""
    row.update(processing_tier=historical_tier.TIER, terminal_no_derived_effects=True, summary_due_at=None)
    if row.get('idle_backlog'):
        row['idle_backlog'] = None
    row['deferred'] = False
    structured = row.get('structured') or {}
    if row.get('recording') or present(structured):
        return
    row.update(
        summary_blocked_reason='historical_on_open', summary_title_provenance=None, summary_first_pending_at=None
    )
    if not structured.get('title'):
        text = ' '.join(s.get('text') or '' for s in row.get('transcript_segments') or ())
        structured['title'] = truncate_on_word_boundary(first_sentence(text)) or fallback_title(row.get('started_at'))
    if not row.get('user_title'):
        structured['title_provenance'] = historical_tier.TITLE_PROVENANCE
    row['structured'] = structured

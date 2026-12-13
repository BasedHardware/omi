"""Processing policy for the transcript actually joined by assignment."""

from typing import Optional

from config.batch_pipeline import PLACEMENT_RUN_FIELD
from utils.conversations.relevance_rules import deterministic_relevance


def needs_fragment_review(segments: list[dict]) -> bool:
    """Whether the deterministic relevance rules discard this transcript outright.

    Speaker IDs, profiles, and is_user are intentionally not consulted. Even a
    false positive keeps a recoverable transcript, and subsequent content is assessed
    over the entire merged recording, allowing automatic promotion. Everything
    the rules cannot settle stays ``keep`` here and is assessed by the
    relevance step when the sync pipeline processes it.
    """
    verdict, rule = fragment_rule(segments)
    # Segments with no recognized words are unknown content here, not filler:
    # intake keeps them, and the relevance step settles them when processed.
    return verdict == 'discard' and rule != 'empty_transcript'


def fragment_rule(segments: list[dict]) -> tuple[Optional[str], str]:
    return deterministic_relevance(
        [s.get('text', '') for s in segments],
        sum(max(0, s['end'] - s['start']) for s in segments),
    )


def apply_idle_contribution(result: dict, incoming: dict, records: list[dict], survivors: list[dict]) -> None:
    incoming_marker = incoming.get('_batch_idle_marker')
    result.pop('_batch_idle_marker', None)
    existing_marker = result.get('idle_backlog')
    if not existing_marker and not incoming_marker:
        return
    # Only speech actually joined to this row participates. A duplicate
    # receipt and unassigned siblings cannot change the row's spending policy.
    previous = [r for r in records if r.get('transcript_segments')]
    ordinary = any(not r.get('idle_backlog') for r in previous) or (survivors and not incoming_marker)
    if ordinary:
        # A row missing-target placement recovered stays quiet whatever joins it later.
        if existing_marker and not result.get(PLACEMENT_RUN_FIELD):
            result.update(
                idle_backlog=None,
                deferred=False,
                summary_blocked_reason=None,
                processing_tier=None,
                terminal_no_derived_effects=None,
            )
        return
    if existing_marker or not survivors or not incoming_marker:
        return
    result['idle_backlog'] = dict(incoming_marker, conversation_id=result['id'])
    mode = incoming_marker['mode']
    result['deferred'] = mode == 'title_emoji_full_on_open'
    result['processing_tier'] = None
    if mode in ('title_emoji', 'deterministic'):
        result.update(processing_tier='historical', summary_blocked_reason='idle_backlog')

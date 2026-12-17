"""Processing policy for the transcript actually joined by assignment."""

from typing import Optional

from config import historical_tier
from utils.sync import processing_hold
from config.batch_pipeline import PLACEMENT_RUN_FIELD
from utils.conversations.historical_minimum import stamp_batch
from database.conversation_idle_policy import HOME_GATE_REASON as BELOW_WORD_MINIMUM, UNDO_HIDE_REASON
from utils.conversations.relevance_rules import deterministic_relevance
from utils.conversations.v3.word_floor import MIN_HOME_WORDS, text_word_count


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


def undone_anchor(matched: dict, incoming: dict, own_id: str | None) -> bool:
    """Whether this chunk's own anchor is an undone placed card (must never be overwritten or duplicated)."""
    return any(
        cid in (incoming.get('id'), own_id) and raw.get('home_hidden_reason') == UNDO_HIDE_REASON
        for cid, raw in matched.items()
    )


def placed_donors(matched: dict, canonical: str, incoming: dict) -> set[str]:
    """Placed rows a plan must leave out; assignment replans without them.

    A placed row is quiet (the historical tier and the run id). Its speech joins only a row that carries the mark,
    so an ordinary unit next to one starts or joins its own row instead of taking the placed row in. An undone
    placed row is never joined either, so ordinary speech cannot vanish into a hidden card.
    """
    undone = {cid for cid, raw in matched.items() if raw.get('home_hidden_reason') == UNDO_HIDE_REASON}
    if (matched.get(canonical) or incoming).get(PLACEMENT_RUN_FIELD):
        return undone
    return undone | {cid for cid, raw in matched.items() if cid != canonical and raw.get(PLACEMENT_RUN_FIELD)}


def gate_placed_home(result: dict) -> None:
    """Keep a row missing-target placement created off Home while its transcript is under ``MIN_HOME_WORDS``.

    Rechecked on every assignment write to the row (a placed unit or ordinary speech joining it), so the row is
    listed once enough of its chain has landed, whatever order its units arrive in. A hide another rule set stays.
    """
    if not result.get(PLACEMENT_RUN_FIELD):
        return
    if result.get('home_hidden') is True and result.get('home_hidden_reason') != BELOW_WORD_MINIMUM:
        return
    text = ' '.join(str(segment.get('text') or '') for segment in result.get('transcript_segments') or ())
    if text_word_count(text) < MIN_HOME_WORDS:
        result.update(home_hidden=True, home_hidden_reason=BELOW_WORD_MINIMUM)
    elif result.get('home_hidden_reason') == BELOW_WORD_MINIMUM:
        result.update(home_hidden=False, home_hidden_reason=None)


def apply_idle_contribution(result: dict, incoming: dict, records: list[dict], survivors: list[dict]) -> None:
    gate_placed_home(result)
    incoming_marker = incoming.get('_batch_idle_marker')
    result.pop('_batch_idle_marker', None)
    result.pop('_batch_historical_only', None)
    if (survivors and incoming.get('_batch_historical_only')) or any(
        historical_tier.is_historical(row) and not row.get('idle_backlog') for row in records
    ):
        stamp_batch(result)
        if processing_hold.FIELD in result:
            result.update(processing_hold.settlement_patch(result, None))
        return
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

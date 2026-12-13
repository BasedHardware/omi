"""Server minimums retain capture/webhooks but never request derived intelligence.

Use the persisted output marker rather than re-evaluating flags or thresholds:
deferred consumers must agree with the notes decision that actually served.
A later enriched replacement naturally removes this restriction.
"""

from collections.abc import Mapping
from typing import Any


def is_server_minimum(conversation: Any) -> bool:
    structured = (
        conversation.get('structured')
        if isinstance(conversation, Mapping)
        else getattr(conversation, 'structured', None)
    )
    provenance = (
        structured.get('title_provenance')
        if isinstance(structured, Mapping)
        else getattr(structured, 'title_provenance', None)
    )
    return provenance == 'server_minimum'


def _field(conversation: Any, name: str) -> Any:
    return conversation.get(name) if isinstance(conversation, Mapping) else getattr(conversation, name, None)


def _automatic_v3(conversation: Any) -> bool:
    from config.conversations_v3 import quality_guards_enabled

    return bool(
        quality_guards_enabled()
        and _field(conversation, 'v3_derived') is True
        and not _field(conversation, 'manual_end')
    )


def below_minimum_card(conversation: Any) -> bool:
    """A finished automatic v3 card under the Home word minimum (``CONVERSATIONS_V3_QUALITY_GUARDS``).

    Its notes are the outline line plus the short task call; folder, goal and memory calls on it returned
    nothing in the day replays, so it does not buy them. The word count is read again so a card that grew
    past the minimum (a late append) gets the full fan-out on that write even if its reason is stale."""
    from utils.conversations.v3.word_floor import BELOW_MINIMUM_REASONS, MIN_HOME_WORDS, text_word_count

    if not _automatic_v3(conversation) or _field(conversation, 'home_hidden_reason') not in BELOW_MINIMUM_REASONS:
        return False
    segments = _field(conversation, 'transcript_segments') or []
    return sum(text_word_count(str(_field(segment, 'text') or '')) for segment in segments) < MIN_HOME_WORDS


def no_side_calls(conversation: Any) -> bool:
    """No folder or memory call: a server minimum, or an automatic v3 card under the word minimum."""
    return is_server_minimum(conversation) or below_minimum_card(conversation)


def skip_goal_call(conversation: Any) -> bool:
    """Goals are the owner's: no goal call where ``no_side_calls`` holds or no segment is the owner's."""
    if no_side_calls(conversation):
        return True
    segments = _field(conversation, 'transcript_segments') or []
    return _automatic_v3(conversation) and not any(_field(segment, 'is_user') is True for segment in segments)


def intentional_short_clip_minimum(row: Mapping[str, Any]) -> bool:
    """Only the server's floor decision waives a summary; provider faults still owe one."""
    decision = row.get('relevance_decision') or {}
    return (
        is_server_minimum(row)
        and isinstance(decision, Mapping)
        and decision.get('verdict') == 'keep'
        and decision.get('decided_by') == 'rule'
        and decision.get('reason') == 'content_below_floor'
    )


def waive_short_clip_summary_debt(write: dict[str, Any], context: dict[str, Any] | None) -> None:
    """Retire summary debt without the terminal marker that suppresses creation delivery."""
    write['summary_due_at'] = None
    write['summary_processing_lease_until'] = 0
    write['summary_blocked_reason'] = 'content_below_floor'
    if context is not None:
        context['blocked_reason'] = 'content_below_floor'

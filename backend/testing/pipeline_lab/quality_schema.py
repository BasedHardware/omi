"""The fixed metric labels permitted in a quality artifact, including older and partial runs.

The inspector can read these artifacts with the standard library alone.
"""

from math import isfinite
from typing import Any, Mapping

Numbers = dict[str, int | float]

QUALITY_KEYS = frozenset(
    {
        'action_item_duplicate_pairs',
        'action_item_non_latin_count',
        'action_items_from_voice_work_cards',
        'action_items_from_zero_owner_cards',
        'action_items_total',
        'cards_hidden',
        'cards_shown_on_home',
        'cards_total',
        'cards_under_2m',
        'cards_under_30s',
        'compound_title_shown_count',
        'consecutive_repeat_loops_shown',
        'daily_summary_chars',
        'daily_summary_inputs_observed',
        'daily_summary_present',
        'day_memory_duplicate_pairs',
        'day_memory_third_party_count',
        'echo_duplicate_segments_shown',
        'hollow_envelope_shown_count',
        'language_named_title_shown_count',
        'language_or_placeholder_title_shown_count',
        'llm_calls_per_shown_card',
        'llm_calls_total',
        'llm_input_tokens',
        'llm_output_tokens',
        'llm_spend_usd',
        'llm_timed_calls',
        'max_serial_stages_per_card',
        'median_card_duration_s',
        'memories_added',
        'memories_from_zero_owner_cards',
        'memories_total',
        'memory_duplicate_pairs',
        'memory_third_party_count',
        'noop_writes',
        'notes_latency_samples',
        'owner_word_share',
        'p50_notes_latency_ms',
        'p50_title_ttft_ms',
        'p95_notes_latency_ms',
        'p95_title_ttft_ms',
        'pairwise_overlap_minutes',
        'placeholder_or_generic_title_shown_count',
        'r20261026_02_hidden_in_daily_summary',
        'r20261026_02_hidden_with_action_items',
        'r20261026_02_hidden_with_memories',
        'r20261026_02_media_or_bg_shown',
        'r20261026_02_total_leaks',
        'reads',
        'repeat_loops_min3_shown',
        'sections_exceed_segments_shown',
        'short_shown_cards',
        'title_ttft_samples',
        'total_llm_wall_ms',
        'total_words_shown',
        'uncertain_background_promoted_shown',
        'ungrounded_second_person_cards',
        'ungrounded_second_person_rate',
        'writes',
        'zero_owner_dense_label_shown',
        'zero_owner_shown_cards',
    }
)


def numeric_quality(values: Mapping[str, Any]) -> Numbers:
    return {
        key: value
        for key, value in values.items()
        if key in QUALITY_KEYS and type(value) in (int, float) and isfinite(value)
    }

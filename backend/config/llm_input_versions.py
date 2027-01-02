"""Explicit prompt versions for the notes and L1 reuse keys.

The reuse key used to hash about 35 source files, so any deploy that touched one
of them voided every stored notes/L1 hash and re-bought unchanged input. The key
now carries one explicit version per feature instead.

Bump the version when a change can change the model's output for the same input:
prompt text, output schema, or the deterministic shaping that feeds the prompt.
`tests/unit/test_llm_input_prompt_version.py` pins a digest of the prompt sources
per version and fails when they change without a bump, so a missed bump is a red
test rather than stale notes in production.

Model routing and installed pydantic/langchain-core versions are included
independently at runtime and always invalidate reuse when they change.
Do not bump for changes that cannot change the output (logging, metrics, client
construction): those must not re-buy anything.
"""

from __future__ import annotations

NOTES_PROMPT_VERSION = 'notes-22'
# notes-22 bounds long transcripts/photos/notes prompts at 24k chars while keeping <=24k inputs identical; keep completed notes reusable.
# Reject partial action lists on new extractions. Keep completed notes for identical inputs reusable.
# notes-20 excludes withdrawn speech and tasks from prior context. Keep checkpoints for identical inputs.
# notes-19 adds the one-shot output-language script mismatch retry (CONVERSATION_NOTES_LANGUAGE_RETRY_ENABLED) in
# utils/llm/conversation_processing.py and script_counts() in utils/llm/output_language.py. Validated notes-18
# checkpoints for identical inputs stay reusable, so nothing is re-bought.
# notes-18 adds the task ownership and implicit-commitment rules (ACTION_ITEM_OWNERSHIP_RULES_ENABLED). They govern
# new model calls only; validated notes-17 checkpoints for identical inputs stay reusable, so nothing is re-bought.
# notes-17 applies the normalized response language to one-shot and agentic notes, on top of notes-16.
# Keep validated notes-16 and earlier checkpoints for identical inputs reusable: new instructions govern
# new model calls, without rewriting saved titles or re-buying completed notes.
# notes-16 adds a single-subject title rule to OUTPUT_RULES (utils/llm/notes_output_contract.py). It shapes new
# titles only; validated notes-15 checkpoints for identical inputs stay reusable, so nothing is re-bought.
# notes-15 adds the voice-work task rule and the unattributed "Follow-ups mentioned" section to the volatile
# quality_rules (utils/conversations/followups_section.py) and enforces that section after the model reply. Cards whose
# quality_rules change get a distinct input fingerprint; a stored notes-14 reply has no such section, so enforcement
# leaves it unchanged and notes-14 checkpoints for identical inputs stay reusable.
# notes-14 adds optional volatile quality_rules to get_conversation_notes() (CONVERSATIONS_V3_OWNER_PERSPECTIVE_GUARD).
# Guarded calls pass quality_rules in arguments (producing a distinct input fingerprint), while unguarded calls
# keep identical inputs and output, so existing notes-13 checkpoints stay reusable when quality_rules is absent.
# notes-13 only adds the guarded L1 memory prompt to utils/prompts.py; no notes prompt reads it, so notes
# output is unchanged and notes-12 checkpoints stay reusable.
# notes-12 freezes the prompt clock for pinned finalization jobs. Existing
# validated notes-11 checkpoints for identical inputs remain reusable.
# notes-11 scopes background model attempts for Flex and lease handoff.
# Prompt inputs and the output contract are unchanged, so notes-10 checkpoints stay reusable.
# notes-10 fences model admission for backfilled v3 notes during account deletion.
# Admitted calls have the same output contract, so notes-9 checkpoints stay reusable.
# notes-9 strips UUID-only citation units from newly generated notes. Keep
# older versioned checkpoints reusable. The completed V3 detail GET repairs
# stored section bodies and their matching derived overview on read. Other
# fields and cached summaries on other read surfaces keep their saved text.
# notes-8 only lets a stored row's schema-hidden title_provenance read back as
# 'historical_minimum' (models/structured.py); prompt, schema and output are unchanged,
# so notes-7 checkpoints stay reusable and nothing is re-bought.
# notes-7 only defaults a missing participants[].source when stored rows are read back
# (models/structured.py); prompt, schema and output are unchanged, so notes-6 checkpoints
# stay reusable and nothing is re-bought.
# notes-6 adds the v3 (recordings and conversations) notes path: its own model,
# low effort and bounded personal context, all behind v3_models.active(). Output
# for every non-v3 conversation is unchanged, so notes-5 checkpoints stay reusable.
# Unchanged notes-4 checkpoints are filtered locally, not invalidated by the
# quality prompt. Retain the earlier unscaled notes-3 alias.
NOTES_REUSABLE_PREVIOUS_VERSIONS = (
    'notes-21',
    'notes-20',
    'notes-19',
    'notes-18',
    'notes-17',
    'notes-16',
    'notes-15',
    'notes-14',
    'notes-13',
    'notes-12',
    'notes-11',
    'notes-10',
    'notes-9',
    'notes-8',
    'notes-7',
    'notes-6',
    'notes-5',
    'notes-4',
)
NOTES_UNSCALED_PREVIOUS_VERSION = 'notes-3'
L1_PROMPT_VERSION = 'l1-4'
# l1-4 bounds long L1 source text at 24k chars while keeping <=24k inputs identical; keep earlier checkpoints reusable.
# l1-2 adds the joke, self-introduction, insurance and name rules (MEMORY_BIOGRAPHY_GUARD_ENABLED). They govern new
# extractions only: a conversation already extracted under l1-1 from identical input is not re-bought.
# l1-3 adds the unlabelled-owner prompt (MEMORY_L1_OWNER_INFERENCE_ENABLED, default on). The owner-labelled prompt is
# unchanged, so l1-2 and l1-1 checkpoints for identical inputs stay reusable.
L1_REUSABLE_PREVIOUS_VERSIONS = ('l1-3', 'l1-2', 'l1-1')

PROMPT_VERSIONS: dict[str, str] = {
    'notes': NOTES_PROMPT_VERSION,
    'l1': L1_PROMPT_VERSION,
}


def prompt_version(feature: str) -> str:
    """The explicit prompt version for a reuse-keyed feature; unknown features fail closed."""
    try:
        return PROMPT_VERSIONS[feature]
    except KeyError:
        raise ValueError(f'No prompt version registered for feature: {feature}') from None

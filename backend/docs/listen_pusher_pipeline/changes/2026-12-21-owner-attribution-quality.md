# Finalization effects: owner evidence for biography, daily attribution and tasks

Derived effects of finalization ([conversation lifecycle](../conversation-lifecycle.md)) credited the owner with other
people's facts, decisions and tasks (SCA-10325). Each change has a default-on ops kill switch and adds no model call
or Firestore read.

## Change

- **Memories** (`MEMORY_BIOGRAPHY_GUARD_ENABLED`):
  - `quality_levers.MemoryGate` drops an owner biographical claim whose only evidence is one segment not recognised as
    the owner's voice, at any length, as reason `non_owner_biography`. Biography covers the existing identity facts
    plus education, vehicle or property, company and personal insurance. Two or more segments, or one owner segment,
    still count as evidence. Imported text is unchanged.
  - Only that claim is dropped, never the card or its other memories. An owner whose voice is unlabelled can still
    lose a true biographical fact said once.
  - "Has not skied for ten years" and "last skiing was more than ten years ago" now compare as one claim. A different
    number is a `claim_conflict`, which keeps the stored claim as before.
  - The L1 prompt refuses jokes, other speakers' self-introductions and credit-card coverage written as personal
    insurance.
  - Company, product and tool names of two or more words from the owner's vocabulary replace a same-sounding form in
    the memory text ("Face Hardware" becomes "Based Hardware"). The term must already be in the vocabulary. Evidence
    quotes stay verbatim.
- **Daily summary** (`CONVERSATIONS_V3_DAILY_OWNER_SHARE`): an episode with recognised owner speech carries
  `owner_share`, the owner's part of its words. Below 0.30 the prompt asks for neutral attribution. An episode with no
  recognised owner speech carries no share, because a missing label is not evidence of absence.
- **Tasks** (`ACTION_ITEM_OWNERSHIP_RULES_ENABLED`): one-shot notes, agentic notes and short v3 tasks get rules that
  leave another speaker's task out, keep the owner's implicit work commitments and skip casual group logistics.

Prompt versions move to `notes-18` and `l1-2`. Earlier checkpoints for identical inputs stay reusable.

## Readback

- `omi_memory_gate_dropped_total{reason="non_owner_biography"}`

Rollback: set a switch to `false`. Nothing already written is changed or backfilled.

# Finalization effects: corroborated memories, specific calendar links, no stale tasks

Three derived effects of finalization ([conversation lifecycle](../conversation-lifecycle.md)) wrote things the
owner never said or did. The fixes are deterministic, each behind its own default-on ops kill switch. Evidence came
from one owner's week of feedback (2026-12-07..14).

## Change

- **Memories** (`MEMORY_SOURCE_GUARD_ENABLED`, `MEMORY_CLAIM_DEDUPE_ENABLED`):
  - L1 admission (`l1_admission.skip_reason`) skips a `voice_work` card. Dictation to an agent is the owner's work,
    not a fact about the owner, so no extraction runs and no write or empty replacement follows.
  - `quality_levers.MemoryGate` drops three kinds of candidate:
    - A candidate that names no person and prescribes ("The game should…"), as reason `spec`.
    - A residence, origin, tenure, employer, age or marital fact about the owner whose only evidence is one transcript
      segment shorter than 3 s (invented example: "lives in Portugal" from a 2.0 s garbled segment), as reason
      `uncorroborated_identity`.
    - An unstructured candidate whose first clause restates, or changes only the number in, a claim of the same subject
      already in the owner's recent memories, as reason `claim_duplicate` or `claim_conflict`. Invented examples:
      Pinterest stored twice, or a tenure of four vs seven months.
- **Calendar links** (`CALENDAR_LINK_SPECIFICITY_ENABLED`): only on the automatic link path (`_enrich_meeting_context`
  through `select_overlapping_calendar_event` and `select_overlapping_meeting`):
  - Overlapping events rank by window overlap over union.
  - An event longer than 3 h that the card covers less than half of is never linked.
  - A remote-call event is linked to a non-call, non-desktop card only when the transcript shares a title or attendee
    word.
  - The meeting active when a recording started (listen's stamp and the desktop Redis mapping) passes the same rules at
    enrichment, with the finished conversation. A refused one is cleared and overlap linking decides. These count as
    `source="stamp"` and `source="mapped"`.
  - The discard override, failed-finalization retain check and manual link endpoint keep longest-overlap selection.
- **Tasks** (`ACTION_ITEM_CREATION_AGE_GUARD_ENABLED`): `_write_action_items` returns before any write, refresh or
  delete when an automatic trigger processes a conversation that ended more than 3 days ago. It uses the same window
  and conversation end time as the #28517 export guard (`task_export_age`). `USER_REPROCESS`, `MERGE` and
  `FIRST_OPEN` still create tasks.

## Readback

- `omi_memory_l1_skipped_total{reason="voice_work"}`
- `omi_memory_gate_dropped_total{reason}`
- `omi_calendar_link_rejected_total{source,reason}`
- `omi_task_auto_create_skipped_total{trigger}`

Rollback: set a switch to `false`. Nothing already written is changed or backfilled.

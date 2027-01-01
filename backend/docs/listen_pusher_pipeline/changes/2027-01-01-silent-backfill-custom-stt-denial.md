## Silent backfill refuses custom-STT budget denial (stuck backfill)

[Stuck backfill](../sync-and-recovery.md) recovery of a substantive stale `in_progress` Omi
recording that used custom STT, with no prior finalization job and no stored summary, could hit
the custom-STT Omi-paid post-processing denial (for example an inactive subscription) while the
funded-processing gate was off. Main then stored the row `completed` with a deterministic
title-only structure and `terminal_no_derived_effects`, and the run journal recorded the recovery
as successful even though no summary was produced.

`_process_conversation_steps` now raises `RecoveryStructureUnavailableError` on that branch when
the trigger is `SILENT_BACKFILL`, before any persistence, matching the funded-budget denial
behavior: the row keeps its in-progress content and lifecycle status untouched, and the existing
finalization dead-letter path (`recovery_structure_unavailable`) owns the terminal disposition.
Regular capture and every other trigger keep the completed transcript-only store; the credit
checks, entitlement policy and retry behavior outside this branch are unchanged. No flag was
added and no existing flag changed state.

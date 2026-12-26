# Keep late live words through Finish

An ordinary live append could land between the finalizer's read and save. Its
stale result could replace those words. The [live write](../conversation-lifecycle.md#end-checkpoint)
now advances the existing revision during processing or after completion and
keeps the recording a live sync target. Replay filtering happens before this
decision, including when a word joins an existing speaker turn.

The worker keeps its bounded revision retry. A second lost inline save rolls
back admission and returns a retryable 503. A completed recording's eligible
late words and notes refresh commit together. The outbox sweep can recover a
missed wake. On a recording already held for pendant sync, an automatic
Finish can use the remaining late refresh for a short tail. The change adds
no flag or wire field. V3 and batch ownership remain unchanged.

Regression coverage lives in
[transaction tests](../../../tests/unit/test_sync_lineage_live_fences.py) and
[inline Finish tests](../../../tests/unit/test_conversation_search_date_validation.py).

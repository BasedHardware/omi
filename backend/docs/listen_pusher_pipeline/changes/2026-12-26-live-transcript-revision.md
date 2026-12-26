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

Live and sync End tails share the same
[refresh budget](../../../utils/enrichment/tail_refresh.py). After a lease starts,
the quiet period doubles from 10 seconds to at most 600 seconds. The outbox
keeps the last 12 lease times across acknowledgments. Each conversation can
start at most six automatic tail refreshes in a rolling 30 minutes and twelve
in 24 hours. Failed or superseded starts count. New words save immediately.
During continuous speech, a refresh becomes due 30 minutes after the first
unclaimed word, subject to those same limits. Once speech stops, a single
refresh covers all remaining words at the next legal slot. A provider error
does not establish whether earlier work was billed, so it keeps its slot.

An existing first-summary deadline always takes priority. Both producers
carry the stored summary status into the same queue entry so a recording
that already has notes uses the refresh budget. Ordinary sync, manual
reprocessing and user-requested merges retain their own admission rules.

`omi_enrichment_tail_starts_per_conversation` samples each rolling count on a
committed lease. `omi_enrichment_tail_limited_total` counts committed deferrals
by limiting window. Neither metric carries conversation or user identifiers.

Regression coverage lives in
[transaction tests](../../../tests/unit/test_sync_lineage_live_fences.py),
[queue tests](../../../tests/unit/test_outbox_firestore.py) and
[inline Finish tests](../../../tests/unit/test_conversation_search_date_validation.py).

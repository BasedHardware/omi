# 2026-12-01: a silent manual Finish row is never summarized

## What changed

#26858 gives a validated manual Finish with no speech a terminal Home row (`utils/conversations/v3/silent_finish.py`):
`terminal_no_derived_effects: true`, empty `transcript_segments`, title "No speech detected".

`utils/conversations/v3/summary.summary_eligible` used to accept that row, because it has `manual_end=True` and
`kind='conversation'`. Opening it through the summary stream or wait route could then start paid notes on an empty
transcript and replace the empty-state title.

`summary_eligible` now refuses a v3-derived row that is marked `terminal_no_derived_effects` **and** has no transcript.
Other rows carrying the marker keep their transcript and their existing eligibility, unchanged:

- budget-waiting rows;
- recovery minimum rows.

Every stream, wait and background path already consults `summary_eligible`, so none of them can start notes for the
silent row.

## Rollout and flags

There is no flag. The refused row has no speech to summarize, so there is nothing to roll back to. No new reads,
writes or model calls; it only removes possible model calls.

## Verification

- `tests/unit/test_conversations_v3_stream.py::test_silent_manual_finish_row_is_never_summarized` covers the silent
  row (refused), the same row without the marker (eligible), and a terminal row with speech (eligible).
- The v3 stream, engine and historical-open suites pass.

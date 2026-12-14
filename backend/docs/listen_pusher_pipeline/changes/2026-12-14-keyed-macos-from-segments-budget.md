# Keyed macOS from-segments uploads get the iOS worker budget

Date: 2026-12-14

A keyed macOS upload used the 25-second HTTP budget for the notes work itself.
Longer recordings lost their notes at 25 seconds, the claim went back to
`in_progress`, and every retry repeated the same work from the start.

Keyed macOS uploads now follow the [keyed iOS path](2026-11-28-keyed-ios-from-segments-budget.md):
the HTTP wait still ends at 25 seconds with the same retryable 503, and the
admitted worker keeps its claim for up to 300 seconds. A retry gets
`from_segments_processing_in_flight` while the worker runs and a 200 with the
stored conversation after it. A stale macOS claim (15 minutes without a lease
renewal) is reclaimed with the stored transcript instead of being deleted.

macOS has its own executor, `macos_from_segments`, with eight workers and four
queue slots, so long Mac notes cannot hold up iOS or other uploads. Work that
gets no slot within the HTTP budget answers the same 503 as before and holds
no claim.

`FROM_SEGMENTS_CONTINUED_PROCESSING_MODE` keeps its meaning: it selects the
async notes path for its cohort and is not needed for this budget.

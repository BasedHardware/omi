# Review Firestore adapter

| Rule | Test |
| --- | --- |
| Project refs stay owner scoped, retain document order, and exclude stale generations and cancelled records | `TestFencedReviewReads` |
| Open loops use yesterday's fallback only when the resolved day's document is absent | `TestFencedReviewReads` |
| Account deletion prevents project reads | `TestFencedReviewReads` |
| A journal change that names a deleted conversation in its refs, edits or transcript correction is hidden | `TestJournalHidesChangesFromDeletedConversations` |
| The journal cursor follows stored rows, so paging passes hidden changes without a gap or a repeat | `TestJournalPagesAcrossDeletedConversations` |
| A deletion marker that cannot be read fails the journal page | `TestJournalFailsWhenAMarkerCannotBeRead` |

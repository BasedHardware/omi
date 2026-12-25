# Review Firestore adapter

| Rule | Test |
| --- | --- |
| Project refs stay owner scoped, retain document order, and exclude stale generations and cancelled records | `TestFencedReviewReads` |
| Open loops use yesterday's fallback only when the resolved day's document is absent | `TestFencedReviewReads` |
| Account deletion prevents project reads | `TestFencedReviewReads` |
| A journal change that names a deleted conversation in its refs, edits, transcript correction or cleanup evidence is hidden. A rewritten or merged memory is hidden only when all its conversations are deleted | `TestJournalHidesChangesFromDeletedConversations` |
| A retired or superseded memory is hidden when all conversations of the target are deleted, a merge when all conversations of the merged memories are. Every other row is returned complete | `TestJournalHidesMemoryCleanupsFromDeletedConversations` |
| Speech quoted by a change that names no conversation is left out of the answer with its title and reason. Nothing is written | `TestJournalLeavesOutSpeechFromAnUnnamedConversation` |
| The journal cursor follows stored rows, so paging passes hidden changes without a gap or a repeat | `TestJournalPagesAcrossDeletedConversations` |
| A page with nothing to show is read past, so the first answer has live changes and a full walk returns each one once | `TestJournalReadsPastHiddenPages` |
| One request reads at most ten hidden pages, then returns an empty page with its cursor, and reads the profile once | `TestJournalStopsAfterTenHiddenPages` |
| A deletion marker that cannot be read fails the journal page | `TestJournalFailsWhenAMarkerCannotBeRead` |

# Review Firestore adapter

| Rule | Test |
| --- | --- |
| Project refs stay owner scoped, retain document order, and exclude stale generations and cancelled records | `TestFencedReviewReads` |
| Open loops use yesterday's fallback only when the resolved day's document is absent | `TestFencedReviewReads` |
| Account deletion prevents project reads | `TestFencedReviewReads` |
| A journal change that names a deleted conversation in its refs, edits, transcript correction or cleanup evidence is hidden. So is one that shows a rewritten or merged memory with a deleted conversation and none left | `TestJournalHidesChangesFromDeletedConversations` |
| A deleted conversation can have shared its recording, and a line, a title or an overview, with the one a change quotes. A change keeps the words as they were, so each change of the living conversation from before that deletion is hidden. An edit stores what stood there before it, so the changes until a day after the conversation was cleaned (`v3_clean_of_deletions`, `v3_cleaned_at`) are hidden too: every one while it is not and the deleted time reaches into it, or the deletion still has to be compared with it (`v3_beside_unchecked` on the marker). A deletion elsewhere in the recording hides those until a day after it. A mark that names no line hides nothing, and a merge is no deletion. A quoted conversation that is neither stored nor deleted counts as lost: its changes from before the newest deletion are hidden. Costs no read for a conversation without recordings, and at most 5,000 recordings and 5,000 markers a page | `TestJournalHidesOldChangesOfAConversationBesideADeletion`, `TestJournalWaitsForTheComparison`, `TestJournalHidesTheFirstDayAfterADeletionBeside`, `TestJournalFailsWhenTheRecordingCannotBeRead`, `TestDeletedBesideReadsALimitedNumber` |
| A memory cleanup is hidden when the old or the new memory has a deleted conversation and none left. An ordinary cleanup is returned complete | `TestJournalHidesMemoryCleanupsFromDeletedConversations` |
| Speech quoted by a change that names no conversation is left out of the answer, with its title and reason, when a conversation was deleted since, counted from a day before the change. Otherwise the change is returned complete. Nothing is written | `TestJournalLeavesOutUnnamedSpeechAfterADeletion` |
| The journal cursor follows stored rows, so paging passes hidden changes without a gap or a repeat | `TestJournalPagesAcrossDeletedConversations` |
| A page with nothing to show is read past, so the first answer has live changes and a full walk returns each one once | `TestJournalReadsPastHiddenPages` |
| One request reads at most ten hidden pages, then returns an empty page with its cursor, and reads the profile once | `TestJournalStopsAfterTenHiddenPages` |
| A deletion marker that cannot be read fails the journal page, with a retryable 503 when a retry can help | `TestJournalFailsWhenAMarkerCannotBeRead` |

# Review Firestore adapter

| Rule | Test |
| --- | --- |
| Project refs stay owner scoped, retain document order, and exclude stale generations and cancelled records | `TestFencedReviewReads` |
| Open loops use yesterday's fallback only when the resolved day's document is absent | `TestFencedReviewReads` |
| Account deletion prevents project reads | `TestFencedReviewReads` |
| A journal change that names a deleted conversation in its refs, edits, transcript correction or cleanup evidence is hidden. So is one that shows a rewritten or merged memory with a deleted conversation and none left | `TestJournalHidesChangesFromDeletedConversations` |
| A memory cleanup is hidden when the old or the new memory has a deleted conversation and none left. An ordinary cleanup is returned complete | `TestJournalHidesMemoryCleanupsFromDeletedConversations` |
| Speech quoted by a change that names no conversation is left out of the answer, with its title and reason, when a conversation was deleted since, counted from a day before the change. Otherwise the change is returned complete. Nothing is written | `TestJournalLeavesOutUnnamedSpeechAfterADeletion` |
| The journal cursor follows stored rows, so paging passes hidden changes without a gap or a repeat | `TestJournalPagesAcrossDeletedConversations` |
| A page with nothing to show is read past, so the first answer has live changes and a full walk returns each one once | `TestJournalReadsPastHiddenPages` |
| The first answer is never empty with more behind it: one request reads past every hidden page, and asks for a retry if that takes too long. It reads the profile once | `TestJournalReadsPastEveryHiddenPage` |
| A request starts no further page after 1,000 reads or 8 seconds. The next try reads the newest page anew and goes on where the last one stopped, for 10 minutes | `TestJournalStopsAtItsReadsAndTheNextTryGoesOn` |
| Each try gets at least one page further, also from a later page that names no next one. Without the cache a try starts over | `TestJournalGetsFurtherWithEverySlowTry`, `TestJournalGoesOnFromALaterPageWithoutAnotherOne`, `TestJournalSearchDoesNotNeedItsCache` |
| A row that can't be read is not forgotten between two tries | `TestJournalRemembersADamagedRow` |
| A change that names a conversation is hidden when that one, or the one it was merged into, is gone or set aside, and when it was imported again after the change | `TestJournalFollowsTheConversationThatAChangeNames` |
| A quote without a named conversation stays only if exactly one conversation has its start and title and may be shown | `TestJournalShowsAnUnnamedQuoteOnlyWhileItsConversationIsThere` |
| A deletion marker that cannot be read fails the journal page, with a retryable 503 when a retry can help | `TestJournalFailsWhenAMarkerCannotBeRead` |

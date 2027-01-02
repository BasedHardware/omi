# Staged-task Firestore reader

`TestGenerationAndTenantScope` covers tenant isolation, generation filtering, inventory cursors and the account deletion fence.

`TestCandidatesHideOnlyWhenEveryConversationIsDeleted` covers deleted, live, mixed, merged and missing sources, offset paging across hidden rows and marker read counts. `TestSuggestedHidesDeletedSourcesAndKeepsAnswers` covers the Suggested list, including answers and mutes that outlive their conversation. `TestStagedTasksHideRowsFromDeletedConversations` covers legacy rows, the Candidates that stand for them and paging. `TestCandidatesFromStagedTasksHideOnEveryRoute` covers Candidates that stand for legacy rows, with their own conversations or without, and that all four routes agree. `TestCandidatesFailWhenAMarkerCannotBeRead` covers a marker that cannot be read: a retryable 503 on all four routes.

`TestCandidateVisibilityFollowsItsConversations` and `TestLegacyRowVisibilityFollowsItsConversation` cover merged, quarantined, locked and withdrawn conversations, and Candidates with several sources. `TestStagedReadsFailWhenAConversationCannotBeRead` covers a conversation that cannot be read. `TestStagedReadsAtTheRowLimit` covers each collection at 5,000 rows, which answers, and past it, which answers 503.

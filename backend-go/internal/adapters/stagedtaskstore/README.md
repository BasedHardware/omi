# Staged-task Firestore reader

`TestGenerationAndTenantScope` covers tenant isolation, generation filtering, inventory cursors and the account deletion fence.

`TestCandidatesHideOnlyWhenEveryConversationIsDeleted` covers deleted, live, mixed, merged and missing sources, offset paging across hidden rows and marker read counts. `TestSuggestedHidesDeletedSourcesAndKeepsAnswers` covers the Suggested list, including answers and mutes that outlive their conversation. `TestStagedTasksHideRowsFromDeletedConversations` covers legacy rows, the Candidates that stand for them and paging. `TestCandidatesFailWhenAMarkerCannotBeRead` covers a marker that cannot be read, on all four routes.

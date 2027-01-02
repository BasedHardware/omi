# Goals Firestore adapter

| Rule | Test |
| --- | --- |
| A canonical create replays its original result. Changed commands or stale generations conflict. | `TestCanonicalCreateReplayAndGeneration` |
| Receipt hashing matches Python's canonical serializer. | `TestRequestHashMatchesPython` |
| Concurrent events receive distinct sequences. Retry replays the event and metric history uses the owner's date. | `TestProgressJournalConcurrentReplayAndLocalHistory` |
| A full focus set requires replacement. Ending with detach clears both kinds of relationship. | `TestFocusReplacementAndLifecycleDetach` |
| Daily scores use due dates, weekly uses creation dates and deleted tasks are excluded. | `TestScoresUseDueDayAndCreatedWeek` |
| An account deletion marker fences both reads and writes. | `TestDeletionRefusesFencedReadAndWrite` |
| The mounted endpoint returns legacy aliases and only serves the authenticated owner's goals. | `TestGoalHTTPCompatibility` |
| Linked tasks of a goal or a workstream leave with their source conversation. One from a locked conversation stays as a locked preview. Only evidence survives a merge, as in Python. | `TestLinkedTasksFollowTheirSourceConversations` |
| A progress event leaves when it cites a withheld or locked conversation, or when all it cites are deleted. | `TestProgressEventsFollowTheirSourceConversations` |
| A conversation that tasks and events both cite is read once. | `TestGoalDetailReadsASharedSourceOnce` |
| A source that cannot be read answers 503, never a partial list. | `TestGoalReadsFailWhenASourceCannotBeRead` |

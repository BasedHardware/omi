# User data write adapter

Only evidence ingestion is registered from the [user data mutations](../../../docs/ports/userdatawrite/DESIGN.md).

| Behavior | Tests |
| --- | --- |
| Import retries and concurrent submissions | TestConcurrentImport |
| Deletion fences and conversation deletion | TestFence, TestConversationDelete |

Import attempts commit each artifact before the run. Conflicts refresh run ID,
state and timestamp only. The run creation and increment are separate fenced
transactions. The latter uses two writes in one commit for counters and time.
Retries can therefore deduplicate artifacts from a partial attempt. Ingestion
creates no product memory, search outbox entry or graph.

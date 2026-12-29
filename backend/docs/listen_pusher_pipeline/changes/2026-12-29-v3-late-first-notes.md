# Save overdue first notes quietly

A card can finish on time and wait for its first notes. The [recovery rule](../conversations-v3.md#recovery-task-origin)
also applies when a pending summary runs, a finalization job retries or the card opens. If the newest
words were ready more than a day ago, the notes transaction stores `v3_quiet_repair` before derived
effects run. The card stays visible and editable. A recent upload
still gets an ordinary announcement. Requested merges and reprocessing keep their existing behavior.

The existing repair mark blocks notifications, task creation, apps and webhooks. Reverting the change
leaves marked cards quiet. The hermetic conversation processing tests cover Home visibility and delivery.

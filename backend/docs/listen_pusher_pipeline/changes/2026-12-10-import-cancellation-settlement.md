# Import cancellation settlement

Contract: [Import job cancellation acknowledgement](../sync-and-recovery.md#import-job-cancellation-acknowledgement).

Import cancellation now separates acceptance from worker completion. A transaction cancels only a
pending/processing job; cancelling a processing job also sets `cancellation_pending=true`. Both
transcript and Limitless workers claim only pending jobs with a unique worker ID. Only that worker
may acknowledge cancellation, atomically with its final counters. A stale/rejected invocation cannot
restart the job, fail another owner, or delete the active worker's upload. Limitless checks cancellation
before every file and uses conditional writes for progress and terminal status.

A cancelled transcript task drains its start claim for at most five seconds. An unknown claim result
preserves the upload and job state. Shutdown during an in-flight file does not certify counters;
failed/crashed acknowledgement remains pending. Successfully imported conversations are retained.
The client preserves history on read failure and bounds settlement polling to twenty three-second
reads, with manual Refresh afterward. Pending never silently becomes a verified terminal count.

## Rollout and compatibility

Deploy the backend before the new client. Old clients ignore the additive boolean; old records and
old backend receipts default to false. Drain old importer workers during backend rollout: they do
not know the acknowledgement contract. A cancelled job left by an old/crashed worker can remain
pending and needs an operator to verify its outcome; this change does not invent a final receipt or
run recovery against customer imports. No flag, production data migration, or deployment is included.
The Python import handlers are not listed in `backend-go/docs/port-map.yaml`.

## Verification

Transaction and worker tests cover final counters, stale owners, failed acknowledgement, cancellation
before start/during a file/at terminal write, bounded shutdown claim drain, and duplicate-worker file
ownership. Flutter production-widget/loopback tests cover settlement, bounded refresh, retained rows,
retry and stale polling. See the PR's exact commands and UI evidence for results.

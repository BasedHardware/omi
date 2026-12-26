## First task capture survives worker restarts

The Python finalizer previously submitted the first task write to an in-memory executor.
The job could finish while capture was still running, and a restart after the notes commit
left the next delivery with no task work to run.

[The finalization contract](../conversation-lifecycle.md#first-task-capture) now covers
first delivery and replay. This rolls out with the Python worker without a new flag or
backfill. The regression cases in `TestFinalizationTaskCapture` cover capture
failure, worker loss, downstream failure, lazy rollout changes, reprocessing, and deletion before replay.

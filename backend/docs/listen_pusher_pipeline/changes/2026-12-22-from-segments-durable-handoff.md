# From-segments uploads finish in the durable finalization job

Date: 2026-12-22

The upload ran every model call inside the HTTP request, with a 25-second
request budget, per-client worker pools and a continuation mode behind a percent
rollout. Slow notes answered 503 and each client retried until a worker happened
to finish.

The request now stores the transcript and admits the finalization job, then waits
up to 20 seconds for the result. The pools, budgets, continuation mode and timing
event are removed. A slow upload still answers the same 503 with `Retry-After`,
but the job runs once, survives a process kill and is retried by its own queue.

The 503 stays because the shipped iOS on-device runner stores whatever a 200
returns. Answering 200 while the notes are still being written needs a client
that refreshes a processing snapshot first.

Behaviour that now matches every other finalized conversation: apps that trigger
on conversation creation receive uploaded recordings, and a failed job is retried
or dead-lettered instead of deleting the uploaded row.

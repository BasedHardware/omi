# Terminal privacy refusals in durable finalization

The [finalization worker](../conversation-lifecycle.md#21-durable-finalization-ownership) now closes a leased job as fenced when batch registration refuses server results. It records `batch_privacy_blocked` and returns HTTP 200 `dropped` without spending a processing attempt or dead-lettering the job. An existing completed fanout receipt survives replay.

The existing privacy check still owns the five-minute refresh window. The worker adds no read or retry. This ships with backend-sync without a flag. Revert the change to restore generic retries. SCA-5952 covers the incident and post-release log check.

# Check the stored object before sending a waiting file

The [batch pipeline](../batch-pipeline.md) checks the staged generation when it
selects waiting audio and again at dispatch. A temporary lock that preserves
the owner's recording is compatible with processing. If the check cannot finish,
keep the staged file and return reserved minutes. Retry under the existing
allowance review or worker schedule, with a limit of three dispatch pauses.

The Go tests in sessionstore, batchobjects and workerd use synthetic recordings.
No flags, schema changes or rollout are included.

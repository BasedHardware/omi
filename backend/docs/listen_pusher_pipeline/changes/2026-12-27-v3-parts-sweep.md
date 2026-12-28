# Run transcript cleanup on its own

The [internal route](../conversations-v3.md#transcript-cleanup) lets Scheduler count consecutive
successful attempts independently of the full sweep. Check the dedicated job's HTTP results.
Both routes contribute to the same phase counters. Setup has 15 seconds and cleanup has 45.

Discovery advances a shared checkpoint in a transaction. If two runs find the same marker,
each transaction reads the current marker, parent and account deletion state before deleting
any expired part. A part still in the manifest survives. The emulator test in
`tests/integration/test_go_written_retirement_firestore.py` resumes a stale pass after the other commits.

The [job](../../runbooks/conversations-v3.md#recovery-sweep) starts paused and uses the existing
invoker and reclamation switch. Pausing it leaves the full sweep unchanged.

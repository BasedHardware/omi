# The oldest-job alert no longer counts healthy waits for missing audio

A finished recording whose server-batch archive is still open waits as a `queued` job, for days if its audio
never comes (`2026-12-13-finalization-open-archive-recheck.md`). One such wait kept
`omi-capture-oldest-nonterminal` firing and hid a really stuck job behind it.

`listen_finalization_oldest_nonterminal_age_seconds` now skips a wait while its recheck is on time, also during
the first 2 minutes of the recheck itself. A wait that stopped being rechecked, or whose worker hangs, counts as old.

The alert now reads only the listener pod with the newest summary. A pod that loses the lease keeps its last age, and
that alone kept the alert firing for hours after the job was gone. If the newest pod disappears, its last age counts for
up to 30 minutes or until another pod publishes, so a crash does not restart the hold. The one-hour limit, the 15-minute
hold and the severity are unchanged.

Two new gauges keep the waits visible in their own Resilience / Fallbacks panel, and the warning
`omi-finalization-archive-waits` fires when one waits over 24 hours or more than 50 wait, for 1 hour:
`listen_finalization_archive_waits` and `listen_finalization_oldest_archive_wait_age_seconds`.

Rules, read cap and cap behavior: `../../listen_finalization_jobs.mdx` ("Reconciliation and runbook").

No flag and no new Firestore index. The gauges come from the process that runs the finalization reconcile loop, so
the change takes effect when that service is deployed. The Go worker is unchanged.

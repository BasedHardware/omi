# The oldest-job alert no longer counts healthy waits for missing audio

A finished recording whose server-batch archive is still open waits as a `queued` job, for days if its audio
never comes (`2026-12-13-finalization-open-archive-recheck.md`). One such wait kept
`omi-capture-oldest-nonterminal` firing and hid a really stuck job behind it.

`listen_finalization_oldest_nonterminal_age_seconds` now skips a wait while its recheck is on time. A wait that
stopped being rechecked still counts as old. The alert, its one-hour limit and its expression are unchanged.

Two new gauges keep the waits visible on the Resilience / Fallbacks dashboard:
`listen_finalization_archive_waits` and `listen_finalization_oldest_archive_wait_age_seconds`.

Rules, read cap, cap behavior and read reuse: `../../listen_finalization_jobs.mdx` ("Reconciliation and runbook").

No flag and no new Firestore index. The gauges come from the process that runs the finalization reconcile loop, so
the change takes effect when that service is deployed. The Go worker is unchanged.

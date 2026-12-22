# Open server-batch archives are rechecked hourly after the first hour

A finalization job that waits on an open server-batch archive is rechecked every
10 seconds for the first 10 minutes, every minute until the first hour, and then
every hour. Before, the one-minute recheck had no end.

Why: one reconcile pass takes 100 due jobs (500 when the oldest is more than
5 minutes late). Thousands of rows whose socket never commits audio could each be
due every minute, fill those passes, and hold up every other retry.

What stays the same: the wait still uses no processing attempt, and an open
archive alone never dead-letters the conversation, so no audio is given up.

Trade-off: nothing wakes the job early. Not a late audio commit, not the archive
close, and not a second Finish. A conversation whose socket was silent for more
than an hour can therefore get its summary up to an hour after its audio arrives.

Known from #28445 and unchanged here: such a job never ends on its own, so the
`omi-capture-oldest-nonterminal` alert counts its age and keeps firing.

No flag. The Go worker keeps its own archive retry policy.

Check after serving on backend-sync: once a day, count queued jobs with
`last_failure_code = live_archive_uncommitted` and `live_archive_wait_started_at`
more than an hour ago.

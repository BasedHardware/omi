# Retry All and older failed recordings

[Home failure age](../conversation-lifecycle.md#home-failure-age-cutoff) now
measures unresolved failures without retiring them by capture date. The existing
flag controls the age counter. Permanent class 11 expiry is unchanged.

[Retry All](../../pending-work.md) bounds the read and reserves at most three
operations per key, so three serial 165 s reprocesses fit the 600 s POST
timeout. Never-tried rows go first, and the key rotates the rest, so rows that
keep failing cannot starve the others. It reports additional candidates in the
read as `remaining` so released clients keep the same three operation states. This ships with the
backend. Replaying a key returns its saved batch, including the original count.

[HTTP and transaction tests](../../../tests/unit/test_pending_work.py) cover
the read limits, operation schema, mixed results and replay.

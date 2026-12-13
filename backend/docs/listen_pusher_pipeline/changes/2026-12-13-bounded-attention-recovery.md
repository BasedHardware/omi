# Retry All and older failed recordings

[Home failure age](../conversation-lifecycle.md#home-failure-age-cutoff) now
measures unresolved failures without retiring them by capture date. The existing
flag controls the age counter. Permanent class 11 expiry is unchanged.

[Retry All](../../pending-work.md) bounds the read and reserves at most five
operations per key. It reports additional candidates in the read as `remaining`
so released clients keep the same three operation states. This ships with the
backend. Replaying a key returns its saved batch, including the original count.

[HTTP and transaction tests](../../../tests/unit/test_pending_work.py) cover
the read limits, operation schema, mixed results and replay.

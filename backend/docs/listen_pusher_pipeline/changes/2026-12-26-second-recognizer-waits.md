# A held unit waits for its second recognizer

A unit held after an empty first answer gets one call of a second recognizer (quarantine recovery). Before each request
the marks of the recording are read, so that deleted audio is not sent. If that read failed at the second call, the unit
was `failed_held` for good: the first call had been paid, so the attempt was closed like any other failure. The reads
fail in bursts of some minutes.

Now such a unit goes back to the ordinary wait (`recovery_state=prepared`, the pauses of the wake) with the answer of the
first recognizer on it (`recovery.first_answer`). Later only the second one is asked.

- The first recognizer is never asked again and never metered again.
- Each try reads the deletion marks before the download and again inside the request. A recording deleted during the wait
  ends as before: `failed_held`, nothing sent.
- The claim of the second call says whether its billable request left (`recognizers.soniox.sent`, written before the first
  byte; if it cannot be written, the request does not leave). So a process that dies between the two calls leaves a unit
  that waits, after the 900 s of a lost attempt and under a new token. One that dies after the request left ends as
  before: that cannot be told from a paid answer.
- A unit that waits keeps waiting when the allowance or the consent does not cover the second call at that moment.
- There is no limit on the number of tries. They cost a download, no recognizer.

`omi_batch_recovery_second_wait_total{outcome}`: `waiting` (went back), `returned` (asks again), `finished` (has a result),
`failed` (ended without one). A unit whose deletion ends the wait is not in the last two.

Limits: the state starts with this change; units that already ended stay as they are. If the first answer itself could
not be written, the attempt still ends as lost. Older code that takes over a waiting unit asks the first recognizer again.

Checks: `tests/unit/test_batch_recovery_second_wait.py`.

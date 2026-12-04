# Integration long Finish widening

The production omi-deployer overlay sets `CONVERSATIONS_V3_FAST_FINISH_LONG_PERCENT=100` and
`CONVERSATIONS_V3_FAST_FINISH_LONG_DAILY_SECONDS=1000000000` on `backend-integration`, the record
admission carrier. The daily cap is non-binding in normal traffic. Long passes and retries still
reserve provider audio against the shared Redis counter and fail closed when Redis cannot answer.
See the [Fast Finish contract](../../listen_pusher_pipeline.mdx#recording-derived-conversations-v3).

Release confirms the eligible Integration predecessor and its effective values, current traffic
map and deployer conditions, and the Integration-only admission preview before admitting the reviewed
candidate. Start the clock at verified serving with the widened values. At **+2 h** and **+24 h**,
compare long-path STT audio-seconds/day, STT spend/day, Fast Finish outcome mix, and Integration
memory against the 25% baseline. Record the serving revision, observation bounds, and traffic share.
Use the observed +2 h sample for an estimated daily rate and the full +24 h window for the measured
daily total. Report the sample size and outcome counts alongside shares.

The full production render against `0c572514` must differ only in the two Integration entries.
The derived projection pump retains `25` and `7200`, and Backend has no overrides for these
settings. See the [PR verification record](https://github.com/BasedHardware/omi/pull/26649) for the
render and inverse proofs, affected Pipeline Lab scenario status, and exact-head check results.
CI and scenario verdicts are outstanding until recorded for the corrected head.

For the inverse, restore Integration to `25` and `7200` and regenerate the composed manifest and
flag registry. This restores the eligible production render. Release admits the inverse through
omi-deployer and verifies both effective values after it serves. Set
`CONVERSATIONS_V3_FAST_FINISH_LONG_PERCENT=0` to stop new long passes, or
`CONVERSATIONS_V3_FAST_FINISH_CHUNKED=off` to stop the whole chunked path.

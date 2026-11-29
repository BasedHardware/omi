# Backend long Finish widening

The production omi-deployer overlay sets `CONVERSATIONS_V3_FAST_FINISH_LONG_PERCENT=100` and
`CONVERSATIONS_V3_FAST_FINISH_LONG_DAILY_SECONDS=1000000000` on `backend`. The long path still
reserves audio against the shared Redis counter and fails closed when Redis is unavailable. See the
[Fast Finish contract](../../listen_pusher_pipeline.mdx#recording-derived-conversations-v3).

Release admits the Backend overlay after confirming the eligible `0c572514`-or-later predecessor
and a clean deployer preview. Once omi-deployer applies it, Release verifies the serving revision
and starts the two-hour observation of STT audio-seconds per day and spend per day. Integration
gets its own overlay PR once Release verifies a settled 100% R40 traffic map and the Backend-first
sequence permits it. That PR checks the rendered values for both Integration and the projection
pump, which derives its configuration from Integration.

Recomposition and a full production render comparison against `0c572514` found exactly two new
environment entries, both on Backend. The dev render matched, and removing the two overrides
reproduced the prior production render. All 521 focused manifest, renderer, validator, and staging
tests passed locally. The Pipeline Lab Scenarios and Backend Hermetic Merge Gate passed in CI at
`b40568f6fe3be2b84fb2e5727b3c38399c56c8dd`. [Verification on PR #26649](https://github.com/BasedHardware/omi/pull/26649/checks)

For the inverse, revert the two Backend overrides and regenerate the composed manifest and flag
registry. The eligible predecessor's effective values were 25% and 7,200 audio-seconds per UTC day.
Release confirms those values against the serving predecessor before activation and verifies their
restoration after omi-deployer applies the inverse.

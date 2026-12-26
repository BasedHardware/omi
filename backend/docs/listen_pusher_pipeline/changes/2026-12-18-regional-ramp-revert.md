# Revert the regional raw-live, cache and chunks ramp to 1%, 5% and 0%

This reverts [PR #29004](https://github.com/BasedHardware/omi/pull/29004). The
synthetic hold and erasure check owed on `omi-audio-canonical-uc1` had no
documented pass by its 2026-12-18T16:00Z deadline. Listen custody failures
reached 4.5% at the 25% rung, and Pusher custody rose above 0.5% after it
received the 25% values. Release treats both as a failed check, as recorded in
[SCA-6559](https://multica.ai/issues/SCA-6559).

`AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT` returns from 25 to 1 on every
surface. `AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT` returns from 100 to 5 on
Listen and Pusher, and `AUDIO_ARCHIVE_REGIONAL_CHUNKS_PERCENT` from 10 to 0 on
Pusher. Regional WAL stays at 1%. Raw-live discovery and bucket bindings stay,
so readers still find audio already routed to the regional bucket. The rollout
changes no [audio custody or playback contracts](../audio-custody-and-playback.md).

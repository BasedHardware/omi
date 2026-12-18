# Keep Listen at 1% regional raw-live and 5% regional cache

After Listen custody errors rose at the higher rollout, Release restored Helm
revision 488. [PR #29065](https://github.com/BasedHardware/omi/pull/29065)
aligns the production Listen chart and runtime overlay with that rollback so
the next Helm rollout keeps the same limits.

For `backend-listen` only, `AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT` drops
from 25 to 1 and `AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT` from 100 to 5.
Regional WAL stays at 1%. Raw-live discovery stays enabled so readers can
still find previously routed audio. Pusher and Cloud Run settings are unchanged.

Before increasing traffic, record the synthetic hold and erasure results in
[SCA-6559](https://multica.ai/issues/SCA-6559). The rollout changes no
[audio custody or playback contracts](../audio-custody-and-playback.md).

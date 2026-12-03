# Regional audio cache: 25% Cloud Run and 5% staged GKE

**What changed:** The production runtime config declares the regional cache at 25% for the Cloud Run serving cohort. The backend-listen and pusher chart values are staged with the cache enabled at 5% and `BUCKET_AUDIO_DERIVED=omi-audio-derived-uc1`. The pusher chart keeps `AUDIO_ARCHIVE_REGIONAL_CHUNKS_PERCENT=0`. The GKE charts are not applied by this change; no bucket lifecycle rules or Step 2 activation are included.

**Why:** [SCA-6455](https://multica.ai/issues/SCA-6455) authorizes the Cloud Run 5%→25% configuration step after the Dec 2 5% readback. Keeping the composed prod environment aligned with the staged chart values lets the runtime-env validator check the same settings the charts declare. The chart work and owned canaries are tracked in [SCA-1317](https://multica.ai/issues/SCA-1317). [PR #27191](https://github.com/BasedHardware/omi/pull/27191) has separate attribution; use distinct measurement windows if both changes serve close together.

**Rollout and flag state:** After the fix receives exact-head review, pin `RELEASE_GO` to the rollout SHA before rollout under [PR #27192](https://github.com/BasedHardware/omi/pull/27192). Omi-deployer owns the first four Cloud Run services; backend-projection-pump requires its selected-service deploy. Apply GKE charts only through their owned canaries. Record serving revisions and both buckets' native request and byte counters per completed playback build and batch job, then observe at least four representative peak hours at 25%. If GKE is activated separately, observe at least 12 hours at 5%.

**Rollback:** Restore the Cloud Run cache percent to 5 through the owning deploy paths. For GKE, disable the cache and set its percent to 0. Keep the destination configured while derived objects remain, for reads and erasure.

**Retention:** `omi-audio-derived-uc1` has no Delete lifecycle rule. This change does not apply one; that requires the separate approval noted on [SCA-6455](https://multica.ai/issues/SCA-6455).

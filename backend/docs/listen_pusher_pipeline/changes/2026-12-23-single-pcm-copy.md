# Store one PCM copy of a confirmed live window

SCA-10532. Listen already stores the original of live audio. Pusher stored the same
audio again as a pack and manifest, read it back, and uploaded it a third time as the
playback chunk. When Listen confirms its original, Pusher now writes only the chunk.
The contract is in [one stored PCM copy](../../runbooks/audio-durable-outbox.md#one-stored-pcm-copy).

## Why some packs have no chunk

A merge marks the source conversation `deleted` without a deletion tombstone. Pusher
then keeps the pack and skips the chunk. The same is left behind when the projection
runs out of retries, or when the process ends between the two. The new writer refuses a
conversation that is missing or marked deleted, so those windows still get their pack.

## Rollout

`AUDIO_CUSTODY_SINGLE_PCM_PERCENT` is 0 in every environment. Deploy both services
first, then raise the same percentage on both. Rollback is 0 on both; see the
[runbook](../../runbooks/audio-durable-outbox.md). Waiting windows stay in Pusher memory
for up to 75 seconds longer than before, so watch memory at each step.

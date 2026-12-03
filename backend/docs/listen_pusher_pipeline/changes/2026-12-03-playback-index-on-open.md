# Playback index on open

The API can now discover a missing playback index when released clients fetch conversation
detail, request precaching or ask for signed URLs. Existing files serve while URL demand
checks for late audio. The metadata transaction checks consent, deletion, ownership,
privacy generation and the stored index. A v3 card can wake the planner for a claimed
recording. Only the planner publishes card windows. Failed discovery preserves existing files.

Production starts in shadow. After 24 hours with observed comparisons, Release checks
`omi_playback_index_derive_total` for zero unexplained losses and under 1% error plus partial,
and p95 `omi_playback_index_derive_seconds` below two seconds. Admission refusals appear in
`omi_playback_index_admission_total`. Release enables serve on readers before producers
and the record-seal-repair prepass. Rollback restores off on producers and maintenance before
readers. Check every positive-traffic revision and worker image, including the projection pump.

The 24-hour target on a fully serving fleet is at most zero net new marker documents,
positive committed fills on read, and zero opened eligible rows still missing a playable
index after successful discovery in a bounded sample of the affected batch window.
Verify playback on the sampled clients. Queue depth alone cannot prove healing.

[Pipeline contract](../../listen_pusher_pipeline.mdx#playback-index-on-open)

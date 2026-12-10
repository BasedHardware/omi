# Mobile upload hold release and dispatch timing

SCA-4372 preserves the ready phone wake through manual trigger coalescing
and the background pass limit. A phone drain takes responsibility at its
start. The hold limits, serial transport, and durable WAL custody are
unchanged.

Fresh batch admission observes
`omi_batch_pipeline_upload_hold_duration_seconds` and
`omi_batch_pipeline_upload_post_release_wait_seconds` from the optional
split timing headers. Both share the hold-age histogram's bounded labels
and buckets. The split clocks use the WAL selected for the hold label.
The existing hold-age header and histogram retain their computation and
admission point. An older client or a restarted app can still report hold
age alone. No fields are added to durable state and no storage operations
are added.

[Request header contract](../../listen_pusher_pipeline.mdx)

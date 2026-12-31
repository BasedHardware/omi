# Playback index derived on read (SCA-6569)

`PLAYBACK_INDEX_READ_DERIVE` is a tri-state flag: `off`, `shadow`, `serve`. Unset or malformed values resolve to `off`. Production pins `shadow` on readers. Explicit `off` restores the marker route.

On a non-poll detail open, precache, or playback URL demand, the server lists the conversation's stored objects and compares coverage with the saved `audio_files`. Shadow records the comparison and does not write or wake the planner. Serve may fill an empty index or apply verified growth. Legacy unstamped rows with the same coverage are `unstamped`, not `lost`. Recordings with `deleted_spans` or a pending or completed audio purge stay unpublished.

Detail waits up to one second; URL and precache wait up to eight. Status polls are excluded. Admission uses a pool separate from legacy on-open repair. Successful checks cool down for 15 minutes in-process; transient failures and empty listings cool down for 30 seconds.

A serve-mode check that does not publish leaves a repair marker so a rollback to `off` still has a recovery path. Serve stops ordinary marker production. The record-seal-repair CronJob receives the flag and skips the projection prepass only in `serve`.

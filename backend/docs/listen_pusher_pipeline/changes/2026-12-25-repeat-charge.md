# Count a metered iPhone upload after checking the live recording

Go keeps speech reserved while the [recording check](../record-admission.md#capture-device-provenance)
is pending. A proven repeat keeps its audio, words and conversation. Only its reservation comes off.
The seal commit schedules usage publication in the background. Fresh speech can reach Redis fair use
two hours late, or later if proof reads fail or the owner does not return.

Only files settled by a worker with this change are stamped. Earlier counts are never read or changed,
so nothing already counted is given back.

The usage response is unchanged, so Python and Go can ship in either order. During a rolling install an
older worker counts at settlement as before. If it also deletes a pending file's conversation in those
minutes, that file is not counted. `GO_BATCH_REPEAT_CHECK_ENABLED=false` counts new files at settlement;
updated workers still resolve pending ones. After a full rollback, pending files keep their reservation
and are not counted. No historical scan or migration.

# Count a metered iPhone upload after checking the live recording

Go keeps speech reserved while the [recording check](../record-admission.md#capture-device-provenance)
is pending. A proven repeat keeps its audio, words and conversation. Only its reservation comes off.
The seal commit schedules usage publication in the background. Fresh speech can reach Redis fair use
two hours late, or later if proof reads fail or the owner does not return.

The usage response is unchanged. Python can ship first. For a rolling Go install, set
`GO_BATCH_REPEAT_CHECK_ENABLED=false` until every purger understands pending files, then remove it.
An old purger could otherwise delete the pending stamp before publication. To roll back, disable new
deferrals and leave updated workers to resolve existing ones. No historical scan or migration.

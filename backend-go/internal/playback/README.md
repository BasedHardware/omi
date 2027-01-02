# Playback timeline

The owner and all recordings come from a single fenced tenant snapshot.
`TestPrivacy` checks owner locks, tombstones and claim membership.
`TestWindows` covers empty piece lists, copied files, late samples and interval subtraction.
`TestTinyWindowNeverFailsTheFile` skips slices under 8 samples, whose rounded length is zero.
`TestTinySliceAfterAFullTimeline` skips them before the size limit applies.
`TestCoversEveryPartAndWindow` checks a cached manifest against the plan.
`TestClockAndOverlap` exercises gap filling, overlap trimming and the normalized wall clock.

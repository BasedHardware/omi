# Playback timeline

The owner and all recordings come from a single fenced tenant snapshot.
`TestPrivacy` checks owner locks, tombstones and claim membership.
`TestWindows` covers empty piece lists, copied files, late samples and interval subtraction.
`TestClockAndOverlap` exercises gap filling, overlap trimming and the normalized wall clock.

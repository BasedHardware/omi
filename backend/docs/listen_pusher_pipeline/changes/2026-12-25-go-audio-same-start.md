# Two pieces of a recording that start in the same millisecond both keep their audio

A saved piece is named after its start, to the millisecond, and a save never overwrites. When two pieces shared a start,
the second had no saved copy unless it began with the stored sound. It is now saved whole a millisecond further on, at
most five times. Nothing is cut by length alone: only a matching hash of the samples skips stored audio. Of two pieces
with one start, the shorter is saved first, so a longer copy of the same sound adds only the rest.

Playback still trims overlapping audio, so of two different sounds at one moment it plays the first and then what is
left of the second. Both stay stored.

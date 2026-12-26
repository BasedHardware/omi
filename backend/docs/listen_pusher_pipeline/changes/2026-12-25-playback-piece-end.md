# Play a conversation whose chunks were joined without a tiny gap

A conversation's one-file sound is cut from merged recording files. The merge joins two stored chunks up to
1 ms apart and drops that gap, so a file of several chunks comes out a few samples shorter than the length
its pieces were cut from. The builder compared the two to the sample, took the piece for sound that had not
landed yet, and after its waits marked the whole conversation `piece_readiness_expired`: no playback, no share.

`build_artifact`, and `Timeline.Append` in the Go worker, now accept a piece that ends up to 1 ms per join past
the merged file and play it to the file's end. A piece that misses more still waits.

Existing marks heal by themselves: a refused conversation may be built again 15 minutes after its mark, the next
time someone opens its sound.

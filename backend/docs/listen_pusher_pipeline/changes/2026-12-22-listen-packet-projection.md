# Exact packet cuts for new recordings (#29267)

Listen packs, Pusher windows and job references can end at different samples.
The [inert writer](../live-listen.md#listen-packet-projection-writer-inert) records explicit
cuts and checks continuous decoding. No serving caller opts in. ACKs, selection,
replay and existing recordings stay unchanged. The
[synthetic tests](../../../tests/unit/test_listen_packet_projection.py) exercise
real custody writes, a split packet, identical PCM from different Opus padding,
and an encrypted source-table round trip with in-memory storage.

Before use, negotiate transport of tags with PCM, trim both together through
retry and overlap handling, and durably associate the create-only chunk write
with its window and ordered Listen receipts. Fence readback on owner, deletion
and privacy generation. Bound late commits, reordering and manifest sizes.
Bind only final slices after all admission cuts, including partial and resumed
jobs. Cover the Go producers and test disconnects and mixed versions before rollout.

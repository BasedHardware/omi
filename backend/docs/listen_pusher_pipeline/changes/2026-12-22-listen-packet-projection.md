# Exact packet cuts for new recordings (#29267)

[Python Listen and Pusher](../live-listen.md#listen-packet-projection-writer) can
carry ordered packet cuts with PCM through buffering, uncertain sends and overlap.
The QA owner setting is unset by default. No rollout, admission changes, new ACKs,
replay permission or backfill. Go needs no change for this slice. Go producers
lack the negotiated format and supply no mapping.

For a single closed Python unit, the writer verifies each selected generation and
its original metadata against the published regional window and Listen receipts.
It checks actual payloads and continuous decoding, then clips to the final slices.
Reads are fenced by sync consent, deletion and privacy generation. Evidence lives
in existing custody objects and encrypted job references under their existing
deletion paths. Removing the QA setting stops new writes.

The [transport tests](../../../tests/unit/test_listen_packet_transport.py) exercise
synthetic Opus through the receiver, authenticated upgrade, Pusher, regional
custody, discovery and selection. A three-socket retry loses tag support after a
partial packet commit. The test checks byte continuity and refuses an incomplete
mapping. [Deadline tests](../../../tests/unit/test_record_packet_projection.py)
cover a blocked executor, both authorization calls and independent staging privacy.
[Mutation tests](../../../tests/unit/test_listen_packet_projection.py)
cover split packets, changed payloads with identical decoded audio, and encrypted
source-table round trips. Require exact samples for every mapped range and zero
mappings for unsupported or mutated cases. No live QA data is required.

Incomplete or late publication, mixed sources, a new decoder or Pusher stream,
nonzero origins, Go handback, partial and multi-unit jobs remain unbound. Limits
are 3,072 cuts per window, eight references, 64 published receipts, and 64 object
reads with a 32 MiB budget. One six-second deadline covers executor queues,
authorization before and after reads, receipt lookup, verification and manifest
size validation. On expiry the original manifest continues through normal staging
and late worker results are ignored. Before wider use, cover
these paths, private-only archive publication, and Go writers. The existing overlap
calculation can retain a repeated sample. Affected windows receive no mapping.

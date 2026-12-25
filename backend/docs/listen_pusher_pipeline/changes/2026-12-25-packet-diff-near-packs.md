# 2026-12-25: the packet match reads the packs near the file first

- `record_wal_packet_diff` read the manifests of every Opus pack of a record before it compared one file. A long record has
  25 to 48 MB of them, more than fits in the 5 s limit, so the check of its files never ended. The phone kept them and
  sent them again.
- It now reads first the packs captured within 10 s of the uploaded files (`capture_start` and `capture_end` of the pack's
  metadata). If every packet of every file is there, in a row and no more than 10 s from its own time, the answer is
  `matched` and the other packs are not read. The rest of the proof is the same: equal SHA-256, duration and size, one
  place only among the packs read, only audio the record took, unchanged owner and objects.
- In every other case the rest is read and the old comparison of the whole record decides, within the same limits: a gap in
  the file, a file across two records, a phone clock further off, the same bytes twice in the packs read, or one pack without
  capture times. If the limit ends first, the answer is as before and the phone keeps its file.
- What no longer stops a file that is whole at its own time: the same bytes in another part of the record (before, two
  places meant no proof), and a damaged pack or overlapping frames there. A missing or doubled manifest anywhere still does.
- Which packs are near comes from their metadata. If it is wrong, a second copy near the file can be missed; the file still
  counts only where the frame times of the manifest itself put its bytes within 10 s of its time.
- The proofs that release older originals (signed, unsigned and retained) look at the whole record and still read all of it.
  The check that only counts (`record_wal_rollover_shadow`) releases nothing and reads the near packs first too.
- A record of more than 128 packs is over the limit as before, also when the near packs would be enough.
- The log line has `near=True` when the near packs were enough.
- Rollback: revert the change.

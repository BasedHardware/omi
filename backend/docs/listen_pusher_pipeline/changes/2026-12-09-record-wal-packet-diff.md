# 2026-12-09: packet-hash diff for re-uploaded WAL copies, in shadow (SCA-5807)

## What changed

- **Verdict.** New `utils/batch_pipeline/record_wal_packet_diff.py` hashes every Opus packet of an uploaded WAL
  (no decode) and diffs it against the live custody manifests' per-packet SHA-256, reusing the sampler's staged
  packet reader, manifest reader, owner authority reads and the anchor alignment in `record_wal_alignment.py`.
  Anchored matches extend one packet at a time along their own diagonal, so repeated-digest packets (silence, DTX)
  inside an anchored run match while a WAL of only repeated packets never does. A live packet counts only inside
  the record jobs' admitted source slices (the intake's `wal_duplicate_source_v1` attestation for the current
  record revision and units, the slices the duplicate proof uses), so audio the record trimmed at an overlap is
  never matched. Output: `matched`, `partial`, `unmatched`, `not_attested` (no current attestation; nothing is
  read), `no_live_packets`, `unsupported`, `over_limit`, `authority_refused`, `timed_out` or `check_failed`,
  with matched and unmatched seconds and the unmatched packet runs per file.
- **Wiring.** On the strict path, on a fresh check (never on a memo hit) of a first copy from a known device,
  the diff runs **before** `_covered`, because `_covered`'s decode removes the staged upload files and a diff
  placed after it reads nothing. `RECORD_WAL_PACKET_DIFF_MODE` decides: `shadow` (code default) counts the verdict
  and changes no answer; `enforce` answers `matched` like proven coverage without the record fetch or decode, and
  every other verdict still gets the PCM check, so enforce only adds releases; `off` does nothing.
  `RECORD_WAL_PACKET_DIFF_PERCENT` (code default 10) is the uid cohort. backend-sync only.
- **Enforce safety.** A `matched` verdict re-reads the generations of the live objects it matched against before
  it answers. Misses memoize under a `packet_diff_v1:` key and the coverage-wait ticket carries its own version,
  so an answer recorded before enforcement never stands in for the diff. A miss that follows `skipped_busy`,
  `timed_out` or `check_failed` is neither memoized nor ticketed: the phone's retry uploads and is checked again.
- **Metrics.** `omi_record_wal_handoff_packet_diff_total{mode,state}` (`state` adds `skipped_busy`),
  `omi_record_wal_handoff_packet_diff_pcm_total{state,pcm}` (what the PCM check answered beside each verdict),
  `omi_record_wal_handoff_packet_diff_audio_seconds_total{mode,outcome}`,
  `omi_record_wal_handoff_packet_diff_seconds_total`, `omi_record_wal_handoff_packet_diff_fetch_bytes_total`. The
  restricted backend-sync scrape profile (`deploy/cloud_run_gmp_sync.yaml`, `deploy/cloud_run_gmp_backend_sync.yaml`)
  already keeps `omi_record_wal_handoff_.*`, so no scrape change is needed.

Contract: [native record WAL packet-hash diff](../record-seal-and-scheduling.md#native-record-wal-packet-hash-diff).

## Why

Phones re-upload their WAL copy of audio the backend already captured live, and the strict path refuses it with
503 `record_capture_pending` / `audio_coverage_unproven` (26.7 refusals/s in production on 2026-12-09) because it
compares independently decoded PCM byte for byte, which differs across decoders and chunk boundaries. The phone
writes each Opus packet to its file and sends the same bytes live, and the live writer already stores a SHA-256 per
packet, so packet identity proves coverage without decoding. David ruled on 2026-12-09 to build this and measure it
in shadow beside today's answer before switching it on.

## Rollout

Merged in `shadow` for 10% of uids on backend-sync. The production number is the `matched` share of
`omi_record_wal_handoff_packet_diff_pcm_total{pcm="miss"}`: the share of copies the PCM check refuses that `enforce`
would release. A non-zero `{state!="matched",pcm="covered"}` count is the audio the PCM check still proves alone.
Ramp: shadow 10% -> shadow 100% -> enforce 10/50/100 (Release). The registry shadow row expires on 2026-12-30, after
which `shadow` reads as `off`. Rollback: `RECORD_WAL_PACKET_DIFF_MODE=off`. The existing proofs stay until the
production readback; deleting them is a follow-up.

## Cost

Per verdict: two owner-authority snapshots (at most 10 Firestore point reads), two GCS listings and at most six
manifest downloads (16 MiB, 20 objects), 5 s wall clock, one verdict per process at a time. The upload's answer
waits for it, in shadow too, including uploads the PCM check then covers. An enforce match saves the record fetch
and the Opus decode of both sides.

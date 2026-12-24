# Go Batch transcribes resent audio once (2026-12-24, SCA-10803)

A phone that regroups its files on a retry sends B again beside C after Go accepted A+B. Go recognised a repeat
only when the merged audio was byte-identical, so B was transcribed and counted twice and its words showed twice.

`backend-sync` now compares each unit of an unbound iOS or Android upload with audio Go has already transcribed,
sample by sample, and leaves out only what it proves identical. The upload names the matched chunks as
`covered_keys`, and its receipt follows them ([contract](../../../../backend-go/internal/session/CONTRACT.md)).

- **Only finished audio counts.** Pending, reserved and held pieces are sent again whole.
- **Any doubt sends the audio whole:** a failed lookup, read or comparison, a deleted or merged recording, or a
  covered chunk that changed before the commit (`covered_changed`).
- **Too little new speech sends the audio whole.** A piece with under 2 s of speech is dropped as silent on a vendor
  route, and under 1 s on a GPU recovery. If trimming would leave such a piece, nothing is trimmed.
- **A retry is cut by its own receipt.** Its list of pieces is fixed, and any other cut is refused. `workerd` returns
  the keys and times on the receipt, and the edge sends exactly those pieces. It needs no stored audio, which expires.

**Rollout.** Install `workerd` first, then `backend-sync`. No migration. `BATCH_REPEAT_AUDIO_TRIM_ENABLED` is on by
default; off sends every new upload whole and still cuts retries by their receipt. Going back to an older
`backend-sync` does not: if a trimmed upload's new piece fails, its retries get 503 until this version is back.

**Metric.** `omi_go_batch_repeat_audio_seconds_total{outcome}`: `trimmed` was left out of an accepted upload,
`unsure` was sent whole after a failure or a `covered_changed` refusal, `short` because too little speech was left.

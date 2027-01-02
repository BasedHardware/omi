# Choose the recording sealer at creation

Go sealed no live recording because only the offline import wrote `record_seal_engine`. New
`batch_live_v1` recordings can now carry `record_seal_engine="go"` from creation. Everything stays off
until `GO_RECORD_SEAL_OWNER_ENABLED` is on and `GO_RECORD_SEAL_OWNER_PERCENT` is above 0. Contract:
[recording seal owner](../record-seal-and-scheduling.md#recording-seal-owner).

Marking a row is not enough. On a marked row Python refuses to seal, so each of these would have
left the recording with no sealer:

- workerd claims only recordings with a Go fact, and Python producers wrote none. Registering
  or reopening audio on a marked row now writes an `open` Go fact in the same transaction.
- Published words outrank `open`, so late audio after them queued nothing. Python and the pusher now report
  that reopen as a Go `words_saved`, and workerd seals it when the audio is open.
- Python facts for words or silence moved the claim away before the seal. They now wait for it.
- After a clean drain a row has no upload token and no pod, which workerd read as still live. It now
  reads a registered row with no token as drained, as `seal_record_audio` does. The quiet time,
  session lease and stored-tail checks still apply.
- The stored tail is rounded to a millisecond and may be packed. workerd now accepts both.
- workerd never seals a failed upload, or a row with no registered audio. Python still can.
- workerd refuses accounts under a legal hold, migration, purge or stopped builder. Their recordings
  are not marked. If one of these starts mid-recording, the seal waits until it ends.

Turning the switch off stops new marks. Marked recordings stay with workerd, so keep `GO_RECORD_SEAL`
and `GO_RECORDING_SHADOW` on until they drain.

Before raising the percent, settle three things:

- **Claim rate.** Each workerd pod claims at most 16 due rows every 30 seconds, oldest first, and older
  held or chased rows share that limit. A marked recording waits behind them. Confirm the limit covers
  the cohort, or raise it with a Firestore read budget.
- **Delay.** workerd also waits five quiet minutes, so a marked recording gets its batch transcript
  later than one sealed by the pusher.
- **Rows Go holds.** A recording that overlaps a deleted conversation, or has deleted spans, stays held.

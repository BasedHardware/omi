# Go sealer: active rows first, a final state without audio, and a wait for blocked accounts

- **Date:** 2027-01-02
- **Area:** Go recording sealer (`backend-go/cmd/workerd/recording_due.go`, `backend-go/internal/adapters/pushdrecord/due.go`, `backend-go/internal/adapters/sessionstore/recording_due.go`)
- **Contract:** [Recording seal owner](../record-seal-and-scheduling.md#recording-seal-owner)

## Summary

The sealer claimed 16 rows every 30 seconds per replica, and a row it could not seal came back every 5 minutes forever. Those rows used nearly the whole queue, so newly marked recordings waited for hours.

- **Queue.** Active rows are claimed before deferred ones. A row that cannot advance waits longer each time, and one that Go does not own waits a day. The loop runs every 5 seconds and takes up to 128 rows per replica. That is a ceiling: rows are handled one at a time, so Firestore latency sets the real rate.
- **No audio.** A `batch_live_v1` recording with no content, no words and no evidence of audio now ends as `no_audio`. It used to return `missing` forever. Its stored transcript is an encoded empty list, so workerd decodes it before deciding. An unreadable transcript is never treated as empty.
- **Blocked accounts.** Cloud sync off, a migration or a protection change during a recording was an error on every pass. It is now `held`, like a legal hold or a paused builder. An owner already refused in Postgres waits the same way, except that a deleted recording still ends as `erased`.
- **Live stream sessions.** Once the ownership and account-protection checks pass, a recording whose session lease is still active reports `live`. A row that fails one of those checks is `held`, whatever its lease.
- **Neighbouring conversations.** V3 stops waiting for the transcript of a recording closed as `no_audio` (`empty_transcription.no_audio`). If late audio reopens it, V3 waits again.

## When a row is looked at again

A row that cannot advance keeps its state and engine. Only `deadline_at` and `reason` change, so Home, retention and the owner's retry see no difference. Any newer fact, a delivered summary or a seal clears the reason.

| Outcome | Next look |
| --- | --- |
| `held`, `missing` | 15 minutes, then 1 hour, then every 6 hours |
| `partial` | 6 hours |
| `held`, because `record_seal_engine` is not `go` and no words are saved | 24 hours |
| `live`, `waiting`, `chase` | 5 minutes, as an active row |

A pass stops early after a short claim, at shutdown, or when Kubernetes cannot list the pods. A blocked recording can therefore resume up to 6 hours after its block ends.

## What counts as audio evidence

Observed bytes, `audio_files`, `audio_bytes`, `server_batch_audio_received`, archive bounds, an undrained or abandoned upload session (`record_upload_sessions`), a phone WAL handoff or a Go upload. Any of these prevents `no_audio`, and so do words, an unreadable transcript or other content such as photos. Without a valid audio tail the recording then stays `missing`. With one it takes the normal `waiting`, `partial` or `sealed` path.

A creation-marked recording that registered an upload (`record_upload_revision >= 1`), drained cleanly (`record_upload_sessions` empty) and never received audio or words ends as `no_audio` once the producer is proven gone (`p.stopped` and grace passed).

## Observability

The sampler leader exports `omi_go_batch_recordings_active_overdue` and `omi_go_batch_recordings_active_overdue_oldest_seconds` every 30 seconds (5-second query timeout; series disappear after 3 minutes without a sample).

## Rollout

No migration and no flag change. `recordings.reason`, `recordings.deadline_at` and the `recordings_due` index already exist. Older replicas ignore the reason and can reset a deferred row to the old 5-minute deadline, so a mixed rollout loses both the backoff and the priority. Finish the rollout before relying on either. `GO_RECORD_SEAL_OWNER_ENABLED` and its percentage are unchanged.

## Verification

`go test -race` for `internal/recording/...`, `internal/adapters/sessionstore`, `internal/adapters/pushdrecord` and `cmd/workerd` against Postgres 16 and the Firestore emulator, and the V3 pending-hold, successor-hold, finish-predecessor and empty-receipt unit tests.

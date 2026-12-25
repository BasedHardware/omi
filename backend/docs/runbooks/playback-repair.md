# Playback repair and daily playback check

A finished recording plays from its saved list of audio pieces. When Pusher's last refresh of that list fails, it
leaves a marker in `record_projection_rebuild_jobs`. The repair job walks those markers and rebuilds the lists that
miss stored audio. A separate daily check samples finished recordings, with or without a marker.

Both run from `backend/scripts/record_projection_rebuild_job.py` as CronJobs in `prod-omi-backend`:
`record-projection-consume` every minute, `record-projection-check` at 09:20 UTC.

## What a repair changes

One transaction writes `audio_files` on the recording, and `recording_pieces` and `audio_files` on the finished
conversations that recording feeds. It writes no other field. It starts no conversation builder pass, so it sends no
notification, calls no model, and leaves notes, titles, tasks, transcripts and the order of Home as they are.

Neither job lists audio while cloud audio is off for the account or the recording, or under a privacy hold. The repair skips deleted and still-open
conversations, and refuses a list that would lose audio the saved one has (`would_shorten`).

## Order and limits

- Three quarters of a pass go to recent markers, newest first. The rest go to older ones.
- A marker left in the queue is looked at again once a day.
- The job stops itself before a pass could cross 5M Firestore reads in a UTC day or $35 in total
  (`config/playback_repair.py`). Its spending and place are in `record_projection_maintenance/playback-repair-v1`.
  Raising either limit needs a new approval.

## Rollout

Set these under `recordProjectionRebuild` in the chart values, one step at a time:

1. `enabled: true`, `mode: count`, `markerLimit: 2000`. The job classifies markers, writes only its own place and
   stops with `limit_reached`.
2. `mode: apply`, `markerLimit: 2000`. Each mode counts its own markers. Compare the repaired conversations before and
   after: player present, duration no shorter, notes and tasks identical.
3. `markerLimit: 0`.

Rollback: `enabled: false`. Repaired lists stay valid.

## Reading it

The job logs one line per run: `event=record_projection_rebuild` with `mode`, `outcome`, `dispositions`, `listings`,
`document_reads`, `day_reads` and `spent_usd`. It never logs owners or paths.

| Disposition | Marker | Meaning |
| --- | --- | --- |
| `rebuilt` | deleted | The list missed audio and now has it |
| `complete`, `unchanged` | deleted | Nothing was missing |
| `cards_updated` | deleted | The list was whole, and a finished conversation now has its audio |
| `retired_no_objects` | deleted | Finished, with no stored audio |
| `owner_gone` | deleted | The conversation has been gone for over a day |
| `recording`, `gone_recently`, `sync_off` | kept | Not listed; looked at again tomorrow |
| `held` | kept | A deletion under way or a privacy hold forbids listing |
| `marked_off` | kept | Cloud audio is on for the account but off on this row. The job never changes that mark |
| `unreadable_piece` | kept | Stored audio cannot be read, and nothing listed covers its time. `unreadable` counts the reasons |
| `raw_invalid` | kept | The strict check refused a stored piece |
| `would_shorten`, `deferred`, `error` | kept | Not proven safe to repair |

`limit_reached` and `budget_stopped` are deliberate stops.

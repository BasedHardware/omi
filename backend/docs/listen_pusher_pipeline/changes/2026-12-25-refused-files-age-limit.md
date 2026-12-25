# Refused files do not run out of time

A file the server refuses with "Retain local audio" stays on the phone and is offered again every day. At 60 days
the upload is refused for age instead (422 `backfill_lookback_exceeded`), which the phone treats as final. The
server could then no longer take a file that only its own refusals had delayed.

The server now records such refusals from day 45, and a recorded file passes the age check until day 90. The
reasons are listed in `KEEPS` (`backend/utils/sync/waiting_uploads.py`). The general limit does not move. This adds
no Firestore rows and no setting. The app needs no change.

- The change buys time. The check that refused the file still has to accept it.
- A lost record, for example after the store is flushed, means the final refusal for that file.

Rollback: revert, before January 1, 2027. From then on recorded files are past the ordinary limit, and any rollback
refuses them for good at their next upload.

Contract: [two-lane offline sync](../../runbooks/sync-two-lane.md).

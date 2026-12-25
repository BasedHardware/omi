# 2026-12-25: ask rarely about uploads behind the closed backlog release

- `GET /v2/sync-local-files/{job_id}` now answers a `poll_after_ms` of four to six hours, fixed per upload, when
  every unit of the upload is transcribed, at least one is a provider backlog unit, and the metered backlog release
  is closed. It was 3000.
- Why: such an upload changes only after an operator opens the release. Phones with many of them asked about each
  one again as fast as their own limit of 18 requests a minute allowed, for as long as the app ran.
- `status` stays `processing` with no `reason_code`, so phones keep their copy and show what they showed before for
  an upload the server has not confirmed recently. Uploads younger than a day still count as pending in the app.
- The release state comes from the gate document, read outside the poll's transaction and at most once a minute per
  process. An open, stale, missing or unreadable gate keeps 3000. Fresh captures and uploads with work still running
  never read it.
- After the release opens, a phone hears about a finished upload up to six hours later, or after its next app start.
  The conversation itself does not wait for the phone.

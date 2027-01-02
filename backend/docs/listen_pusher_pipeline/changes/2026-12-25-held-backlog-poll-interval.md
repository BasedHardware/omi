# 2026-12-25: ask rarely about uploads that wait for the backlog release

Since SCA-10452 (ruling R-20270102-03) the interval is four to six hours with the gate open too: a release that admits
every paid account must not make waiting phones, free accounts' included, ask more often. The one-to-two-hour interval
below is gone.

- `GET /v2/sync-local-files/{job_id}` answered a `poll_after_ms` of 3000 when every unit of the upload is
  transcribed and at least one is a provider backlog unit that waits for the metered release. It is now four to six
  hours while the release is closed and one to two hours while it is open, fixed per upload.
- Why: such an upload changes only after an operator opens the release, and an open release takes days to reach
  every upload. Phones with many of them asked about each
  one again as fast as their own limit of 18 requests a minute allowed, for as long as the app ran.
- `status` stays `processing` with no `reason_code`, so phones keep their copy and show what they showed before for
  an upload the server has not confirmed recently. Uploads younger than a day still count as pending in the app.
- The release state comes from the gate document, read outside the poll's transaction and at most once a minute per
  process. A missing or unreadable gate keeps 3000. A stale one counts as closed since 2026-12-26: it releases
  nothing, and on that day its writer had stopped. Fresh captures and uploads with work still running
  never read it.
- After the release opens, a phone hears about a finished upload up to six hours later, or after its next app start.
  Once it has asked again, two hours is the longest.
  The conversation itself does not wait for the phone.

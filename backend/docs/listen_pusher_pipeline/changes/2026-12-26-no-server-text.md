# Stop all server transcription for an owner

An owner can ask us not to turn their sound into text at all. Until now nothing could do that: choosing on-device text
in the app covers new live sessions only, and uploads, retries and queued pieces still reached our own models or
another company's.

The `no-server-text` runtime cohort stops every recogniser, ours included, on every path and keeps the sound. It
defaults to empty, so nothing changes until an owner is listed. The rules per path are in
[owners without server text](../../stt-cap-dispatch.md#owners-without-server-text), the steps in the
[cohort runbook](../../runbooks/rollout-cohorts.md#no-server-text).

- The list is checked where permission to spend is given, and again right before each request with sound.
- An open session or socket stops as well, within a minute or so of the listing.
- The desktop app's Gemini requests are refused when they carry sound or video, a link to a file, or a file that does not
  say it is a picture, a text, a PDF or JSON. Its chat takes only text and pictures inside the request. Live words are
  refused before the connection is answered.
- Uploads get the existing capacity pause. A 503 would start a per-file wait that some released builds end for good
  after three days.
- Files can wait longer than the 60 days after which the server refuses an upload for good. The `no-upload-age-limit`
  cohort (also empty) takes that limit away for an owner, for the time after the stop. A file that the server took more
  than 45 days earlier, while the phone never learned of it, can then come in a second time.
- A process waits up to ten seconds at its start for the first read of the list, so a deploy does not turn ordinary sound
  away. If the list stays unreadable, only sound waits, and the answers say to try again.
- Limit: a paused phone still tries about once a day and after each start of the app. The server throws that sound
  away. Only the phone itself could hold it back.
- Limit: the apps have no message for this state. They show a paused upload or "Transcribing…".
- Limit: a piece already in the Go queue keeps its staged copy for 14 days after its upload.

Checks: `tests/unit/test_server_text_{off,senders,start}.py`, and in `backend-go` `cmd/workerd/session_server_text_test.go` and
`internal/platform/docstore/server_text_test.go`; the age limit in `tests/unit/test_waiting_uploads.py`.

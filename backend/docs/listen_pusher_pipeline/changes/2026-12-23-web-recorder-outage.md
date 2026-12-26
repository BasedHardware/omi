# Web recorder survives a short connection drop (SCA-10566)

`web/app/src/lib/transcriptionSocket.ts` used to retry an established recording three times, then stop. One hung
attempt ended it at once. No server contract changes.

- After a drop the microphone stays on. The newest 120 seconds of unsent audio are held in memory; older audio is
  dropped and counted. Chunks still in the browser's send buffer when the socket closed are sent again.
- Retries keep the same `client_conversation_id` and the linear backoff, for up to five minutes.
- On a reconnect, held audio is sent only after `service_status: ready`. The server can still close with 1013 between
  `auth_response` and `ready`, and audio sent in that window would be lost. If `ready` does not arrive within
  15 seconds the audio is sent anyway.
- Close codes 1003, 1008 (except `Auth timeout`) and 4000 and above, a failed `auth_response`, and `stt_failed` with
  `retryable: false` are refusals and are never retried.
- A longer outage than the server's conversation timeout can continue in a new conversation; the client follows the
  id in `conversation_session`, as before.

Kill switch: `web-recorder-reconnect-disabled` (Omi flag store; true restores the old behavior once the page is
reloaded). Readback: PostHog event `Recording Outage Ended`, by `outcome`, with `delivered_seconds` and
`unsaved_seconds`.

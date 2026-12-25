# An upload whose notes fail keeps its transcript

Date: 2026-12-25

An upload that carries the person's own provider keys writes its notes inside the request, because a
queued job cannot hold the keys. When their provider account had no credit or a rejected key, the
request deleted the transcript it had just stored and answered 429. Notes that always ran out of time
answered 503. The app sent the same recording again every hour and it never reached the account.

The first-party route now never deletes the stored transcript because its notes failed
([contract](../sync-and-recovery.md)):

- An account state only its owner can change (`byok_quota`, `byok_invalid_key`,
  `byok_route_unavailable`) closes the conversation at once without notes and answers 200.
- Any other failure keeps the claim and the same 429, 503 or 500, so a later upload tries the notes
  again. One hour after the first failure the conversation closes without notes.

Closing reuses the crash-recovery terminal: the conversation is visible, gets a title from its first
words, and the person can ask for its summary again. Each close records
`omi_fallback_total{component="conversation_notes",from_mode="inline_notes",to_mode="transcript_only"}`.

A stored row whose notes wait for the person to open it (`deferred`) now answers 200 with
`processing_deferred`. The finalization job refuses such a row, so its upload answered 503 forever.

The developer API route still deletes the row and returns the error, since its caller holds the text and
expects finished notes. Waiting recordings arrive without an app update: the app already sends them again
every hour under the same id, and the route takes 30 uploads an hour per account. No flag or data
rewrite is needed.

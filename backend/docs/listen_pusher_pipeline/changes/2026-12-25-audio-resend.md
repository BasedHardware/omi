# 2026-12-25: a phone can send the sound of a transcribed recording again

- **What:** with `audio_resend` on for an account, `GET /v2/sync-local-files/audio-resend` lists stretches of time, and
  `POST /v2/sync-local-files/audio-resend/{window_id}` takes the phone's own files for one of them (up to 20 files, 24 MB).
  The sound becomes playable in the conversation that already has its text. Off by default: both paths answer 404.
- **Proof:** a piece's key names its owner, its start and its exact decoded sound. The server decodes the files on one
  clock, cuts them at the piece's own times and stores a piece only if that gives the same key. File names, the
  grouping of the upload and the phone's own claims decide nothing.
- **Two accounts on one phone:** the key names the account, so one account's files prove nothing for another.
- **Where it goes:** through `go_session_audio`, so deletions, the owner's and the row's cloud sync, deleted words, the
  protection level and the owed erasure are decided as for every other save. `owns_pieces` must confirm the session
  first. Stricter than other saves: a merged recording stays as it is, and so does a stretch whose card the owner
  deleted (`deleted_spans`), even while its words are still in the recording. A piece that would overlap sound already stored in the conversation is left out (`conflict`).
- **Left alone:** accounts with cloud sync off or switched since the list was written, with any deletion marker or
  request, or with a legal hold. Read when the list is written, for every list and report, and twice for every upload.
  They get an empty list, and an upload is answered `later` with nothing stored.
- **How much a phone still has:** `POST /v2/sync-local-files/audio-resend/{page}/held` takes a number of stretches and
  their seconds, kept on the page. No names, no times.
- **What it never does:** transcribe, create a conversation, use an allowance, or tell a phone to delete its copy.
- **Answers:** `stored`, `not_needed`, `unproven` (asked for three times at most) and `later`. The first two remove the
  stretch from the list. A temporary failure is a 503 with `Retry-After`.
- **The list:** `users/{uid}/audio_resend/{page}`, written by `scripts/load_audio_resend_windows.py` (dry run by default; it
  writes only the input whose checksum it is given), erased with the account.
- **Refactor:** `go_session_audio.save` is split into listing, `attempt` and settling, so both callers share one save. Its
  behavior is unchanged.
- **Watch:** `omi_audio_resend_pieces_total{outcome}` and `omi_audio_resend_windows_total{result}`.

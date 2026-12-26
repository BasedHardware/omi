# 2026-12-25: a phone can send the sound of a transcribed recording again

- **What:** with `audio_resend` on for an account, `GET /v2/sync-local-files/audio-resend` lists stretches of time, and
  `POST /v2/sync-local-files/audio-resend/{window_id}` takes the phone's own files for one of them (up to 80 files, 30
  MB). The sound becomes playable in the conversation that already has its text. Off by default: both paths answer 404.
- **Proof:** a piece's key names its owner, its start and its exact decoded sound. The server decodes the files on one
  clock, cuts them at the piece's own times and stores a piece only if that gives the same key. File names, the grouping
  of the upload and the phone's own claims decide nothing.
- **Two pendants at once:** what the whole upload does not prove is looked for in each device's files alone. If one
  device name still covers two recordings of the same time, a miss does not count as a try.
- **Two accounts on one phone:** the key names the account, so one account's files prove nothing for another.
- **Where it goes:** through `go_session_audio`, so deletions, the owner's and the row's cloud sync, deleted words, the
  protection level and the owed erasure are decided as for every other save. `owns_pieces` must confirm the session
  first. Stricter than other saves: a merged recording stays as it is, and so does a stretch whose card the owner
  deleted (`deleted_spans`), even while its words are still in the recording. A piece that would overlap sound already
  stored in the conversation is left out (`conflict`), and so is one whose time another conversation of the account has
  sound for, but for two seconds at the edges. That compares times, not sound: a second device that recorded the same
  minutes keeps a piece out as well. The other conversations are looked at once for each recording, so a second device
  that uploads during those seconds can still give two conversations sound for the same time.
- **Left alone:** accounts that ever switched cloud sync off since its version is counted, with any deletion marker or
  request, or with a legal hold. Read when the list is written (again before each page), for every list and report,
  twice for every upload and around every write. They get an empty list, and an upload is answered `later` with nothing
  stored. If cloud sync goes off, or off and on again, while pieces are written, what was just written is erased. A
  piece can be stored in parts; the account and the recording are read before each of them.
- **A recording that changes while it is saved:** deleted, cut, hidden, merged, its cloud sync off or a line gone:
  nothing more is written and the answer is `later`. What was written since the last look is erased at once, those
  objects only, by their generation (`Save.check_owner`). While another deletion of the owner's runs, it tries again for
  up to 14 s. In rare cases (that deletion runs longer, the server stops right after a write, the recording can't be read
  twice in a row) one part stays until the recording or the account is deleted. A deleted or merged recording and one
  under a hold are left to the erasure that every save owes, because a merge may be copying the sound.
- **Switched off:** new requests get 404 at once. An upload that is already being stored finishes the recording it is at
  and starts no other.
- **How much a phone still has:** `POST /v2/sync-local-files/audio-resend/{page}/held` takes a number of stretches and
  their seconds, kept on the page. No names, no times. The page also adds up the uploads and bytes of each day.
- **What it never does:** transcribe, create a conversation, use an allowance, or tell a phone to delete its copy.
- **Answers:** `stored`, `not_needed`, `unproven` (asked for three times at most) and `later`. The first two remove the
  stretch from the list. A temporary failure is a 503 with `Retry-After`. Whatever the answer, one stretch is asked for
  on at most ten different days, server errors included; the day is written down before anything is decoded.
- **Too much for one upload:** more than 80 files, 30 MB (Cloud Run itself takes 32 MiB) or a name over 200 bytes is a
  400, more than 200,000 frames or an hour of sound is `unproven`. Both cost the stretch a day and none of its three
  tries, and so does an upload that breaks off on its way. The app leaves a stretch that is too much out: a request that
  Cloud Run refuses never reaches this code, so it could not be counted. The frame size and rate in a file's name count
  only where they are ones a recorder writes.
- **The list:** `users/{uid}/audio_resend/{page}`, written by `scripts/load_audio_resend_windows.py`, erased with the
  account. It takes a fixed list of pieces and a file with what the jobs database says about them now: exact times and
  conversation of each piece that may still be asked for. A piece keeps being there after a save settled it as
  `staged_missing`, so it doesn't matter which comes first. The script itself asks neither the database nor workerd, and
  it refuses answers that belong to another list or are older than two hours. The answers have no line counts, so the
  server stores such a piece line by line, never whole. Only owners whose consent version is missing or 0 get a list,
  and a version that can't be read stops the run. Nor does it start when its leave-out file is older than the list of
  people who must get none (`--never`), or lacks one of them. The list itself is a dry run by default and takes only the
  input whose checksum it is given. Failed calls are tried again, and a stopped run goes on where it was. A daily and a total number
  of lists limit every run that writes, and a run that stops still counts the lists that were being written.
- **Refactor:** `go_session_audio.save` is split into listing, `attempt` and settling, so both callers share one save.
  Its behavior is unchanged. `Save.policy` is what a save asks before and after each write, so this one can ask more.
- **Watch:** `omi_audio_resend_pieces_total{outcome}` and `omi_audio_resend_windows_total{result}`.

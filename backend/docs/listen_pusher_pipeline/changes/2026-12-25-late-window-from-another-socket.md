# 2026-12-25: an open recording accepts a window its other socket stored

- A phone can hold two sockets for one recording: the app's own and Android's native background one, or an old connection that is
  still storing its last window after a reconnect. Once the newer socket owned `listen_batch_producer`, the other one's stored
  window was refused with `desktop batch capture owner unavailable`.
- The sound was not lost. The file was already in the recording's prefix, so transcription and playback used it at its own time.
  Two things were wrong: the recording's start or end stood up to 310 s away from its sound, and the phone was never told the
  window was kept, so it could send it again.
- `note_server_batch_audio` now accepts that window while the recording is `in_progress`, not closed, has no finalization job and is
  not deleted. The deletion check is read live in the transaction that writes. The caller then sends the custody receipt.
- Accepting it stops empty cleanup (`has_content`, `server_batch_audio_received`). When the recording already has bounds, a clock
  moves to the window's edge only if the pause before it is at most `CONTINUE_GAP_SECONDS` (120 s) and no other recording of the
  device, no `deleted_spans` entry and no start of an erased conversation lies in between. Otherwise the clocks stay and only the
  receipt is sent. Words keep their real time in both cases, and the pause plays as silence.
- The two neighbour reads are plain queries, made only when a clock would move, so they take no locks on live rows.
- Unchanged: the token, its lease and session, who may close or release, billing (each socket counts the time it received), and
  every refusal on a closed, finalizing, finished, deleted, discarded, locked or parked recording. The same window twice writes
  nothing. Sound heard by both sockets is still trimmed by transcription and by playback.
- A replaced socket without a token is no longer ended by this refusal. A socket that starts beside an owner is still turned away at
  its first sound.
- Python only. Go's `publish` still requires the owner.
- Production, 2026-12-18 to 2026-12-25 (metadata only): 53 live recordings had such a refusal. 33 were open and owned by another
  socket, which this accepts; 3 of those have a pause over 120 s (the longest 202 s) and keep their clocks. In 6 the finalization
  job already existed. 14 had been closed first and stay unfinished; they are repaired separately.

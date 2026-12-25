# A burst after an outage no longer ends the session

A client that kept audio through a dropped connection sends it all when it is back. The
[live tail](../live-listen.md) holds 26 s and drains at the catch-up rate (1.5x), so a longer burst
filled it. The full tail then counted as a dead leg, every provider hop met the same burst, and the
listen session closed with 1011. Nothing after the close was archived either, so no later pass could
repair the transcript.

A full tail now sheds its oldest waiting audio, at least 5 s at a time, and the leg lives on. A
message longer than 1 s is queued in 1 s pieces, so one large message loses only its excess. The
archive receives the whole burst.

- Stored audio no provider heard still owes its words: shed, expired after 28 s, or cut at close.
  The recording gets `record_lane_owner=batch_live_v1` while it runs, whatever its cohort or language.
  Finalization then registers it and batch transcribes the whole recording from storage, replacing its
  live words. An auto-language recording needs whole-unit language proof first.
- The batch lane does not meter such a recording again; its minutes are the live clock's. Compute is
  spent on the whole recording.
- No mark without stored audio, for custom STT, phone calls and onboarding, or while live batch
  admission is off. A recording already finished when its audio is dropped keeps the gap. The log line
  `event=live_words_owed outcome=refused` counts refused marks.
- Later words keep their own audio. The provider clock runs on over a hole, so with
  `AUDIO_TIMELINE_V2` off both callback paths add the dropped length to visible times. A sentence
  across a hole starts where it was spoken and gets no capture window.
- A shed interval alone leaves the replay ring. Speech sent before it and not yet answered stays
  owed to the next provider. Expiry (28 s residence) still cuts everything older, as before.
- A stalled provider dies on its 2 s write limit, now also on a replacement leg. Without one, a full
  tail ends the leg only when nothing was written for 10 s.
- Fair-use provider minutes are taken back for shed audio.
- Bounds are unchanged and now hold for inherited and admitted audio too: 26 s per live tail
  (832,000 bytes at 16 kHz), 28 s residence.
- Shed audio counts in the same `REPLAY_SKIPPED` seconds as expired audio. A full tail no longer
  reports `send_queue_full`; that reason now means a full provider send queue.
- No flag, no wire change. Released clients benefit as they are.

Tests: `tests/unit/test_listen_outage_burst.py`, `test_live_tail_catchup.py`,
`test_live_replay_provider_pairs.py`.

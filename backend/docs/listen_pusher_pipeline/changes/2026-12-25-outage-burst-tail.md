# A burst after an outage no longer ends the session

A client that kept audio through a dropped connection sends it all when it is back. The
[live tail](../live-listen.md) holds 26 s and drains at the catch-up rate (1.5x), so a longer burst
filled it. The full tail then counted as a dead leg, every provider hop met the same burst, and the
listen session closed with 1011. Nothing after the close was archived either, so no later pass could
repair the transcript.

A full tail now sheds its oldest waiting audio, at least 5 s at a time, and the leg lives on. A
message longer than 1 s is queued in 1 s pieces, so one large message loses only its excess. The
archive receives the whole burst, which is what the record projection needs to replace the live gap
for recordings it owns. Recordings without that projection keep the gap, so a client should send held
audio no faster than the catch-up rate.

- Later words keep their own audio. The provider clock runs on over a hole, so with
  `AUDIO_TIMELINE_V2` off both callback paths add the dropped length to visible times. A sentence
  across a hole starts where it was spoken and gets no capture window.
- Live words are still lost. A client that sends held audio at once, then stays connected, loses 6 s
  of live words after 30 s offline and 36 s after 60 s. After 10 s it loses none.
- Only the shed interval leaves the replay ring. That does not save speech sent before it if the
  provider dies right after: one replay carries the newest 19 s (25 s wall, less 5 s to connect and a
  1 s margin), and over 20 s are waiting. That limit is unchanged. Expiry (28 s residence) still cuts
  everything older.
- A stalled provider dies on its 2 s write limit, now also on a replacement leg. Without one, a full
  tail ends the leg only when nothing was written for 10 s.
- Fair-use provider minutes are taken back for shed audio. Two small errors remain: a debit still open
  when the session ends is dropped, and audio inherited by a replacement was never counted but can be
  taken back. Each is at most 26 s a time.
- Bounds are unchanged and now hold for inherited and admitted audio too: 26 s per live tail
  (832,000 bytes at 16 kHz), 28 s residence.
- Shed audio counts in the same `REPLAY_SKIPPED` seconds as expired audio. A full tail no longer
  reports `send_queue_full`; that reason now means a full provider send queue.
- No flag, no wire change. Released clients benefit as they are.

Tests: `tests/unit/test_listen_outage_burst.py`, `test_live_tail_catchup.py`,
`test_live_replay_provider_pairs.py`.

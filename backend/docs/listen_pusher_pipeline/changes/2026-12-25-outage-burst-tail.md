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

- Bounds are unchanged: 26 s per live tail (832,000 bytes at 16 kHz), 28 s residence. A leg that stops
  writing still dies on its write or residence deadline.
- Shed audio counts in the same `REPLAY_SKIPPED` seconds as expired audio. A full tail no longer
  reports `send_queue_full`; that reason now means a full provider send queue.
- No flag, no wire change. Released clients benefit as they are.

Tests: `tests/unit/test_listen_outage_burst.py`, `test_live_tail_catchup.py`,
`test_live_replay_provider_pairs.py`.

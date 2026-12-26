# A returning phone waits for its old connection

SCA-9435. Contract: [mobile server-batch reconnect grace](../record-seal-and-scheduling.md#mobile-server-batch-reconnect-grace).

When a phone reconnected before the server had closed its old connection, the new one was refused with 1013
(`producer_busy`) and the app tried again later. 98% of old connections finish within 10 s, so the new one now waits.

- **While it waits** `EarlyPackets` is the socket's only reader. It keeps the phone's packets in order with their arrival
  times; the ordinary receive loop reads them first and stores them at those times. A hang-up is acted on only after the
  sound that came before it. The phone gets no custody receipt until its sound is stored.
- **A connection that never closes** is asked to let go. It watches until it has heard nothing for 5 s. If packets still
  come it answers `in_use` and the new connection is refused. Otherwise it answers `closing`, stores its sound and
  releases normally. A packet that arrives after the last silence check and before the socket closes is neither stored
  nor confirmed. Android's background socket never lets go: it answers `in_use` at once.
- **A holder that is stuck or whose process died** answers nothing. The new connection is refused after 10 s and the
  holder keeps its full 300 s lease: there is no way to tell it from one that is still storing sound.
- **No packet is stored twice.** The app gives a packet to its one current socket. Android's background socket does not
  follow that rule, so neither side of a wait may be one. The release must also come from the exact holder waited for and
  say its last packet came before the new connection opened. The same proof is needed to take held packets into a next
  recording, for example at midnight. Packets are never compared or skipped.
- **Only app build 1789 or newer waits.** Builds before Sep 26 marked pendant sound as delivered once it was sent, and
  later ones up to at least 1520 did so for the phone's microphone. A refusal after a wait would leave a gap in their own
  file. A build that does not say its number is refused at once, as before.
- **Limits:** 256 waiting connections and 16 MiB per process, one process per pod. Above either, a new one is refused at
  once. The worst ten seconds on one pod between Dec 18 and 25 had 114 refusals. A draining pod refuses.

Off: `LISTEN_PRODUCER_WAIT_ENABLED=false` on backend-listen. New connections are refused at once again; holders still
answer requests, so pods with different settings can run together, and an older pod never answers.

Read `omi_listen_producer_wait_total{outcome}`, `omi_listen_producer_wait_seconds` and
`omi_listen_producer_answer_total{answer}`. The server not noticing a dead connection shows in two places: answers
`closing` are the ones the wait repaired, and waits `no_answer` are phones refused after 10 s because the old process never
replied (or is an older pod). `still_storing` had answered but was not done at 15 s. `overlap` should stay near the share of old pods and Android holders;
`error` should be zero.

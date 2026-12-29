# Live STT drains latch an undrained tail dead; Soniox held recovery bills only a sent POST

Live STT drains (see [provider STT stream ends](../live-listen.md#provider-stt-stream-ends)) could drop the tail
of a session while the socket still read alive, so the caller never replayed it.

- **Parakeet** (`ParakeetWebSocketSocket.drain_and_close`): queued audio plus `finalize` now get their own 10 s
  window (`PARAKEET_WS_DRAIN_TIMEOUT`); the 5 s flush and 10 s receiver grace no longer eat it. A full send
  queue at drain, or a sender or receiver cancelled before `finalize` and its flush completed, latches the
  socket dead. So does a receiver cancelled before the provider closed after `finalize`: the 5 s sleep is
  not proof the tail flushed. The enqueue no longer blocks on a full queue.
- **Modulate** (`SafeModulateSocket._drain_and_close`): a full send queue latches dead as `send_queue_full`; a
  send loop that misses the 10 s drain latches dead as `replay_send_stalled`. Neither waits 60 s for a `done`
  frame that cannot come. `_flush_partial` errors are no longer swallowed.
- **Soniox held recovery** (`utils/stt/soniox_batch.py`): `submitted` is set only once `POST /transcriptions`
  reached the HTTP client. An HTTP-permit wait timeout or an allowance-observation failure is unbilled. Async
  polling is bounded by the 120 s deadline, not 60 reads. The sync path keeps its 60-read cap: fast finish polls
  every 0.5 s and needs the ~30 s cap to leave its Modulate retry budget. DELETE cleanup is unchanged.

No flag; rollback is a revert. Tests: `tests/unit/test_stt_clean_close_latch.py`,
`tests/unit/test_modulate_stt.py::TestDrainTailCustody`, `tests/unit/test_soniox_batch.py`,
`tests/unit/test_soniox_batch_async.py`.

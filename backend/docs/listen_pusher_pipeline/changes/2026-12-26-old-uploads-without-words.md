# Old uploads without words can be finished

Pieces parked before [two empty answers closed a piece](../batch-pipeline.md) keep their whole upload `partial` for ever,
and the phone asks for it again and again. `scripts/batch_no_speech_close.py` finishes such uploads, and can undo it.
Steps and limits: [runbook](../../runbooks/batch-no-speech-close.md).

- Only the upload's record moves to `completed`. The pieces stay parked, so no recognizer, merge, projection, charge or
  notification runs, and no card appears.
- The phone's status answer (`durable_status`) counts the pieces named in `no_speech_close` as done. Before, a parked piece
  in a completed upload would have read as "failed".
- The sound gets an end, 30 days later. It had none.
- `stuck_people` does not count these pieces as somebody waiting, and reads past all of them to a piece that does wait.
- An older server tells the phone "failed" for a closed upload: `apply` only when every server is new, `undo` before a rollback.

Nothing runs by itself: no switch, no job. An operator runs the program after the deploy.

Proof: `tests/unit/test_batch_no_speech_close.py` and, on a Firestore emulator,
`scripts/batch_no_speech_close_emulator_test.py` (undo, thirty days of kept sound, immediate account deletion).

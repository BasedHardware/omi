# The final speaker pass checks its audio again before the diarizer

Before the joined audio of a card goes to the diarizer, the pass now asks again whether every piece may still be used:
the check that already ran after the diarizer. A deletion, or cloud sync turned off, while the pieces were being read
ends the pass as `failed_revoked`, and the audio is not sent. It covers the pieces of both engines and has no switch.

Cost: one more call to `workerd` for each card, or one more reference read for each Python piece.
`tests/unit/test_batch_final_pass.py` deletes the audio between the read and the diarizer, for both engines.
See [Go units in the speaker step](2026-12-25-go-unit-speaker-evidence.md).

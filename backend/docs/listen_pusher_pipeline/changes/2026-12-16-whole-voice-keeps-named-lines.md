# Whole-voice naming keeps lines already named to someone else

`PATCH /v1/conversations/{id}/recording-speakers` with `whole_recording: true` used to name every line
of the selected scoped voice, including lines already named to another person or marked as the wearer.
A diarized voice can hold two people, so one tap could overwrite someone else's label.

Expansion now skips a line whose label differs from the new name, unless the request selected that
line or another line with the same label. Correcting a named voice therefore still moves that
voice's own lines. Unnamed lines are named as before. When any line is skipped, the request writes
segment receipts only, with no `manual_speaker_assignments.voices` default. A voice default would
relabel the skipped lines when the transcript is read. Released clients send every line of the
voice as selected, so this guard covers lines they did not list. The mobile sheet stops listing
lines named to someone else (SCA-8667). The `voice` request form and `use_for_speech_training` are
unchanged.

Contract: [recording renames](../speakers.md#transactional-manual-speaker-boundaries).
No flag; revert the change to restore whole-voice overwrite.

[Tests](../../../tests/unit/test_recording_speakers.py)

# Speaker naming requests say which line was tapped

`PATCH /v1/conversations/{id}/recording-speakers` accepts an optional
`tapped_line: {conversation_id, segment_id}`. It must name one of the selected lines; otherwise the
request is rejected with 422.

Released clients list every line of the voice as selected when "whole voice" is on, so the
whole-voice guard ([whole-voice-keeps-named-lines](2026-12-16-whole-voice-keeps-named-lines.md))
could not tell "correct this named voice" from "name the unnamed part of a merged voice", and a
listed line named to someone else was overwritten. With `tapped_line`, only the tapped line counts
as selected: whole voice writes it, unnamed lines, and lines carrying its label or the new one. A
listed line named to someone else or marked as the wearer is kept, and the save writes no voice
default. Without the field, behavior is unchanged. The mobile naming sheet sends it from the
conversation detail and live capture saves (SCA-8667).

Contract: [recording renames](../speakers.md#transactional-manual-speaker-boundaries).
No flag; the field is additive and optional.

[Tests](../../../tests/unit/test_recording_speakers.py)

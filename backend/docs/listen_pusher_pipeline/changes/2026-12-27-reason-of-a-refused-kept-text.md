# Tell why a kept recording text was refused (2026-12-27)

`omi_from_segments_text_checks_total{outcome="refused"}` has two reasons now. `continued`: its owner deleted, hid or
corrected words in a later conversation of the same recording. `none`: they did it in the recording's own conversation,
as before. The answer to the app is the same 422 for both.

A search for later conversations that runs out of time was already answered 503 with `Retry-After` and counted as
`unclear` with the reason `unreadable`. A test holds that now, for both searches, before a text is stored and in the step
that stores it.

`left_alone` with the reason `unreadable` counts only a stored upload that can't be decoded. Until now it also counted a
read that failed only this time, such as of a transcript kept as an object.

[Route tests](../../../tests/unit/test_from_segments_durable_handoff.py)

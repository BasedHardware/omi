# Playback pieces with a stalled client clock

Go Batch raises `BESIDE` from 5 to 50 ms. When a client repeats the same integer
second, distinct pieces can use the original name and the next 50 millisecond
names. Writes remain create-only. A full window still returns `conflict`.
The dry run uses the same window, and a free first name costs no extra GCS calls.
Resent audio still uses `most_beside=0`. No flag change is needed.

[Save states](../../../../backend-go/deploy/workerd/README.md) ·
[Collision tests](../../../tests/unit/test_go_session_audio.py)

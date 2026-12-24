# The v3 recovery sweep continues past a failure

The five-minute conversations v3 sweep runs its phases in order: stale owners, owed summaries, pending audio
purges, transcript parts, memory. One failed wake or unreadable row used to end the sweep there, so later
owners and phases waited for a sweep without errors.

Each owner, row and phase now fails alone. A wake phase ends early after three failed wakes in a row, so that a
queue outage does not use up the sweep's deadline; the later phases still run. If a wake, row or scan failed,
the route answers 500 at the end. A failed audio purge keeps its own durable retry, as before, and does not by
itself fail the sweep. Nothing owed is cleared by a failure.

`omi_conversations_v3_sweep_steps_total{phase,outcome}`: `finished`, `failed`, `stopped`. There is no switch.

Pusher's `BUCKET_SPEECH_PROFILES` is aligned with the other services in the same change.

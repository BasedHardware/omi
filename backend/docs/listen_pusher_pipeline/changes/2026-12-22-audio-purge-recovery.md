# Recover abandoned conversation audio purges

On December 21 two abandoned audio gates refused recording writes for six hours (SCA-10443).
Standalone privacy prefix purges and v3 recording and donor sweeps now arm the existing
conversation erasure reconciler. Non-cascade and developer deletes atomically hand the
running gate to a recoverable token for GCS prefixes, even with canonical storage enabled.
Prompt cache deletion and pack rewrites precede the handoff. Frames require a successful
handoff back to the original token. Neither handoff admits writes or holds.
The [durable audio outbox](../audio-custody-and-playback.md#durable-audio-outbox-default-on)
and the account write fence keep their existing admission rules.

A gate becomes eligible for recovery 90 seconds after acquisition, handoff or the last GCS
mark or clear. The default 60-second reconciler checks four due accounts per tick. With a healthy
scheduler and no backlog this gives up to 150 seconds plus settlement time. In the fake-clock
tests a worker lost between calls released at 90 seconds and one lost during a delete at
149 seconds with an offset tick. This is a recovery schedule, not a timeout on exclusion.

Each synchronous GCS DELETE has a 10-second timeout and SDK retries disabled. A timeout
does not prove the server stopped. Recovery rotates the token and repeats only the marked
generation and metageneration. Success, absence or a precondition miss proves the old
request cannot delete anything further. If proof fails the gate stays closed and another
tick retries. A late worker cannot clear that mark, delete the next object or commit a
regional route deletion. Read-only listing may outlive recovery and loses mutation authority.

Old readers already honor running gates and outstanding remote work. Only new prefix
owners publish the due field. Unmarked gates, including broader outer operations and
canonical pack rewrites, keep their original policy. During rollback via Delivery, drain
marked requests before removing the last recovery worker. A legacy reader cannot settle
a remote mark. After rollout compare 24 hours of attributable Listen refusals with the
incident and report unknown when attribution is unavailable.

Regression coverage lives in `tests/unit/test_audio_purge_gate.py` and `tests/unit/test_audio_purge_routes.py`.

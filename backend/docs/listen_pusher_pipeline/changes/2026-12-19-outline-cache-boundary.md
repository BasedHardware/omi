# Outline cache rollback and public instructions

Caller markings survived the gateway rollback and could keep billing explicit
writes. Python and Go now strip them when explicit caching is off. A separate
default-off Python experiment shares only pinned public instructions, excluding
the variable rules, transcript and all notes calls. No prompt or tier changes.

See [controls and readback](../../runbooks/conversation-flex-replay.md#outline-cache-controls).
Synthetic stream and nonstream wire coverage lives in
`tests/unit/test_gateway_outline_cache.py`. The Go policy replays the Python
marked-part and caller-key vectors with the switch off.

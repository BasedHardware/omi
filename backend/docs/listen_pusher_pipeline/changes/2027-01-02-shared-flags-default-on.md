# Three shared End and live-text flags stay on when their rule cannot be read

`end_open_conversation`, `end_button_by_device` and `instant_live_text` serve everyone. The app keeps them on without
an answer from the flag store (#31901), but the server read a missing rule or an unreadable store as off. An End could
then send its time and the server would ignore it, and a phone that reported its transcript on screen was not streamed.

- Python reads them as on with no rule or an unreadable store: `DEFAULT_ON` in
  `backend/config/reliability_experiments.py`. An account's first check on an event loop uses the rule already in memory.
  A read that raises counts in `omi_fallback_total`
  (`component=feature_flags`, `to_mode=default_on`).
- Go's `syncreceipts.Gate.Enabled` does the same for the two keys the live poll reads.
- No environment variable, wire field or stored shape changes. Nothing changes while the store is readable: the three
  rules are at 100 %.

Rollback: set the rule to 0 % or deactivate it. Deleting the rule leaves the flag on.

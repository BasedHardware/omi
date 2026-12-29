# Background park decisions and recent speech

The live builder records the latest background decision on the builder lease in the existing fenced
park update. No extra document operations, flag, change to seed selection or change to retry timing.
An open leaves this evidence alone. A successful commit can clear the active park, so use the timestamp
to interpret the last observation.

- `v3_park_decided_at` is the transaction clock. `v3_park_decision` is `no_attribution`,
  `already_held`, `filter_disabled`, `locked_closure_exemption`, `pulled_back`, `immature`, `overlap`, `unproven`, `full` or `set_aside`.
- `v3_park_rejected_kind` is null outside size failures. It distinguishes `source`, `derived_card`,
  a proven `indirect_dependency`, `request_too_large` and `unknown`.
  `omi_conversations_v3_park_decisions_total` counts these combinations after commit, using `none` for null.
- `omi_conversations_v3_recent_speech_blocked_total` counts one event per confirmed background park
  outside account deletion with at least one loaded, eligible, completed pending recording with words, no claims or deleted spans,
  and a finish time more than two hours and at most seven days ago. Only `finished_at` sets the age.
  Partial placements and ambiguous spans are excluded. A failed load or bounded page can hide newer
  recordings behind the blocker. A first event before the first scrape can also be missed.

The [alert](../../../charts/monitoring/alerts/conversations-v3.json) checks the 75-minute increase
by reason for five minutes. Agent-only and muted pending a baseline. Silence cannot establish health. Retries count again. These are events, never a count of people.
See [offline checks](../../../tests/unit/test_conversations_v3_park_observation.py).

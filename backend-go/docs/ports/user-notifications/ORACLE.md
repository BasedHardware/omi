# User notifications oracle

Record the initial fixtures after Captain registers the unit, routes and these rule IDs.

| Rule | Observations |
| --- | --- |
| user-notifications.fcm-token | Ordered registration, legacy migration, stale order, exact retry and strict order validation. Compare device and user writes, timestamps, status and effects. |
| user-notifications.time-zone | Validating against the scheduler catalog, trimming, preserving false and zero, unchanged no-op. |
| user-notifications.notification-settings | Defaults, partial update response and range validation. |
| user-notifications.mentor-notification-settings | Default zero, merged write and invalid range. |
| user-notifications.daily-summary-settings | Defaults, atomic combined patch, null no-op, invalid depth and hour. |

Run `make parity-record UNIT=user-notifications`, then `make parity-rerecord UNIT=user-notifications`, then `make parity UNIT=user-notifications`. The recorder owns `then`. Timestamp and validation message normalization use the existing shared rules. Firestore emulator tests separately exercise concurrent schedule and timezone writes, account deletion and an ordered replay after a newer timezone sync.

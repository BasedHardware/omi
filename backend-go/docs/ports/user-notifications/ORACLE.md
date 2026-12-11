# User notifications oracle

The corpus contains 44 cases across eight routes. The recorder runs the FastAPI routes at Python source revision `fbbdf09155de` with synthetic accounts on a local Firestore emulator. The Go runner replays the requests through apix and compares response status, body, headers, durable state, effects and operation counts.

| Rule | Observations |
| --- | --- |
| user-notifications.fcm-token | Ordered and unversioned registration, first registration without device headers, order bounds and conflicts, exact replay after a newer timezone sync, legacy fallback precedence and duplicate cleanup. Observe platform and device activity, Redis throttles, and deletion refusal. |
| user-notifications.time-zone | Scheduler catalog coverage across the Americas and the Pacific, whitespace trimming, explicit false and zero values, and unchanged settings. |
| user-notifications.notification-settings | Defaults, independent field patches, range validation and missing authorization. |
| user-notifications.mentor-notification-settings | Default zero, merged write and invalid range. |
| user-notifications.daily-summary-settings | Defaults, atomic combined patch, null no-op, invalid depth and hour. |

[Round 9](../integration/answers/user-notifications-integration.md) approved omitting the `Push Token Status` analytics event. Authenticated requests record the platform and valid device activity after the account-deletion gate. Firestore fences protect each write. An exact registration replay preserves the accepted device and the current schedule while reconciling a legacy singleton or duplicate fallback.

The comparator uses the shared normalization rules for server timestamps, generated IDs and validation wording. The fixture that observes new Redis throttle keys uses a future clock so the Python recorder can read the keys after restoring wall time.

Run `make parity-record UNIT=user-notifications` and `make parity-rerecord UNIT=user-notifications` to regenerate and check the goldens. Run `make parity UNIT=user-notifications`, `make parity-selftest UNIT=user-notifications` and `make parity-mutate UNIT=user-notifications` to verify the recorded contract. The Firestore race tests also cover concurrent schedule and timezone writes and a deletion fence that closes after HTTP admission.

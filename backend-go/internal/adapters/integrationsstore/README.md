# Slice 1a integration reads

`Bind` supplies typed handlers to `internal/api/integrations`. The store checks the app key before
the HTTP shell checks the account-deletion marker. Owner queries run with a Firestore
fence. Shared views and entitlement reads come through owner ports.

| Contract | Test |
| --- | --- |
| Connection responses, calendar reads, X ordering, messaging seats and import ownership | `TestSlice1aHTTPParity` |
| Developer app key, enablement, capabilities, pagination, filters and locked previews | `TestSlice1aHTTPParity` |
| Deletion rejection, fail-closed authority, Firestore read counts and zero writes | `TestSlice1aHTTPParity` |
| Transaction-local channel switch and subscription reads | `TestMessagingSharedReads` |
| Search request speaker validation | `TestSearchSpeakerType` |

## Messaging proofs

`TestMessagingProofs` in cmd/apidreplay replays the FastAPI route, with
the same synthetic entropy for both processes. The production binding uses
crypto/rand. Follow the [archive refresh steps](../../api/memories/README.md#refresh-the-python-comparisons)
with `unit=messaging-proofs` and `-run '^TestMessagingProofs$'`. The SDK
accounting check includes authentication and rejects excess reads. A
retry starts from the previous reservation and proof state.

The full-mode unit checks the channel policy, cohort, subscription, seat
cap and line placement together. The proof and its mirror commit in a
second fenced transaction. Capacity refusals save a waitlist entry instead.
`TestProofSwitchRefreshesAfterOneMinute` checks the optional remote switch
across requests. The shared chat counter uses Redis. No Postgres tables
or composite indexes are involved.

Rollout needs reads of deletion markers, users, rollout_cohorts, the optional
switch and channel_capacity including members and lines. Grant writes to
the line records, user channel_lines and channel_waitlist, and global and
per-user channel_link_proofs. Match Python's messaging policy, environment,
link targets and subscription settings. Resolve the outstanding plan alias
flag review and the caller policy with the route owner first. The manifest
specifies Firebase for link proofs. The replay kit accepts its synthetic
admin fixture as Firebase. The separate settings route stays on Python
pending reconciliation of its write contract.

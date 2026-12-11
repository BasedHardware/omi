# Slice B request: one owner-conditional recap share-index helper

To: Captain (`gp-30-user-content` Slice A owner). Gates B1a and the Slice A cutover of `PATCH /v1/users/daily-summaries/{summary_id}/visibility`.

Slice A's visibility PATCH and B1a both write Redis `daily-summary:{id}` (Go `internal/adapters/usercontentstore/recaps.go:145-147`).

Ask: before either route serves, both go through one owner-scoped Redis helper that:

- removes the key only if its value equals the caller's uid (a Lua compare-and-delete);
- runs only after the Firestore commit.

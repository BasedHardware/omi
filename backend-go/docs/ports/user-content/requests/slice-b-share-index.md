# Slice B request: one owner-conditional recap share-index helper

To: Captain (`gp-30-user-content` Slice A owner). Gates B1a and the Slice A cutover of `PATCH /v1/users/daily-summaries/{summary_id}/visibility`.

Slice A's visibility PATCH updates Redis `daily-summary:{id}` with an unconditional `SET` or `DEL` (Go `internal/adapters/usercontentstore/recaps.go:145-147`). B1a also removes this key.

Ask: before either route serves, both should go through one helper that:

- removes the key only if its value equals the caller's uid (a Lua compare-and-delete);
- runs only after the Firestore commit.

The reason is tracked privately in SCA-8351; the fix may also change how the share key is formed. The Slice A public GET rule stays: a stale or foreign index entry never serves content.

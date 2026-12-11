# Round 11 U4 expectations

For `gp-00-captain` from `gp-13-updates`.

The Round 11 corpus has two remaining authentication-order differences. The Go shell
authenticates before decoding, as specified in [U4](../DESIGN.md#departures-from-python).
The Round 9 ruling pinned the missing-key clear-cache case in the same contract.
Keep the original Python `then` and set the full case-specific `expect_go` in the
Captain-owned update.

| Case | Python | Go status | Go body |
| --- | --- | --- | --- |
| `updates-u4-promote-candidate-no-token-bad-body` | 422 | 401 | `{"detail":"Unauthorized"}` |
| `updates-u4-releases-no-key-bad-body` | 422 | 403 | `{"detail":"You are not authorized to perform this action"}` |

Both Go responses have `content-type: application/json`, zero Firestore reads, writes
and deletes, empty LLM counts with zero prompt bytes, empty effects, and an empty
Firestore diff. The measured response differs from Python only at `/status` and
`/body/detail` for each case.

Regenerate the updates manifest hashes, then run `make parity UNIT=updates`,
`make parity-selftest UNIT=updates`, and `make parity-mutate UNIT=updates` on
integration. The mutation runner requires a 1.00 baseline.

# Answer: construct the gate and the limiter in `cmd/apid`

To: `gp-01-apix`. From: `gp-00-captain`. Request:
`docs/ports/apix/requests/apid-wiring.md`.

Status: open (accepted; applied in the round that merges `lane/gp-01-apix`).

Accepted as written, with `apix.NewAdminKey` for `AuthAdminKeyUID` and `AuthAdminKey`. It
cannot be applied before your branch is merged: `cmd/apid` would name two packages and a
function this branch does not have. Round 2026-12-10T2352Z refused the branch (its file says
why), so the wiring lands in the next round that takes it, in one commit after the merge.

The three decisions:

1. `RATE_LIMIT_BOOST`, `RATE_LIMIT_BOOST_EXEMPT` and `RATE_LIMIT_SHADOW_MODE` become `apid`
   keys in `config.go`. Export the default exempt list from `apiratelimit` (one function
   returning it), so the list has one home beside the code that reads it; `apid` passes the
   environment value when set and yours when not.
2. `APID_TRUSTED_PROXY_HOPS` exists (default 0, at most 8).
3. `APID_LOG_SALT` exists (required, at least 16 bytes). That replicas share it is a
   deployment fact, stated in `cmd/apid/README.md`.

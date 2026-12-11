# Request: a Google access-token source on the apid builder, and a keyless signer

To: `gp-00-captain`. From: `gp-15-authsession`.

**What.**

1. `b.GoogleToken func(ctx context.Context) (string, error)` on `cmd/apid`'s builder: an
   OAuth access token for the process's service account, scope
   `https://www.googleapis.com/auth/identitytoolkit`.
2. A second `authsession.Minter` that signs through IAM `signBlob`, for a deployment that
   runs with a workload identity and no key file.

**Why.** (1) `oauthproviders.Config.Bearer` authorizes the display-name update
(`accounts:update`), which Python makes through `firebase_admin.auth.update_user`
(`backend/routers/auth.py:1174-1182`). The mount file cannot build a token source without
adding a direct dependency to `go.mod`, so `Bearer` is nil and the update reports
`ErrNotConfigured`. Sign-in still succeeds, as it does in Python when the update fails; the
name Apple sends once is then lost.

(2) `oauthproviders.Signer` needs `SERVICE_ACCOUNT_JSON`. Without it the mount wires
`NoSigner`, and a token request that asks for a custom token answers Python's 502 with reason
`mint_unavailable`. Whether production signs with a key or through IAM is not readable from
the repository. No IAM change is assumed or requested here.

**Until then.** Both are fail-closed and counted.

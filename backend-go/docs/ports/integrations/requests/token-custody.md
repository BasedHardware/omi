# Request: where third-party credentials live when Go reads them

To: the captain (path B also needs a Python change on `main`). From: `gp-36-integrations`.

Slices 1b and 2b (DESIGN.md rows 14–16 and 25–33) read or write Google and X OAuth credentials.
Today these are plaintext `access_token` / `refresh_token` fields on
`users/{uid}/integrations/{google_calendar,x}` (`backend/database/users.py:2998-3015`,
`backend/utils/x_connector.py:228-243`). `backend/docs/integrations/oauth-control-plane.md`
makes Python the credential authority and says a rewrite must not read live plaintext rows.

Go will not hold a plaintext credential at rest. Pick one:

- **A. Control-plane vault.** Go waits until `utils/external_oauth` has a production repository
  and a KMS-backed `ExternalSecretExecutor`. Go then calls a lease port and never sees ciphertext.
  Cost: blocked on the KMS, IAM and verification gates in that doc. No date exists.
- **B. Seal the legacy rows in place (recommended).** Use the existing `ENCRYPTION_SECRET` through
  the existing codecs (`backend/utils/encryption.py:15-70`, Go `internal/platform/crypt`):
  `access_token_enc` / `refresh_token_enc` (per-uid HKDF, AES-GCM). It adds no secret and no
  infrastructure. Order:
  1. Python readers of these fields accept `*_enc` and fall back to plaintext (Google:
     `utils/retrieval/tools/google_utils.py`, `routers/google_calendar.py:155-167`, chat calendar
     and Gmail tools; X: `utils/x_connector.py:262-303`).
  2. Every Python writer writes `*_enc` and deletes the plaintext field in the same write.
  3. Only after both serve does any Go writer run. Go seals on every write and never writes plaintext.
  4. A one-off backfill seals the rest. Its read budget goes on the issue first.

Under both paths every Go writer writes only the credential fields, as `UpdateAtVersion` at the
Firestore `LastUpdateTime` of the read it leased (`internal/platform/docstore/docstore.go:340`),
and never rewrites a dict it read earlier. This needs no Python writer change: every Python
`set(merge)` (`database/users.py:2998-3015`) advances `UpdateTime`, so Go's write loses any race
and is dropped. Python writers' own conformance is reviewed privately (SCA-8351).

Until this is answered, the adapter for slices 1a and 2a uses a field mask without credential
fields, except a presence bit reduced inside the adapter (`calendar_onboarding.py:42`).

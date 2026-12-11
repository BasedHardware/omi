# Request: a byte-exact GET with an allow-listed redirect in `httpx`

From lane `gp-13-updates`, 2026-12-10. For: `gp-00-captain` (`internal/platform/httpx`, frozen to this lane).

## What

Beta promotion and break-glass rollout verify a release from its own assets before a pointer moves (`backend/utils/beta_candidate_evidence.py:143-205`, `backend/utils/beta_breakglass_evidence.py:119-327`): they download a release asset from `https://github.com/BasedHardware/omi/releases/download/<tag>/<asset>`, which answers `302` to a signed `objects.githubusercontent.com` or `release-assets.githubusercontent.com` address, hash the bytes with SHA-256 and compare with the digest in the manifest. `httpx.Client` decodes JSON only and does not expose the body bytes or follow a redirect to a second origin.

## Signature wanted

```go
// GetBytes sends GET and returns the response body unchanged, up to limit bytes. A body
// longer than limit is a Fault (FaultTooLarge), never a truncated result. A redirect is
// followed only to an origin in allow; any other Location is a Fault (FaultRedirect). No
// request header is forwarded across origins.
func (c *Client) GetBytes(ctx context.Context, path string, header map[string]string, limit int64, allow []string) (body []byte, fault *Fault)
```

## Why

The digest must be computed over exactly what a user's updater will download. A decoded or re-encoded body cannot be compared, and following a redirect to an origin nobody listed would let a release body point the verifier anywhere.

## Until then

`internal/adapters/githubreleases` has the release list only. The evidence rules (`rules/evidence.go` in the design) and the two routes that need them (`promote-candidate`, break-glass `rollout`) are not built.

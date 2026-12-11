# Request: an `apid` auth class for a pipeline-held shared secret

To: `gp-01-apix`. From: `gp-46-sweeps`. Blocks: sweeps Slice 2, route S2
(`POST /v2/internal/app-review-config/submissions`).

## What

S2's caller is the release pipeline, not a user or a Google identity. Python authenticates it with a header
(`X-Review-Config-Token`) compared in constant time against a Secret Manager value
(`backend/routers/app_review_config_sweep.py:66-88`), with a per-IP rate limit of 10 per 60 s
(`backend/route_policy_manifest.yaml:173`).

## Ask

An auth class `secret-header{header, secret}` in `apix` that:

1. Compares the header with `subtle.ConstantTimeCompare` against a value read through the existing secrets port and
   cached for a stated TTL (Python: 60 s).
2. Answers the same `401` with the same body for a missing header, a wrong value and an unavailable secret.
3. Carries no tenant principal, so the cutover, deletion and BYOK fences do not apply, and declares that in the route
   manifest.
4. Runs the route's rate-limit policy before the secret comparison, and runs body validation in the same order Python
   does (body first, then the header). That keeps the `401`/`422` split equal on parity cases.
5. Exposes a rejection counter labelled by reason, with no header value or prefix in any label or log.

## Test

Parity cases: no header, wrong header, secret unavailable (all `401`, identical bodies), and a valid header with a bad
body (`422`). A Go unit test checks that the comparison is constant-time.

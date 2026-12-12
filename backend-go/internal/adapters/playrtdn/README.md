# Play RTDN

A push requires a Google RS256 signature from the configured JWKS endpoint, a valid time range, the expected audience and the verified service account. The caller handles message decoding.

`TestPushIdentity` covers the contract, cancellation and size limits. No binary registers this adapter.

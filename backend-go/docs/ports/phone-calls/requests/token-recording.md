# Record phone call tokens as digests

GitHub Push Protection rejected the signed Twilio access tokens in two successful recordings.
The [paid case](token-recording/phone-calls-token-basic.json) and the
[free plan with quota case](token-recording/phone-calls-token-free-with-quota.json)
are kept as inputs here until the recorder can save them without token literals.

Add a parity rule that stores a SHA-256 digest of `/body/access_token` in the Python
recording and hashes the Go response token before comparison. The rule should require
a nonempty string on both sides. The frozen case clock keeps the signed JWT deterministic,
so a different claim or signature still fails the comparison.
Then restore both inputs to the active corpus and record them again.

# Phone call token recording

Round 12 restored the [paid token case](../../../../parity/corpus/phone-calls/phone-calls-token-basic.json)
and the [free plan with quota case](../../../../parity/corpus/phone-calls/phone-calls-token-free-with-quota.json).
The recorder stores the SHA-256 of the full JWT and the sorted header and claim
names at `/body/access_token`. The frozen clock makes the signed JWT deterministic,
so a change to any claim value or the signature fails comparison.

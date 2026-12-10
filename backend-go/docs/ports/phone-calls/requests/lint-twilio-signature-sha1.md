# Request: one lint exclusion for Twilio's signature

To: `gp-00-captain` (owner of `.golangci.yml`). From: `gp-20-phonecalls`.

`make lint` reports one finding in this unit:

```
internal/adapters/twilio/signature.go:5:2: G505: Blocklisted import crypto/sha1: weak cryptographic primitive (gosec)
```

Twilio signs each callback with HMAC-SHA1 keyed by the account's auth token, and sends the
result in `X-Twilio-Signature`. The algorithm is the provider's; a receiver that checks the
signature has to compute the same one. `sign` in that file is the only use, it is an HMAC
(the construction does not rest on SHA-1's collision resistance), and the comparison is
constant-time. The expected values in `signature_test.go` were produced by the Twilio
SDK's `RequestValidator` (twilio 9.5.0).

The lane may not suppress a finding and has not. Asked for, in `.golangci.yml`:

```yaml
      # Twilio's callback signature is HMAC-SHA1 by the provider's definition.
      - path: (^|/)internal/adapters/twilio/signature\.go$
        text: "G505"
        linters: [gosec]
```

Until it is added, `make lint` is not clean for this unit by exactly this one line.

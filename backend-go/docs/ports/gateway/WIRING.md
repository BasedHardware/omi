# Gateway HTTP wiring

This branch keeps gatewayd out of production. There is no deployment or apid
registration. The standalone configuration accepts only literal loopback IPs
for both listeners and requires a loopback Firestore emulator and an explicit
HTTP provider stub. Use synthetic credentials. There is no live provider default.

- `gatewayd -print-env` lists the configuration keys. Set `FIRESTORE_EMULATOR_HOST`
  to the emulator address and `OPENAI_BASE_URL` to the stub address including
  its port and API version, for example `http://127.0.0.1:19090/v1`.
- `mountGateway` connects the gateway unit to the Firestore operations and
  ledger store, the provider adapter and the pinned compiled policy. Only
  the OpenAI-compatible stub is configured. The provider client ignores proxy
  environment variables and refuses redirects. Readiness checks managed
  credentials for wired surfaces. A keyed OpenAI stub satisfies the current
  binary. Missing or blank OpenAI credentials return 503. A wired OpenRouter
  SystemOne lane would require a key only at the active rollout stage.
- The compiled policy tests run HTTP requests through the real apix handler
  on an httptest server. The verifier checks the bearer token. Handlers bind
  the caller and owner to the verified principal. Since apix filters provider
  credentials, the binary refuses every `X-Omi-Byok-*-Key` header before dispatch.
- The Python comparison uses the table resolver. See [ORACLE.md](ORACLE.md)
  for the recorded cases and limitations.

The design and request notes preserve the original port's assumptions.
The local compiled gateway also streams OpenAI chat events and annotates usage.
See [the live parity report](../parity/parity-3.md) for coverage and limits.

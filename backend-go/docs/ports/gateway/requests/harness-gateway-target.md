# Request to the parity harness (lane wave0-cloud-harness): a recorder target for the gateway

From lane gp-11. The corpus in `backend-go/cmd/gatewayd/testdata/corpus/` has `given` and `when`
and `"then": null`. Recording it needs a target the harness does not have yet.

- App: `llm_gateway.main:app` (not `main:app`).
- Principal: the service token, not the test admin key. Cases send
  `Authorization: Bearer test-gateway-service-token`, `X-Omi-Service-Caller: backend`,
  `X-Omi-User-Uid: uid-test-…`.
- Environment for both sides: `OMI_LLM_GATEWAY_SERVICE_TOKEN=test-gateway-service-token`,
  `LLM_GATEWAY_ALLOWED_CALLERS=backend`, `LLM_GATEWAY_IDEMPOTENCY_ENVIRONMENT=local`,
  `LLM_GATEWAY_IDEMPOTENCY_CUSTOMER_PROJECT=<the emulator project>`,
  `LLM_GATEWAY_IDEMPOTENCY_ENCRYPTION_SECRET=synthetic-idempotency-secret-0123456789abcdef`,
  `LLM_GATEWAY_ACCOUNTING_ENABLED=true`, `OPENAI_API_KEY=test-provider-key`,
  `OPENAI_BASE_URL=<the provider stub>/v1`. No other provider key is set.
- Provider stub lane `llm.chat` on `/v1/chat/completions` and `llm.embeddings` on
  `/v1/embeddings`; `then.effects` must list every call, because the departure cases
  assert a count (zero or one).
- The Python gateway writes the ledger from a background task after the response; the
  recorder must wait for the accounting sink to drain before reading `firestore_after`
  (`llm_gateway.gateway.accounting_sink`), or the ledger cases record nothing.
- `given.firestore` in the keyed cases carries claims and sealed results produced with the
  secret above by `backend/testing/go_port_vectors/gateway_http/gen_cases.py`; `bytesValue`
  and `timestampValue` must be seeded as typed values.
- Clock: the claim timestamps in `given` are relative to `given.clock`; the recorder has to
  pin `datetime.now` in `llm_gateway.gateway.idempotency_store` to it.
- The Go side mounts `gateway.New` through `apitest.Handler` in
  `cmd/parityd/unit_gateway.go`. That file is not written: `cmd/parityd` and
  `apitest.Handler` do not exist on `go-port/integration` yet.

# Oracle for the gateway unit

## Shared gateway target, 2026-12-15

Run `make parity UNIT=gateway` from `backend-go`. The shared runner checks the
Python and corpus digests, runs the service-specific HTTP oracle with a required
Firestore emulator, and counts one comparison per completed case. It refuses
missing, duplicate or skipped replays. See `.parity/gateway/report.json`.
This target uses the gateway recorder and Go test rig instead of the general
`parityd` user-authenticated transport. Held-out cases and mutation plans are
unsupported. The cost fields do not measure billing.

`backend-go/parity/go_port_vectors/gateway_http/record_python.py` drives the real
`llm_gateway.main:app` in process on the Firestore emulator, with the real
`OpenAICompatibleChatCompletionProvider` pointed at a scripted loopback stub, the clock of
the idempotency store pinned to the case's clock, and the accounting sink drained before
the store is read. It writes what Python did to
`backend-go/parity/go_port_vectors/gateway_http/recorded/python_recorded.json` (Python commit
recorded in the file) and never touches the corpus. The D3 case raises inside the
FastAPI route and panics inside the Go route mounted through the real apix test
handler. Both return 500 with zero provider calls and ledger attempts. The oracle
pins the two exact error bodies, which differ in capitalization.

`TestTheGoUnitAnswersTheCorpusAsThePythonGatewayDid` (`cmd/gatewayd/oracle_test.go`) replays
the same 59 cases through the Go unit (real `gatewaystore` on the emulator, real
`gatewayproviders` against the same scripted answers) and compares status, body bytes, the
protocol headers (`X-Omi-Idempotency-Key`, `Cache-Control`, `Retry-After`,
`WWW-Authenticate`), the provider calls, the number of ledger attempts and ten fields of
each, the number of rollup documents, the claim states and the number of stored results.

At Python revision `4eea163ae93f`, all 59 cases passed with zero unexplained
differences. Alongside the two existing exceptions below, the D3 test asserts
the error text difference. Both record and replay send the first keyed POST
twice, require identical success bytes and observe exactly one provider call.

SECURITY-FINDING: count=1 (redacted — see private tracker SCA-8351)

| Case | Python | Go | Kind |
| --- | --- | --- | --- |
| `gateway-ready-authenticated` | 503 (a managed provider key is not set in the recording environment) | 200 from the table resolver | policy plane, not this unit |

## What this comparison does not cover

- The policy plane. The Go side resolves through `gatewaytest` (a table), so lane
  resolution, request shaping, prices and the request bytes sent to the provider are not
  compared. `rate_card_id`, cost and `route_artifact_id` on the attempt are not compared.
- Outside D3, the Go side is served by a test-only front. Its request-id header on
  refusals, body limits and error rendering are the front's, not the shell's.
- The usage-units annotation and rollup shadow fields (not ported).
- Concurrency: sequential requests only. Concurrent same-key requests are covered by Go tests
  only (`TestConcurrentRequestsWithOneKeyDispatchOnce`,
  `TestConcurrentRequestsWithOneKeyProduceOneClaim`).
- Streaming, messages, notes v2, images, systemone, Vertex: no case, not ported.

## Departure cases

| Departure | Case | What must be asserted |
| --- | --- | --- |
| D7 paid once | `gateway-keyed-replay-one-dispatch`, `gateway-keyed-concurrent-one-dispatch`, `gateway-keyed-pending-past-window-is-held`, `gateway-keyed-provider-5xx-is-held` | `effects` holds zero provider calls (one for the last); Go: `TestAKeyedRequestIsDispatchedOnceAndReplayedByteForByte` counts calls on the fake provider |
| D1 / SCA-4851 | `gateway-accounting-refused-for-deleting-account`, `gateway-keyed-owner-deleting`, `gateway-keyed-lookup-owner-deleting` | `firestore_after` has no `llm_gateway_attempts`, `llm_gateway_user_days`, claim or result document |
| D3 closed reasons | `gateway-injected-fault-is-unknown-500` | 500 with pinned generic detail; Go: `TestAnUnexpectedFaultIsAnErrorForTheShellNotAnInventedAnswer` |
| G1 | `gateway-keyed-first-post-commits-result-and-attempt` | result, claim state, attempt and rollup in one commit |
| G3 | `gateway-chat-retry-then-success-writes-two-attempts` | Python's lane makes one attempt, so this case records one; the two-attempt path is covered by `TestARetriedProviderFailureRecordsEveryAttempt` |
| G4 | `gateway-provider-4xx-message-is-bounded` | no provider text in the body |
| P1 (proposal, not implemented) | `gateway-keyed-managed-429-proposal` | Go equals Python today |

## Mutation

Run on 2026-12-10 in a scratch copy of `backend-go` (deleted afterwards): the claim in
`keyedChat` was replaced by an unconditional "claimed" (`Operations.Claim` not called).
`./scripts/with-firestore.sh go test ./cmd/gatewayd/` then failed five tests:
`TestAKeyedRequestIsDispatchedOnceAndReplayedByteForByte`,
`TestConcurrentRequestsWithOneKeyDispatchOnce`,
`TestAKeyedRequestWhoseOutcomeIsUnknownIsHeldAndNeverDispatchedAgain`,
`TestTheExistingGoClientCompletesReplaysAndRecoversAgainstThisGateway` and
`TestNothingIsRecordedOrClaimedForAnAccountBeingDeleted`. The duplicate-key tests go red
when the idempotency check is disabled. The harness's `parity-mutate` has not run.

## Other parity evidence

- Rule vectors recorded from the Python functions
  (`internal/api/gateway/rules/testdata/python_vectors.json`): canonical request bytes,
  Starlette response bytes, scope ids, provider status to class to error body, request ids,
  backoff, SSE framing, usage receipts, ledger field names and defaults, service auth.
- Crypto vectors (`internal/adapters/gatewaystore/testdata/python_crypto_vectors.json`):
  key version, fingerprint, sealed bytes.
- Consumer contract: the workers' existing client `internal/adapters/llmgateway` runs
  unchanged against the Go unit.

## To re-record

```
cd backend
PYTHONPATH=../backend-go .venv/bin/python -m parity.go_port_vectors.gateway_http.gen_cases
../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.go_port_vectors.gateway_http.record_python
cd ../backend-go && make parity UNIT=gateway
```

Case format notes for the harness: invalid-JSON cases carry the body as `when.body_text`
(the format has only `when.json`).

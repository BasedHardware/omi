# e01s02 — User-selectable local model

**type:** feat
**risk:** P0 (privacy/security boundary)
**context:** domain

## Context

Coach inference is hard-coded to Apple Foundation Models (`AFMLocalInferenceAdapter`). The provider guide `desktop/macos/docs/omi-coach-custom-ai-providers.md` defines the seam: `LocalServerInferenceAdapter` already exists and enforces `requireLoopback(baseURL)` plus a redirect policy that refuses every redirect — including alternate loopback ports. This story adds user selection (base URL + model name) and routes every Coach feature through the selected provider.

**Zoom-out.** Module: `LocalInference/LocalServerInferenceAdapter.swift` — purpose: structured-output inference against a user-run loopback server. Callers: Coach card engine, commitment extractor, recap (e01s03), chat. Contracts: loopback-only transport, no redirect following, strict JSON schema output, `LocalInferenceError.nonLoopbackBaseURL` before any request.

**Discovery:** existing tests `LocalServerInferenceAdapterTests` cover `testRedirectPolicyRefusesEveryRedirect`, `testRejectsNonLoopbackURLWithoutSendingHTTP`, and `LocalInferenceLoopback.isAllowed` cases (adapter file lines 71–99, 204–227 of the test file).

## Requirements

#### ADDED: User selects a loopback model endpoint in settings
User configures base URL and model name; selection persists locally. Default remains Apple Foundation Models on-device.

#### ADDED: All Coach inference runs through the selected provider
Cards, commitments, recap, and chat use the provider captured at operation start; a mid-operation settings change does not corrupt in-flight work.

#### ADDED: Fail-visible model errors
Unavailable server or unverifiable structured output shows an error in place; no silent fallback to another endpoint, no free-text writes into the store.

## Steps

1. Settings field for loopback base URL + model name, persisted locally; default AFM → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoach.*Tests'`
2. Route all Coach inference through the selected provider, identity pinned at operation start → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'LocalServerInferenceAdapterTests'`
3. Fail-visible surface for unavailable server / unverifiable output → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoach.*Tests'`
4. Privacy-boundary tests: only the selected endpoint receives requests; redirects refused; non-loopback URL rejected pre-transport; add a Coach-level selection test if absent → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoach.*Tests|LocalServerInferenceAdapterTests'`

## Verification Script (Step-by-Step)

### logging-audit

Manual data-flow audit of `desktop/macos/Desktop/Sources/LocalInference/LocalServerInferenceAdapter.swift`:

1. Enumerate every logging/print statement in the adapter.
2. Trace each logged value to its source: it must not contain request bodies, response bodies, or prompt text derived from meeting data.
3. Remove or redact any statement carrying prompt content; status codes, durations, and endpoint host may remain.
4. Record each inspected statement and its verdict below; "no statements found" is valid only when supported by the enumeration.

**Audit log:**
- `LocalServerInferenceAdapter.swift:181-183` (`Self.emit` in transport error `catch`): logs `elapsed_ms`, `timeout_s`, `request_bytes` (`request.httpBody?.count`), `nsError.domain`, and `nsError.code` only. Verdict: **Safe** (no request body, response body, URL query, or localized error text).
- `LocalServerInferenceAdapter.swift:189` (`Self.emit(Self.httpErrorLogLine(...))` on non-2xx HTTP status): logs `status`, `elapsed_ms`, and `request_bytes` only; response `data` is not decoded or interpolated. Verdict: **Safe** (previous 600-byte response body preview removed).
- `LocalServerInferenceAdapter.swift:194-202` (`Self.emit(Self.okLogLine(...))` on 2xx HTTP status): logs `elapsed_ms`, `request_bytes`, `prompt_tokens`, `completion_tokens`, and `sanitizedFinishReason(finishReason)`, which allowlists `stop`, `length`, `content_filter`, `tool_calls`, and `function_call` and maps any other non-empty server string to `other` (or `unknown` when absent). Verdict: **Safe** (redacted untrusted `finish_reason` string so response text cannot reach logs).
- `LocalServerInferenceAdapter.swift:241-246` (`Self.emit`): emits only the pre-sanitized line above to `Logger(subsystem: "com.omi.desktop", category: "local-inference")` and, when `OMI_LOCAL_INFERENCE_TRACE=1`, stdout. Verdict: **Safe**.

## Out of scope

- Bundled model weights or a bundled runtime (user runs the external server)
- Remote/cloud inference, remote-provider API keys, BYOK

## Risks

- **Privacy boundary** (P0): a selected loopback server may forward prompts — user-trusted recipient, disclosed in scope; redirects to non-loopback hosts must never be followed (existing `LocalInferenceRedirectPolicy` + tests).
- Settings changed mid-operation corrupting in-flight work → pin provider at operation start (step 2).
- Free-text degradation into the store → structured-output verification rejects unverifiable output in place.

## Slopcheck

No new external packages. Swift `URLSession` and existing adapters only.

# gatewaypolicy

The policy plane of the LLM gateway (`backend/llm_gateway/gateway`): which lane and route a
request gets, when it may fall back, how its time and output are budgeted, what it costs, how
it is cached, and how reserved Gemini capacity is used. Staged draft: nothing serves from it.
The design, the departures from Python and what is deliberately not ported are in
[`docs/ports/gateway-policy/DESIGN.md`](../../docs/ports/gateway-policy/DESIGN.md); what the
tests prove and do not prove is in [`ORACLE.md`](../../docs/ports/gateway-policy/ORACLE.md).

There are no ports. The decisions are pure functions in [`rules`](rules/README.md). This
package loads the compiled configuration, parses the operator switches once, and supplies
SHA-256 to the three rules that hash.

- `policy.json` is written by `backend/testing/go_port_vectors/gateway_policy/export_config.py`
  from the Python gateway's own loaders in production mode. Do not edit it: change the Python
  configuration and run the exporter (`--check` fails when the file is stale).
- `testdata/vectors/*.json` are written by `generate_vectors.py` in the same directory, by
  calling the serving Python functions. Each `Test…Vectors` test feeds the inputs to the Go
  rule and compares the whole output. `holdout.json` was drawn with a fixed seed and committed
  before the Go rules were written.

Request bodies are `map[string]any` decoded by `DecodeBody`, which keeps numbers as written
(`json.Number`): Python tells `64` from `64.0`, and so do the rules.

## Loading

| Rule | Test |
| --- | --- |
| The compiled document loads, and with no switch set the defaults are Python's. | `TestCompiledConfigLoads` |
| Changes to returned configuration, switches, and resolved routes leave the snapshot unchanged. | `TestSnapshotReturnsIndependentCopies` |
| A field the loader does not know is refused, at any depth. | `TestLoadRefusesUnknownField` |
| Only schema `gateway-policy-config/v1` loads. | `TestLoadRefusesUnknownSchema` |
| A name outside a closed set (surface, rollout stage, failure class, cache mode, Flex gate) is refused. | `TestLoadRefusesUnknownClosedValue` |
| A rate card must state its input, cached-input and output rates, and an image card its price, as whole numbers. | `TestLoadRefusesMissingRate` |
| A route that does not fit its lane, a lane pointing at a missing route, and a duplicate route are refused at load, not at the first request. | `TestLoadRefusesRouteLaneMismatch` |
| The document is one JSON value and nothing after it. | `TestLoadRefusesTrailingData` |
| Each switch accepts exactly the words Python gives a meaning to. | `TestParseSwitches`, `TestParseSwitchesFlexFirstLanesOff` |
| A switch value Python would ignore or misread stops the load: an unknown word, an unknown lane, a timeout that is not a positive number, a pin or state for a model with no reserved order. | `TestParseSwitchesRefusesNonsense` |
| A body is one JSON object; numbers keep their written form. | `TestDecodeBody` |
| The decision-model question order is the caller's, with a repeated name at its first position. | `TestQuestionOrder` |
| `Serve` hands a request to the last-known-good route when the active one may not serve, and applies Dream's capacity pin to the route that serves. | `TestServe`, `TestDreamGateVectors` |

## Rules compared with Python

Every row is a vector file: the same inputs, Python's output, compared whole.

| Rule | Test |
| --- | --- |
| Which failures may move to the last-known-good route or the route's next provider, and which may be retried, for every route and failure class. | `TestFallbackVectors`, `TestLKGVectors` |
| A chat request resolves to its lane and two routes, or to the same rejection (code, class, parameter, message) as Python. | `TestResolveChatVectors`, `TestValidateChatVectors` |
| Embeddings validate after the lane is found; decision-model requests before. | `TestResolveOtherVectors`, `TestValidateEmbeddingVectors`, `TestValidateSystemOneVectors` |
| A request's canary bucket is the same number Python computes from the same messages. | `TestCanaryBucketVectors` |
| The serving route and its class for every rollout stage. | `TestServingVectors` |
| Which credentials a route admits, and the rejection a provider failure becomes. | `TestCredentialVectors` |
| The route's output cap applies only when the caller set none; metric buckets. | `TestOutputBudgetVectors` |
| The pause after a provider 429. | `TestBackoffVectors` |
| Flex-first and background Flex admission for every lane, and the Flex attempt timeout. | `TestFlexVectors` |
| Cost and cache savings in whole micro-USD for every rate card at its boundaries. | `TestCostVectors`, `TestRateCardVectors` |
| OpenAI, Vertex and Anthropic usage normalise to the same counts and cache status. | `TestUsageVectors` |
| The worst-case reservation of one budgeted attempt. | `TestProactivityEnvelopeVectors` |
| A lane's cache mode per provider, what the policy does to a request, and how a cache key is bound to its owner. | `TestCachePolicyVectors`, `TestCachePlanVectors`, `TestCacheRequestVectors` |
| Reserved capacity: effective and cutover states, the action per anchor and lane, the attempt plan, the dispatch guard, and how a Vertex failure is classified. | `TestPTStatesVectors`, `TestPTActionVectors`, `TestPTPlanVectors`, `TestPTGuardVectors`, `TestPTFailureVectors` |
| 600 held-out cases on random routes, messages and usage. | `TestHoldout` |

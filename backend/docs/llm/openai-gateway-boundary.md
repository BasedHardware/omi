# Backend vendor gateway boundary

Route new paid OpenAI, Anthropic, Gemini pay-as-you-go, Soniox, Modulate,
Deepgram and Pinecone requests through `llm_gateway`. The
`openai-gateway-boundary` manifest check compares Python and Go SDK calls,
literal vendor endpoints and credential references with the merge base.
It also checks backend deploy manifests for new vendor key bindings. Existing
callers cannot transfer their allowance to another file or function. OpenAI
retains its explicit exceptions below. Remove those entries as callers migrate.

The check runs before merge. Gateway spend alerts never drop requests.
Dynamic imports, computed endpoints and credentials injected outside the repo
still require separate runtime verification.

## Existing serving paths

| Surface | Current path and reason for the exception |
| --- | --- |
| Desktop realtime session mint | `routers/desktop_realtime.py` mints OpenAI client secrets for released desktop clients. The gateway has no realtime client-secret surface. The router uses the shared platform credential. |
| Legacy desktop TTS | `routers/desktop_tts_updates.py` retains OpenAI speech as a rollback provider behind the legacy TTS selector. The gateway has no speech synthesis surface. This path can use BYOK or the shared platform credential. |
| Omni realtime relay | `routers/omni_relay.py` uses the provider WebSocket when gateway feature mode is off or the direct exception override is enabled. It can use BYOK or the shared platform credential. |
| File chat | `utils/other/chat_file.py` directly manages OpenAI file objects for existing chat sessions. Its completions use the gateway when enabled, with a direct fallback for missing gateway lanes and for disabled or invalid feature mode. Any credential move must account for stored OpenAI file IDs and their owning project. |
| Shared LLM transports | `utils/llm/clients.py`, `providers.py`, and `summary_embeddings.py` retain local/legacy provider constructors, BYOK and OpenAI-compatible providers. Company-paid `get_llm` uses the gateway. Embeddings and direct agentic chat still depend on their production routing settings. |
| Pendant button to Claude | `utils/button_agents.py` starts a routine in the person's own Claude account with the token that person gave Omi. Claude counts it against their plan, and the gateway has no surface for it. The check accepts only the routine trigger address; any other Anthropic URL still fails. |
| Compatibility and fixtures | `gateway_client.py` SDK clients target the internal gateway. The processing-retry module reads SDK exception classes and shaped notes checks the transport type. Replay harnesses instantiate gateway providers with local fakes. |
| Synthetic conversation Flex replay | `scripts/replay-conversation-flex.py` instantiates the gateway adapter with an in-memory HTTP transport, a reserved `.invalid` endpoint, and a synthetic key. The replay blocks outbound connections. |

## Direct operator and evaluation workloads

The proposed project names identify the intended owner workload. David must
approve project and credential creation and the monthly USD limit before
provisioning. Each project needs its own named key and **Enforce a hard limit**
in Project → Limits. Store the key in the workload's secret store and confirm
the project ID, key ID, and enforced amount in the rollout record. [OpenAI project spend limits](https://help.openai.com/en/articles/9186755-managing-projects-in-the-api-platform#set-a-project-spend-limit)

| Caller | Proposed project | Credential binding |
| --- | --- | --- |
| `scripts/rag/_shared.py` and its analysis scripts | `omi-rag-operator` | `OMI_RAG_OPERATOR_OPENAI_API_KEY` |
| `scripts/stt/h_brainstorming.py` Whisper experiment | `omi-stt-experiment` | `OMI_STT_EXPERIMENT_OPENAI_API_KEY` |
| `scripts/smoke-llm-gateway-openai-schemas.py` live OpenAI schema smoke | `omi-gateway-schema-smoke` | `OMI_GATEWAY_SCHEMA_SMOKE_OPENAI_API_KEY` |
| `tests/eval/test_proactive_tools_eval.py` live generator and judge | `omi-proactive-eval` | `OMI_PROACTIVE_EVAL_OPENAI_API_KEY` |
| `scripts/finops/vendor/openai_admin.py` read-only reporting | OpenAI organization admin API | Existing `OPENAI_ADMIN_KEY` |

The first four bindings require dedicated credentials. The OpenAI admin tool
reads usage and cost reports with a separate organization credential. It does
not generate inference spend.

Check jobs that call shared backend adapters as part of rollout. The vector
backfills in `migrations/005_backfill_memory_vectors.py` and
`migrations/007_backfill_action_item_vectors.py`, the legacy retrieval repair
in `scripts/users/retrieval.py`, and the memory export and task-intelligence
fixture runners can inherit backend provider configuration. Verify they use
the gateway or supply a separately approved project credential in an isolated
job environment before running them. The opt-in integration tests for prompt caching, mentor
topics, the Pinecone user path, and live QoS also need this review. The repo
inventory covers checked-in callers. The OpenAI key roster and usage export are needed to identify jobs
running from other repos, hosts, or consoles.

## Spend readback

After merge and rollout, take two complete consecutive settled UTC days.
Use organization usage grouped by project, key and endpoint and the settled
OpenAI Costs export for the same windows. Confirm which keys were bound to
gateway and non-gateway workloads during each window and compare gateway
provider attempts with vendor usage. A shared key can contain both types of
traffic. A project total or an aggregate gateway estimate alone cannot
attribute that residual. Record the UTC day, attribution evidence, and
unattributed direct spend for both days on SCA-7488. The acceptance target is
`$0/day` on each day.

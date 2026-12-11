# Request to the entitlements unit (lane gp-27): quota and managed-compute ports for desktop money routes

From lane gp-43 (`internal/api/desktop`, design only). The desktop unit makes no plan decision of its own; it needs these as ports, with Python's answers, including its failure answers.

Status: open

| # | Port | Python | Callers | Failure semantics to keep |
| --- | --- | --- | --- | --- |
| 1 | `Quota.EnforceChat(ctx, call, platform string, opts ChatQuotaOpts) error` with `opts{RequiredProvider:"anthropic", BYOKExempt bool, Provision:false}` | `utils/subscription.py:909-990`, `:993-1012` | `/v2/chat/completions`, `/v2/realtime/session`, `/v2/realtime/usage` | `402 {"detail":{"error":"quota_exceeded",…}}` with the full body; the shared-budget `chat_at_cap` overlay; the funded-compute `402 usage_budget_exhausted` (`utils/generated_compute.py:113-137`) |
| 2 | `ManagedCompute.Authorize(ctx, call, feature, owner) (Decision, error)` | `utils/managed_compute.py:242-512` | `/v1/screen-task/gate`, both Gemini proxy routes | `allowed`, `reason` and `plan`; a dependency failure is `authorization_unavailable` (the caller answers 503), never an allow |
| 3 | `ManagedCompute.RequireGenerated(ctx, call, feature, allowBYOK bool) error` | `utils/generated_compute.py:62-137` | `/v2/realtime/session` | as above |
| 4 | `ManagedCompute.CloudScreenVectors(ctx, call) (Entitlement, error)` | `utils/screen_vector_entitlements.py` | the Gemini proxy embed actions | an error answers 503 `plan authorization is temporarily unavailable` |

The quota-question **writer** (`database/llm_usage.py:301-388`) is not requested here: the desktop unit owns it (`adapters/desktopusage`), because its transaction must also carry the turn's token usage. The plan-key resolution it reads (`_plan_key`, `:81`) is a pure rule this unit will share with you through `rules`; please say whether you would rather own it.

# adminopstail

This dark unit has no production composition or routing change. The source baseline is `a9406ce70cd84046cde248a2ff0aea60c95b3a4b`. Its 35 endpoints comprise 15 GET, 19 POST and one PUT. Only support health omits credentials.

## Inventory and de-duplication

I extracted each Python router decorator with its APIRouter prefix, preserving path parameters and HTTP method. I compared those 46 keys to the 12 registrations read with `git show origin/lane/cloud-w6-wave4-part-a:backend-go/internal/api/supportadmin/unit.go` at `318c9da1ee38ff3b9f8549b19d9f7a304c1c1126`. The same file is identical on the main baseline. Ten match. The other two on that branch are GET `/v1/support/lookup` and GET `/v1/support/trace`. The latter has no UID segment. The 35 new keys have zero intersections with that set. `TestInventory` pins the exclusions. The remaining Python handler directly calls `dream_agent.run_pass` at `backend/routers/dream_report.py:52`. Scheduled work crosses a job port. The feedback job produces a daily ledger receipt (`backend/jobs/feedback_daily_report.py:183`).

| Method | Effective path | Python decorator | Auth class or disposition |
| --- | --- | --- | --- |
| GET | `/v1/admin/fair-use/flagged` | `backend/routers/fair_use_admin.py:127` | supportadmin |
| GET | `/v1/admin/fair-use/user/{uid}` | `backend/routers/fair_use_admin.py:141` | supportadmin |
| POST | `/v1/admin/fair-use/user/{uid}/resolve-event/{event_id}` | `backend/routers/fair_use_admin.py:161` | AdminKey |
| POST | `/v1/admin/fair-use/user/{uid}/reset` | `backend/routers/fair_use_admin.py:168` | AdminKey |
| POST | `/v1/admin/fair-use/user/{uid}/set-stage` | `backend/routers/fair_use_admin.py:176` | AdminKey |
| GET | `/v1/admin/fair-use/case/{case_ref}` | `backend/routers/fair_use_admin.py:204` | supportadmin |
| GET | `/v1/fair-use/case/{case_ref}/status` | `backend/routers/fair_use_admin.py:226` | supportadmin |
| GET | `/v1/fair-use/status` | `backend/routers/fair_use_admin.py:268` | supportadmin |
| GET | `/v1/admin/feedback/reports` | `backend/routers/feedback_admin.py:83` | supportadmin |
| GET | `/v1/admin/feedback/reports/{report_date}` | `backend/routers/feedback_admin.py:92` | supportadmin |
| POST | `/v1/admin/feedback/reports/{report_date}/generate` | `backend/routers/feedback_admin.py:105` | AdminKey |
| POST | `/v1/admin/feedback/reports/generate-yesterday` | `backend/routers/feedback_admin.py:131` | AdminKey |
| GET | `/v1/admin/feedback/events/{event_id}/context` | `backend/routers/feedback_admin.py:149` | supportadmin |
| POST | `/v1/mobile/device-diagnostics` | `backend/routers/device_diagnostics.py:109` | FirebaseUser |
| GET | `/v1/admin/device-diagnostics/{ticket}` | `backend/routers/device_diagnostics.py:129` | supportadmin |
| POST | `/v1/mobile/chunk-diagnostics` | `backend/routers/device_diagnostics.py:140` | FirebaseUser |
| POST | `/v1/admin/chunk-diagnostics/lookup` | `backend/routers/device_diagnostics.py:158` | supportadmin |
| GET | `/memory/admin/users/{uid}/non-active-route-report` | `backend/routers/memory_admin.py:73` | AdminKey |
| POST | `/memory/admin/users/{uid}/short-term-lifecycle/run` | `backend/routers/memory_admin.py:100` | AdminKey |
| GET | `/v1/support/health` | `backend/routers/support_ops.py:358` | None |
| GET | `/v1/support/account/resolve` | `backend/routers/support_ops.py:367` | SupportCaller |
| GET | `/v1/support/account/{uid}` | `backend/routers/support_ops.py:387` | SupportCaller |
| GET | `/v1/support/trace/{uid}` | `backend/routers/support_ops.py:418` | SupportCaller |
| GET | `/v1/support/conversation/{uid}/{conversation_id}` | `backend/routers/support_ops.py:450` | SupportCaller |
| GET | `/v1/support/holds` | `backend/routers/support_ops.py:494` | SupportCaller |
| GET | `/v1/support/holds/{uid}` | `backend/routers/support_ops.py:503` | SupportCaller |
| POST | `/v1/support/holds/{uid}/place` | `backend/routers/support_ops.py:512` | SupportCaller |
| POST | `/v1/support/holds/{uid}/release` | `backend/routers/support_ops.py:532` | SupportCaller |
| GET | `/v1/support/retention/{uid}` | `backend/routers/support_ops.py:551` | SupportCaller |
| GET | `/v1/support/credits/{uid}` | `backend/routers/support_ops.py:575` | SupportCaller |
| POST | `/v1/support/credits/{uid}/grant` | `backend/routers/support_ops.py:591` | SupportCaller |
| POST | `/v1/support/credits/{uid}/revoke` | `backend/routers/support_ops.py:619` | SupportCaller |
| POST | `/v1/support/dsar/{uid}/export` | `backend/routers/support_ops.py:638` | SupportCaller |
| GET | `/v1/support/held-uploads/{uid}` | `backend/routers/support_ops.py:663` | SupportCaller |
| POST | `/v1/support/held-uploads/{uid}/cancel` | `backend/routers/support_ops.py:672` | SupportCaller |
| PUT | `/v1/users/release-channel` | `backend/routers/dream_cohort.py:21` | FirebaseUser |
| GET | `/v1/dream/runs` | `backend/routers/dream_report.py:20` | FirebaseUser |
| POST | `/v1/dream/runs` | `backend/routers/dream_report.py:46` | Manual LLM pass, excluded |
| POST | `/v2/dream-agent/canary` | `backend/routers/dream_sweep.py:25` | InternalOIDC |
| POST | `/v2/dream-agent/sweep` | `backend/routers/dream_sweep.py:31` | InternalOIDC |
| POST | `/v2/internal/app-review-config/submissions` | `backend/routers/app_review_config_sweep.py:53` | SignedToken |
| POST | `/v2/app-review-config/sweep` | `backend/routers/app_review_config_sweep.py:97` | InternalOIDC |
| GET | `/v2/pipeline-ledger/census` | `backend/routers/pipeline_ledger.py:76` | InternalOIDC |
| GET | `/v2/pipeline-ledger/explain/{conversation_id}` | `backend/routers/pipeline_ledger.py:100` | InternalOIDC |
| POST | `/v2/summary-auto-retry/sweep` | `backend/routers/summary_auto_retry.py:13` | InternalOIDC |
| GET | `/v2/desktop/prompts` | `backend/routers/desktop_prompts.py:80` | FirebaseUser |

## D5 admin and legal-hold boundary

The shell owns Firebase and service identity verification through `apix.Authenticator`. Composition must supply a verified tenant, support invoker identity in RateKey, or verified OIDC scope (`tasks` versus `census`). A request header cannot assign a scope. Census uses its own audience and service account (`backend/routers/pipeline_ledger.py:40`). The dedicated Admin authenticator checks the exact header family in constant time and derives the actor hash. Neither admin nor support impersonates a Firebase tenant. Receipt verification uses a separate constant-time token comparison and a 10-per-minute IP budget (`backend/routers/app_review_config_sweep.py:53`). Absent secrets fail closed.

Support context follows `backend/utils/support_api_auth.py:111`. Actor, ticket and reason are claims recorded alongside the verified caller. Before access, persist an intent with a digest and content-free attributes in `support_actions`, following `backend/database/support_actions.py:100`. Only a consented conversation lookup may return the bounded transcript projection (`backend/routers/support_ops.py:299`). Apply defaults to false. Applied release, credit changes, export and cancellation require approval. Export also needs a note in preview. Bulk cancellation requires the reviewed count.

Firebase admission checks deletion and the adapter rechecks on commit. Explicit operator targets pass through a single-owner live guard. Deletion markers are interpreted by docstore. Local mutations also read `legal_holds/{uid}` in the same transaction and conservatively refuse active or malformed authority (`backend/database/legal_holds.py:128`). This includes non-destructive stage and channel writes while dark. Inspection and authorized release remain possible on held accounts. A precheck cannot authorize a later external commit. Commands, lifecycle, GCS and dispatch adapters must independently fence their writes, honor the legal-hold deletion gate and enforce preview and approval semantics. No destructive command implementation or credentials are wired here.

## Implicit state

- Stage merges follow `backend/database/fair_use.py:55` and reset fields follow `backend/database/fair_use.py:203`. Redis key `fair_use:stage:{uid}` is deleted after commit (`backend/utils/fair_use.py:452`). Restriction lasts 30 days. Decay and quiet period are injected.
- Day boundaries, receipt age, observation retention and half-hour policy use injected time or scheduler metadata. The submission window is five minutes ahead through fifteen minutes old (`backend/services/app_review_config_lifecycle.py:98`).
- Technical reports have a closed nested allowlist (`backend/models/chunk_diagnostics.py:93`). A TTL readiness check precedes each write. Canonical JSON and the observation window identify a retry. Expiry is observation plus 30 days (`backend/database/chunk_diagnostics.py:45`). The prompt scan projects 50 active records before stable SHA-256 rollout and sorting (`backend/database/serving_query_reads.py:19`).
- The unit implements HTTP behavior. Support CLI operations, directory lookup, bounded Dream owner eligibility and projection, non-active memory reports, ledger aggregation and projection, release lease updates, Cloud Tasks, scheduler execution, TTL authority, enrollment, GCS upload and export signing are injected contracts. Tests supply deterministic implementations without live services. The Dream report provider must enforce eligibility and read budgets (`backend/utils/dream_report.py:17` and `backend/utils/dream_report.py:183`). The ledger provider must reject truncation and schema mismatch. The HTTP layer never receives raw sweep reports.
- Departures include normalized validation errors, conservative write fences, finite body caps, explicit cache failure, and content-free audit outcomes without CLI summary digests. The dark unit does not publish Python telemetry, refresh gauges or provision Cloud Tasks. Production activation requires integration review of these boundaries.

## Crash and race table

| Point | Durable state and recovery |
| --- | --- |
| Audit create fails | No access or command. Return 503. |
| Crash after intent or command | Intent may remain started. Reconcile by action ID before retrying an applied command. A finish failure returns 500 and withholds data. |
| Marker or hold changes during a local write | Firestore retries against both authorities. Rejection commits no tenant data. |
| Stage committed before Redis DEL | Cache may be stale. A failed eviction returns 503. Reconcile the cache before retrying a time-sensitive change. |
| Duplicate technical page | Same digest and expiry overwrite the same document. |
| External dispatch races deletion | Executor must recheck at commit and use Call.Operation for idempotency. No detached work is started here. |
| Concurrent release submission | Lease conflict returns 409 through the submission provider. |

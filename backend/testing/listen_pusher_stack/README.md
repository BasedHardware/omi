# Local listen → pusher stack gauntlet

Run this explicit, local-only gauntlet when changing the listen WebSocket,
`ListenPusherSession`, pusher opcode handling, or finalization lifecycle:

```bash
backend/testing/listen_pusher_stack/run.sh --keep
```

On a loaded development host, `--startup-timeout 120` gives each owned process
up to 120 seconds to bind its loopback port. This bounded option accepts 20–300
seconds and leaves the normal 20-second floor (45 seconds for backend/worker)
unchanged. It does not alter scenario assertions or production settings.
The live-client restart scenario waits for its owned pusher in a worker thread
so a slow import cannot block the harness WebSocket's ping/pong processing.

Prerequisites are the backend virtual environment (`backend/scripts/sync-python-deps.sh`),
the root Node dependencies (`npm ci`), Redis, and Java 21+. The runner discovers
Homebrew's `openjdk@21` automatically when `java` is not already on `PATH` and
chooses a per-run Firestore emulator port, so it does not conflict with shared
developer services.

The Firebase session is owned by `emulator_supervisor.py`, not by a bare
`firebase emulators:exec`. Firebase can only bind the chosen port after the probe
that picked it has been closed, so the port can be taken in that window; a
Firestore client that lands on an HTTP/1.1 responder reports
`Trying to connect an http1.x server (HTTP status 400)`, and the client's default
retry turns that into a 60-second `RetryError`. Firestore also answers plain HTTP
on its gRPC port before the gRPC surface is ready, so an open port proves
nothing. Each attempt therefore:

* chooses a fresh port and prints it;
* proves the emulator answers a real Firestore RPC (`emulator_readiness.py`)
  before any scenario starts;
* retries only emulator/connection/protocol startup failures, capped at three
  attempts and `OMI_STACK_EMULATOR_MAX_TOTAL_SECONDS` (default 900s); the budget
  is enforced *inside* an attempt too, so a hung Firebase startup is killed at
  the deadline instead of running until the CI job ceiling cancels the job;
* gives every attempt its own `<state-dir>/attempt-<n>` scenario state, so a
  retry never inherits a half-run ledger, cursor or evidence set;
* never retries a scenario assertion, a pytest failure, or any other non-zero
  exit from the gauntlet itself, so a real regression stays red;
* prints the emulator log tail and the loopback listeners in use when every
  attempt fails.

It starts an isolated Redis and local ASGI processes while Firebase's command
owns a fresh Firestore emulator. The inline scenarios use the real backend,
pusher, and Parakeet stub; durable scenarios start separate real listener and
finalization-worker processes with a strict loopback Cloud Tasks client:

```text
native /v4/listen client → real backend → real pusher
                               ↘ real Parakeet WS client → local protocol stub

real listener admission → real tasks_v2.Task → strict loopback task record
                                                   ↘ separate real finalization worker route
```

The child-process environment is allowlisted: it has a private empty
`HOME`/cloud config directory and receives no provider credentials, developer
proxies, ADC configuration, or production project settings. The harness also
rejects a non-loopback Firestore endpoint.
Numerical library pools are limited to one thread in each owned child,
including pusher restarts.

The test deliberately exercises the production listen runtime (`main:app`),
real pusher router, binary frames 101/102/103/104/201, Firestore finalization
jobs, leases, fanout admission/idempotency, recording-session binding,
reconnect code, and the real Cloud Tasks finalization handler.
It seeds private-cloud mode to exercise 103 + 101 and the default durable
archive barrier. Media and manifests use the owned filesystem adapter with
create-only writes, persisted metadata and generation pins. Derived audio
projection remains instrumented. No cloud credentials are available.

The Cloud Tasks entrypoint replaces only provider-side leaves below the real
processing persistence and memory safety fence:

- conversation summary generation;
- canonical memory provider/store work after `MemoryService.ensure_canonical_mutation_ready`;
- external-integration delivery.
- other credentialed derived effects such as vector writes and webhooks.

The inline pusher entrypoint retains its older whole-processing and memory
mocks for protocol/lifecycle race scenarios. Those scenarios are explicitly
protocol evidence, not memory-safety evidence. The mandatory Cloud Tasks path
sets `MEMORY_ENABLED=on`, executes the production parser and fence, then proves
the post-fence leaf runs. A negative scenario unsets the flag and proves the
durable job stays retryable, the post-fence leaf does not run, and the bounded
`memory_fence` diagnostic is emitted without identifiers.

Private-cloud audio storage is also local-only; the queue and 101/103 frame
handling remain real.

The real finalizer still persists through the lifecycle owner and claims and
completes durable fanout. Inline pusher scenarios also send the real pusher
result frame. In durable mode, production code builds the real `tasks_v2.Task`;
the strict local client
accepts only its opaque `{job_id, dispatch_generation}` payload, a loopback
HTTP handler URL, expected OIDC audience/service account, and the production
dispatch deadline. The harness replaces only OIDC signature verification with
a local bearer token, while the production FastAPI dependency and retry-count
header remain in the request path.

It does not prove LLM/vector output quality, GCS delivery, downstream
integration delivery, Cloud Tasks IAM provisioning, or Google OIDC signature
verification. Trace files record durable IDs, frame metadata, and byte counts,
never audio or transcript text. Local test audio objects are confined to each
scenario's `audio-storage/` directory and are removed with the owned run state.
Their existence is harness evidence, not production pod-loss durability.

Scenarios:

1. audio → one bounded live-STT accepted attempt → streaming segment → one matching successful terminal (including after teardown replay) → stale live-session lifecycle → persisted content → completed inline job;
2. completed native UUID reconnect replays the terminal binding without a new job;
3. a stale empty desktop recording is removed by the next-session lifecycle path and creates no job;
4. a pusher process loses the first 104 before claim, is restarted, and the
   live backend session replays the same job ID and dispatch generation exactly once.
5. source close immediately after the inline opcode-104 handoff waits until the
   pusher connection cleanup has run, then proves the already-claimed durable
   finalizer still completes without a later listen session;
6. concurrent public `POST /v1/conversations/{id}/finalize` retries produce one
   opaque named task and one outbox job, prove the `AlreadyExists` boundary,
   then survive listener restart before the detached worker completes and safely
   ACKs a duplicate delivery. A bounded test-entrypoint read barrier makes the
   intended stale-read race deterministic without replacing the route,
   lifecycle transaction, or task construction. An exhausted Firestore
   contention budget may refuse an initial request with 503. Only a matching
   request-scoped test-entrypoint receipt for that exact uid/conversation and
   `FirestoreContentionExhausted` cause permits one retry after the burst, within
   the original 60-second budget. At least two initial admissions must still
   prove `AlreadyExists`; later retries must return the same processing snapshot
   without adding task events, changing the queued job, or starting provider
   work. Missing configuration, unattributed 503s, unsuccessful retries and
   exhausted time budgets remain hard failures;
7. a session closes during the deferred pending-finalization window; the real
   recovery path from #9960 enqueues one opaque Cloud Tasks task, then a real
   worker retry preserves `processing` until it completes the same job;
8. a worker exhausting its two-attempt test budget is granted exactly one
   delayed requeue (the row parks with a reset budget, `budget_requeue_count=1`,
   and no early task); once the park is due, the reconciler dispatches the
   requeued generation, and that life's exhaustion atomically dead-letters the
   job with `terminal_outcome=failure`, `budget_requeue_count=1`, and the
   still-current conversation closed with `finalization_status=dead_letter`,
   while later duplicate deliveries of both generations are fenced;
9. an integration failure after processing retries only durable fanout, never
   re-runs completed conversation processing.
10. in `RECORDING_SESSION_MODE=enforce`, one operation-scoped `completed`
    envelope write fails before Firestore, emits no matching client event, and
    leaves the durable phase/sequence at `processing`/`1`; a fault-free
    same-controller retry, released only after those assertions, then persists
    `completed`/`2` and emits exactly one matching sequenced event;
11. `shadow` and `dual_write` repeat the same selected write failure and prove
    only their documented unsequenced legacy compatibility event is emitted,
    while the durable phase/sequence remains `processing`/`1`.

The fault capability exists only in the harness listener entrypoint. Its
`OMI_STACK_RECORDING_LIFECYCLE_FAULT` value is an exact JSON selector containing
`uid`, `recording_session_id`, `conversation_id`, and `phase`; the matching
write is failed once and only once. Production starts `main:app` directly and
does not import this selector. The Phase 0A offline-sync replay harness does not
consume this seam; later streaming replay work can opt into the listener
entrypoint and operation selector.

Inline source-close coverage uses a file-gated local provider leaf only to make
the post-claim timing deterministic. It retains the real listener, pusher
router, Firestore claim/completion, and connection cleanup paths.

This complements, rather than replaces, the storage race test:

```bash
npm run test:listen-lifecycle:emulator
```

It intentionally does not test real Parakeet inference, LLM/vector quality,
GCS, or external integration delivery.  Those require their own environment
and should not turn this deterministic local failure test into a credentialed
integration suite.

# Ordinary sync finalization adapters

The workerd runtime can bind these ports only with an explicit HTTPS origin, OIDC
audience and keyed notes gateway. The Python receiver also requires the workerd
service account and expected audience. This slice does not create Go intents.
A pre-existing job needs the ordinary sync trigger and the same Go owner epoch
on the job and conversation before the worker can enter its lifecycle.

| Port | Python reference | Proof |
| --- | --- | --- |
| Meeting evidence | `utils/conversations/meeting_evidence_admission.py`. Its wait applies to capture-end and client-finalize, while this adapter accepts only the sync trigger. | `TestReferenceBindsEveryCallToJobAndSyncRevision` |
| Notes and short clips | The serving one-shot prompt builder and short-clip policy run against the fenced snapshot. The Go gateway still owns the paid turn, and the Go compare-and-apply write records deterministic minimums and rule discards. Agentic, rich evidence and unresolved related-task inputs yield. | Paired ordinary-sync replay, including provider message digests |
| Batch custody | `utils/conversations/finalizer.py` and `database/conversation_finalization_jobs.py`. The ordinary sync worker refuses batch custody and cannot reserve, finish or delete batch recordings. | `TestSyncFinalizationHandlerRunsOnlySeededGoWork` |
| Effects | `utils/conversations/process_conversation.py` for preferred-app output, memory and task sources, and goal progress on a completed revision. The transcript checkpoint, app output and Home display commit with the effects receipt after rechecking the claim and source. Eager sync skips conversation vector refresh. Lazy effects require a separate Go debt owner. | `test_eager_effects_commit_only_current_outputs`, `test_lost_response_blocks_reexecution_across_takeover_and_append` |
| Integration targets | `utils/enrichment/callback.py` emits creation for a discarded-to-visible transition. Already-discarded inputs are outside Go serving scope. An older worker requesting targets receives an empty list under the usual claim fence. | `TestSyncFinalizationHandlerRunsOnlySeededGoWork`, `test_targets_respect_ordinary_sync_creation_policy` |

Mutating reference calls reserve a job-level receipt before starting and settle
it after the operation completes. An unresolved entry in
`go_sync_reference_operations` blocks replay and must block handback. It stays
unresolved across a worker takeover or an input revision change. The worker
yields while that result is unknown. There is no automatic reissue of the paid
Python effect on a missing response. Lane C must serialize its handback with
this receipt and the separate Go gateway and webhook reservations.

Keep the cohort closed. The ordinary-sync replay checks the active enrichment
callback and the workerd handler against the same stored inputs. Full relevance
and effects parity remain open, along with the read budget and drain gates.

## Managed text-only enrichment notes

`TextNotes` implements the worker's `NotesPrompt` port for a resolved,
single-source mobile turn. The supported profile uses the general title
rules, legacy packet and open-loop parser without screen bindings. The caller must have already selected managed one-shot
notes, resolved language and contextual evidence, and excluded agentic,
rich, v3, held-budget and BYOK work. Supply the same evidence on replay.
The resolver reads only the guarded transcript and bound metadata. It supports
one scope with up to eight unnamed numeric speakers. It escapes spoken wake
markers, marks invocations, renders the local capture clock, and counts words
on the full shaped context. Named speakers and mixed scopes fail closed.
Task capture requires the separate, resolved Python reminder gate to include
reminder instructions or admit claims. The enabled profile
requires unbound speakers, direct citations and segment offsets. Unknown
owners remain review candidates. The recorded clock, captured timezone and
speaker evidence are part of the retry fingerprint.

The ordinary action validator drops invalid items independently, filters
citations against stored IDs, and normalizes due dates with the captured user
timezone and extraction clock. The provider cannot supply completion state.
The Go session receipt combines Python's successful record and ack for the
current first-summary lease. A newer version under the same lease gets a
fresh wake. Replaced leases and holds cannot settle. For lazy effects the
transaction also stages the Python effects row, preserving an existing lease.
The caller is responsible for dispatching the post-commit wake hints.

Python remains the sole owner of `/v2/enrichment/run`. No live caller binds
these adapters. Do not enable the retired ordinary-sync reference receiver.
The intake deployment binds the existing gateway transport. It still sends
summary tasks to Python. Folded sync admission needs a producer-authorized
pending row and refuses batch-owned sources. The worker checks deletion,
source, generation and BYOK again before the paid call. The separate batch path uses the session binding and its own paid queue kind.
The profile resolver is unbound in deployed configuration. Registering the
gateway alone cannot change routing.

## Batch session delivery

For eligible mobile text, the session poller stages its usual durable outbox
row before enqueueing a content-free job through the tenant scope. A keyed
gateway reservation takes the existing Firestore lease. Account authority,
privacy generation and the tombstone are checked before submission and again
at publication. Source and lease update times guard the single commit of notes,
Home invalidation, the summary receipt and a versioned immediate effects wake.
Unresolved paid work is reserved for keyed recovery. A new outbox version
can advance independently. Unsupported profiles can hand back the original
wake before a reservation.

The existing Python effects-only queue performs apps, memories, tasks, goals
and profile refresh on the settled revision. The app output and transcript
checkpoint commit under the source update time. A newer producer version or
heartbeat invalidates the fast acknowledgement and uses normal reconciliation.
As with Python eager delivery, a crash between a downstream call and its
checkpoint can redeliver that call. Rollback requires draining reserved turns
and the effects consumer before removing their handlers.

From `backend-go`, run the following synthetic oracles with the backend
virtual environment. Add `--write` to regenerate fixtures.

```sh
../backend/.venv/bin/python scripts/parity/enrichment_notes_oracle.py
../backend/.venv/bin/python scripts/parity/enrichment_source_oracle.py
../backend/.venv/bin/python scripts/parity/enrichment_reminder_oracle.py
scripts/with-firestore.sh ../backend/.venv/bin/python scripts/parity/enrichment_receipt_oracle.py
scripts/with-firestore.sh ../backend/.venv/bin/python scripts/parity/enrichment_gateway_oracle.py
scripts/with-firestore.sh ../backend/.venv/bin/python scripts/parity/enrichment_batch_oracle.py
```

`TestEnrichmentResolvedPythonParity` compares prompt bytes and action fields.
`TestEnrichmentSessionReceiptBudget` checks the entire Python receipt and
counts document operations including the deletion fence. The independent
`TestEnrichmentManagedNotesRecovery` exercises Postgres, Firestore, and a
mocked keyed gateway. Its worker counts exclude the gateway's own claim and
result storage described in [the gateway contract](../../../../backend/docs/llm_gateway.mdx).

`TestEnrichmentGatewayHandoffBudget` combines the Python gateway emulator
measurements with the actual settlement transaction for the same synthetic
owner, conversation, operation and response. This covers gateway accounting,
daily usage, supersession and lazy effects handoff. It excludes upstream claim,
source loading, admission, notes persistence and downstream execution.
`TestEnrichmentManagedNotesRecovery` meters the worker separately with
synthetic downstream ports. Neither test measures the entire Python route.

`TestBatchEnrichment` exercises the session producer, Postgres worker, v2
transport and Firestore transactions. The paired HTTP oracle covers the age
preflight, claim, source, processing, settlement and effects-only route. It
counts empty queries and committed Home writes. Model output, meeting and
speaker resolution, external effect implementations and telemetry are synthetic.
On a fresh first summary without contention, the Go worker uses 11 reads and
6 writes, v2 uses 3 and 4, and the queued effects route uses 11 and 5. The
Python route uses 21 and 14 plus 4 and 3 at the gateway. Both total 25 reads.
Go uses 15 writes versus 17. These exclude shared intake and retries. The
oracles measure the eligible fixture only. No live coverage is implied.

### Measuring batch summary admission

Use matching windows and keep the two denominators separate. In the integration
service, group authenticated attempts by source and path. Substitute
`wall_seconds` and `thread_cpu_seconds` for `attempts` to compare the clocks.

```promql
sum by (source, path) (increase(omi_enrichment_obligation_route_attempts_total{service_name="backend-integration"}[24h]))
sum by (decision) (increase(omi_go_batch_summary_sources_total{job="prod-omi-workerd"}[24h]))
max(omi_go_batch_summary_admission_basis_points{job="prod-omi-workerd"})
sum by (decision) (increase(omi_go_batch_summary_claims_total{job="prod-omi-workerd"}[24h]))
```

The route counts HTTP retries and final passes. A late worker can contribute
consumer thread CPU after the HTTP response ends at `consumer_pending`.
Thread CPU excludes child threads, preflight and platform overhead. Early
wakes, demand parking, lease loss and deferred callbacks are separate outcomes.
A session text source passes a metadata screen only. Neither the HTTP source
nor the producer's first committed obligation proves a funded profile.
Only `reserved` on a live worker claim counts a new admission. Count recovered
attempts separately. At zero, there is no paid eligibility measurement.

The shipped configuration binds no funded resolver and no cohort. A future
binding must supply both to admit new jobs. A stable owner cohort accepts
1–500 basis points. Zero or out-of-range values close admission. On rollback,
return the cohort to zero while keeping the same resolver and worker alive.
Unpaid jobs return their original wake to Python. Drain or redrive reserved
jobs by their existing gateway key before removing the worker.

On the emulator, a stale token uses two reads and no writes on either path.
An unleased, early SQL wake before the historical cutoff yields until due
with two reads and no writes. Python's corresponding wake takes eight reads
and one write to rearm. Both measurements exclude the next delivery.

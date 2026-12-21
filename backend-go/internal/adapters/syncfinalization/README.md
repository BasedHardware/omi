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
rules, legacy packet, open-loop parser, no screen bindings, and no task
intelligence capture. The caller must have already selected managed one-shot
notes, resolved language and contextual evidence, and excluded agentic,
rich, v3, held-budget and BYOK work. Supply the same evidence on replay.
The resolver reads only the guarded transcript and bound metadata. It supports
one scope with up to eight unnamed numeric speakers. It escapes spoken wake
markers, marks invocations, renders the local capture clock, and counts words
on the full shaped context. Named speakers, mixed scopes and reminder intents
require more evidence or policy and fail closed.

The ordinary action validator drops invalid items independently, filters
citations against stored IDs, and normalizes due dates with the captured user
timezone and extraction clock. The provider cannot supply completion state.
The Go session receipt combines Python's successful record and ack only for
an unchanged first-summary lease. A rotated wake can still settle. A replaced
lease, newer version or hold must keep its obligation.

Python remains the sole owner of `/v2/enrichment/run`. No live caller binds
these adapters. Do not enable the retired ordinary-sync reference receiver.
Admission, privacy and payment gates, supersession/rearm, effects, and a
matched end-to-end Firestore budget remain prerequisites for activation.

From `backend-go`, run the following synthetic oracles with the backend
virtual environment. Add `--write` to regenerate fixtures.

```sh
../backend/.venv/bin/python scripts/parity/enrichment_notes_oracle.py
../backend/.venv/bin/python scripts/parity/enrichment_source_oracle.py
scripts/with-firestore.sh ../backend/.venv/bin/python scripts/parity/enrichment_receipt_oracle.py
```

`TestEnrichmentResolvedPythonParity` compares prompt bytes and action fields.
`TestEnrichmentSessionReceiptBudget` checks the entire Python receipt and
counts document operations including the deletion fence. The independent
`TestEnrichmentManagedNotesRecovery` exercises Postgres, Firestore, and a
mocked keyed gateway. Its worker counts exclude the gateway's own claim and
result storage described in [the gateway contract](../../../../backend/docs/llm_gateway.mdx).

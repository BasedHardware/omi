# Go batch migration

The first served cut covers ordinary staged sync uploads. Native record and WAL
handoff, coalescing, source reuse and BYOK owners remain on Python. The shadow
kernel has no paid port or user-document writes. See the [wire contract](../contracts/batch-go-wire.md)
and the [behavior contract](../contracts/batch.md).

## Lane ownership

| Contract | Implementer |
| --- | --- |
| Admission, ordered merge, compute, projection/completion/status decisions | K1, K2, K3 and K4 respectively |
| `Intake`, `ComputeStore`, `PaidLedger`, `Store`, `ArtifactStore`, `Erasure`, database `Clock` | K5 Postgres adapter. K6 drives intake and compute, K7 drives commit, projection and completion, and K13 drives retention and erasure. |
| `ExternalLeases` | PQ1 owns the underlying PA-2 queue primitive. K6 implements the tenant-scoped bridge and K10a exposes the GPU HTTP boundary. K10b owns the Python client. |
| `Provider`, `ComputePolicy` | K6 wires the provider and Go policy client. K10a/K10b wire dispatch authorization to Python policy with Go sealing the grant. PA-14 provides the speech adapter's caller-supplied operation ledger. |
| `AdmissionLedger`, `Ledger`, `EraseAuthority` | K8 owns fenced Firestore effects and proof reads. K11 owns the Python edge, pin and status consumer. K13 owns the synchronous erase handler and sequence. |
| `Planner` | K9a Go client and K9b Python route, contingent on the planner parity finding below. |
| `Objects` | K13 generation-matched storage adapter and erase coordination. |
| `Meter` | K12 wires serving instrumentation, R6 supplies replay counting, and K14 wires shadow counters. |
| Executable wiring, erase replay, transfer | K12 wires the serving kernel, K14 wires the isolated shadow kernel, K15 restores the erase journal, K16 adds external-cohort transfer and write-back. |

## Projection follow-up and quarantine holds

Apply these constraints when porting projection follow-up from Python (#27410).

1. Make follow-up due only when a dependency changes: a sibling result lands,
   quarantine recovery settles, or a hold is released. Use durable event-driven
   scheduling in place of a periodic discovery scan.
2. Park quarantine-held uploads in Postgres coordination state. Resume or settle
   them when recovery or expiry changes the hold. Skip attempts while it is parked.
3. Write hints and state only when the stored value would change. Count the writes
   in the per-unit budget. Compare Go against the post-SCA-6905 Python baseline
   in the SCA-3177 replay oracle.
4. Check sibling readiness with a plain read before opening a transaction or
   obtaining a privacy proof. Re-verify readiness inside the completion transaction.

## Python planner spike

This comparison describes the former Python upload shadow before K-077. Its planner and worker have been removed.

**First-owner decision:** `shadow_projection.plan` is insufficient for serving
ordinary sync uploads. It reuses the production word/segment builder and core
assignment body, so it is a starting point for a Python planner. Making its
discard sink return the writes would still miss ordinary unbound sync
assignment, atomic multi-document edits, and the work that turns an assignment
into a completed upload. Treat K9b as a serving-path extraction with a parity
gate. If that extraction cannot be qualified in time, port planning before
serving. Native-record exclusions do not resolve the ordinary-sync gaps.

This is a source audit of BasedHardware/omi `origin/main` at
`d284b96819f99c03a5f0848128b72aa9990e6141`. No runtime or deployed cohort was
sampled. Small means a bounded wrapper/input change, medium means extracting
and testing a serving branch, and large means several components or a new
atomic effect boundary. File names below are under `backend/utils/batch_pipeline/`
unless a longer path is given.

| Area | Source-backed gap | Size and work to close it |
| --- | --- | --- |
| Returned plan and part sequencing | `shadow_projection.py:37-43` requires a shadow item. At `:85-101` it drops the assignment result and returns counters. `shadow_transaction.py:97-127` caches reads across parts and discards the operations and payloads. Serving gives each part its own session, and a replay resumes from its persisted receipt (`projection.py:1143-1164`, `:1299-1300`). | **Medium.** Extract the one-part entry point with a versioned read set and write recorder. Resume after the previous part commits, against the resulting snapshot. Reuse the current shadow isolation separately. |
| Real intake context and frozen policy | Shadow synthesizes a one-segment binding with segment ID in place of upload and content IDs and omits client platform and private playback (`shadow_projection.py:49-65`). Serving loads the authenticated audio manifest, resolves per-part lineage and geolocation, and validates repair provenance (`projection.py:1116-1134`, `:1172-1195`, `context.py:55-75`, `:95-155`). | **Medium.** Supply the real upload binding and authenticated bytes, including actual capture evidence and the pinned projection policy. A direct target or receipt clock must keep its distinct behavior. |
| Speaker labels and names | The shared builder covers word alignment, deterministic segment IDs and the allocator for the snapshots it sees (`projection.py:293-344`, `projection_segments.py:18-62`, `backend/utils/sync/assignment.py:958-980`). Shadow forces authoritative labels (`shadow_projection.py:72`), whereas serving reads the projection policy from the job (`projection.py:636-640`, `:1187-1195`). The assignment output is an intermediate transcript. Final identity and display names also depend on the enrichment/read paths (`backend/utils/conversations/render.py:80-112` resolves user/people names and uses persisted speaker resolution). | **Small** to carry the correct frozen labels policy. **Medium** to qualify spoken identity, abstention, manual assignments and rendered names through the actual post-assignment processing; shadow's counters provide no result to compare. |
| Target discovery and ordinary live merge | Shadow supplies only the initial target and a point reader (`shadow_projection.py:49-50`, `:85-93`; `shadow_transaction.py:84-107`). Serving can resolve a different target, discover closest/live candidates, apply coverage evidence and manual End cuts, and stamp v3 state (`projection.py:1172-1182`, `:1207-1259`; `backend/database/conversations.py:5987-6001`). The assignment body uses the resulting evidence to choose survivors and dedupe against live text (`backend/utils/sync/assignment.py:821-929`). | **Large.** Extract read-only candidate and provenance preparation with bounded revision witnesses. The shared core can reuse live dedupe once the input and the observed rows match. |
| Full provisional-record replacement | For a record-lane document shadow passes only a replacement interval (`shadow_projection.py:49-51`, `:80-93`). That reaches `replace_record` through the common transaction body (`backend/utils/sync/assignment.py:379-405`). Serving also supplies partial preservation, whole-record and live-target flags and rereads restoration obligations (`projection.py:1198-1208`, `backend/database/conversations.py:5955-5976`). Replacement can remap manual labels and corrected text or abstain, change the content revision, and update discard/manual-End/summary debt (`live_projection.py:27-175`). | **Closed in `batchconv.ReplaceRecord` for one part.** It handles partial preservation, the whole-record and live-target flags, the obligation reread, manual-End, terminal-empty receipts and summary provenance. Python's record oracle checks it (`internal/batchcompare/testdata/record`). Still open: per-part receipts, idle-marker contribution and size rollover. A rollover refuses to Python. Ordinary sync still has the separate live-merge gap above. |
| Storage encoding and transaction scope | Shadow uses `deepcopy` for encoding and a no-op invalidator (`shadow_projection.py:85-93`). Serving encodes using the storage protection policy, validates the target plan, invalidates processing fields and commits the assignment receipt with the write (`backend/database/conversations.py:5912-5953`, `:5963-5983`). The assignment body writes the per-owner assignment index, canonical, rollover, donor and ancestor rows together (`backend/utils/sync/assignment.py:260-267`, `:1508-1537`). | **Large.** Preserve field deletions, protected encodings and all read preconditions. A single conversation patch with its revision cannot represent this transaction. Before serving affected cases, define a bounded atomic write group with one receipt in K7/K8/K9. |
| Silence, held, superseded and erased projections | Shadow treats empty zero-speech as a metric outcome and collapses errors to `error` (`shadow_projection.py:45-48`, `:140-149`). Serving proves terminal-empty recovery, checks predecessors, emits empty/superseded/deleted dispositions, records structural ambiguity and invalid payload holds, and distinguishes a fresh writer or infrastructure retry from a poison head (`projection.py:172-250`, `:646-707`, `:1051-1087`, `:1299-1324`, `:1336-1348`; `projection_hold_policy.py:22-53`). Holds retain custody and can advance the ordered cursor; no conversation ID is fabricated. | **Medium.** Carry typed decisions and minimum evidence through planner and kernel. Qualify silence and recovered-empty separately, and preserve the bounded writer wait, hold reason and charge consequence on retry. |
| Assignment receipt versus follow-up readiness | Serving records outputs, created status, language, playback need, survivor inputs, per-part speech and enrichment need with assignment (`backend/database/batch_pipeline_projection_session.py:552-655`, `:681-693`). A full part set and current fence are prerequisites for follow-up (`projection_followup.py:697-735`, `:907-946`). The shadow loop has neither the output metadata nor a continuation. | **Medium.** Persist sufficient reference-only part receipts and a durable successor. A text write alone cannot settle the part or upload. |
| Bridge, playback, enrichment and indexing | Sync finish reconciles canonical redirects, copies private playback for surviving intervals, and arms enrichment with a ready receipt (`projection.py:1354-1406`, `:1408-1484`); the async path can revisit a redirect after copying audio (`projection_followup.py:1002-1090`). The ordinary enrichment path commits task and ready receipt before wake, retaining backfill routing (`backend/database/batch_pipeline_projection.py:506-565`). Assignment also stops quiet checks, converges search/people stats and dispatches v3 work (`backend/database/conversations.py:6002-6032`, `projection.py:1243-1285`). | **Large.** Match the required effect and receipt sequence outside the effect-free function. Go owns batch Firestore writes and the durable handoff. A generic follow-up flag lacks the output/range, redirect and enrichment evidence needed for parity. |
| Completion, usage and retention | Serving checks every sibling before completing, settles partial uploads only when remaining work is held, uses idempotent speech steps across partial-to-complete transitions, suppresses publication after source deletion, and acknowledges retention per sibling (`projection.py:347-377`, `:380-426`, `:770-880`). Shadow has no accounting or completion boundary (`shadow_projection.py:1-6`). | **Large kernel work**, independent of which language plans transcript edits. Preserve usage period, prior charge, publish eligibility, custody and acknowledgment order. |
| Phone poll | The internal projection status is only completed/processing (`backend/database/batch_pipeline_projection.py:416-431`). The public poll has cancellation and auth, privacy and erased-ID behavior, missing/expiring input, held partial and allowance/recovery hints, segment counts and timing, and experiment-gated frame verdicts (`intake.py:246-340`, `:343-499`; `projection.py:1217-1220`, `:1286-1298`; `backend/routers/sync.py:2319-2354`). Shadow `planned\|empty\|error` is not a substitute. | **Medium K4/K7/K11 work.** Derive the same public fields from durable ledger updates without the Python poll's coordination reads/redrive. Preserve authenticated deletion behavior even between effect and cleanup. |

The contract commit remains the lane integration baseline. The single-document
planner patch is suitable for exercising a bounded fixture. First-owner
qualification also needs the atomic write-group and follow-up handoff above.
Compare the actual stored edit, speech and public status at intermediate
checkpoints, not the shadow write count. Include a simple new conversation, an
unbound upload merging into a live target, a multipart restart between receipts,
a manual speaker correction, silence and terminal-empty recovery, a held
sibling with a later successful redrive, target deletion, private playback and
enrichment across a lost reply. Exercise both sync and async finishing against
the frozen Python policy.

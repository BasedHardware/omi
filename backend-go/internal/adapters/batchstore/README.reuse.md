# Batch coalescing and source reuse

Migration `002_reuse.sql` introduces `batchreuse_*` custody. Each tenant
table cascades directly from the queue tenant. Scanner readiness is one
database-wide receipt. Its row lock serializes offers across owners. Active
group counts are derived from unreleased groups, so retirement and tenant
erasure release quota in the same transaction as the custody change.

- Use `Admission.AdmitIngress` with a producer that packs original files and
  decodes lazily. The ingress shell returns the one-second retry hint on wait
  and release. The worker scans `DueCoalescing`, resumes any unbound holds,
  claims a sealed group, and submits its canonical batches with the claim.
  `Admission.FinishDrain` forwards original content receipts before it retires
  the group and moves exact raw generations into the admitted target's archive
  inventory. The poll reader follows `batch_go.coalesced_content_id` under
  the same owner, epoch, and privacy fences and keeps the original public ID.
- Supply trusted exact-source keys from the decoder. Stage adapters reserve
  the exact own-audio generation and the marker generation with its privacy
  dependencies. The completion writer publishes a canonical receipt via
  `PublishSourcePrimary` after completing projection and ledger settlement.
  The ordinary ledger and canonical dependency fences are rechecked while
  creating an alias binding.
- Compose the erasure backend with `Store.WithReuseErasure` to page pre-unit
  raw packs and source stages during object-first deletion. The tenant
  cascade handles account row removal.

| Rule | Verification in `cmd/workerd` |
| --- | --- |
| Missing scan proof bypasses; the winner replays before packing; an overlapping member releases and retries; sealed drain requires the live token. | `TestBatchCoalescingThroughAdmissionAndDrain` |
| Producer-off drains convert the original content and handle in place. | `TestBatchCoalescingOffConvertsExactOriginal` |
| A confirmed exact source uses one real ordered-commit claim, skips paid work, and cascades along with pre-unit coalescing custody at account erasure. | `TestBatchSourceAliasPreparesOnlyOrderedCommit` |
| A changed canonical proof rolls back the entire sibling preparation. | `TestBatchSourceAliasProofChangeRetriesBeforePreparing` |

Serving integration supplies the original-file pack/restore and marker object
producers, the verified-reader roster and scanner loop, the projection
completion writer and marker reader, and retained Python canonical transfer
at cutover. The local witnesses use a synthetic completed canonical and
synthetic object pins against real Postgres, the queue, and the Firestore
emulator.

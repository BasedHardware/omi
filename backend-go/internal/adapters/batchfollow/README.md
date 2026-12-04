# Batch assignment follow-ups

The assignment worker hands the first job from `batch.NewFollowupJob` to
`queue.DoneThen` after the complete ordered assignment. Register
`batch.FollowupDeclaration` with `batch.Followup`. That worker uses one durable
successor per phase, per part, with extra copy/publish successors if a redirect
moves after playback. Postgres stores cursor references. Firestore stores
playback copy receipts and part readiness under the content ledger's
`batch_go` map. The post-assignment loader can use `Store.LoadPart`, which requires the full
part set and validates custody before returning reference-only inputs. The completion loader can use `Store.ReadReady` before
publishing sibling results. The source port records deletion in coordination storage before the
completion worker evaluates siblings. The final callback can supply a
sequence-specific completion obligation when the shell has not already queued it.

| Rule | Python reference | Proof |
| --- | --- | --- |
| An assignment part's ready receipt and enrichment obligation commit together. A lost arm or wake reply preserves one obligation, one task name and the admitted backfill route. | `database/batch_pipeline_projection.py:506-565`, `database/outbox_firestore.py:227-365` | `TestLostRepliesArmEnrichmentOnce` |
| Follow redirects after copying and copy the donor's exact generation to the new survivor. Retain only the surviving input range when deduplication drops a line. | `utils/batch_pipeline/projection.py:1408-1484`, `projection_followup.py:1002-1090`, `utils/sync/bridge.py:292-321,430-465` | `TestRedirectRevisitedAfterAudioCopy`, `TestObjectCopyUsesBothGenerationPreconditions`, `TestSlicePCMClipsToCapturedSamples` |
| Recheck source deletion before publishing playback or arming enrichment. Stage absence before copying is an ordinary no-audio result. | `utils/batch_pipeline/projection_followup.py:697-735,907-946`, `database/batch_pipeline_privacy.py:883-950`, `utils/batch_pipeline/projection.py:1450-1455` | `TestLoadPartRequiresAllAssignmentReceipts`, `TestSourceDeletedDuringCopySuppressesPublication`, `TestSourceDeletedAtManifestWriteSuppressesPublication`, `TestStagedGenerationRemovedBeforePublicationSuppressesPublication` |
| Retire quiet checks only while they are no longer owed. Index from current state and invalidate people stats. Mark v3 pending before dispatch, then use the same task name on retry. | `database/conversations.py:6002-6032`, `database/quiet_check_retirement.py:98-132`, `utils/conversations/v3/triggers.py:55-83`, `database/conversations_v3.py:1678-1720` | `TestAssignmentEffectsConvergeBeforeEnrichment` |

The assignment receipt writer supplies `incoming_segment_count` so the
playback worker can tell a full part from a partial merge, `speaker_scope`
when assignment used a custom scope, and `privacy_conversation_ids` for
sources outside the unit's intake authority.

Wire the stage-qualified owner and ledger collections, the verified receipt
loader, the same protected waveform and private Opus/manifest codecs, the
current-state index/cache client, and the named task client. Tests use a
Firestore emulator, local Postgres and in-memory effect ports. The GCS request
test uses a local HTTP fixture and requires no credentials.

`Runtime.Wire` binds asynchronous follow-up and completion. The ordered
completion job waits on Firestore readiness, or reads Postgres's durable
source-deletion disposition when the part's authority is gone.

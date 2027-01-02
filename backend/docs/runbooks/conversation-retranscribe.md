# Redo a window of conversations from original audio

`backend/scripts/conversation_retranscribe.py` re-transcribes one owner's finished live v3 window
from the retained private-cloud-sync audio with Soniox, replaces the source recordings' transcripts,
and rebuilds the window's rows and notes through the existing live re-derive
([conversations-v3.md](conversations-v3.md), "Live re-derive"). Use it ad hoc: an owner re-doing old
days after an STT fix (for example Mandarin/English that batch Parakeet heard as English), or a
user-authorized support repair. It is never product logic, and deploying a backend revision does not
run it.

**It throws away transcript edits.** Rebuilt rows lose their custom title and overview, correction
notes, manual speaker assignments, title lock and the card's task list (the owner's task documents
stay). Get the owner's request, or a support ticket in which the user asks for it, before `apply`.

## What it covers

One owner, one window `[since, until)` of at most 31 days that ended at least 15 minutes ago. The
window is loaded with the live re-derive loader (`load_live_rederive`) and its protections. Then:

- A **recording** is re-transcribed only when every row that claims it is rebuilt. Recordings with
  deleted spans, custom STT/BYOK, a protection level other than standard or enhanced (a
  missing level is refused, never defaulted), excluded speakers, a lock, a native record-lane
  recording whose batch projection has not landed or whose transcription window
  (`home_transcription_deadline_at`, else the pending stamp plus the deadline length) is open or
  unproven, no claims, or more than two hours are left alone.
- A **row** is rebuilt only when every recording it names is re-transcribed. Rows the re-derive
  protects stay, except `edited` and `action_items`, which apply clears. Rows with transcript
  corrections, stars, folders, photos, kept relevance, claim transfers, excluded speakers or task or
  event edit revisions also stay.

Both sets are closed under claims, so nothing is half-redone. `plan` prints why each kept row or
recording was kept.

## Run

Use the worktree's locked environment and the prod-operator tier. The owner uid, `ENCRYPTION_SECRET`
and `SONIOX_API_KEY` come from `0600` files (or injected environment), never argv. The ledger is an
owner-only directory outside any git checkout (for example
`/Volumes/Ephemeral/scratch/conversation-retranscribe/<ticket>/`, mode `0700`). Keep it until the redo
is confirmed: it is the only copy of what `apply` cleared.

```bash
S=backend/scripts/conversation_retranscribe.py
A="--owner-file $OWNER --secret-file $ENC"            # both 0600
W="--since 2026-11-26T02:00:00Z --until 2026-11-26T03:30:00Z"
backend/.venv/bin/python $S $A plan $W                 # read-only: counts, clears, kept, plan_sha256
backend/.venv/bin/python $S $A --soniox-key-file $KEY candidate $W \
  --approve-plan-sha256 $PLAN --ledger $LEDGER --budget-usd 2   # paid; no production writes
CONVERSATION_RETRANSCRIBE_APPLY=conversation-retranscribe-v1 \
backend/.venv/bin/python $S $A apply $W --approve-plan-sha256 $PLAN \
  --approve-candidate-sha256 $CAND --ledger $LEDGER --consent-ref SUPPORT-123
PYTHONPATH=backend backend/.venv/bin/python backend/scripts/conversations_v3_backfill.py status --owners-file $OWNER
```

- **plan** reads only. It prints rows rebuilt (and Home-visible), recordings, recorded seconds and a
  Soniox estimate at the list price ($0.12 per audio hour), the edits apply would clear by field, the
  kept rows and recordings by reason, and `plan_sha256` over the window, model and every row and
  recording update time. Any change to those documents changes the digest.
- **candidate** re-checks the plan digest, the account-deletion marker and batch privacy authority,
  then, before every unit, re-reads the recording (its planned update time and this tool's source
  refusals must still hold), checks provider admission and the key before anything is reserved
  (`provider_not_admitted` otherwise), and reads each recording's audio with the batch record walker (`retained_record_units`) and the
  generation-pinned `read_reference`, exactly as batch admission does, with each object's PCM digest
  checked. Each unit (the walker cuts at gaps and at one hour) is one Soniox call, so speaker labels
  stay consistent across it: on a one-hour family dinner whole units gave 4 speakers where 300 s slices
  gave 37. Each unit is reserved against `--budget-usd`, claimed in the ledger before dispatch and
  transcribed once (`utils.stt.soniox_batch`, `stt-async-v6`, language identification and diarization
  on, no language hint and no context terms; the 2026-11-28 dinner hill-climb found neither changed
  agreement beyond run-to-run noise). Results are cached under the unit's PCM digest, so a rerun pays
  nothing. A claim without a stored result
  (`paid_attempt_unproven`) is never paid again: investigate before continuing. A refusal Soniox
  proves unbilled (`submitted=false`) releases its claim and reservation and stops with
  `provider_refused_<kind>`; rerun after the cause clears. Privacy authority is
  checked again before each unit's dispatch. Words are placed on the recording clock (unit capture
  time minus the recording's `started_at`). Words more than 30 s outside the recording's own span are
  left out and counted (`words_outside_recording`); a unit that starts more than 30 s before the
  recording refuses (`clock_unproven`). The tool tracks retained audio intervals inside each unit;
  stored segments are replaced only when retained audio covers their full span. Segments that cross
  short gaps or extend outside retained audio are kept and counted (`stored_segments_kept_without_audio`).
  Segments are grouped by the prerecorded grouper with new
  ids, `stt_provider: soniox`, and no speaker identity. The candidate is written encrypted to the
  ledger with `candidate_sha256`.
- **apply** requires `CONVERSATION_RETRANSCRIBE_APPLY=conversation-retranscribe-v1`,
  `GCP_AGENT_TIER` prod-operator, no emulator, `CONVERSATIONS_V3_BACKFILL=on`, both digests,
  `--consent-ref` (recorded only in the ledger), and no active re-derive run for the owner. It takes
  the `backfill-builder` and `builder` leases and refuses while any row's notes are in flight. For each
  document it first writes the stored original to the ledger (encrypted, fsynced), then in one
  transaction rechecks the planned update time, the source or row protections and privacy authority:
  - **recordings** get the candidate transcript through the stored-transcript codec at their
    persisted protection level, lose `speaker_resolution` and `speaker_match_scores`, and have
    `sync_content_revision` incremented. A recording with a manual speaker assignment receipt is
    refused, along with its claiming rows;
  - **rows** get an empty transcript (so the re-derive's speech-coverage guard lets them be rebuilt),
    no card task list, an empty overview if the summary counts as edited, `title_locked: false`, and
    lose the cleared edit fields.
  - Manual speaker assignment receipts are never cleared. A row or recording with one is refused, and
    claim closure keeps its connected rows and recordings unchanged.

  It then releases the leases and plans a `rederive-live` run over the same window. The run carries
  exactly the digest-approved recording and conversation IDs in `rederive_live_scope`; its estimates
  and loader exclude every other document (including unclaimed in-window recordings), and the final
  write plan refuses an out-of-scope source or pre-existing row with `rederive_live_scope`. New rows
  split from approved sources are in scope. The sweep starts the run within about five minutes. The
  rebuilt rows are stamped `backfilled`, so no memories, tasks, apps, vectors, notifications or
  created webhooks fire. Until the run commits, the cleared rows show no transcript.

  If apply refuses after one or more document writes, it prints
  `refused reason=<x> written=N of M; run undo --apply`. Do not start a re-derive run from that
  partial apply. Run this tool's `undo --apply` directly; its write-ahead ledger restores documents
  whose contents still match apply's output and safely refuses changed documents.

## Undo

Undo the re-derive run first, then this tool:

```bash
PYTHONPATH=backend backend/.venv/bin/python backend/scripts/conversations_v3_backfill.py undo \
  --owners-file $OWNER --run $RUN
backend/.venv/bin/python $S $A undo --ledger $LEDGER                          # dry-run: document count
CONVERSATION_RETRANSCRIBE_APPLY=conversation-retranscribe-v1 \
backend/.venv/bin/python $S $A undo --ledger $LEDGER --apply
```

Undo restores newest first, and refuses during account deletion, without batch privacy authority, or
when a document's protection level changed since apply (`undo_protection_changed`). A recording is restored only while its transcript still equals what apply
wrote (`undo_source_changed` otherwise). A row is restored only while it still holds exactly what apply wrote: an empty transcript, the
cleared edits absent, no task or event edit revision, and the same structure (so tasks added after
apply are never overwritten). That is, after the re-derive undo (`undo_row_changed` otherwise). An intent whose commit line
is missing (a lost receipt) is restored if the document holds apply's output, else counted as
`never_applied`. Restored documents get their original transcript re-encoded at their current
protection level and the saved fields back exactly. Not undone: Soniox spend, the outline cache, and
speaker evidence or media boundaries the re-derive's notes wrote.

## Measuring a redo before applying it

When other recorders captured the same conversation, score the candidate against them in the
pipeline lab before `apply` (`python -m testing.pipeline_lab retranscribe score`, see
`testing/pipeline_lab/README.md`). It aligns each reference device's drifting clock to the Omi audio
and reports, per minute, recall of the words two references agree on and precision against all of
them, with a view restricted to minutes the pendant has audio for.

## Not covered (v1)

- Memories and tasks are not regenerated from the new transcript, and old ones stay (re-derived rows
  take no derived effects). Old transcript-chunk vectors stay until a later edit or backfill.
- Rows with transcript corrections, manual speaker assignment receipts or owner choices listed above,
  and their recordings.
- Speaker identity: new segments are anonymous (`no_match`), so Home's wearer-recognition hiding can
  change for rebuilt background windows. Compare `visible_before`/`visible_after` in the run status.
- Rows that name a merged or deleted recording (`sources_blocked_deleted`), or a recording the live
  pipeline is still working on (`sources_blocked_unsealed`), stay with every row and recording they
  share audio with. A fragmented conversation is one connected group, so one such recording keeps all
  of it; plan again after the pipeline settles.
- Rows whose retirement the re-derive blocks because a linked task document exists
  (`rederive_live_donor_tasks`): undo, then plan a narrower window.

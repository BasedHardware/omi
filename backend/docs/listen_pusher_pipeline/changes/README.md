# Listen + Pusher pipeline change notes

One file per change, named `YYYY-MM-DD-<short-slug>.md`. Two PRs never edit the same note, so pipeline
documentation no longer forces a merge of `main` into every audio, transcription or lifecycle branch.

Between 2026-10-18 and 2026-11-01, 165 fleet PRs edited `backend/docs/listen_pusher_pipeline.mdx` and 77 of them
had to merge `main` back in. Each catch-up re-ran the pre-push gate and a full CI cycle.

## What goes where

- **Change notes go here.** This covers what changed, why, the rollout and flag state, and the evidence links:
  the narrative sections that used to be appended to the pipeline doc.
- **Contracts live in the topic docs beside this directory (`../<topic>.md`).** That means env vars and their
  defaults, wire and payload fields, ordering and idempotency guarantees, and the sequence diagrams. Tests and the
  flag registry cite the owning topic doc directly (for example `tests/unit/test_vad_cache_ttl_config.py` reads
  `../sync-and-recovery.md`), so edit the contract section there when a contract changes.
  `../../listen_pusher_pipeline.mdx` is the index: the topic map, the wire protocol and the timing constants. CI
  check `pipeline-docs` (`.github/scripts/check_pipeline_docs.py`) budgets the index and every topic doc and
  fails on an anchor into them that does not resolve.

A note links to the contract section it changes. CI check `pipeline-change-notes-retention`
(`.github/scripts/check_pipeline_change_notes_retention.py`) caps notes that no file outside this directory
references and prints the `git rm` command for the oldest ones when the cap is exceeded.

# Retire the action-items-v2, task-validity and STT-vocabulary modes

**What changed.** The code behind `ACTION_ITEMS_V2_MODE`, `ACTION_ITEM_VALIDITY_MODE` and `STT_VOCAB_MODE` is
deleted, with their `*_SERVE_PERCENT`, `*_SERVE_UID_SHA256S` and `STT_VOCAB_MODE_SHADOW_PERCENT` cohort keys. The
ten registry rows move to `retired:` in `config/feature-flags.yaml`, so the checker fails if a name comes back.

- **Action items v2.** `utils/llm/action_item_v2.py` is gone. The notes writers no longer swap the task rules
  on their prompt mount, and `filter_extracted_items` returns the legacy owner and status guards' result.
- **Task validity.** `utils/conversations/action_item_validity.py` is gone. Nothing runs after extraction.
- **STT vocabulary.** `utils/stt/vocabulary.py` is gone. `process_audio_soniox` no longer takes `uid`, which only
  the vocabulary lookup read; the four live callers stop passing it.

**Contract.** These were rollout env vars read through `config.refactor_modes`. The listen and pusher env contract
lives in [`listen_pusher_pipeline.mdx`](../../listen_pusher_pipeline.mdx). No runtime manifest or Helm values file
named any of the ten keys, so no deploy input changes.

**Why.** David ruled retirement on 2026-11-17 (both action-item modes) and 2026-11-28 (all three). None had a
readout, and the owner-only vocabulary pilot never ran. All three have defaulted to `off` since 2026-11-28.

**Output.** Unchanged for every user. No production runtime ever set a mode or a serve cohort key, so
`serving_for` was false for every account: every notes prompt carried the legacy task rules, every extracted
task list came from the legacy guards, and no Soniox session carried context terms. The notes reuse key keeps
its `action_items_v2: false` component as a literal, so existing notes checkpoints stay reusable.

**Rollback.** Revert the PR. It restores code that again runs nothing until a mode is set.

**Readback.** Daily notes and extracted action-item counts hold against the prior 24 h.
`omi_calls_refactor_shadow_total{check=~"action_admission|stt_vocab"}` stays flat (the two labels are removed
from the closed check list and would now count as `unknown`).

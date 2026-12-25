# v3 outline reuses paid outlines and sends a compact cached prefix

A v3 outline pass (`backend/utils/conversations/v3/service.py:_outlines_by_lines`, decisions in
`v3/outline_reuse.py`) now buys fewer outlines and caches more of each request. Kill switch:
`OMI_V3_OUTLINE_COMPACT_REUSE` (default on).

## What changes

- **Settled reuse.** When every line of a stretch belongs, in contiguous runs, to title-locked cards whose summary
  covers their whole window, the pass rebuilds the outline from those cards instead of asking the model.
- **Growth reuse.** A stretch's stored outline is reused, re-anchored by line start times, while the stretch has
  grown less than 2x in lines and in words, by fewer than 600 words, in the same output language, and under the same
  prompt templates, `CONTEXT_VERSION` and (policy `key`) preceding conversation (`outline_reuse.prompt_key`). A prompt
  deploy still asks again, and so does any change to the lines it was paid for (a revised transcript): only an
  append is a growth.
- **Compact prefix.** Where `OMI_OUTLINE_CACHE_PREFIX` is on, the shared cached prefix is
  `outline.OUTLINE_CACHE_PREFIX_COMPACT` (1,052 tokens, above the 1,024-token explicit-cache floor) with the same
  output contract.
- **Transcript breakpoint.** A transcript of at least 4,096 characters gets an explicit cache breakpoint on the last
  line end before a 4,096-character boundary, so the next growth pass reads the earlier transcript from the cache.
- **Always on.** `save_outline` stores the row's `lines_key` (and, with the switch on, the growth baseline), so a
  pass whose projection commit conflicts no longer leaves a row the next pass counts as `miss=other`.

## Rollout and flags

Ships default on. `OMI_V3_OUTLINE_COMPACT_REUSE=off` restores the previous outline prompt, cache request and cache
lookup on the next pass; stored growth fields are ignored while off. Owner: Goal: Margin (SCA-4247).

## Evidence

- Unit: `tests/unit/test_conversations_v3_outline_compact_reuse.py` covers both switch states.
- `pipeline_lab` three-day bakeoff and scenario verdicts are in the PR body (numbers only).

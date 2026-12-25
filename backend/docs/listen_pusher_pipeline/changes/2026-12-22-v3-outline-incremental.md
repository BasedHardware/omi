# v3 outline can continue from its stored result instead of reading the stretch again

`OMI_V3_OUTLINE_INCREMENTAL_PERCENT` picks a stable share of owners (default 0; needs
`OMI_V3_OUTLINE_COMPACT_REUSE`). Decisions live in
`backend/utils/conversations/v3/outline_incremental.py`; `service._outlines_by_lines` calls them.

## What changes for an admitted owner

- A paid outline row also stores `c_marks`: a chained digest of its lines every 16 lines and at the end.
- When a stretch has outgrown compact reuse, the pass finds the last checkpoint that still matches. It sends the
  model a bounded summary of the stored outline, up to six already-read lines and every line after the checkpoint.
- The reply covers those lines only. It either continues the open conversation or starts a new one, and it is merged
  with the stored entries through `outline.parse`. Earlier conversations keep their boundaries and titles.
- An append resumes at the end. A revised tail resumes just before the first changed line. A change near the start,
  another prompt, another language, or less than 200 words saved reads the whole stretch as before.
- A reply that does not fit costs one full read in the same pass. It has its own attempt count, so it never uses up
  the full read's.

This is not a reuse threshold (`K-056`), a compact wire format (`K-058`), draft deferral (`K-060`) or a merged
notes and memories call (`K-101`): the passes, their timing and the output contract stay the same.

## Evidence

`python -m testing.pipeline_lab.outline_reads` runs the product's own outline path on invented speech with a scripted
model. Per unique spoken token (o200k_base), shipping code against the switch:

| stream | speech read | all input | input tokens per audio hour |
|---|---:|---:|---:|
| 2 h, grows every 10 min | 6.5x to 1.06x | 11.3x to 2.83x | 102,411 to 25,660 |
| 2 h, grows every 3 min | 10.01x to 1.08x | 17.5x to 3.65x | 158,669 to 33,049 |
| 1 h, live tail revised each pass | 5.49x to 1.5x | 10.31x to 4.28x | 93,543 to 38,837 |
| 1 h, early gap filled late | 3.37x to 1.6x | 6.31x to 3.66x | 57,264 to 33,243 |
| 4 min, read once | 1.0x, unchanged | 3.96x, unchanged | 35,954, unchanged |

- What remains above the speech is the fixed rules, line marks and context of each call. Short stretches that never
  grow gain nothing.
- Dollars fall less than tokens: with every reusable prefix served warm from the provider cache, the first row is
  3.03x to 2.2x.
- The streams are invented, so these ratios are not a production forecast. The scripted model always answers well,
  so nothing here measures title or boundary quality. `--live` replays private corpus days on a real model.

## Rollback

Set the percent to 0, or revert. At 0 the builder sends main's request, writes no checkpoints and ignores stored
ones.

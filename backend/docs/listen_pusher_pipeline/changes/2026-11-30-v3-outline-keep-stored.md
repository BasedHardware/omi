# The v3 builder keeps the outlines of stretches a pass did not visit

The builder stores each stretch's outline in a list on its lease (`outline_cache`) and reuses an entry
only on an exact key match: the stretch's lines, the prompt and the context block. A pass that is not
partial rebuilt that list from the stretches it loaded and wrote it over the stored one. The outline of
every stretch the pass did not load was dropped, although nothing about that stretch had changed.

A finished stretch is loaded again whenever its recording owes a pass again: a late line elsewhere in
the recording, or any write to the recording row (a speaker field write re-arms it). The pass then finds
no entry for the unchanged stretch and sends the model the same prompt a second time. A cache key gets
two model attempts (`outline_attempt`), so a third visit takes the fallback outline.

Measured on production on 2026-11-29 and 2026-11-30:

- 12.6% of the cache keys in a sample of builder leases had been sent to the model twice (the attempt
  counts the lease keeps), which is about 11% of outline calls.
- 14% of outline calls with a prompt of 1,200 tokens or more were served from the provider's prompt
  cache for all but a few tokens: the identical prompt had been sent minutes before. No call had a
  partly cached prompt, so a changed context block with unchanged lines was not a measurable cause.
- The repeated calls answered differently: for 70% of repeats of large prompts the answer's length
  differed by more than 10% from the earlier one.
- On-open passes were not the cause: the per-caller pass metric showed builder passes only.

## The change

Experiment `outline_keep_stored` (Omi flag store rule, per account, default off). On, a live builder or
on-open pass keeps the stored outlines of stretches it did not visit (`outline.with_unvisited`):

- only successful model outlines: no failed outline (it leaves the list as on main, so the stretch can be
  asked again) and no timing preview;
- newest first, within 128 rows (the bound `save_outline` already applies during a pass) and 256 KiB of
  JSON; the pass's own rows are never dropped;
- a kept row is marked `kept` until a pass visits its stretch again.

The cache key is unchanged. A stretch whose lines, prompt or context changed is outlined again as
before, and a reused entry is the model's own answer to exactly that key. Backfill and re-derive passes
are untouched. Off, the list is written as on main.

Two visible differences, both where main loses the model's outline and the experiment still has it:

- A stretch that was outlined while finished and is later loaded while it is not ready for an outline
  (it became the last stretch of the pass) keeps showing its outline. On main it keeps it for one such
  pass and then falls back to the placeholder until it is ready again.
- The third visit. On main a third visit to an unchanged stretch finds both model attempts of its key
  spent and plans from the fallback outline, whose title is the stretch's first seven words. A published
  conversation keeps its own title, but that stand-in title is what the model is given as the preceding
  conversation when the next stretch is outlined in the same pass. On, the model's outline is still
  stored, so the next stretch's prompt carries the real title. The wording of a title outlined after
  that point can therefore differ between the two; which conversations exist, their cuts, transcripts,
  statuses, summaries owed and deliveries do not.

A model that answers a repeated prompt differently has the same effect one visit earlier: main's second
answer replaces the first as the preceding conversation of the next stretch, while the experiment keeps
the first answer.

## Readout

`omi_conversations_v3_outline_reuse_total{source}` (added to the backend-sync scrape keep rule):
`visited` is a hit main also has, `kept` is a model call saved by the experiment, `kept_open` is the
difference described above. Compare `kept` with `omi_conversations_v3_model_calls_total{kind="outline"}`.

## Evidence

- `tests/unit/test_reliability_experiment_outline_keep_stored.py`: off, the unchanged stretch is sent
  again with the same prompt after another pass or an app open; on, it is not, changed lines still are,
  the bounds hold, a backfill pass keeps nothing.
- `tests/integration/test_conversations_v3_outline_keep_stored_firestore.py` (Firestore emulator, part
  of the emulator proofs): two accounts in one database, one admitted through the per-account resolver,
  are told the same story and everything stored under them is compared after every builder pass, the
  builder's lease document apart. Real: the builder pass, its lease and attempt counters, the summary
  stage's begin, persist and settle writes, the created-delivery claim, the speaker field write. Faked:
  the outline, live-title and summary models, Cloud Tasks, the integrations fanout. Stories: a late piece
  that reloads an unchanged stretch, a speaker named on a line, an app open, speech the model cannot
  outline, an outline aged out of the bounds, a capture in progress. With a model that gives the same
  answer to the same prompt, nothing stored differs in any of them. The third visit and a model that
  answers a repeat differently are the two stories where only the model's wording is left out of the
  comparison; both are pinned as described above. The same stories run on main's own
  `service.py`, `outline.py`, `metrics.py` and `reliability_experiments.py` left the baseline account
  with exactly what it has on this branch, at every pass.
- Pipeline lab scenario `outline_kept_across_passes` (the experiment on, model-call budget at the new
  count). `scenario compare` of main, this branch with the experiment off, and on, over the 20
  scenarios: off equals main on every operation count; on, every conversation is the same and the new
  scenario takes one model call, five reads and three writes fewer.

## Not covered

- A stretch that grows by a line or two after its first outline is outlined again in full. That is the
  larger share of repeated outline work (39-51% of large calls continued an earlier, slightly smaller
  call, a third of them within 90 seconds) and needs a different change: holding the first outline of a
  finished stretch until its lines stop arriving, which delays that stretch's first title.
- A stretch loaded without its predecessor has another context block and another key.
- The lease document grows by the kept rows (bounded above). Operation counts do not change.
- The integration stories run under default timing only (no custom silence or lock seconds, so no
  timing previews) and at one instant: a stretch crossing its lock delay between passes is not in them
  (the pipeline lab's virtual clock covers that). The not-ready case above is covered by a unit test only.

## Rollout and rollback

Activate the rule for an allow list, then by percent. Rollback: deactivate the rule; the next pass that
is not partial drops the kept rows. No stored data needs repair either way.

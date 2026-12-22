# v3 builder: the same pass with fewer database requests

Three experiments, each a per-account flag store rule, default off: `lean_builder_pass`,
`outline_context_on_demand` and `tombstone_check_written_rows` (`config/reliability_experiments.py`).

One live builder pass (`utils/conversations/v3/service.py` `reconcile`) re-reads its own lease document about ten
times, renews the lease before every stretch and before the commit although a pass usually lasts two seconds and
the lease 240, reads the pending recording rows twice, and reads the account background for the outline prompt
on nine passes in ten although only a third of those passes ask the model. In production the pass is about 6% of
all Firestore reads and 8% of all writes. About a sixth of its reads and an eighth of its writes are bookkeeping
of this kind.

## `lean_builder_pass`: bookkeeping only

What the pass plans and commits is unchanged. Live builder only (not on-open, not backfill).

- **Back-off inside the claim.** `leases.acquire_observed` takes the lease and returns the lease document it
  read; a gate inside that transaction answers the back-off question (`store.backoff_of`). That copy also serves
  `store.load`, which read the lease again for its state. Two reads of the lease fewer per pass.
- **Lease renewed by age.** `service._renew_lease` skips the renewal until a third of the lease's life has
  passed (80 s, the cadence `renewal.renew_until_done` already uses during a paid call). The commit and every
  other lease-fenced write still check the token and the expiry in their own transaction. A typical pass saved
  two or three renewals, each a transaction of three round trips and one write.
- **Pending rows read once.** `store.clear_terminal_pending` returns the page its terminal-marker scan read
  (`PendingPage`), and `store.load` seeds from it when the page provably holds the rows its own query would
  return: the scan saw every pending row, or more rows than the load asks for. When the page holds no terminal
  marker, the fenced clear transaction (a read of the lease and of the deletion marker, no write) is not run; the
  projection commit checks both before it writes anything. The page is a plain read, as the query it replaces
  is (neither runs in a transaction), taken a moment earlier in the same pass and used only by the pass's first
  load. A recording that lands after it keeps its pending marker and is taken by the follow-up pass, as one
  that lands after the baseline's query is; a row that changed after it is caught by the commit, which reads
  every source row again in its transaction and compares revisions.
- **Batched reads.** Source recording rows of a closure round and planned ids outside the closure
  (`store.adoptable`) are fetched with `get_all` instead of one read each. Same documents, same billing, fewer
  round trips, and the lease is held for less time.

One case costs more: a parked account is answered from the claim transaction (three round trips, one read)
where the baseline makes a single read. Parked passes are about one in twenty.

## `outline_context_on_demand`

Deleted 2026-12-22 ([note](2026-12-22-delete-dead-v3-builder-flags.md)); the `key` outline policy does this for every owner.

The outline step read the account background (profile, bound people, the day's earlier titles: up to 53
documents) before it could look anything up, because the background is part of the outline cache key. A stored
outline now also carries `lines_key` (`context.lines_key`): a key of what was said alone, the stretch's lines
and the outline (title and summary line) of the stretch just before it in the same pass. A stretch is looked
up by that key first.

- Found by lines: the stored outline and its stored fingerprint are kept. No background read.
- Not found, and the pass has nothing to store for the stretch (it is not ready for an outline, the pass is
  not on-open and no title preview applies): shown without an outline, as before. No background read, as long
  as every stored row carries a `lines_key` (see below).
- Not found otherwise (ready, on-open or under a title preview): the background is read, the prompt and
  fingerprint are built and looked up exactly as before, the attempt budget (`outline_attempt`) is unchanged.

`lines_key` is built only from inputs of the fingerprint, so an outline that would match by fingerprint always
matches by lines. A stored row can lack the key: every row the old path stored, and a paid outline saved early
(`store.save_outline`) by a pass that did not reach its commit. While any stored row lacks it, a miss by lines
cannot rule out a match by fingerprint, so every miss reads the background and falls back to the fingerprint
lookup, also for a stretch that is not ready: until then the pass reads what the old path reads. A row gains
the key only when a pass stores that stretch's outline again, which it does for a stretch that is ready, on an
on-open pass or when it reuses a stored title preview. A keyless row whose stretch is not stored again is
dropped from the list or carried over as it is (partial passes, `outline_keep_stored`), exactly as the old path
treats it. So the saving on misses starts for an account once its keyless rows have been rewritten or have
left the list.
The old path ignores the field, so switching back needs no cleanup.

**Declared difference in outcome:** an outline is kept when the stretch's lines and the outline of the stretch
just before it are unchanged and only the background changed (the profile edited, a bound person renamed, an
earlier conversation of the day retitled). Off, that stretch is asked about again. The limit: when the outline
just before a stretch changes, because that earlier stretch was asked about again and answered differently,
the later stretch no longer matches by lines and is asked about again, on as off. A user's rename of a stored
conversation changes only the background, not that outline.

## `tombstone_check_written_rows`

The commit looked up a deletion tombstone for every planned conversation, including those it then left
unwritten because they equal what is stored (`CONVERSATIONS_V3_SKIP_UNCHANGED_WRITES`). It now decides which
rows are unchanged first (`staged_row`, `stored_already` in `commit_projection`, every read still ahead of every
write) and looks up only the rows it will write, plus absorbed, retired and settled ones as before. The write
loop uses the same decision, so a row that is written was always looked up. New ids are always looked up, and so
is an unchanged row whose multipart transcript parts the batch writes. A planned row that the plan carries as
deleted is skipped by the write loop in both paths; with the experiment on it is not looked up either.

**Declared difference in outcome:** a pass that planned a conversation it does not write (unchanged, or
carried as deleted) whose tombstone already exists commits its other rows instead of parking the owner on
`target_deleted`. That state is a delete caught between its tombstone and the release of its claims. A delete
that has released its claims (`store.release_claims`) is handled identically either way, and a tombstoned
conversation that would change is refused in both. This touches the deletion guard, so the owner of
conversation deletion reviews and agrees it before the first account is admitted: that agreement is the
precondition of the first cohort in the flag's ramp.

## Evidence

- `tests/integration/test_conversations_v3_fewer_requests_firestore.py` (Firestore emulator, run by
  `scripts/run-emulator-proofs.sh`; only the model, Cloud Tasks and the summary stage are stubbed). Two synthetic accounts get the same recordings, late speech
  and model. One runs the baseline, the other the three experiments. After every step both accounts hold the
  same documents and the model was asked the same prompts. Over a day of ten steps: reads 243 to 159 (-35%),
  writes 101 to 82 (-19%), round trips 365 to 224 (-39%). A backlog of 60 pending recordings, a parked account,
  a held lease and a real delete are covered the same way; each declared difference has its own test.
- Pipeline lab, every committed scenario on three arms (`origin/main`, experiments off, experiments on): no
  conversation differs, title and summary digests are equal, off against main differs in 0 metric keys; with the
  experiments on the whole chain (capture to Home) uses 10% fewer reads and 9% fewer writes for the same model
  calls. New scenario `fewer_requests_two_talks_and_late_sync` runs with the experiments on under a budget
  measured that way; `scenario compare --arms scenario/fixtures/arms/fewer_requests.json` compares any scenario
  off against on. A scenario has one budget for every arm, so in that compare the off arm fails this
  scenario's read, write and no-op write budgets by design: compare reports an outcome difference for it (exit
  1) while no conversation differs, and the two arms' counts are the saving.
- `tests/unit/test_conversations_v3_fewer_requests.py`: each piece against the strict transaction fixture, and
  the old path when an experiment is off.

## Rollout and rollback

All three are flag store rules read per account; a pass reads them once at its start. Switch an account either
way between passes: no stored state depends on them except the ignored `lines_key`.

What to watch. Every counter below grows with traffic and none carries an account label, so the admitted
accounts cannot be picked out of them and a raw count says nothing. Read each as a share or as a rate per
committed pass (`omi_conversations_v3_reconciles_total{outcome="committed"}`), over the whole fleet, against
the same hours before the rule; the expected change scales with the admitted share of passes.

- Per committed pass, expected to fall: reads and writes by origin `http:/v1/conversations-v3/reconcile`, reads
  by caller `database.conversations_v3_context:earlier_titles` and
  `database.conversations_v3:_projection_snapshots`.
- Share, expected unchanged: `omi_conversations_v3_builder_commit_total` by outcome (first try share).
- Per committed pass, expected not higher: `omi_conversations_v3_races_total{reason="lease_lost"}`,
  `omi_conversations_v3_model_calls_total{kind="outline"}` and
  `omi_conversations_v3_blocked_total{reason="target_deleted"}`.

Old against new for one account, exactly, is what the emulator test above measures.

See the [pipeline contract](../conversations-v3.md#recording-derived-conversations-v3).

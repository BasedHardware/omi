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
  projection commit checks both before it writes anything.
- **Batched reads.** Source recording rows of a closure round and planned ids outside the closure
  (`store.adoptable`) are fetched with `get_all` instead of one read each. Same documents, same billing, fewer
  round trips, and the lease is held for less time.

One case costs more: a parked account is answered from the claim transaction (three round trips, one read)
where the baseline makes a single read. Parked passes are about one in twenty.

## `outline_context_on_demand`

The outline step read the account background (profile, bound people, the day's earlier titles: up to 53
documents) before it could look anything up, because the background is part of the outline cache key. A stored
outline now also carries `lines_key` (`context.lines_key`): a key of what was said alone, the stretch's lines
and the conversation before it. A stretch is looked up by that key first.

- Found by lines: the stored outline and its stored fingerprint are kept. No background read.
- Not found and not ready for an outline: shown without one, as before. No background read.
- Not found and ready: the background is read, the prompt and fingerprint are built exactly as before, the
  attempt budget (`outline_attempt`) is unchanged.

`lines_key` is built only from inputs of the fingerprint, so an outline that would match by fingerprint always
matches by lines. Rows stored by the old path have no `lines_key`; while any such row is stored, a miss by
lines falls back to the fingerprint lookup, and the pass rewrites its rows with the key. The old path ignores
the field, so switching back needs no cleanup.

**Declared difference in outcome:** an outline whose lines are unchanged is kept when only the background
changed (an earlier conversation renamed, the profile edited). Off, that stretch is asked about again.

## `tombstone_check_written_rows`

The commit looked up a deletion tombstone for every planned conversation, including those it then left
unwritten because they equal what is stored (`CONVERSATIONS_V3_SKIP_UNCHANGED_WRITES`). It now decides which
rows are unchanged first (`staged_row`, `stored_already` in `commit_projection`, every read still ahead of every
write) and looks up only the rows it will write, plus absorbed, retired and settled ones as before. The write
loop uses the same decision, so a row that is written was always looked up. New ids are always looked up, and so
is an unchanged row whose multipart transcript parts the batch writes.

**Declared difference in outcome:** a pass that planned an unchanged conversation whose tombstone already
exists commits its other rows instead of parking the owner on `target_deleted`. That state is a delete caught
between its tombstone and the release of its claims. A delete that has released its claims
(`store.release_claims`) is handled identically either way, and a tombstoned conversation that would change is
refused in both. This touches the deletion guard: review with the owner of conversation deletion before
admitting accounts.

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
  off against on.
- `tests/unit/test_conversations_v3_fewer_requests.py`: each piece against the strict transaction fixture, and
  the old path when an experiment is off.

## Rollout and rollback

All three are flag store rules read per account; a pass reads them once at its start. Switch an account either
way between passes: no stored state depends on them except the ignored `lines_key`. Watch, per committed pass on
admitted accounts: reads and writes by origin `http:/v1/conversations-v3/reconcile`, reads by caller
`database.conversations_v3_context:earlier_titles` and `database.conversations_v3:_projection_snapshots`,
`omi_conversations_v3_builder_commit_total` by outcome (first try share unchanged),
`omi_conversations_v3_races_total{reason="lease_lost"}` (unchanged),
`omi_conversations_v3_model_calls_total{kind="outline"}` (not higher) and
`omi_conversations_v3_blocked_total{reason="target_deleted"}` (not higher).

See the [pipeline contract](../../listen_pusher_pipeline.mdx#recording-derived-conversations-v3).

# Batch privacy certificate epoch: console edits and restores

Owner: Goal: Margin (Firestore). Issue: SCA-3508 (c′). Tool: `backend/scripts/bpp_cert_epoch.py`.

`BPP_CERT_MODE=on` lets a cached privacy certificate serve a batch check with one
token read (`backend/database/batch_privacy_cert.py`). A **fenced** writer rotates
the owner token in its own Commit, so a certificate can never outlive it. An
**unfenced** writer (a Firestore console edit, a restore, a Go writer before
SCA-6041) does not, so before one the operator stops every process from accepting
cached authority and waits until the attempts that already accepted it have ended.
This runbook is the only supported way to do that. The script enforces each step
and refuses to continue on anything it cannot verify.

## What the drain relies on

| Mechanism | Where | What it proves |
| --- | --- | --- |
| Monotonic epoch `{value, seq, frozen}` | `global_epoch` | A process never installs a lower `seq`, or a read sent before the one it holds (an in-flight refresh returning after the freeze is discarded). It serves an epoch read for at most 60 s **from when the read was sent**, so no process accepts under a superseded epoch past write + 60 s. |
| `bpp_global_epoch_seen{service,revision,pod,seq,frozen}` | each process | Set after the cache changes; value = unix time its authority expires (`frozen` or `none` = holds none). Every process that loads the module reports from start (`seq="none"`). |
| `bpp_cert_inflight{service,revision,pod,kind,seq}` | each process | `txn`: counted atomically with the check that the epoch is still installed; ends at Commit, at Rollback, when the Commit request cannot be built, or at the server deadline. A Commit with an unknown outcome stays counted until its server deadline, even after the SDK rolls back. `external`: a pre-call permit from acceptance until the vendor call and its result handling end, and until any tracked worker ends (a client timeout does not end it). |

Scrape coverage: the four Cloud Run GMP configs keep both series
(`backend/deploy/cloud_run_gmp_*.yaml`); backend-sync's worker group sums them
across workers (each series carries its pid in `pod`); the sync job supervisor
exports the executing child's; GKE listen and pusher export them in the 120 s bulk
scrape, and the batch worker scrapes everything.

Bounds the script waits for, with their sources:

- **Convergence:** at least write + 60 s + 5 s skew (`EPOCH_CACHE_SECONDS`), and
  every instance of every Cloud Run revision **with running instances** (old 0 %
  revisions included, from `run.googleapis.com/container/instance_count`) and
  every running listen, pusher and worker pod reported after the write, none still
  serving an older unfrozen seq. Missing telemetry never counts as converged.
- **Transactions:** always the full 270 s after convergence
  (`FIRESTORE_TRANSACTION_LIFETIME_SECONDS`, Firestore's server-enforced
  transaction lifetime). A zero `txn` count never shortens it: an ambiguous
  Commit may still apply until its server deadline.
- **External requests already started:** `external` = 0 on fresh reports from
  every reconciled process, capped at the longest configured client timeout
  (`external_call_timeouts()` in the script): Soniox batch `DEADLINE_SECONDS` +
  5 s cleanup; Modulate `MODULATE_TIMEOUT` (connect + write + read + pool);
  summary LLM `get_llm` default 120 s / `FOREGROUND_REQUEST_TIMEOUT_SECONDS`.
  At the cap with requests still open the script **keeps the freeze and stops**.

Contained, not undone: a request that started within 5 s of an accepted
pre-freeze check may already have read the payload or reached the vendor. Every
outbound request inside a pre-call scope (each vendor or model attempt, library
retries included) checks again once its permit is 5 s old, so no request is
*sent* on cached authority after convergence + 5 s. A request already sent stays
in the `external` count until it returns, and until its tracked worker ends if
the caller timed out first. Its result is written only by a transactional content
write, which walks live during the freeze and serializes with the edit: it lands
before the edit (and the edit acts on it) or after it (and the live walk sees the
edit). That holds even after the local worker has exited: a vendor result fetched
later (a redelivered provider attempt) is published by the same transactional
store write, which accepts no certificate while frozen or after the epoch value
changed, and refuses after the edit (`test_late_vendor_result_cannot_publish_*`).
The summary permit also covers its content writes; an STT result is written by
the stage's later transactional step. The receipt records how many such requests
were open (`external_open_at_start`, `external_max_open`).

**Remote work that cannot be confirmed stopped keeps the freeze.** A client
timeout proves nothing about the vendor or model side. If `external` is not zero
on fresh reports from every process when the cap expires, the script exits
`FREEZE KEPT, DO NOT EDIT`, writes a `blocked` receipt and leaves `frozen=true`.
There is no verified containment mechanism for a vendor job that outlived its
caller (Soniox keeps a submitted transcription until the cleanup `DELETE`), so the
operator does not edit: wait for the requests to end (check
`bpp_cert_inflight{kind="external"}`) and rerun `freeze` after `unfreeze`, or keep
the freeze until they do. The summary hold covers the whole `process_conversation`
scope, not one model call, so a long summary can hold the drain past the cap; that
also keeps the freeze. Postprocess tasks that make model calls (goal progress,
memories, action items, vectors) are tracked and stay in the count. Exports
marked `utils.executor_marks.no_provider_call` (task-integration sync, the
conversation-created webhook) are not: they never hold the drain, and any
request they send under a certificate permit walks live first, scope open or not
(fallback reason `unheld`).

**L1 uploads (`LIVE_PRIVACY_LEASE`, PR #27158).** L1 answers listen and pusher
upload checks from cached authority under the same epoch document. #27158 exports
no series counting uploads admitted from its lease that are still running
(`privacy_global_epoch_reuse_allowed_until_seconds` bounds acceptance, not
in-flight work), so this drain cannot count them. `freeze` therefore refuses,
before writing, while `LIVE_PRIVACY_LEASE` is anything but `off` or `shadow` on
any listen, pusher or worker pod or Cloud Run revision (a `valueFrom` value is not
proven off), and checks again after the drain (`FREEZE KEPT` if L1 came on). In
`shadow` the live check decides every upload, so there is nothing to drain.
Before L1 `on`, #27158 must export a per-process in-flight gauge
(`service, revision, pod, seq` labels, reported from start, counting each upload
from its lease acceptance until the storage call and its library retries end),
kept by the listen and pusher scrapes; the script then drains it like `external`.

Revisions built before the certificate code export nothing and never reuse
cached authority. Acknowledge each by image digest with `--legacy-digest`; the
receipt lists them. An unacknowledged revision or pod without reports blocks.

## Before either procedure

```bash
source ~/.local/bin/gcp-agent-env.sh ro-prod   # read-only tier: GMP, Cloud Run and GKE reads
cd backend
.venv/bin/python scripts/bpp_cert_epoch.py status
```

Every write is a compare-and-set on the document's update time: if another
operator wrote first, the script exits and nothing is written. Keep the receipt
log (`--receipt-log`, default `~/.local/state/omi/bpp_cert_epoch_receipts.jsonl`)
for the whole procedure; restore-finish reads it.

Only the epoch document is written, and that write needs a Firestore write
identity for that one document. Everything else the script does is a read.

## Console edit

1. `bpp_cert_epoch.py freeze --reason "<ticket>: <what>" --apply`
   - refuses, writing nothing, while L1 may serve anywhere (see above);
   - writes `frozen=true`, `seq+1` and a new value;
   - waits for convergence on that seq;
   - drains transactions (full 270 s) and external requests (verified zero, capped).
   - Exit 0 prints the receipt with `next: edit, then unfreeze`. Any other exit
     says `FREEZE KEPT, DO NOT EDIT` with what could not be verified; fix it
     (an idle instance that never reported, an unacknowledged legacy digest) and
     rerun from step 1 after `unfreeze`, or wait and check again.
2. Make the edit.
3. `bpp_cert_epoch.py unfreeze --reason "<ticket>: done" --apply` writes
   `frozen=false`, `seq+2` and a new value. Certificates minted before the freeze
   carry the old value and are never accepted again. Unfreeze refuses unless the
   document is the freeze this receipt log wrote.

A missing or unreadable epoch at any point means no acceptance and no mint.

## Restore

1. Set `BPP_CERT_MODE=off` and `LIVE_PRIVACY_LEASE=off` on every service that
   runs them (runtime env and the listen/pusher/worker chart values) and roll.
2. `bpp_cert_epoch.py restore-prepare --reason "<ticket>"` (dry run) checks the
   switches on every Cloud Run revision with running instances, **from the
   revision's env**, and on every running listen, pusher and worker pod **from
   the pod's env**. A value the pod spec cannot show (`valueFrom`) is not off.
3. `bpp_cert_epoch.py restore-prepare --reason "<ticket>" --apply` repeats the
   check, drains (full 270 s for transactions; verified zero for external
   requests) and re-checks. It never writes the epoch.
4. Restore.
5. `bpp_cert_epoch.py restore-finish --reason "<ticket>" --apply` re-checks that
   both modes are still off, then writes a fresh value with
   `seq = max(highest seq in the receipt log, the restored document's seq, server time in ms) + 1`
   (or creates the document if the restore dropped it) and reads it back. The
   server-time floor keeps the seq above anything issued even by another
   operator's log. Every warm process rejects a restored lower seq; a cold process
   has no prior seq, which is why the modes stay off until this step is verified.
6. Turn both modes back on and roll. Check `bpp_global_epoch_seen` reports the
   new seq with `frozen="false"` on every revision.

## Controlled drill before production use

Run this once in staging, and again after any change to the script, the
certificate module or the scrape configs, before relying on this runbook in
production. Use the staging project, namespace and receipt log
(`--project <staging> --namespace staging-omi-backend --receipt-log ~/.local/state/omi/bpp_cert_epoch_drill.jsonl`).

1. **Setup.** Staging runs `BPP_CERT_MODE=on` with the
   `bpp_shared_owner_cache` lever at 100 on backend-sync, and
   `LIVE_PRIVACY_LEASE=off` (or `shadow`) on listen and pusher. Provision the
   epoch if missing, and confirm `bpp_cert_global_epoch_state{state="ok"} == 1`
   and `bpp_global_epoch_seen` on every staging revision and pod.
2. **Load.** Use a synthetic staging owner. Drive batch units through provider STT
   and a summary enrichment so that `bpp_cert_hit_total{mode="on"}` rises on
   `stt_precall`, `summary_precall` and a store site.
3. **Hold one remote request open.** Point the staging vendor route at a stub that
   accepts the request and answers only when released (or holds past the client
   timeout), so a request is in flight with a certificate permit. Confirm
   `bpp_cert_inflight{kind="external"} >= 1`.
4. **Freeze.** `freeze --apply`. Expect: convergence, the full 270 s transaction
   wait, and then `FREEZE KEPT, DO NOT EDIT: external requests not drained` while
   the stub still holds the request. Confirm the document stays `frozen=true` and
   the receipt says `blocked`.
5. **Late result.** Make the edit the drill rehearses (a tombstone on the
   synthetic owner's conversation), then release the stub. The late result must not
   publish: the store write walks live and refuses (`privacy_blocked`), and
   `bpp_cert_hit_total` does not rise while frozen.
6. **Dispatch recheck.** With a fresh freeze/unfreeze cycle, slow the stub's
   first response by more than 5 s and make it fail once so the client retries.
   `bpp_cert_precall_dispatch_total{result="rechecked"}` must rise for the retry,
   and a revocation between the attempts must stop the retry
   (`result="refused"`) with no second request at the stub.
7. **L1 refusal.** Set `LIVE_PRIVACY_LEASE=on` on one staging pusher pod and run
   `freeze --apply`: it must refuse before writing. Restore the value.
8. **Clean finish.** Release everything, `unfreeze --apply`, rerun `freeze --apply`
   and expect exit 0 with `external_drained_at` in the receipt, then `unfreeze`.
9. **Restore path.** Run `restore-prepare` with the modes on (must refuse), turn
   them off, run it with `--apply`, then `restore-finish --apply`, and confirm a
   cold staging instance started during the procedure accepts nothing until the
   modes are back on.

Record the receipts and the metric readouts on SCA-3508. Production use waits for
a drill that passed every step.

## Rollback

`BPP_CERT_MODE=off` stops all certificate reuse. The script never changes the
mode; a stuck freeze is lifted with `unfreeze`.

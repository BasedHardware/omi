# A user's End goes first on the account's builder lock

One experiment, a per-account flag store rule, default off: `end_lock_priority` (backend). Both arms report lock outcomes.
See the [manual End contention contract](../../listen_pusher_pipeline.mdx#manual-end-and-builder-lock-contention).

## What was slow

Every builder pass of an account runs under one lock (the `builder` lease in
`users/{uid}/conversation_v3_leases`), because a pass plans and writes account-wide state. A pass that finds
the lock held answers busy at once. For the task that carries a user's End (the user lane of
`utils/conversations/v3/handoff.py`) the route then answers "retry" and the queue delivers it again on its
backoff: 2, 4, 8, 16, 32 seconds.

While speech keeps landing, background passes of the same account run back to back, and a pass with outline
model calls to make holds the lock for the whole row of them. In a timed End on a phone the End's task was
answered busy nine times in a row, each retry landing inside another background pass, and the ended
conversation was committed about 28 seconds after the tap, by a background pass. The lock was free for a
second or more several times in between; the retries simply were not there.

## What the rule changes

One lock stays. A second lock for Ends would only turn "busy" into commit collisions, since the two passes
would still write the same state. The rule changes who gets the lock next
(`utils/conversations/v3/end_priority.py`):

- **The End's task waits.** The first pass of a user-lane delivery that finds the lock held claims it again
  every 0.5 s for at most 8 s (at most 16 further claims, one read of the lock document each), then answers
  busy exactly as before. While it waits it keeps a Redis key that says an End is waiting for this account
  (two-second life, set again at every step, removed when the wait ends). An in-flight Firestore claim can finish after the retry deadline. A successful claim then runs under the usual release guard. The delivery's pass budget is
  checked at every step. Follow-up passes of the same delivery do not wait.
- **A background pass steps aside.** A pass nobody waits for (an ordinary or settlement wake on the builder
  queue; not the user lane, not an app-open pass, not a backfill, not a native Finish or held-End wake) reads
  that key right before each outline model call, and nowhere else. When the key is set the pass stops there
  and takes the way out of a pass that lost a race (`service.RACES`, reason `end_waiting`): it commits
  nothing, schedules the next-minute wake, releases the lock and answers its task `raced`. Nothing of the
  next stretch has been paid for at that point, and the attempt allowance of the stretch is untouched.
- **Nothing paid for is lost.** Each outline is stored with the lock document as soon as the model answers
  it (`store.save_outline`), before the next stretch, so the next pass finds it by fingerprint. A test
  asserts that no stretch is put to the model twice.
- **A bound on stepping aside.** The first yield opens a 60-second window for that account. Up to four passes
  may yield in the window. Later yields do not extend its expiry. After the fourth yield, the next background pass in
  that window runs through its commit and an End waits for it as for any other pass. A successful End pass plans the whole account, including the work the background pass left.
- **Redis is best effort.** A fault reads as "nobody is waiting" for a background pass, which then stops
  looking for the rest of that pass, and as an unannounced wait step for the End; the next step retries the marker.

Off, the End's task answers busy at once and no pass reads or writes the key.

## What it does not change

- The lock, its 240-second life, the fenced writes, what a pass plans and what it commits.
- The answer after a wait that ran out: the existing task-target retry response, retried by the
  queue as before.
- The number of outline model calls an account makes.

It acts only for accounts whose End travels on the user lane (`stage_queues`). The two extra wakes
`fast_end_feedback` schedules 15 and 35 seconds after an End are user-lane tasks too: each waits and keeps
the key the same way if it finds the lock held, so up to three waiting deliveries of one account can
overlap; they share one key and each makes at most its own 16 claims.

## Known limit: the End's pass inherits the outline calls that were still owed

One pass plans every stretch it loaded and commits them together, so when the account has finished
stretches without outlines, the End's pass makes those model calls before it can commit the ended
conversation. This is main's behaviour whenever the End's pass is the one that gets the lock; the rule
makes it the common case. In the emulator test below the End's pass made two inherited calls and its own.
Letting that pass outline only the conversation being ended is a separate change and is not in this PR:
a stretch's prompt names the stretch before it and the earlier titles of the pass, the commit clears the
pending marker of every recording the pass loaded, and neighbouring stretches are merged or split in the
same plan.

One consequence is visible in a prompt. Outlined in the pass that also outlined the late recordings, the
ended conversation's prompt names them as earlier titles and as the conversation before it; outlined after
a background pass had committed them, it does not. Both happen on main today, depending on which pass got
the lock.

## Measurements (every account, no rule)

- `omi_conversations_v3_end_lock_wait_seconds{outcome}`: the first claim of each user-lane delivery.
  `free` (the lock was not held), `busy` (held, answered at once: an account outside the rule), `got` and
  `gave_up` (after waiting), `stopped` (the pass budget, or a refusal met while waiting). The share of Ends
  that find the lock held is `1 - free / all`, in both arms.
- `omi_conversations_v3_end_lock_yields_total{outcome}`: `yielded`, `capped` (the four yields in the current fixed window were
  spent), `redis_error`. A pass that stepped aside is also counted as
  `omi_conversations_v3_races_total{reason="end_waiting"}` (and in `reconciles_total{outcome="raced"}`).
- Both are on the sync services' scrape allow-lists.

## Proof

- `tests/unit/test_reliability_experiment_end_lock_priority.py`: the wait (cadence, bound, slow
  claims, the key's life, a Redis fault, the pass budget), the look-out (allowance per account and minute,
  faults), the pass in both arms (off never touches Redis; which passes wait and which step aside; a pass
  that stepped aside and its successor ask the model once per stretch and write what an undisturbed pass
  writes; the wake; per-account switch), the route's answer, the scrape lists. No test sleeps.
- `tests/integration/test_end_lock_priority_firestore.py` (Firestore emulator, registered in
  `scripts/run-emulator-proofs.sh`): three accounts in one database with the same story. An open
  conversation, four late recordings, a background task that starts four outline calls (a stand-in model,
  one second a call), and an End pressed during the second call, delivered on the user lane with the
  queue's own backoff.
  - Three paired trials on the standalone branch gave a median 6.01 s from End to lease acquisition
    in the control and 1.51 s with priority (74.9% shorter). The median time to the committed
    conversation went from 7.08 s to 4.62 s (34.7% shorter). The background pass yielded after its
    second call. The End took one delivery with priority and three in the control.
  - All three pairs recorded 139 control and 147 priority Firestore reads through the next wake,
    45 writes and zero deletes per arm. Both arms paid for five outline calls.
  - Every stretch was put to the model exactly once in every account, and the account's next wake asked
    for nothing.
  - Documents: the rule's account ends with exactly the documents, lock document and stored outlines of
    the third account, a baseline account where the End was pressed just before the background task ran,
    so its pass planned the same recordings itself. Against the baseline account whose background pass
    finished first, the only differences are the ended conversation's title and outline (the prompt
    context described above) and write counters.
- Pipeline lab: `scenario compare --arms scenario/fixtures/arms/end_lock_priority.json` with and without this rule for the same user-lane scenarios. The lab delivers tasks one at a time, so no pass meets a held lock there: the comparison
  shows the rule changes nothing when there is no contention.

## Cost

Per End that finds the lock held (about one in six user-lane deliveries on the sampled day): at most 16
lock-document reads, 16 Redis transactions of two commands each, and one waiter removal, against which it saves the task deliveries the queue would
have retried. Per background pass of an admitted account: one Redis `EXISTS` per outline model call, no
Firestore operation. Per pass that steps aside: the reads of the load it throws away and one next-minute
wake. An occupied mark costs one Redis transaction of two additional commands before yielding.
A new allowance starts when the previous 60-second key expires. Frequent attempts can exhaust the four
yields, and the fifth pass then runs through its outline calls. The allowance alone does not guarantee a
wall-clock bound for a background task delivered only once per window. Successful End passes plan the
same account backlog. In the controlled four-stretch fixture, each prompt was paid once in both arms. Monthly spend depends on how many admitted deliveries actually encounter a held lock and how much
the interrupted pass already read. The emulator does not establish a fleet-wide dollar estimate.

## Rollback

Deactivate the rule. The next End task answers busy at once and background passes stop reading the key; a
key already set lapses in two seconds. A pass in flight finishes as it began.

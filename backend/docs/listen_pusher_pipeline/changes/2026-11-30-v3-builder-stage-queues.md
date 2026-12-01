# v3 builder: stages on their own queues (rollout switch `stage_queues`)

A builder task held its `conversations-v3` slot through everything it did for an owner: grouping, the outline
model call, then every owed summary with its derived effects, memory extraction included. On 2026-11-30 the
model vendor slowed down, every slot was held longer and the queue saturated for hours; a user's End waited
12 to 36 minutes for its title and summary behind automatic work. User Ends are under 1% of summaries.

The work is now three stages, each one function, and one hand-off decides after a stage whether the next one
runs in the same task or as a task of its own (`utils/conversations/v3/handoff.py`):

| Trigger | Grouping and title | Summary | Memory extraction |
|---|---|---|---|
| Automatic (text lands, silence closes the conversation) | `conversations-v3` | `conversations-v3-summary` | `conversations-v3-memory` |
| User End or Finish | `conversations-v3-user`: one task does both, for that conversation | same task | `conversations-v3-memory` |
| Late speech joins an automatic conversation that already has a summary | `conversations-v3` | rewrite on `conversations-v3-memory`, the lowest priority | `conversations-v3-memory` |

- **Grouping and title** is `service.reconcile` up to its commit, unchanged. After the commit it hands each owed
  summary off (`service.drain_processing`) instead of writing it. The queue is `handoff.summary_queue`: a
  background pass that finds a user-ended conversation owed sends its summary task to the user queue, and the
  rewrite of an automatic conversation's summary (`v3_rewrites` on the row) goes to `conversations-v3-memory`
  behind everything nobody waits for, so rewrites never delay first summaries. Rewrites were 2 to 3% of summary
  writes until late speech started joining its published card (#26769) and 20 to 26% in the hours after.
- **Summary** is `service.summarise`: one conversation under its `summary-<id>` lease, the loop body the grouping
  task ran before. Summary tasks reuse `POST /v1/conversations-v3/reconcile` with extra payload fields (`stage`,
  `cid`); a revision that predates this ignores them and runs a whole pass, which writes the same summary. A
  summary that cannot begin now (not due, source under repair) or whose conversation is held answers 503.
- **Memory** is `utils/conversations/v3/memory.py`. The summary pass leaves the step out
  (`defer_memory_extraction`) and its settle arms `v3_memory_pending` with the hash of the content it read, in the
  transaction that marks the summary done. The memory task (`POST /v1/conversations-v3/memory`, its own route, so
  a revision without it answers 404 and the queue retries) claims the marker, extracts and clears it. It skips a
  conversation whose summary is owed again, and a summary that settles while it runs re-arms the marker, so the
  last extraction reads the text of the last settled summary. It does not hold the summary lease: a rewrite never
  waits for an extraction. One extraction per owner at a time is a Redis lock (fail open).
- **User lane.** `triggers.enqueue` sends a wake that carries a user's End (`manual_end_id`,
  `native_manual_ready`) to `conversations-v3-user` with `lane: user`. That task groups the owner in the
  foreground and writes the summaries of user-ended conversations itself; a busy owner answers 503 and the queue
  retries after 2 s.

Queue names are the builder queue's name plus a suffix, so no deployment needs a new setting.

## The switch

`stage_queues` is a per-account Omi flag store rule (`config/reliability_experiments.py`), default off, read
only by the hand-off. Off, every stage runs in the grouping task as before: no new read, write or task. The task
handlers never read it and serve whatever a conversation owes, so an account can be switched either way with
work in flight. It exists for the rollout: the end state is every account on, then the switch and the inline
path are deleted.

An enqueue that fails runs the stage in the task that tried and is counted
(`omi_fallback_total{component="conversations_v3",from_mode="stage_queue",to_mode="inline"}`). The three queues
are declared with `enabled: false` in `deploy/ops/prod.yaml` and `staging.yaml`, so nothing creates them until
that line changes; until they exist an admitted account behaves as with the switch off.

A memory marker whose task is gone does not wait for the owner's next summary: the builder sweep offers a
task to every owed extraction past its due time (`memory.sweep`, `v3_memory_due_at`; the settle and every claim
move that time 15 minutes ahead). The query is one collection-group page of at most 500 rows a sweep, empty
while extractions finish in time; a row it returns costs one more read, one write and one task creation, and
its next visit is 15 minutes later, doubling up to 6 hours, and the tenth visit is the last. Runbook:
`docs/runbooks/conversations-v3.md`.

Metrics: `omi_conversations_v3_stage_handoffs_total{stage,mode}`,
`omi_conversations_v3_memory_extractions_total{outcome}` and `omi_conversations_v3_memory_sweeps_total{outcome}`.

## Cost

Measured in the pipeline lab on one automatic conversation, switch on against off: 2 more Firestore writes (the
memory claim and its finish) and 6 more reads per summarised conversation, the same model calls. A grouping pass
that writes no summary reads and writes nothing more than before.

## Evidence

Unit tests: `tests/unit/test_conversations_v3_stage_queues.py`, `tests/unit/test_pipeline_lab_stage_queues.py`.
Pipeline lab scenarios `stage_queues_*` (`testing/pipeline_lab/scenario/scenarios/`): automatic end, user End,
user End during a backlog, late text after the summary, the switch flipped with work in flight, missing queues,
failures, a lost memory task. `scenario compare --arms testing/pipeline_lab/scenario/fixtures/arms/stage_queues.json` runs any
scenario with the switch on against off and reports metric `stages` (conversations, title and summary digest,
memory runs). The lab's loopback queue gained slots, retries, filler load and missing queues for these
(`testing/pipeline_lab/README.md`, Scenarios).

## Not changed

Folder assignment, apps, action items, goals and the webhook stay in the summary task. The 64-slot cap of
`conversations-v3` is unchanged. A failed model call inside memory extraction is still absorbed by the
extraction (it returns without memories) and is not retried by this change.

# Request: a family and worker wiring for `action_item_effects`

To: `gp-00-captain` (routing), the owner of `cmd/workerd` and `cmd/apid`. From: `gp-16-actionitems`.

**What exists.** `internal/adapters/actionitemstore/effects.go` declares the kind
(`EffectsDeclaration`), its input (`EffectsMeta`: item ids, effect names, admission time,
optional completion marker; references only) and the admission protocol (enqueue `Initializing`
→ fenced write → `Activate`, or `CancelInitialization` when this request recorded the job and
changed nothing). Tested with `queuetest`.

**What is missing.**

1. A family directory (suggested `internal/actioneffects`) with the handler, its ports and
   adapters: vector index, FCM data messages, task-integration sync, proactivity purge, follow-up
   outcome, dream dirty mark, the sharer push. `WIRING.md` beside this file specifies the handler.
2. `cmd/workerd` declaring the kind and running the handler.
3. `cmd/apid` opening the queue with `actionitemstore.EffectsDeclaration()` and setting
   `builder.Queue`. Until then `mountActionitems` refuses to mount when serving
   (`cmd/apid/mount_actionitems.go`) and mounts for the print modes.

**The one rule the worker must keep** (DESIGN, "Durable effects"): a job claimed while still
`Initializing` is not settled before `admitted_at + 300 s` (`actionitemstore.EffectsSettleAfter`).

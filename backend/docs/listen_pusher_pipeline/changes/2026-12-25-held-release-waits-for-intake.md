# 2026-12-25: a held-audio release waits while intake refuses held files

- With `BATCH_PIPELINE_PYTHON_INTAKE_REFUSE` on, intake refuses held audio for an owner who is not on Go. The release
  worker treated that like a problem with one hold. It passed over every hold and spent the shared recovery budgets on
  each, then ended the owner's choice with the audio still held.
- The release now waits: [release gate](../../stt-cap-dispatch.md). It asks whether intake is closed before it reserves
  a hold, so a wait spends nothing. A refusal it did not foresee gives every hour back, including normal-priority hours.
- A refusal that concerns one hold (missing conversation, a conversation the backfill route does not take, an earlier
  Python job) has its own code, and the release passes that hold over.
- While it waits the owner's state is `waiting_choice`: apps list the recordings and offer Process, and a tap asks again.
- A failed worker visit or a lost reply no longer ends a release that is waiting for intake.
- A finite plan's release still ends with its month, waiting or not.
- No flag. `omi_held_content_backlog_release_total{decision="intake_waiting"}` counts each closed answer. Waiting items
  leave `omi_held_content_paid_oldest_age_seconds` and have `omi_held_content_intake_waiting_oldest_age_seconds`.
- A release that already ended stays ended. This does not restart it.

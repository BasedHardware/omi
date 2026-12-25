# 2026-12-25: a held-audio release waits while intake refuses held files

- With `BATCH_PIPELINE_PYTHON_INTAKE_REFUSE` on, intake refuses held audio for an owner who is not on Go. The release
  worker treated that like a problem with one hold. It passed over every hold and spent the shared recovery budgets on
  each, then ended the owner's choice with the audio still held.
- The release now waits and retries the same hold: [release gate](../../stt-cap-dispatch.md). Its hours are given back,
  including normal-priority hours, which a passed-over hold used to lose.
- While it waits the choice stays `processing`, so apps show it as running instead of offering the Process button.
- A failed worker visit no longer ends a release that is waiting for intake.
- No flag. `omi_held_content_backlog_release_total{decision="intake_waiting"}` counts each refusal.
- A release that already ended stays ended. This does not restart it.

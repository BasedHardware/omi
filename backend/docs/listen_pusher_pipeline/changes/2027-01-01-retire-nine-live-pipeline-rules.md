# Nine pipeline rules that served every account become the only behaviour

Each rule below was at 100% with no denied account. Its live path is now unconditional and its off path
and flag key are gone. The flag store rules stay until no running build reads them.

| Retired rule | Behaviour now permanent |
| --- | --- |
| `batch_frame_outcomes` | A completed upload that carried capture-evidence claims reports `frame_outcomes_v1`; other uploads carry none. |
| `recovery_fresh_dispatch` | Recovery claims fresh units while its window setting is 60 s to 6 h. Unset, `0`, `off`, malformed and out-of-range values keep it off. |
| `speech_first_lid` | Language is proved, and a near-silent unit is closed, by the strict speech measure. |
| `declared_unsupported_language_route` | A declared language the GPU model does not support goes to the vendor route. |
| `end_lock_priority` | A user's End takes the conversation builder lock first. |
| `pending_audio_card` | iOS and Android Home shows a card for audio that is waiting. The platform test stays, in Python and Go. |
| `lean_builder_pass` | A live builder pass reuses the lease row and sends fewer database requests. |
| `commit_wake` | A batch commit wakes the serving backend. The head-wait timer, the gone-head skip and the in-process retry of a failed closing attempt always run. |
| `batch_scan_pace` | The sweep's old-stock read runs at most once per 900 s per process, the interval the live rule carried (the code's own default was 300 s). The follow-up discovery read does too while `BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS` is unset; a set value wins, and `0` reads every pass. The newest-commits read still runs on every pass. |

Every path still does nothing for an empty owner.

Rollback: revert and redeploy the serving and worker images. The flag store rules cannot bring the old paths back.

Metrics: the commit-to-text and ready-to-text histograms lose the `cohort` label, and the End-lock wait
metric loses the outcome `busy`, which only the off path produced. A failed waiting-audio read now counts as
`omi_fallback_total{from_mode="waiting_audio_card"}`; before this it was `pending_audio_card`.
`omi_batch_projection_stock_passes_total{outcome="read"}` now counts every stock read.

The old-stock pace has no switch any more, and it also holds where no flag store is reachable (a local stack), which used to read on every pass.

Contract: [Head wait: retry timer and gone-head skip](../batch-pipeline.md#head-wait-retry-timer-and-gone-head-skip).

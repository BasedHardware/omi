# Eight pipeline rules that served every account become the only behaviour

Each rule below was at 100% with no denied account. Its live path is now unconditional and its off path
and flag key are gone. The flag store rules stay until no running build reads them.

| Retired rule | Behaviour now permanent |
| --- | --- |
| `batch_frame_outcomes` | Frame outcomes are recorded for every batch unit. |
| `recovery_fresh_dispatch` | Recovery claims fresh units whenever its window setting is above zero; an explicit zero still turns it off. |
| `speech_first_lid` | Language is proved, and a near-silent unit is closed, by the strict speech measure. |
| `declared_unsupported_language_route` | A declared language the GPU model does not support goes to the vendor route. |
| `end_lock_priority` | A user's End takes the conversation builder lock first. |
| `pending_audio_card` | iOS and Android Home shows a card for audio that is waiting. The platform test stays, in Python and Go. |
| `lean_builder_pass` | A live builder pass reuses the lease row and sends fewer database requests. |
| `commit_wake` | A batch commit wakes the serving backend. The head-wait timer, the gone-head skip and the in-process retry of a failed closing attempt always run. |

Every path still does nothing for an empty owner.

Metrics: the commit-to-text and ready-to-text histograms lose the `cohort` label, and the End-lock wait
metric loses the outcome `busy`, which only the off path produced. The fallback label of a failed
waiting-audio read is now `waiting_audio_card`.

Contract: [Head wait: retry timer and gone-head skip](../batch-pipeline.md#head-wait-retry-timer-and-gone-head-skip).
`batch_scan_pace` keeps its rule.

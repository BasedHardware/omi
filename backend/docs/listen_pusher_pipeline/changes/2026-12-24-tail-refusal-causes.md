# Count why retained audio ends before Finish

SCA-10615. Some closed recordings stay `record_pending` because their retained
audio stops before `finished_at`
([tail check](../../../utils/batch_pipeline/record_barrier.py)).
`omi_batch_record_tail_refusals_total` splits those refusals. Admission, retry
timing and stored rows are unchanged.

| Label | Values |
| --- | --- |
| `source` | `omi`, `limitless`, `phone`, `desktop`, `unknown` |
| `close_reason` | The client's `finalization_reason`; else `native_stop`; else `producer_active`, `producer_disconnected`, `producer_ended`; else `unknown` |
| `shortfall` | `<10s`, `10s_60s`, `1m_10m`, `>10m`, `unknown` |
| `finish_clock` | `committed_audio`, `past_committed_audio`, `no_committed_end` |

## Reading `finish_clock`

- `committed_audio`: the server stored live audio up to Finish, but admission
  cannot find it. Treat as lost or unlisted audio.
- `past_committed_audio`: Finish is later than the last live window the server
  stored. Another writer moved it. Phone uploads joined to an open recording do
  this in Python (`utils/sync/assignment.py`) and Go
  (`backend-go/internal/adapters/batchconv/session.go`).
- `no_committed_end`: a streaming capture. Finish is the time of the last
  transcript or photo write, not an audio position.

The counter counts attempts. A row older than an hour retries every 15 minutes,
so one stuck recording adds about 24 per 6 hours. Go listen does not store the
client's reason, so its recordings show the producer phase. An attempt refused
without decoding takes the end from the object listing, or `unknown` when an
object has no span.

```
sum by (source, close_reason, shortfall, finish_clock) (increase(omi_batch_record_tail_refusals_total[6h]))
```

`RECORD_BARRIER_CAUSE_METRICS=false` stops this counter and the two barrier
cause counters.

# Parakeet scheduling

## What is measured

`parakeet_request_duration_seconds` is HTTP handler duration after multipart
parsing, not GPU service time. V1 includes upload read/write, queue, ASR and
conversion; v2 also includes speaker post-processing. A long backfill request
can therefore inflate the fleet p99 despite low GPU utilization. Scrapes rename
the application endpoint label to `exported_endpoint`; `endpoint` is the scrape
port. Keep this histogram and the delivery/refusal alarms.

`parakeet_service_seconds_per_audio_second{lane}` observes GPU worker batch wall
time / total audio duration, excluding admission queue, upload and v2 speaker
post-processing. Worker-side file decode and result serialization are included.
It is a per-batch service-efficiency distribution, not an end-to-end delivery
histogram or an audio-weighted fleet RTF. Compare at fixed duration/batch shapes.

Queue gauges refresh every 100ms on the service event loop, without requiring
`/batch/metrics` traffic. `parakeet_batch_lane_oldest_pending_seconds{lane}` is
the oldest *locally queued GPU quantum*, excluding running work. Zero means no
local wait; it does not mean an upstream Cloud Tasks queue is empty. Missing
telemetry must remain missing, never `or vector(0)`. Demand HPA uses the existing
active-requests target 2 plus pod queue ages (live .75s, backfill 30s), removing
raw GPU/p99 *scaling inputs*. Requests include admitted HTTP uploads, queued
work, v2 speaker work and open WS streams; they are not GPU occupancy. Existing
window pressure admission and `PARAKEET_WINDOW_MAX_SESSIONS` are unchanged.

## Dispatch

The GPU service uses whole-file backfill and the existing live-window lane.
After four live batches an aged backfill can take a turn. The legacy live-stream
marker stays on the backfill lane. The CUDA decoder follows `PARAKEET_CUDA_GRAPHS`
at model load. The packing and timestamp decoder experiments are retired.

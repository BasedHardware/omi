# Keep idle transport traffic out of held audio

The [desktop idle heartbeat](../live-listen.md#desktop-idle-heartbeat) changes only
the timer's send. A legacy 320-byte heartbeat is valid PCM. The capture clock
reanchors after the idle gap and the 100 ms join tolerance keeps the resulting
10 ms clip separate. Each discontinuity consumes a slot. A byte match, Opus size
or arrival pattern cannot establish intent. Keep the original path for all binary data.

## Synthetic check

`tests/unit/test_listen_idle_heartbeat.py` feeds two six-second PCM runs through
Listen with denied dispatch and nine idle ticks at 45 through 165 s. The test
uses real encoding and slot consumption with storage and archive IO replaced.
On FFmpeg 6.1.1 each legacy tick produced one 183-byte Opus fragment.

| Idle wire | Slots | Median group | Slots per held audio hour | Slots per input audio hour |
| --- | ---: | ---: | ---: | ---: |
| Binary | 11 | 10 ms | 3,275.43 | 3,300 |
| Text | 2 | 6 s | 600 | 600 |

Held duration includes legacy padding. Both inputs contain 12 seconds of real
PCM. Genuine gaps and short captures still consume separate slots.

## Release check

Keep the explicit production `false` pending pre-live approval through Release.
The code default enables the negotiated capability, so rollback must set
`LISTEN_IDLE_HEARTBEAT_ENABLED=false` in the Listen chart and runtime overlay.
Regenerate the manifest with `python3 backend/deploy/compose_runtime_env.py`.
Stage Listen and the compatible Electron build, establish a control baseline,
then enable on a Listen canary. Old builds keep sending PCM. Check an idle period over
90 s followed by real capture on both direct and LEP1 sockets. Confirm rising
`omi_listen_idle_heartbeats_total`, normal close, and complete replay and archive
receipts after resuming. The Go direct batch path excludes desktop sources.
Python batch-only sockets bypass the live hold writer and keep the old protocol.
Use the live cohort, including cap-paused sessions, for the comparison.

Compare equal 24-hour windows of new connections on the same build and similar
capture mix. Use `heartbeat="control"` (offer, switch off) versus `text` (grant).
`legacy` identifies eligible sockets without v1 and `other` covers remaining traffic.
A grant records eligibility even if no idle tick occurs. Verify both cohorts have
traffic and held seconds. For the approximate median in seconds use

```promql
histogram_quantile(0.5, sum by (heartbeat, le) (increase(omi_held_content_live_slot_seconds_bucket[24h])))
```

For consumed slots per held audio hour use

```promql
3600 * sum by (heartbeat) (increase(omi_held_content_live_slot_seconds_count[24h]))
/ sum by (heartbeat) (increase(omi_held_content_live_slot_seconds_sum[24h]))
```

The writer counts a group once at retirement after durable fragment receipts,
including deferred composition. Standalone and journal receipts count once.
In-flight groups and process death before retirement can cause undercounting.
Unused block reservations and refunds are outside these measurements.

Expect a higher median, a smaller share at or below 10 ms and fewer slots/hour.
A monthly reset alone can lower refusals. If controls arrive without improvement,
check adoption and other sources before expanding. Stop on lost capture, receipt
mismatches, excess idle closes or worse transcript outcomes. Compare
`omi_held_content_capture_total`, quota refusals and no-dispatch/no-transcript
outcomes alongside these ratios. Disable the switch on Listen and drain existing
connections normally. If needed restore the preceding image or desktop build.
No ledger edits or replay changes are required.

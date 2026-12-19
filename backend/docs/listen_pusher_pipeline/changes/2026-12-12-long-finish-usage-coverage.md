## Integration long Finish metrics

Integration registers the Finish counters and scrape marker before starting its metrics
exporter. The marker carries the application's `K_REVISION` as `app_revision`. The
GMP profile also retains Cloud Run revision metadata and the target's `instance` identity.
For each canary or promotion, compare the observed marker revisions with Cloud Run's
positive traffic allocations. Use the Cloud Run request-count series to check which
revisions actually served traffic during the readback window. A revision with no live
instances can have no current scrape.

Check successful target scrapes missing the application marker, before aggregating away
target identity. Check stale or failed scrapes separately with `up == 0`. A target
absent from both series requires checking the Cloud Run revision and instance readbacks.

```promql
(up{cluster="__run__",namespace="backend-integration",job="omi-cloud-run-application-metrics"} == 1)
unless on (project_id, location, cluster, namespace, job, instance)
(omi_conversations_v3_fast_finish_scrape_ready{cluster="__run__",namespace="backend-integration"} == 1)
```

```promql
count by (app_revision) (
  (omi_conversations_v3_fast_finish_scrape_ready{cluster="__run__",namespace="backend-integration"} == 1)
  and on (project_id, location, cluster, namespace, job, instance)
  (up{cluster="__run__",namespace="backend-integration",job="omi-cloud-run-application-metrics"} == 1)
)
```

Measure provider audio over the fresh +2 h and +24 h windows. Change `[2h]` to
`[24h]` for the latter and evaluate at the respective end of each window.

```promql
sum by (provider, attempt, billing) (
  increase(omi_conversations_v3_fast_finish_provider_audio_seconds_total{
    cluster="__run__",namespace="backend-integration"
  }[2h])
)
```

- `initial` and `retry` are dispatches to the current route. `fallback` takes
  precedence when the dispatch changes routes, including a fallback on the chunk retry.
  `probe` covers the separately charged Modulate language probe.
- Modulate `billable` measures input audio on successful HTTP responses, including a
  response whose payload subsequently fails parsing. Transport errors and 5xx contribute
  `unknown` audio. Explicit refusals contribute no billable seconds.
- Soniox `billable` means the job was observed completed. Use its reported duration
  when present and the submitted WAV duration otherwise. A later transcript fetch failure
  does not undo completion. Explicit failed jobs and rejected submissions contribute no
  billable seconds. A possibly submitted job whose terminal result could not be determined
  contributes `unknown` audio.
- Parakeet successful processing is tagged `self_hosted`, including its v2-to-v1
  endpoint fallback. It is excluded from third-party billable totals.

For vendor spend, reconcile `billable` and `unknown` against vendor usage before
applying contract prices, any minimums, or rounding. These counters describe the
Integration chunked long Finish path. The canonical batch pipeline has separate usage telemetry.

[Cloud Run scrape identity](https://docs.cloud.google.com/run/docs/monitoring-managed-prometheus-sidecar) ·
[Modulate rates and minimums](https://www.modulate.ai/api-pricing) ·
[Soniox usage logs](https://docs.soniox.com/guides/usage-logs) ·
[Soniox job duration](https://docs.soniox.com/api-reference/stt/transcriptions/get_transcription)

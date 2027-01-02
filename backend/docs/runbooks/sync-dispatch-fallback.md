# Sync v2 dispatch acknowledgement uncertainty

Grafana rule `bfobs1syncenq01` warns when more than 20% of session admission
requests have an uncertain acknowledgement over a rolling 10 minutes for
10 minutes. It retains the Omi - Services Alerting (Telegram) receiver and
agent tier. See panel 3 on `omi-resilience-fallbacks`.

The legacy Cloud Tasks transcription dispatcher was removed. Its
`event=sync_dispatch` log is no longer a detection signal. The replacement
measures each request from `utils/batch_pipeline/go_session.py::_submit` to
workerd, including individual parts of split uploads. Polls and uploads that
never reach this transport are outside the denominator.

- `acknowledged` means a matching accepted, cached or permitted staged receipt.
- `refused` covers explicit rejection and known pre-send failures.
- `enqueue_uncertain` means the request may have committed, but the caller
  lacks a valid receipt. This includes a lost reply or mismatched receipt.

The transport has no client build, so all three modes use `app_build="unknown"`.
Each starts at zero. The backend-sync Cloud Run collector keeps `omi_sync_.*`
on a 120-second interval. The rule and panel query `gmp-cloud-run` directly.

## Verify deployment and diagnose NoData

After Release rolls out backend-sync, allow multiple scrapes. In Grafana
Explore on `gmp-cloud-run`, check aggregate activity by mode.

```promql
sum by (mode) (increase(omi_sync_dispatch_attempts_total{project_id="based-hardware",cluster="__run__",job="omi-cloud-run-application-metrics",namespace="backend-sync"}[10m]))
```

Verify positive total traffic and a present `enqueue_uncertain` child, which
can legitimately be zero. Compare panel 3 and rule query A at the same UTC
timestamp. Record the revision, provisioning receipt, aggregate result and
rule evaluation. A missing numerator, insufficient samples or zero total
rate yields NoData. Check revision traffic and collector health before
interpreting a gap. Query errors use KeepLast to preserve the previous alert
state, including a firing alert. Check the datasource health alerts for outages.

For an elevated share, check workerd availability, latency and aggregate
`go_session_admission` rejection reasons. A timeout does not establish that
the upload failed. Preserve ownership and staged audio while the normal
receipt and retry paths resolve it. Do not force a second dispatch.

Release can revert the instrumentation and Grafana changes together. No
job state or migration changes are required. Owner is the backend-sync team.

# SCA-2116 Grafana page alarms

The production dispatch owns these five existing alert rules.

- `omi-batch-unit-unpublished-2h`
- `omi-record-pending-dwell`
- `omi-enrichment-fresh-dwell`
- `omi-pipeline-projection-drain-stall`
- `omi-pipeline-held-row-age`

## Apply

Release first confirms SHIP and green required checks on the exact implementation
and [alarm source](https://github.com/BasedHardware/omi/pull/25284) heads. Land
the operator path first. Its files are outside the Grafana push triggers.
Refresh the baseline with the authenticated Viewer credential through
`GET /api/v1/provisioning/alert-rules` and arrange a window without other
Grafana rule writers or UI edits. Merge the alarm source and dispatch within the
same release sequence because merged source changes the pusher route check.

On `main`, dispatch **Provision Grafana dashboards** with
`environment=prod`, `alert_scope=sca-2116-page-alarms`,
`alert_operation=apply`, and `scope=full`. The alert-only selection skips
dashboard and bulk alert provisioning. The job uses the existing protected
production Environment and alert-writer lock. It requires the merged five
definitions to match the digest of the reviewed alarm source.

The job verifies the production organization, receiver and read-only datasource
canaries. It captures five raw Grafana rule definitions and provenance, the
approved definitions, and fingerprints for the live non-target rules. The
artifact `sca-2116-page-alarms-<run_id>` must upload successfully before the
first PUT. Preserve it with the release evidence before the 15-day expiry.
The job checks the live rule definitions before each PUT and at the end. The
legacy API lacks conditional writes, so serialization with external rule
editors depends on the release window. If a PUT fails or its response is lost,
check the resulting live state and use the scoped restore. Each new apply uses
a fresh dispatch and backup.

Release reads back all five rules through the Viewer credential, comparing
against the reviewed source and the non-target fingerprints against the
pre-apply baseline. In SCA-2116, record the reviewed head, merged SHA, run
URL, backup artifact, UTC apply and readback times, verification method, and
non-target change count, which must be zero. Include a row per target with
existence, pause false, repeat 24h (Grafana may report `1d`), and threshold
comparison. Record the handset drill separately.

## Restore after a full or partial apply

Dispatch the same workflow on `main` with the same environment and scopes,
`alert_operation=restore`, and the original apply's `source_run_id` and
full `source_sha`. Restore accepts the artifact from that completed main
dispatch even if the apply job failed. The job compares each rule against its
preimage and expected applied definition. It stops before writing if a rule
matches neither. It skips rules that already match their preimage and PUTs
only the affected UIDs using the captured definition and provenance. It then
verifies all five preimages and zero changes to non-target rules against the
pre-restore baseline. Record the restore run and authenticated readback on the
issue.

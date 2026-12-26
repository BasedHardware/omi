# Paid backlog release and fresh uploads

The release mark described here was replaced on 2026-12-25: [every released piece is marked](2026-12-25-named-account-release.md).
The paid-plan check stands.

[Historical batch projection](../sync-and-recovery.md#historical-batch-projection) uses the
owner's first metered commit time as the cutoff. Only earlier enqueues can receive the release
mark. Trusted captures must exceed the historical age. Untrusted captures require an explicit
`fresh_capture=False` at admission. Missing or null stamps preserve ordinary summary eligibility.
Marked speech stays out of live fair-use windows and still counts toward
monthly usage. The gate refuses a held piece that would not be marked for its age or clock
(`omi_batch_pipeline_backlog_refused_total{reason="recent"}`), so a recent one waits until it passes the
historical age. Ordinary uploads committed behind a released head keep their usual summary.

Both metered and legacy unmetered provider releases require a paid owner. With the meter
disabled, ordered merge holds unpaid provider backlog even when the legacy switch is on.
Fresh provider uploads can still pass the held head.

Merge reads the stored subscription and promotion together. It caches the decision per process
for up to five minutes. Free, trial, unknown and failed lookups stay held. The worker uses the
plan catalog without importing CPU intake. Before activation, verify transcript-only processing on every
committer.

The provider merge proof covers fresh uploads during a drain on all three stores.
`test_batch_backlog_release.py` covers eligibility, cache expiry and the cutoff.

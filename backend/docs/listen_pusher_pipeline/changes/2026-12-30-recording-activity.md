# Recording status in Activity and Home

[Recording reads and owner retry](../conversation-lifecycle.md#recording-reads-and-owner-retry)
are disabled in deployment configuration. [PR #31531](https://github.com/BasedHardware/omi/pull/31531)
keeps the pipeline ledger, its routes, monitoring, indexes and retention policy in place
through the 1%, 25% and 100% cohorts. Retirement is separate work after 24 hours at 100%.

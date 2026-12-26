# Measure Go summary timeliness from the original eligible close

SCA-9476 enables [cohort measurement](../observability.md#go-batch-first-summary-cohorts) by default for intake.
An older close can deliver inside a window while a newer close delivers later.
The SQL readback keeps both in their original intervals, including pending work.
Release must verify manual migration 015 before installing this build and verify
the serving Python receiver before installing enabled workerd. Set
`intake.summaryCohort=false` to disable measurement. Python still owns durable
summary execution and settlement.

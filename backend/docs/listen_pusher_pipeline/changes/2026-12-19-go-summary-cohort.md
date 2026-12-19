# Measure Go summary timeliness from the original eligible close

SCA-9476 adds [opt-in cohort measurement](../observability.md#go-batch-first-summary-cohorts).
An older close can deliver inside a window while a newer close delivers later.
The SQL readback keeps both in their original intervals, including pending work.
Release must apply manual sessionstore migration 015 before installing this build.
The measurement defaults off. Python still owns durable summary execution and settlement.

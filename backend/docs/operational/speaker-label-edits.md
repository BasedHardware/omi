# Speaker label edits

Use the backend GMP counter `omi_speaker_label_edits_total` for seven complete days after
all serving revisions carry it. Verify series availability in both cohorts. Missing series
are unavailable. Sparse counters can miss the first increment before a scrape, and an
interrupted worker can lose a committed observation. Treat this as a best-effort signal.

```promql
sum by (go_cohort, client, previous, replacement, prior_source) (
  increase(omi_speaker_label_edits_total[7d])
)
```

Count one explicit request with at least one committed change, including a partial recording
edit. Replays that leave the identity unchanged produce no observation. A change from one
named person to another counts. Several changes in one request count once. Owner removals
take precedence, then differing categories collapse to mixed. A later reversal is a new edit.

The client comes from first-party headers or recognized user agents. The web proxy forwards
the platform, and only the backend counts. Unrecognized clients and known scripts are excluded.
Headers cannot prove a human acted. Automatic resolution and learning do not open an edit scope.
Cohort is the speaker flag at edit time, not proof of the path that originally named a line.
Carried, mixed and unknown sources must stay separate from confirmed automatic assignments.

Report owner-to-named and owner-to-unknown separately by prior source. Divide automatic owner
removals by all counted edits in the same cohort to describe the mix of **edits** only.
An error rate per exposed owner assignment requires a matched exposure denominator. Do not
divide requests by global segment counts or treat unedited predictions as correct.

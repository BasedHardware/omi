Home and read-only recording interval checks can reuse a signed absence or a strictly disjoint set of cut windows after a Firestore privacy token check. Overlapping and touching windows, incomplete probes, and builder commit fences still read live data. The memo holds no recording or conversation identifiers, claims, or transcript content.

Both Firestore read levers default to zero. Keep them off until every writer rotates the authority token on cut changes. Enable `disclosure_memo_shadow` first and require 24 hours of comparisons with coverage and zero mismatches. Then disable shadow and ramp `disclosure_memo` through 10%, 50%, and 100%. Shadow takes precedence. Set both to zero to roll back.

Each serving lookup reads the authority document afresh. The reader refuses the memo if either cut field is absent from the writer fence. When time or document headroom is tight, the reader skips the serving lookup. Shadow checks run after live probes with a separate read allowance. Their authenticated schema prevents a sample taken across a concurrent write from authorizing a later serving decision.

## Experiment and readout

The Margin team owns both cohorts. The hypothesis is that the token read costs less than the cut and marker reads it avoids across the actual mix of accounts. The control uses live Firestore. Assign treatment by the stable owner hash in `FIRESTORE_READ_LEVERS`. Measure billed reads per disclosure pass, including authority reads and overflow scans, alongside Home first-page latency and error rates.

In shadow, check both probes in `omi_disclosure_memo_shadow_total` for matches, false clean decisions, other mismatches and unavailable comparisons. Require samples for both clean and disjoint outcomes in `omi_disclosure_memo_total`. Missing coverage cannot establish parity. During the serving comparison, keep the remaining owners on live reads and compare comparable page and pass sizes. Stop for any disclosure mismatch, a latency or error regression, or no net read reduction. Verify the full cohort against the prior live baseline for a day. Revert both percentages to zero by 2027-01-08 UTC unless the experiment is reviewed and promoted.

# Go finalization comparator telemetry

SCA-3551 adds Python engine and population labels to the existing
closed-to-summary histogram and finalization dead-letter counter. Each event
still contributes once to its metric. Dashboard queries that aggregate the
existing metric and bucket names include both populations. The rollout guard
can select the ordinary sync population. Serving processes export empty
comparator series and the bounded admission label pairs at startup. Python
admissions are counted after creation of an eligible sync conversation, or
after Python settles a hold that was still a Go candidate. An eligible
creation offered to Go that stays on Python uses the `pin_declined` reason.

The `backend` and `backend-sync` Cloud Run scrape profiles keep these series
and attach the receiving revision. The cohort CLI targets the shared
`omi-uc1` data plane.

After the Python revisions receive traffic, confirm recent raw samples in
GMP for the exact receiving revisions of both services. Confirm where the
Go and Python admission series increment and bind both to their Python intake
revision. Bind workload selectors separately. Match all billed Firestore
callers for each engine against the guard's reviewed caller map.

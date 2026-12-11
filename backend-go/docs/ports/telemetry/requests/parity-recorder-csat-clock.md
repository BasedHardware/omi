In the Python recorder, give `database.csat` a case-local clock for the rating's integer
`created_at` field. Read the instant from `given.clock` and leave the process wall and
monotonic clocks available to the runner and its services. Verify by re-recording
the CSAT success cases twice and comparing their bytes.

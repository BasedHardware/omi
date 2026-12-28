# Expiry evidence for percentage uploads

The [admission contract](../../../utils/ADMISSION_CONTRACT.md) allows a verified
pendant conversation to establish expiry when ring sync stamped pairing late or
never ran. Release fills a separate user timestamp with the bounded admin sweep.
The 1% upload gate reads that projection and falls through to monthly admission
when expiry remains uncertain. No flag, pairing stamp or client field changes.
See `test_backfilled_percentage_admission` for the seven-day boundary and read budget.

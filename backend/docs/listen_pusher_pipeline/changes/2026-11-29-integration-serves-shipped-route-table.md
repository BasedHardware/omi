# Integration serves the shipped batch vendor route table

Production Integration now renders `BATCH_VENDOR_ROUTE_TABLE` from
`vendor_route_table.prod.json` (`soniox-unsupported-1127`), the same table
backend-sync admits with. The `en-overflow-1116` pin from 2026-11-28 is removed. Its table file stays as
the restore source named by the Soniox page's remediation.

Vendor attempts run on Integration, so its table sets the failover list and the
caps. Admission and execution now agree: unsupported-language units start on
Soniox with Modulate as failover, and Soniox has no daily cap. Spend is watched
by the `omi-batch-soniox-daily-hours` page (over 1,500 audio-h per 24 h)
instead (David, 2026-11-27).

Rollback: restore the 2026-11-28 pin (revert this change); the next deploy
renders `en-overflow-1116` again. Units already admitted keep their route.

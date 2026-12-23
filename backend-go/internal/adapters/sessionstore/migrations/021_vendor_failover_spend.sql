-- Dollars of second vendor sends on one UTC day, shared by every worker.
ALTER TABLE queue_settings ADD COLUMN vendor_failover_day date;
ALTER TABLE queue_settings ADD COLUMN vendor_failover_usd double precision;

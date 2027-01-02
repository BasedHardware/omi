# 2026-12-25: a partial page whose receipt expired is not staged again

- A partial recording is admitted page by page. Each page has a `sync_content_ledger` receipt, which expires
  `LEDGER_RETENTION_DAYS` (45) after it settles as `partial` or `completed`. The units it admitted stay longer.
- Without the receipt the drain took the page for a new one: it staged a manifest for every unit, then admission refused the
  existing units (`segment ID reused with different immutable work`), and the row came back after 60 seconds.
- While a page waits, `drain_partial` renews a receipt that has under 14 days left (`renew_page_receipt`). Delivery of the
  units needs it, and it no longer expires before the page settles. A `completed` receipt keeps its date.
- For a receipt that is already gone, `drain_partial` looks for a unit of the page before it stages anything. If one exists, it
  stages nothing, counts `omi_record_audio_partial_reruns_total{outcome="receipt_expired"}` and the row is due again after
  24 hours.
- Unit identities derive from the page content, so an existing unit proves that this exact page was admitted. A first admission
  has no units and is unchanged. The page is not marked complete, and no unit is transcribed again.

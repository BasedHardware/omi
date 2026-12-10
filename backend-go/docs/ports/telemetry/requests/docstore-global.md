# Request: a docstore transaction for documents that belong to no tenant

To: `gp-00-captain`. From: `gp-14-telemetry`.

## What

Six operations of the telemetry unit write documents that have no owner uid. `docstore` has
`Fenced` and `FencedRead`, which need an owner, and (on the integration branch today)
`Reader.Lookup` and `Store.ScanCollection` for global reads. It has no way to write a
global document, so the six adapter methods return `telemetrystore.ErrNeedsGlobalWrites`
and their routes answer `503` with a declared reason. The decisions are already pure rules
with tests; only the transaction is missing.

| Route | Adapter method | Transaction it needs | Rule that decides |
| --- | --- | --- | --- |
| 4 `POST /v1/telemetry/client/ops/seal-day` | `Store.SealDay` | get `client_telemetry_days/{day}`; set it with `rollup_sealed`, `sealed_at` | `rules.SealCheck`, `rules.Seal` |
| 5 `POST /v1/telemetry/client/ops/purge-expired` | `Store.PurgeExpired` | scan `client_telemetry_dedup` and `client_telemetry_observations` where `expires_at <= now` (limit 300 each); delete each row whose expiry the rule confirms | `rules.Expired` |
| 6 `POST /v1/telemetry/client/ops/enroll-channel` | `Store.Enroll` | set `client_telemetry_channel_roster/{owner}` | `rules.EnrollRequest` |
| 20 `POST /v1/announcements` | `Store.Create` | create `announcements/{id}` (fails if it exists) | handler |
| 21 `PUT /v1/announcements/{id}` | `Store.Update` | get, update named fields, return the result, in one transaction | `rules.AnnouncementUpdate.Fields` |
| 22 `DELETE /v1/announcements/{id}` | `Store.Delete` | get; update `active=false` or delete | handler |

## What I am asking for

One method, in whatever shape fits `docstore`:

```go
// Global runs fn in one transaction on documents that belong to no tenant. It refuses any
// ref under users/ or account_deletions/ before any RPC.
func (s *Store) Global(ctx context.Context, fn func(*Tx) error) error
```

with the existing `Tx` (`Get`, `Set`, `Create`, `Update`, `Delete`). The purge also needs
the scan it already has (`ScanCollection` with an inequality filter on `expires_at`).

## Why it is safe to add

None of these collections holds tenant data keyed by uid in the path. The roster and the
telemetry aggregates do carry owner ids as values; that is Python's stored shape and is
called out in the unit's DESIGN note (Reads, Writes). The refusal of `users/` and
`account_deletions/` paths keeps the fence the only way to write tenant documents.

## Until then

The six routes answer `503` (`telemetry_unavailable`, `announcement_unavailable`), which
`TestWritesWithNoTenantAreRefusedUntilTheStoreHasThem` and
`TestUnitServesFromTheRealStore` assert. Their parity cases are written and will fail
against Go until this lands; that is the intended signal, not a departure.

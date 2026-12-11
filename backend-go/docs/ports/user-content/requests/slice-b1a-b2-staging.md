# Slice B1a and B2 staging handoff

The eight routes in [Slice B design rev 2](../DESIGN-SLICE-B.md) build on
`9e859771a163e0c6d9df2fb64e119c412cf26c46`. The production and parity mounts still
use Slice A. The 40 unrecorded inputs live in
`backend-go/internal/api/usercontent/testdata/slice-b/`. Each draft has `then: null`
and is parsed by `TestSliceBDraftFixturesParse`. The pinned base has 16 Slice A
inputs and no recorded `MANIFEST.json`, so the parity runner stops before replay.

## Staging wiring

Construct the existing dependencies with `base := usercontentstore.New(docs, redis, clock, nil)`.
Then construct `staged := usercontentstore.NewSliceB(base, cfg)` and mount
`usercontent.SliceBUnit(staged, staged)` on a separate `apix.Server`. The two
HTTP ports are `usercontent.ContentDeleter` and `usercontent.DeveloperWebhooks`.
The staging unit has the same registered name as Slice A, so it mounts separately
until the Captain combines the route declarations.

- `SliceBConfig.ShareIndex` takes a `usercontentstore.RecapShareIndex`. The Redis
  implementation is `usercontentstore.RedisRecapShareIndex{Cache: redis}`. It
  uses an owner comparison and delete in one Lua call after the Firestore commit.
  A missing dependency returns 503 before a recap delete commits.
- `SliceBConfig.ProfileCache` controls post-commit invalidation of the Python
  projection. Supply the effective namespace enable flag and global version.
  Version defaults to `1`. `InvalidationError` receives a countable signal with
  no owner identifier when an enabled cache cannot be invalidated.
- `SliceBConfig.Resolver` accepts a `WebhookResolver` with the same method as
  `net.Resolver.LookupNetIP`. The default uses the system resolver and checks
  every address with `safehttp.ValidateAddresses`. Use deterministic answers
  in staging. Enable and disable never resolve a target.
- `SliceBConfig.Delivery` accepts a `ButtonDelivery` with
  `DeliverButton(ctx, owner, target, event) error`. The store checks opt-in and
  serializes by owner and device. Deliver through the existing devwebhook
  transport with the event ID as the Idempotency-Key. A configured button
  without a delivery port returns 503. With a port, the route acknowledges all
  delivery outcomes with 200.

Configuration uses a single atomic Redis `EVAL`. The pooled `redisx.Client`
exposes individual commands, so the script provides the atomic boundary from
E10 without a connection-scoped `MULTI/EXEC` dependency. A corrupt health key
fails before any configuration write. Configuration and first-time status
writes re-check the account marker and remove their keys if it refuses the
write. Status initialization uses `SET NX` and returns the existing toggle when
a concurrent writer wins.

## Before recording

- Register the eight route policies and draft rule IDs. Move the draft inputs
  into the registered corpus when the Captain is ready to record their outcomes.
  Keep the existing Slice A manifest and recordings intact.
- Record exact `redis_observe` URL and toggle bytes and add `HGETALL` observation
  for `redis_hash_observe` in both harnesses. Pin the plain-value health
  key suffix and the seven-day TTL. Enable the profile cache in its deletion
  cases. Record the approved 404 for a missing user and the Go 400 for a
  configured 6to4 target.
- Bind the DNS cases to deterministic answers and route the button delivery
  cases to the hermetic provider. The retry fixture requires sequential 503
  and 200 responses to the same request.

## Before mounting

- B1a requires [Slice A and B1a to share the owner-conditional index
  operation](slice-b-share-index.md). The Slice A visibility path still needs
  this wiring.
- B2 requires the [wipe coverage receipt](slice-b-wipe-coverage.md) and
  [registration and delivery wiring](slice-b-registration.md). The existing
  devwebhook reader and auto-disable write must use the same enum-form URL and
  toggle bytes. Its button extension owns transport safety, retry, process and
  owner concurrency bounds, health, DLQ and notifier effects. The staging
  tests exercise the delivery port and receipt. The provider fixtures are for
  verifying the wired transport.

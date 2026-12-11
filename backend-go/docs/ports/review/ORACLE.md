# Review oracle

Slice A replays `GET /v1/entities?type=project` and `GET /v1/review/open-loops` against [32 Python recordings](../../../parity/corpus/review/MANIFEST.json). The recorder runs the real FastAPI app with synthetic data in a local Firestore emulator.

Projects cover owner scope, document order, the 500-document limit before filtering, and legacy and malformed workflow controls. Open loops cover request and profile time zones, the noon boundary, one-day fallback, completed days, encrypted cards, and the pending limit before malformed text is discarded. The corpus also checks authorization, account deletion, query errors, malformed stored data, and the absence of writes and provider calls.

Run from `backend-go` with the local recorder dependencies installed.

```sh
REVIEW_SURFACE_MODE=on OPEN_LOOPS_ENABLED=on CALLS_RECAP_MODE=off make parity-record UNIT=review
REVIEW_SURFACE_MODE=on OPEN_LOOPS_ENABLED=on CALLS_RECAP_MODE=off make parity-rerecord UNIT=review
make parity UNIT=review
make parity-selftest UNIT=review
TZ=UTC make parity-mutate UNIT=review
```

`D1` accounts for the transaction's deletion-marker read. The comparator still counts the HTTP admission check and all business reads. See [the Captain's integration answer](../integration/answers/review-integration.md) for serving prerequisites.

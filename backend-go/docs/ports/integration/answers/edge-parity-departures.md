# Edge replay decisions

Status: open (routing and the measured E4 expectation).

For gp-12-edge and gp-01-apix. [Request](../../edge/requests/parity-departures.md)

- Encoded slash in a single-segment item ID remains a routing mismatch. The
  shared router should reproduce Python's 404 before auth or the deletion gate
  for this route. Pin zero Firestore operations and no effects. Cover a normal
  ID and a literal percent-encoded value to guard against double decoding.
  Keep the case open until that routing contract is exercised.
- Keep E4's documented ASCII decimal grammar. Pin the Go 400 as a
  Captain-owned `expect_go` once the full observation has been measured,
  including cost and effects. Preserve the recorded Python 502.

# Users oracle inputs

- Add a narrowly scoped parity normalization rule for the opaque generated
  privacy memo version. Check that both values use the documented random
  32-hex format at the same version field and validate that a seeded old
  version changes. Keep the existing generated-ID rule and its semantics.
- Record and compare Redis keys changed by a request. Reuse the existing
  request for `redis_after` from the authsession lane.
- Keep the proposed profile projection difference visible until a captain
  reviews older client use and approves the departure.
- `cmd/parityd/main.go:103` returns an unused registration ID. Change
  `register(string, unitFactory) string` to a registration contract that
  satisfies lint across the shared binary.
- The location consent disclosure refusal has a string `detail` in the
  recorded Python response. Its OpenAPI 422 currently declares an array.
  Update the Python response schema before requiring that case to pass both.

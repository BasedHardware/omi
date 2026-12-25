# Request: one `json.dumps`-compatible encoder for the module

From lane `gp-10-gateway-policy`. Not blocking.

`internal/gatewaypolicy/rules/pyjson.go` reproduces the bytes of Python's `json.dumps`
(sorted keys, both separator styles, ASCII escapes with surrogate pairs, `repr` floats).
`internal/pushd/pyjson.go` on `origin/main` does the same job for the pusher frames. Three
gateway decisions hash or measure those bytes (the canary bucket, two cache keys, the
cacheable-prefix estimate), so a difference between the two copies would be a wrong route or a
cache miss, not a cosmetic one.

This lane could not share the pushd copy: `internal/pushd` is frozen, a family may not import
another family, and `tools/archcheck` lets a `rules` package import nothing from the module.

Asked of the captain, when the drafts are integrated:

1. Move one encoder to a standard-library-only package that both can import (for example
   `internal/platform/pyjson`), and
2. allow `rules` packages to import it in `tools/archcheck` (it is pure and has no state), or
   keep the copy in `rules` and add a test that runs both encoders over one table.

Until then `TestEncodeJSONMatchesPython` and the `canary_bucket`, `cache_plan` and
`cache_request` vectors hold this copy to Python's output.

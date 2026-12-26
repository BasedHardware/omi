# Cloud Tasks

Each task uses the configured queue and OIDC identity, a 1500-second deadline and a caller-supplied stable ID. Only ALREADY_EXISTS counts as a duplicate.

`TestDispatch` covers the contract, cancellation and size limits. `cmd/audiomerged` constructs the dispatcher in `main.go`.

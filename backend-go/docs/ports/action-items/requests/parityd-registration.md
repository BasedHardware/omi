Add `"action-items": mountActionItems,` to `registered` in `cmd/parityd/main.go` with case-unit-only mounting so unrelated factories cannot consume the seeded IDs.
Run replay with `./scripts/with-postgres.sh make parity UNIT=action-items` for real queue admission.

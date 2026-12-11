Register `"apps-catalog": mountAppsCatalog,` in the `registered` map in `cmd/parityd/main.go`.
The named factory in `cmd/parityd/unit_apps-catalog.go` mounts the catalog's real HTTP routes for parity.

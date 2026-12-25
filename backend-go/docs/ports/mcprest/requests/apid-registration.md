# Request: register `AuthMCPKey` and the `mcp` unit

To: `gp-00-captain`. From: `gp-35-mcp`. Status: open.

1. **`cmd/apid/auth.go`, one line** inside `authenticators`, next to the Firebase entry:

   ```go
   auth[apix.AuthMCPKey] = mcpkeys.New(mcpkeys.Config{Docs: docs, Redis: redis, Clock: c})
   ```

   This means `authenticators` must receive the docstore and Redis clients that `builder.go` already builds. Until this line exists, `Mount` refuses both Slice-1 routes (`internal/platform/apix/ports.go:17-20`).
2. **`docs/ports/integration/lanes.tsv`**: add the row `gp-35-mcp	mcp	backend-go/internal/api/mcprest backend-go/internal/adapters/mcpkeys backend-go/cmd/apid/mount_mcprest.go backend-go/docs/ports/mcprest backend-go/parity/corpus/mcp backend-go/cmd/parityd/unit_mcp.go`.
3. **`parity/units.json`**: add an `mcp` unit whose `go_paths` are the paths above. `internal/api/mcprest/**` must be one of them so archcheck's design rule maps the package to `docs/ports/mcprest/DESIGN.md` (`tools/archcheck/main.go:153-175`, `tools/archcheck/docs.go:161-195`).
4. **`mount_mcprest.go`**: the binary adapts `goalstore.Store` and `actionitemstore.Store` to the `mcprest` ports. Regenerate `units_gen.go`.

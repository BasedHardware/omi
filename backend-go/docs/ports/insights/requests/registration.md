# Insights registration

Add the insights row to `parity/units.json` with the nine routes and owned paths from ../DESIGN.md. Add `"insights": mountInsights` to the `cmd/parityd/main.go` registry, and include `mountInsights` in apid's generated unit registration. Keep the three generation routes routed to Python. Record/rerecord the synthetic corpus once the manifest row and Python recorder router allowlist are available.

For mixed-runtime cursor continuity, provide apid the existing `MEMORY_V3_CURSOR_SECRET` and optional `MEMORY_V3_CURSOR_TTL_SECONDS`. The parity mount uses a fixed synthetic key. Match it in the recorder before adding canonical pagination fixtures.

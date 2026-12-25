# A device-sync copy no longer shows beside the live lines it repeats

A pendant's safety copy that lands on its live row is stored whole. The v3 projection hides what it repeats
(`sync_repeats.hide`), but an app that predates v3 reads the stored row and showed the speech twice.

- `sync_repeats.as_served` applies the same rule when `GET /v1/conversations/{id}` and `GET /v1/conversations`
  answer with a row that is not a v3 conversation. Nothing stored changes. Shown lines keep their id and times.
- The Go detail route hands such a row to Python where its detail handoff is on. Without the handoff, and on the Go
  list, the row is served as stored.
- `CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE=off` turns this off too.

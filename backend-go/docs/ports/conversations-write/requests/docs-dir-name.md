# Request: the API directory and the docs directory do not pair

To: `gp-00-captain`. From: `gp-22-conversations-write`.

What: `tools/archcheck/docs.go:159-175` pairs `internal/api/<dir>` with `docs/ports/<unit>` when
`strings.ReplaceAll(unit, "-", "") == dir`. This lane's Owns are `internal/api/conversationwrites`
and `docs/ports/conversations-write`: `conversationswrite` != `conversationwrites`, so the first
Go file under `internal/api/conversationwrites` fails `make arch`.

Ask (pick one, the captain's call):
1. Rename the package directory to `internal/api/conversationswrite` (and the adapter to
   `internal/adapters/conversationswritestore`, mount `mount_conversationswrite.go`) in `units.json`
   `go_paths` and the lane's Owns. Recommended: no rule changes.
2. Or rename the docs directory to `docs/ports/conversation-writes`.

Answered (Round 4, `integration/answers/conversations-write-docs-dir-name.md`): keep both names;
archcheck resolves `internal/api/conversationwrites` to this directory through the registry. Closed.

# Associate the conversations API with its read design

To the captain. Resolve the API's design directory using the unit registry before falling
back to normalized package names in `tools/archcheck/docs.go:designRule`.
The registered API directory `internal/api/conversations` has its note at
`docs/ports/conversations-read/DESIGN.md`. The existing string comparison looks
for `conversations` and rejects that note. Add a checker test for this exact registry pair.

# Notes language across writer paths (#27083)

New note generation now applies one shared output-language instruction to both
one-shot and agentic notes, including the default shadow packet path and both
agent lookup modes. The instruction covers title, overview, headings, body,
tasks and events while preserving names and exact quotations. Legacy request
construction normalizes language names/tags and rejects sentinel/unsafe strings
before selecting the capture language or English. Packet-v2 keeps its existing
account-preference authority.

No flag, API field, routing model or persistence contract changes. The combined
prompt is notes-17, retaining main's notes-16 single-subject title rule and its
historical digest. Both agent cache-prefix variants advance to v10. Validated
notes-16 and earlier checkpoints remain reusable for identical inputs; no saved
notes are rewritten and no completed model work is repurchased.

Verification checklist:

- [x] Reproduce the missing agent instruction in both lookup modes.
- [x] Reproduce legacy/shadow raw language values reaching one-shot requests.
- [x] Exercise model-bound agent and one-shot requests in off/shadow/serve modes,
  including normalized names and unsafe language input.
- [x] Preserve names, exact quotes, single-subject titles and historical prompt versions.
- [x] Verify the final prompt digest and affected regression suite (490 tests).
- [ ] Pass normal push hooks and current-head CI.
- [ ] Obtain current-head CI and review before merge.

Synthetic fixture providers exercise request construction and note parsing; they
do not establish deployed-model language compliance or deployment completion.

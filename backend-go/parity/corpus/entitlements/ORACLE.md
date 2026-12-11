# Entitlements Slice 1 oracle

Python reference `a09850cd62db753029556299a53e7c46a9582b2a`, including #28056.

These are recorder inputs. Register the unit and rule IDs in `parity/units.json`, then run `make parity-record UNIT=entitlements` and `make parity-rerecord UNIT=entitlements`. The recorder owns the response, cost, manifest, and OpenAPI evidence. Register the Go mount before running the comparison.

| Cases | Python contract |
| --- | --- |
| `ent-paywall`, `ent-trial` | Paywall is disabled. Trial returns the full constant metadata with the catalog chat string when the legacy overlay is unset. |
| `ent-llm-five`, `ent-llm-three` | The inclusive cutoff and later non-date key qualify. Earlier rows do not. Equal totals keep first-seen order. The summary returns five ranked features and the dedicated endpoint defaults to three. |
| `ent-llm-empty`, `ent-llm-invalid` | Empty summary and rankings are JSON objects and arrays. Both invalid ranking bounds yield query validation errors. |
| `ent-llm-total` | Sum the primary desktop chat cost over all documents, treat null as zero, and round to six places. |
| `ent-usage-*` | Fall back from the invalid query zone to the owner zone. Filter UTC buckets by local calendar boundaries. All-time uses UTC years. The DST case spans a 23-hour day. |

P1 has no HTTP route of its own. `TestStoredPlanAndNoWrites` seeds the post-#28056 projected and fallback rows directly in the emulator. It verifies the inclusive paid boundary and reads the document back to prove D1. Add the P1 replay cases to phone-calls when the captain wires `entitlementstore.Plans` into its parity mount.

The design documents the extra R3 and R4 reads. Keep the comparator strict while resolving them.

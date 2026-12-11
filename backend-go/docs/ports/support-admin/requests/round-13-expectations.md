# Round 13 Support Admin expectations

Round 12 base `1961f51dd5922cf59c8846f17ddfb2c3e11849f0`. Request Captain-owned case expectations for the [Slice 1 design](../DESIGN.md) on the isolated `parityd` mount. Preserve each Python recording, keep the comparator exact, and keep the serving mount gated.

## Response departures

The IDs below omit the common `support-admin-` prefix. Each Go error body is `{"detail":"<value>"}`.

| Case | Go status | Detail value | Design |
| --- | ---: | --- | --- |
| `supportadmin-missing-key`, `supportadmin-secret-key-refused` | 403 | `Invalid admin key` | C1–C2, SA-D1–D2 |
| `supportadmin-operator-required` | 403 | `operator_required` | C3, SA-D3 |
| `fair-use-case-unverified` | 403 | `operator_verification_required` | C3, P2 |
| `supportadmin-ticket-required` | 422 | `X-Support-Ticket is required` | C5, SA-D5 |
| `feedback-context-target-deleting` | 409 | `target_deleting` | C6a, P5, SA-D7 |

## Durable audit departures

For the 16 cases below, expect one final document at `support_actions/3821628e-6b4d-4314-bfca-9219911de40e`, with zero deletes and a two-write budget for its start and finish. The private kit draws the ID from seed 40. The audit can be compared exactly:

- Common fields are `schema_version=support_action.v1`, `agent=support-admin`, `mechanism=admin_key`, `principal=admin_key:fixture`, `actor=uid-test-operator` and `apply=false`. Both timestamps equal the fixture clock `2026-12-01T08:00:00Z`.
- `command` and `attributes.route` use the registered route pattern. `summary` contains only the final HTTP `status`. The outcome is `succeeded` below 400 and `failed` otherwise. There is no `args_digest`.
- Verified content routes have `actor_verified=true`, `ticket=fixture-ticket` and `reason=Review record`. Aggregate report and flagged routes have `actor_verified=false` and empty ticket and reason strings.

| Case | Additional attributes | Target uid | Final status |
| --- | --- | --- | ---: |
| `chunk-after-cursor`, `chunk-first-page` | `window="41576"` | `uid-test-target` | 200 |
| `chunk-target-empty` | `window="1"` | `uid-test-target` | 200 |
| `supportadmin-chunk-window-zero` | `window="0"` | `fixture-target` | 200 |
| `device-ticket-found` | `target_source=diagnostics_ticket`, `ticket_id=ABCDEF123456` | `uid-test-target` | 200 |
| `device-ticket-missing` | Same ticket attributes | absent | 404 |
| `fair-use-case-found` | `target_source=case_ref`, `case_ref=ABCDEF123456` | `uid-test-target` | 200 |
| `fair-use-case-missing` | Same case attributes | absent | 404 |
| `fair-use-user-found` | Route only | `uid-test-target` | 200 |
| `feedback-context-missing` | `target_source=feedback_event`, `event_id=fixture-event` | absent | 404 |
| `feedback-context-target-deleting` | Same event attributes | `fixture-target` | 409 |
| `feedback-report-dates` | Route only | absent | 200 |
| `feedback-report-found` | `report_date=2026-11-30` | absent | 200 |
| `feedback-report-missing` | Same report date | absent | 404 |
| `flagged-filter-and-clamp` | `stage=warning` | absent | 200 |
| `supportadmin-audit-no-args-digest` | Route only | absent | 200 |

Apply C4 and P4 only to those writes. The lookup fixture records a bearer refusal in both runtimes. To exercise SA-D15 through the shared oracle, provide a deterministic credential-free Firebase verification and exact email-directory fixture to both recorders, then expect a pinned `support_audit_log` row without `email_sha256` on successful lookup. The emulator audit test verifies the omission on a record that was actually written.

## Read budgets for the isolated shell

Request exact per-case allowances for C3's admin roster lookup, C6's pinned marker and legal-hold reads and target existence check, C6a's owner-bound reread, and the isolated shell's fenced child reads and expiry transaction. The allowances below apply to the current emulator binding. Re-measure the serving binding once the Captain supplies the authoritative directory and projected owner reads.

| Case | Python reads | Isolated Go reads |
| --- | ---: | ---: |
| `chunk-after-cursor`, `chunk-target-empty`, `supportadmin-chunk-window-zero` | 1 | 6 |
| `chunk-first-page` | 2 | 7 |
| `device-ticket-found` | 0 | 4 |
| `device-ticket-missing` | 0 | 1 |
| `fair-use-case-found` | 1 | 7 |
| `fair-use-case-missing` | 1 | 2 |
| `fair-use-user-found` | 2 | 8 |
| `feedback-context-missing` | 1 | 2 |
| `feedback-context-target-deleting` | 1 | 5 |
| `fair-use-public-active-window` | 2 | 8 |
| `fair-use-public-found` | 3 | 11 |
| `fair-use-self` | 5 | 9 |

The official mutation runner requires a passing baseline. Re-run the stock parity and mutation commands after the Captain publishes the case-specific expectations and manifest.

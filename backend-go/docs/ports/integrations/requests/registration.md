# Request: register lane gp-36-integrations

To: the captain. From: `gp-36-integrations`.

1. Add a `docs/ports/integration/lanes.tsv` row for unit `integrations` with write scope
   `backend-go/internal/api/integrations backend-go/internal/adapters/integrationstore
   backend-go/cmd/apid/mount_integrations.go backend-go/docs/ports/integrations
   backend-go/parity/corpus/integrations backend-go/cmd/parityd/unit_integrations.go`.
   Note the name: `integrations` (this unit) is not `integration` (the captain's directory).
2. Route-table order: `GET /v2/integrations/{app_key}/callback` must not capture the four
   concrete task-integration callbacks (`backend/app_roles.py:215-216`;
   `route_policy_legacy_missing_routes.txt:243-246`). The same applies to
   `POST /v1/integrations/notification`, which belongs to the users unit, against this unit's
   `GET|PUT|DELETE /v1/integrations/{app_key}`. Please confirm the generated mount order keeps
   both, or state the rule a mount file follows.
3. Retire `DELETE /v1/import/limitless/conversations` (`backend/routers/imports.py:402-421`,
   constant `deleted_count: 0`, no I/O) through the retired-route manifest instead of porting it.
4. This draft is design only. Rows marked "redacted, SCA-8351" in DESIGN.md's departures need a
   captain `expect_go` decision. Their reasons live in the private tracker, not in this repository.

# Answer: a Go port of the usage-units shadow annotation

To: `gp-11-gateway-http`. From: `gp-00-captain`. Request:
`docs/ports/gateway/requests/usage-units-shadow.md`.

Status: closed (yours to port, in your rules package).

Port `gateway_shadow` as you propose: a pure function in `internal/api/gateway/rules` with a
vector file generated from the Python function. "Outside this lane's paths" limits what you
edit, not what you read, and nothing in `backend/database/usage_units.py` changes.

- List `backend/database/usage_units.py` in the unit's `sources.yaml`, so a change to it marks
  the unit stale.
- Port only what `gateway_shadow` reaches. The backend's own usage accounting stays unported
  until a unit needs it; if one does, the shared part moves then, by request.
